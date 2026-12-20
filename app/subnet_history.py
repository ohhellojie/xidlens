"""Recover a historical NVL8 map without converting inferred identities to measurements."""
import re

from identity_history import valid_id
from module_slots import device_type

GUID = r'(0x[0-9a-fA-F]{16})'
MODULE = re.compile(r'nodeID 0, moduleId ([0-7]), gpuGuid ' + GUID + ',')
PORTS = re.compile(r'UID: ' + GUID + r' \) received general port info response message: '
                   r'NodeId 0, moduleId ([0-7]), numPortEntries 18\b')
MISSING = re.compile(r'Missing GPU node guid ' + GUID + r', chassisId 0, slotNumber \d+, hostId 1, deviceId ([1-8]) ')
ENTRY = re.compile(r'entries\[(\d\d?)\] smPortNum (\d\d?) portLID (0x[\da-fA-F]{1,4})')
ENTRY_BLOCK = re.compile(rb'(?:' + ENTRY.pattern.encode() + rb' {0,4}\r?\n){1,18}')
LID = re.compile(GUID + r'\s+(0x[\da-fA-F]{1,4})\s+(0x[\da-fA-F]{1,4})')
DOWN = re.compile(r'Switch ' + GUID + r'.*? port (\d{1,3})\s*\(Access\) changed state from ACTIVE to DOWN')
REMOVE = re.compile(r'Removed port with GUID:' + GUID + r' LID range \[(\d{1,5}), (\d{1,5})\]')
STAMP = re.compile(r'^\[?([A-Za-z]{3}) +(\d\d?) (?:(\d{4}) )?(\d\d:\d\d:\d\d)(?: (\d{6}))?')
MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
# Vendor's physical SXM1..8 -> BIOS GPU order, not a PCI bus ordering rule.
BIOS = (3, 1, 2, 0, 4, 6, 5, 7)


def stamp(line):
    m = STAMP.match(line)
    if m and m[1] in MONTHS:
        return f'{m[1]} {int(m[2]):02d} {m[4]}', m[3], m[5]
    return None, None, None


def slot_inventory(report):
    """Prefer explicit NVIDIA evidence. Only fall back to an audited board profile."""
    if (not report.get('complete') or len(report['gpus']) != 8 or
            report.get('nvlinkPorts') or report.get('fabricRoutes')):
        return {}
    cards = [gpu.get('modulePosition') for gpu in report['gpus']]
    if not any(cards) or all(c and c['kind'] == 'board' for c in cards):
        return board_slots(report)
    slots = {}
    for gpu, card in zip(report['gpus'], cards):
        if (not card or card['kind'] in ('board', 'inferred') or not device_type(gpu)
                or gpu.get('identityHistory') or not valid_id(gpu['uuid'])
                or len(gpu['fields'].get('uuid', [])) != 1 or gpu.get('slot') == '冲突'):
            return {}
        uid = gpu['fields']['uuid'][0]
        refs = card['refs']
        line = refs.get('smi') or refs.get('probe') or refs.get('fabric')
        if not line or not card.get('nodeGuid') or uid['value'].lower() != gpu['uuid'].lower():
            return {}
        slots[card['slot']] = (gpu['pci'], gpu['uuid'].lower(), line, uid['evidence']['line'])
    if len(slots) != 8 or any(len({v[i] for v in slots.values()}) != 8 for i in (0, 1)):
        return {}
    return slots


def board_slots(report):
    if (not report.get('complete') or report.get('nvlinkPorts') or report.get('fabricRoutes')
            or not re.fullmatch(r'G894-SD3-AAX7(?:-000)?', report['server']['model'])
            or len(report['gpus']) != 8):
        return {}
    slots = {}
    for g in report['gpus']:
        fields = g.get('pciFields', {}).get('slotDesignation', [])
        if (len(fields) != 1 or 'B300' not in g['model'] or not valid_id(g['uuid'])
                or g.get('identityHistory') or g.get('slot') == '冲突'
                or len(g['fields'].get('uuid', [])) != 1):
            return {}
        field = fields[0]
        m = re.fullmatch(r'SXM([1-8])_GPU([0-7])', field['value'])
        if not m or BIOS[int(m[1])-1] != int(m[2]) or str(g.get('index', '')) not in ('', m[2]):
            return {}
        if not field.get('bus_evidence') or not field.get('evidence'):
            return {}
        if g['fields']['uuid'][0]['value'].lower() != g['uuid'].lower():
            return {}
        slots[int(m[1])] = (g['pci'], g['uuid'].lower(), field['evidence']['line'], field['bus_evidence']['line'])
    if any(len({v[i] for v in slots.values()}) != 8 for i in (0, 1)):
        return {}
    return slots


class SlotHistory:
    """Keep the last contiguous port response per module, not all FM heartbeats."""
    def __init__(self):
        self.modules, self.missing, self.blocks = {}, {}, {}
        self.removed, self.down, self.lids = {}, {}, {}
        self.pending = None
        self.in_lids = self.done = self.bad = False

    def entry_prefix(self, data, first, tables):
        """Only batch contiguous rows still belonging to this response."""
        start, rows = self.pending
        if self.bad or first != start + len(rows) + 1:
            return 0
        # The first bytes only narrow the search. Even the last byte of
        # the last port must agree before reusing the validated length.
        if not rows and (prior := tables.get(data[:48])) and data.startswith(prior):
            return len(prior)
        match = ENTRY_BLOCK.match(data)
        if not match or data.count(b'\n', 0, match.end()) > 18 - len(rows):
            return 0
        return match.end()

    def accept_entries(self, block):
        # Keep the original rows (including padding) for resolve() to check
        # numbering, duplicate LIDs and completeness just as for observe().
        _, rows = self.pending
        rows.extend(block.decode('ascii').splitlines())
        if len(rows) == 18:
            self.pending = None

    def observe(self, line, n):
        if self.bad:
            return
        if self.pending:
            start, rows = self.pending
            if line.startswith('entries[') and len(line) <= 128 and n == start + len(rows) + 1:
                rows.append(line)
                if len(rows) == 18:
                    self.pending = None
                return
            self.pending = None
        if line.startswith('fmMajorVer '):
            m = MODULE.search(line[:256])
            if m:
                guid, slot = m[2].lower(), int(m[1])+1
                prior = self.modules.get(slot)
                if prior and prior[0] != guid:
                    self.bad = True
                self.modules[slot] = guid, n
        elif 'received general port info response message:' in line:
            m = PORTS.search(line[:512])
            if m:
                guid, slot = m[1].lower(), int(m[2])+1
                if self.modules.get(slot, (None,))[0] != guid:
                    return
                self.pending = n, []
                self.blocks[guid] = (*self.pending, stamp(line))
        elif 'Missing GPU node guid' in line:
            m = MISSING.search(line[:512])
            if m:
                self.missing[int(m[2])] = m[1].lower(), n, stamp(line)
        elif line.startswith('*** nvlsm-bug-report: ') and line.rstrip().endswith('/guid2nvlid'):
            begin = line.startswith('*** nvlsm-bug-report: start file ')
            if self.done or self.in_lids == begin:
                self.bad = True
            self.in_lids, self.done = begin, not begin
        elif self.in_lids:
            m = LID.fullmatch(line.strip())
            if m:
                key = int(m[1], 16)
                if key in self.lids or m[2] != m[3] or len(self.lids) >= 4096:
                    self.bad = True
                self.lids[key] = int(m[2], 16), n
        elif 'changed state from ACTIVE to DOWN' in line:
            m = DOWN.search(line[:512])
            if m:
                key = m[1].lower(), int(m[2])
                time = stamp(line)
                if key not in self.down or self.down[key][0][0] != time[0]:
                    self.down[key] = time, n
                if len(self.down) > 4096:
                    self.bad = True
        elif 'Removed port with GUID:' in line:
            m = REMOVE.search(line[:512])
            if m and m[2] == m[3]:
                self.removed[int(m[1], 16)] = int(m[2]), n, stamp(line)[0]
                if len(self.removed) > 4096:
                    self.bad = True

    def resolve(self, routes):
        if (self.bad or not self.done or len(self.modules) != 8 or len(self.missing) != 8
                or len(routes) != 144 or not all(r.get('nodeGuid') for r in routes)):
            return []
        by_port = {(r['nodeGuid'], r['link']): r for r in routes}
        result = []
        seen = set()
        for slot in range(1, 9):
            guid, module_line = self.modules[slot]
            missing, missing_line, (when, year, _) = self.missing[slot]
            if not when or not year or guid != missing or guid not in self.blocks:
                return []
            start, entries, (at, y, _) = self.blocks[guid]
            if (len(entries) != 18 or max(start+18, module_line) >= missing_line or y != year
                    or at[:6] != when[:6] or at > when):
                return []
            ports = []
            for i, entry in enumerate(entries):
                m = ENTRY.fullmatch(entry.strip())
                row = by_port.get((guid, i))
                if (not row or not m or int(m[1]) != i or int(m[2]) != i+1
                        or row['missingLine'] != missing_line):
                    return []
                pg, lid = int(guid, 16)+i, int(m[3], 16)
                switch_port = row['switch'], row['port']
                if (not lid or lid in seen or pg not in self.lids or pg not in self.removed
                        or switch_port not in self.down):
                    return []
                seen.add(lid)
                cached, lid_line = self.lids[pg]
                removed, removed_line, removed_at = self.removed[pg]
                (down, _, micros), down_line = self.down[switch_port]
                if cached != lid or removed != lid or down != when or removed_at != when or not micros:
                    return []
                ports.append(dict(link=i, lid=lid, fmLine=start+i+1, lidLine=lid_line,
                                  removedLine=removed_line, downLine=down_line, micros=micros))
            result.append(dict(slot=slot, nodeGuid=guid, moduleLine=module_line, missingLine=missing_line,
                               when=when, year=year, response=at, responseLine=start, ports=ports))
        return result


def bind_history(report, history):
    slots = slot_inventory(report)
    if not slots:
        return []
    result = []
    for card in history:
        address, uuid, slot_line, bus_line = slots[card['slot']]
        gpu = next(g for g in report['gpus'] if g['pci'] == address)
        position = gpu.get('modulePosition')
        if position and position['nodeGuid'] != card['nodeGuid']:
            return []
        result.append(dict(card, address=address, uuid=uuid, slotLine=slot_line, busLine=bus_line,
                           source='module' if position else 'board'))
    return result
