"""Read NVLSM snapshots without treating a switch GUID as a host PCI address."""
from collections import Counter, defaultdict
import re

from identity_history import valid_id

GUID = r'0x[0-9a-f]{16}'
PROBE = re.compile(r'received GPU Probe Request .{0,150}?\bstatus 0,.*?gpuGuid (' + GUID +
                   r'),.{0,130}?pciInfo 0x([0-9a-f]{1,8}), UUID (GPU-[\da-f-]{36})\b', re.I)
SWITCH = re.compile(r'Updated links for switch \( G?UID: (' + GUID +
                    r') \)\. Active links are \[([\d, -]*)\]\. Inactive links are \[([\d, -]*)\]', re.I)
PAIR = re.compile(r'(' + GUID + r'):(\d{1,3})\s+(' + GUID + r'):(\d{1,3})', re.I)
DUMP = re.compile(r'^\*\*\* nvlsm-bug-report: (start|end) file (?:\S*/)?(nvlsm-smdb.dump|neighbors)$')


def numbers(text):
    values = set()
    for value in text.split(',') if text else ():
        left, _, right = value.strip().partition('-')
        start, end = int(left), int(right or left)
        if not 0 <= start <= end <= 255:
            raise ValueError('port range')
        values.update(range(start, end + 1))
    return values


def unique(rows, key, value):
    if key not in rows:
        rows[key] = value
    elif rows[key] is not None and rows[key][:-1] != value[:-1]:
        rows[key] = None


class Subnet:
    """Keep only bounded, complete dumps from one report. No cross-file joins."""
    def __init__(self):
        self.block = self.table = ''
        self.done = set()
        self.bad = False
        self.probes = {}
        self.smi = {}
        self.states = {}
        self.ports = {}
        self.edges = []
        self.neighbors = {}
        self.gpus = set()
        self.switches = set()
        self.link_table = False
        self.missing = {}
        self.live = {}

    def observe(self, line, n, current_gpu):
        if self.bad:
            return
        try:
            self.consume(line.strip(), n, current_gpu)
        except (ValueError, IndexError):
            self.bad = True
        if (len(self.probes) + len(self.smi) + len(self.states) + len(self.live) + len(self.gpus) +
                len(self.switches) + len(self.missing) > 2048 or len(self.ports) > 16384
                or len(self.edges) > 8192 or len(self.neighbors) > 16384):
            self.bad = True

    def consume(self, text, n, current_gpu):
        marker = DUMP.fullmatch(text)
        if marker:
            action, name = marker.groups()
            if action == 'start':
                if self.block or name in self.done:
                    self.bad = True
                self.block = name
            elif name == self.block and not self.table:
                self.done.add(name)
                self.block = ''
            else:
                self.bad = True
            return
        if not self.block:
            if current_gpu and text.startswith('GPU Fabric GUID'):
                m = re.fullmatch(r'GPU Fabric GUID\s*:\s*(' + GUID + ')', text, re.I)
                if m:
                    unique(self.smi, m[1].lower(), (current_gpu, n))
            elif 'received GPU Probe Request' in text:
                m = PROBE.search(text[:1024])
                if m:
                    bus = int(m[2], 16)
                    address = f'{bus >> 16:04x}:{bus >> 8 & 255:02x}:{bus & 255:02x}.0'
                    unique(self.probes, m[1].lower(), (address, m[3].lower(), n))
            elif 'Updated links for switch' in text:
                info = re.search(r'Updated links for switch \( G?UID: (' + GUID +
                                 r') \)\. Active links are \[([\d, -]*)\]', text[:2048], re.I)
                if info:
                    self.live[info[1].lower()] = (numbers(info[2]), n)
                m = SWITCH.search(text[:2048])
                if m:
                    self.states[m[1].lower()] = (numbers(m[2]), numbers(m[3]), n)
            elif 'Missing GPU node guid' in text:
                m = re.search('Missing GPU node guid (' + GUID + r')\b', text, re.I)
                if m:
                    self.missing[m[1].lower()] = n
            elif 'Missing ' in text and 'GPU(s):' in text:
                for guid in re.findall('G?UID: (' + GUID + ')', text[:4096], re.I):
                    self.missing[guid.lower()] = n
            return
        if not text or text.startswith('#'):
            return
        if self.block == 'neighbors':
            m = PAIR.fullmatch(text.lower())
            if m:
                unique(self.neighbors, (m[1], int(m[2])), (m[3], int(m[4]), n))
            return
        if text.startswith('START_'):
            self.table = text[6:]
            if self.table == 'LINKS':
                self.link_table = True
            return
        if text.startswith('END_'):
            self.table = ''
            return
        if not text.lower().startswith('0x') or len(text) > 4096:
            return
        r = [x.strip().lower() for x in text.split(',')]
        guid = r[0]
        if not re.fullmatch(GUID, guid) or not int(guid, 16):
            return
        if self.table == 'GPU_NODES':
            self.gpus.add(guid)
        elif self.table == 'SWITCHES':
            self.switches.add(guid)
        elif (self.table == 'NODES' and r[2] == '2' and re.fullmatch(GUID, r[1])
              and int(r[1], 16)):
            self.switches.add(r[1])
        elif self.table == 'PORTS' and r[8] == 'valid' and re.fullmatch(GUID, r[2]):
            unique(self.ports, (guid, int(r[1])), (r[2], r[5], r[12], n))
        elif self.table == 'LINKS':
            self.edges.append((guid, int(r[1]), r[2], int(r[3]), n))

    def identities(self, inventory):
        ids = {}
        for address, device in inventory.items():
            values = {t['value'].lower() for t in device['fields'].get('uuid', []) if valid_id(t['value'])}
            if len(values) == 1:
                ids[address] = values.pop()
        count = Counter(ids.values())
        result = {}
        for guid in self.probes.keys() | self.smi.keys():
            if not int(guid, 16) or guid in self.switches:
                continue
            probe, smi = self.probes.get(guid), self.smi.get(guid)
            if (guid in self.probes and not probe) or (guid in self.smi and not smi):
                continue
            address, n = smi if smi else (probe[0], probe[2])
            uid = ids.get(address)
            if not uid or count[uid] != 1 or (probe and probe[:2] != (address, uid)):
                continue
            result[guid] = (address, uid, n)
        counts = Counter(t[0] for t in result.values())
        return {g: t for g, t in result.items() if counts[t[0]] == 1}

    def history_by_guid(self):
        # A reset can leave SMDB with management ports only. Never invent
        # a PCI address from device order. Require an entire reciprocal NVL8
        # cache, the missing nodes, and both switches' final active sets.
        if (self.gpus or len(self.switches) != 2 or len(self.missing) != 8
                or 'neighbors' not in self.done):
            return []
        result = []
        for g, line in self.missing.items():
            if not int(g, 16) or g in self.switches:
                return []
            counts = Counter()
            for i in range(1, 19):
                pg = f'0x{int(g,16) + i - 1:016x}'
                peer = self.neighbors.get((pg, i))
                if not peer:
                    return []
                sw, port, cache = peer
                back = self.neighbors.get((sw, port))
                if not back or back[:2] != (pg, i) or sw not in self.switches or not 1 <= port <= 72:
                    return []
                live, state = self.live.get(sw, (set(), 0))
                if state <= line or live != {73, 74} or (sw, port) in self.ports:
                    return []
                counts[sw] += 1
                result.append(dict(nodeGuid=g, switch=sw, port=port, link=i-1, kind='history',
                                   cacheLine=cache, reverseLine=back[2], stateLine=state, missingLine=line))
            if sorted(counts.values()) != [9, 9]:
                return []
        if len({(r['switch'], r['port']) for r in result}) != 144:
            return []
        return result

    def routes(self, report):
        if (self.bad or self.block or 'nvlsm-smdb.dump' not in self.done or
                not report['complete'] or report.get('nvlinkPorts') or report.get('fabricRoutes')):
            return []
        devices = self.identities(report['gpu_inventory'])
        if not self.gpus:
            return self.history_by_guid()
        # A masked or absent BDF/GUID table can still have SMI module numbers
        # and separate FM responses. Only join the cache after inventory checks.
        recovered = {}
        evidence = report.get('module_evidence')
        if evidence and len(evidence['modules']) == 8 and not self.link_table:
            from module_slots import cache_identities
            recovered = cache_identities(report, evidence)
            occupied = {row[0] for row in devices.values()}
            recovered = {g: v for g, v in recovered.items() if g not in self.probes
                         and g not in self.smi and v[0] not in occupied and g not in self.switches}
            devices.update(recovered)
        if not devices:
            return []
        current, cache = {}, {}
        for left, p, right, q, n in self.edges:
            if left in self.switches:
                left, p, right, q = right, q, left, p
            if left in self.gpus and right in self.switches:
                unique(current, (left, p), (right, q, n))

        # Neighbor records use *port* GUIDs. The port table is authoritative
        # for live GPUs. Only extrapolate for absent devices after verifying
        # the full PortGUID/PortLabel convention on a live 18-link peer.
        pattern = {}
        for (g, i), port in self.ports.items():
            if g in self.gpus and port and re.fullmatch(r'(?:gpu)?p\d+', port[2]):
                label = int(port[2].split('p')[-1])
                if label == i - 1 and int(port[0], 16) == int(g, 16) + label:
                    pattern.setdefault(g, set()).add(i)
        can_restore = any(s == set(range(1, 19)) for s in pattern.values())
        if 'neighbors' in self.done:
            for (pg, i), peer in self.neighbors.items():
                if not peer or not 1 <= i <= 18 or peer[0] not in self.switches:
                    continue
                back = self.neighbors.get(peer[:2])
                if not back or back[:2] != (pg, i):
                    continue
                g = f'0x{int(pg, 16) - i + 1:016x}'
                if g not in devices:
                    continue
                if g in self.gpus:
                    if i not in pattern.get(g, ()):
                        continue
                elif not can_restore or g not in self.missing:
                    continue
                cache[g, i] = (*peer, back[2])

        rows = []
        for g, i in sorted(current.keys() | cache.keys()):
            if g not in devices or not 1 <= i <= 18:
                continue
            address, uid, ref = devices[g]
            direct = current.get((g, i))
            saved = cache.get((g, i))
            if (g, i) in current and not direct:
                continue
            if direct and saved and direct[:2] != saved[:2]:
                saved = None
            switch, peer = (direct or saved)[:2]
            port = self.ports.get((switch, peer))
            if not port or not 1 <= peer <= 255:
                continue
            active, down, fm = self.states.get(switch, (set(), set(), None))
            local = self.ports.get((g, i))
            history = g not in self.gpus
            if history:
                if direct or not saved or port[1] != 'dwn' or peer not in down or peer in active:
                    continue
                kind = 'history'
            else:
                if not local or local[1] != 'act' or port[1] != 'act':
                    continue
                if not re.fullmatch(r'(?:gpu)?p' + str(i - 1), local[2]):
                    continue
                if not direct and (self.link_table or peer in down):
                    continue
                kind = 'measured' if direct else 'cache'
            row = dict(address=address, uuid=uid, link=i-1, switch=switch, port=peer, kind=kind,
                       identityLine=ref, switchLine=port[3])
            if g in recovered:
                row['moduleGuid'] = g
            if direct:
                row['line'] = direct[2]
            if saved:
                row.update(cacheLine=saved[2], reverseLine=saved[3])
            if history:
                row.update(missingLine=self.missing[g], stateLine=fm)
            else:
                row['localLine'] = local[3]
            rows.append(row)
        counts = Counter((r['switch'], r['port']) for r in rows)
        return [r for r in rows if counts[r['switch'], r['port']] == 1]
