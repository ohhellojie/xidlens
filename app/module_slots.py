"""Resolve HGX NVL8 module numbers within a single report, never by PCI order."""
import re

from identity_history import valid_id

BLACKWELL = re.compile(r'\bB[23]00\b|\[10de:(?:2901|3182)\]', re.I)
GUID = r'0x[\da-fA-F]{1,16}'
REQUEST = re.compile(
    r'received GPU Probe Request .*?header nodeID 0, header moduleId ([0-7]), '
    r'status 0, nodeId 0, gpuGuid (' + GUID + r'), .*?'
    r'(?:pciInfo ([^,]+), )?UUID (GPU-[\da-fA-F-]{36}), moduleId ([0-7])\b')
KINDS = ('direct', 'verified', 'history', 'inferred', 'board')


def record(mapping, key, value, line):
    old = mapping.setdefault(key, (value, line))
    if old and old[0] != value:
        mapping[key] = None  # conflicting observations cannot be fixed by a later repeat


def node_id(text):
    value = int(text, 16)
    if 0 < value < 2**64 - 1:
        return f'0x{value:016x}'


def device_type(gpu):
    return BLACKWELL.search(gpu['model']) or any(
        BLACKWELL.search(row['value']) for row in gpu['pciFields'].get('pci_model', []))


class FilteredSmi:
    """A filtered -q dump may omit GPU headers and end each record with Bus Id."""
    def __init__(self):
        self.active = False
        self.fields = {}

    def consume(self, text, n, parser):
        if text.startswith('---'):
            self.active = bool(re.fullmatch(r'---+\s*nvidia-smi\s+-q\b.*---+', text))
            self.fields.clear()
            return
        if not self.active or not text:
            return
        key, _, value = text.partition(':')
        key, value = key.strip(), value.strip()
        if key == 'Product Name':
            self.fields.clear()
            if not BLACKWELL.search(value):
                return
        elif not self.fields:
            return
        if (key not in {'Product Name', 'GPU UUID', 'Serial Number', 'Minor Number', 'VBIOS Version',
                        'Board ID', 'Board Part Number', 'Chassis Serial Number', 'Module Id', 'Bus Id'}
                or key in self.fields or len(value) > 128):
            self.fields.clear()
            return
        self.fields[key] = (value, n, text)
        if key != 'Bus Id':
            return
        fields, self.fields = self.fields, {}
        match = re.fullmatch(r'([0-9a-fA-F]{4,8}):([\da-fA-F]{2}):([01][\da-fA-F])\.([0-7])', value)
        if not match or int(match[1], 16) > 65535 or 'Board ID' not in fields:
            return
        address = f'{int(match[1], 16):04x}:{value.split(":", 1)[1].lower()}'
        for label, name in [('Bus Id', 'pci'), ('Product Name', 'model'), ('Serial Number', 'serial'),
                            ('GPU UUID', 'uuid')]:
            if label in fields:
                val, line, original = fields[label]
                parser.field(address, name, address if name == 'pci' else val, line, original,
                             'nvidia_smi_snapshot')
        if 'Module Id' in fields:
            _, line, original = fields['Module Id']
            parser.module_evidence.module(address, original, line)
        parser.r['recognized'] = True


class ModuleEvidence:
    def __init__(self):
        self.smi = {}
        self.probes = {}
        self.bad = False

    def module(self, address, text, line):
        match = re.fullmatch(r'Module Id\s*:\s*([1-8])', text)
        if match and len(self.smi) < 256:
            record(self.smi, address, int(match[1]), line)
        elif match or re.fullmatch(r'Module Id\s*:\s*\d+', text):
            self.bad = True

    def probe(self, text, line):
        m = REQUEST.search(text[:1024])
        if not m:
            return
        slot, uid = int(m[1])+1, m[4].lower()
        guid = node_id(m[2])
        address = ''
        if m[3] and m[3] not in ('N/A', 'Unknown'):
            if not re.fullmatch(r'0x[\da-fA-F]{1,8}', m[3]):
                self.bad = True
                return
            bus = int(m[3], 16)
            if not bus or (bus & 255) > 31:
                self.bad = True
                return
            address = f'{bus >> 16:04x}:{bus >> 8 & 255:02x}:{bus & 255:02x}.0'
        if m[1] != m[5] or not guid or not valid_id(uid):
            self.bad = True
            return
        record(self.probes, slot, (guid, uid, address), line)

    def finish(self, history, subnet):
        if self.bad or history.bad or subnet.bad:
            return None
        return dict(smi=self.smi, probes=self.probes, modules=history.modules,
                    guids=subnet.smi, switches=list(subnet.switches))


def cache_identities(report, evidence):
    # Provisional cache candidates only. convert() requires the final PCI
    # inventory to independently resolve the same address and node GUID.
    modules = evidence['modules']
    candidates = {}
    if any(not row for row in evidence['smi'].values()):
        return {}
    for address, (slot, line) in evidence['smi'].items():
        candidates[address] = (slot, line)
    for slot, observation in evidence['probes'].items():
        if not observation:
            return {}
        (guid, uid, _), n = observation
        if modules[slot][0] != guid:
            return {}
        for addr, item in report['gpu_inventory'].items():
            ids = item['fields'].get('uuid', [])
            if len(ids) == 1 and ids[0]['value'].lower() == uid:
                if candidates.setdefault(addr, (slot, n))[0] != slot:
                    return {}
    devices = {}
    for addr, (slot, line) in candidates.items():
        ids = report['gpu_inventory'].get(addr, {}).get('fields', {}).get('uuid', [])
        guid = modules[slot][0]
        if guid in devices:
            return {}
        if len(ids) == 1 and valid_id(ids[0]['value']):
            devices[guid] = (addr, ids[0]['value'].lower(), line)
    return devices


def resolve(report, evidence):
    """A probe is historical unless there is a matching current SMI observation."""
    gpus = report['gpus']
    if not report['complete'] or not evidence or not 1 <= len(gpus) <= 8:
        return {}
    smi, probes, modules, guids = (evidence[k] for k in ('smi', 'probes', 'modules', 'guids'))
    if not (smi or probes or modules) or not any(device_type(g) for g in gpus):
        return {}
    if any(None in d.values() for d in (smi, probes, guids)):
        return {}
    if any(g.get('identityHistory') or '冲突' in (g['uuid'], g['sn'], g['slot']) for g in gpus):
        return {}
    inventory = {g['pci']: g for g in gpus if device_type(g)}
    uuids = [g['uuid'].lower() for g in gpus if valid_id(g['uuid'])]
    if len(set(uuids)) != len(uuids) or len({v[0] for v in smi.values()}) != len(smi):
        return {}
    if any(not node_id(g) or g in evidence['switches'] for g in guids):
        return {}
    if len({v[0] for v in guids.values()}) != len(guids):
        return {}
    by_address = {addr: (guid, n) for guid, (addr, n) in guids.items()}
    mapping = {m: guid for m, (guid, _) in modules.items()}
    by_uid, by_bus = {}, {}
    for slot, ((guid, uid, address), n) in probes.items():
        if (mapping.setdefault(slot, guid) != guid or uid in by_uid or
                (address and address in by_bus)):
            return {}
        by_uid[uid] = (slot, n)
        if address:
            by_bus[address] = (slot, n)
            if address in inventory and inventory[address]['uuid'] and inventory[address]['uuid'].lower() != uid:
                return {}
    if (len(set(mapping.values())) != len(mapping) or
            any(not node_id(x) or x in evidence['switches'] for x in mapping.values())):
        return {}
    reverse = {v: k for k, v in mapping.items()}
    result = {}
    for address, gpu in inventory.items():
        uid = gpu['uuid'].lower()
        sources = {}
        if address in smi:
            sources['smi'] = smi[address]
        if address in by_bus:
            sources['probe'] = by_bus[address]
        if uid in by_uid:
            slot, n = by_uid[uid]
            if probes[slot][0][2] not in ('', address):
                return {}
            sources['uuid'] = (slot, n)
        guid, line = by_address.get(address, ('', None))
        if guid in reverse:
            sources['fabric'] = (reverse[guid], line)
        if not sources:
            continue
        slot = next(iter(sources.values()))[0]
        if (any(m != slot for m, _ in sources.values()) or
                (guid and mapping.get(slot, guid) != guid)):
            return {}
        refs = {key: n for key, (_, n) in sources.items()}
        if 'uuid' in refs:
            refs['identity'] = gpu['fields']['uuid'][0]['evidence']['line']
        if slot in modules:
            refs['module'] = modules[slot][1]
        if slot in probes:
            (_, probe_uid, probe_address), probe_line = probes[slot]
            if ((probe_address and probe_address != address) or (uid and probe_uid != uid)):
                return {}
            refs['probe'] = probe_line
        if guid:
            refs['fabric'] = line
        current = 'smi' in sources or 'fabric' in sources
        kind = ('verified' if len(sources) > 1 else 'direct') if current else 'history'
        result[address] = dict(slot=slot, kind=kind, nodeGuid=mapping.get(slot, guid), refs=refs)

    used = {card['slot'] for card in result.values()}
    node_ids = [c['nodeGuid'] for c in result.values() if c['nodeGuid']]
    if len(used) != len(result) or len(node_ids) != len(set(node_ids)):
        return {}
    # Seven trusted current bindings, eight distinct live PCI devices and
    # eight FM modules leave exactly one possible assignment. Never chain guesses.
    if (len(inventory) == len(modules) == 8 and len(used) == 7 and
            all(c['kind'] in ('direct', 'verified') for c in result.values()) and
            all(g.get('pciEvidence') and valid_id(g['uuid']) for g in inventory.values())):
        slot, = set(modules) - used
        address, = set(inventory) - result.keys()
        if address not in by_address and slot not in probes:
            result[address] = dict(slot=slot, kind='inferred', nodeGuid=mapping[slot],
                                   refs=dict(module=modules[slot][1], pci=inventory[address]['pciEvidence']['line']))
    return result


def validate_positions(data):
    """Drop the entire optional association on conflicts; keep the raw inventory."""
    rows = [g for g in data['gpus'] if 'modulePosition' in g]
    if not rows:
        return
    seen, nodes = set(), set()
    inferred = 0
    for gpu in rows:
        card = gpu['modulePosition']
        slot, kind, guid, refs = (card[k] for k in ('slot', 'kind', 'nodeGuid', 'refs'))
        if (not data['complete'] or gpu.get('identityHistory') or not device_type(gpu)
                or type(slot) is not int or not 1 <= slot <= 8 or slot in seen
                or kind not in KINDS or not isinstance(guid, str)
                or (guid and (not re.fullmatch(r'0x[\da-f]{16}', guid) or not node_id(guid) or guid in nodes))):
            raise ValueError('模块编号或设备身份冲突')
        seen.add(slot)
        nodes.add(guid)
        if not isinstance(refs, dict) or not refs or any(
                key not in ('smi', 'probe', 'identity', 'uuid', 'module', 'fabric', 'board', 'pci')
                or type(n) is not int or not 1 <= n <= data['lines'] for key, n in refs.items()):
            raise ValueError('模块证据无效')
        if kind == 'inferred':
            inferred += 1
            if not guid or set(refs) != {'module', 'pci'}:
                raise ValueError('推算缺少模块清单')
        elif kind == 'board':
            if not data.get('slotHistory') or set(refs) != {'module', 'board', 'pci'}:
                raise ValueError('槽位依据不完整')
        elif kind == 'history':
            if 'probe' not in refs or not guid:
                raise ValueError('缺少历史探测')
        elif not ('smi' in refs or ('fabric' in refs and guid)):
            raise ValueError('缺少采集时的设备记录')
    if inferred and (inferred != 1 or len(seen) != 8 or
                     any(g['modulePosition']['kind'] in ('board', 'history') for g in rows)):
        raise ValueError('无法唯一推算')
