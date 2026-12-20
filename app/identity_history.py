"""Track time-scoped GPU identity without rewriting the device's historical fields."""
from collections import defaultdict
import re

from fabric_topology import DEVICE, timestamp
from gpu_summary_core import bdf

FM_DEVICE = re.compile(r'(?:fid: 0 +(?:Partition ID: 0 +)?Physical ID|'
                       r'Compute NodeId: 0 +(?:Partition ID: 0 +)?GPU ID): \d+ +Index: \d+ +Handle: \S+ +PCI Bus ID:')

UUID = re.compile(r'GPU-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', re.I)


def valid_id(value):
    return bool(UUID.fullmatch(value) and value[4:].strip('0-'))


class IdentityHistory:
    def __init__(self):
        self.samples = defaultdict(dict)
        self.snapshots = {}
        self.epoch = None
        self.invalid = set()
        self.kernel = {}
        self.overflow = False

    def field(self, address, key, value, origin, evidence):
        if key not in ('uuid', 'serial') or not address or len(value) > 100:
            return
        n = evidence['line']
        if key == 'uuid':
            if not valid_id(value):
                return
            value = value.lower()
        if origin == 'kernel_history':
            if len(self.kernel) >= 20000:
                self.overflow = True
                return
            self.kernel[n] = dict(address=address, uuid=value, line=n,
                                  time=evidence['time']['raw'], section=evidence['section'],
                                  boot=evidence['boot_marker'])
        elif origin == 'kernel_history_adjacent':
            prev = self.kernel.get(n - 1)
            if prev and prev['address'] == address and prev['section'] == evidence['section']:
                prev.update(sn=value, serialLine=n)
        elif origin in ('proc_information', 'nvidia_smi_snapshot', 'report_header', 'nvidia-smi CSV'):
            bucket = self.samples[address]
            if len(bucket) >= 32:
                self.overflow = True
                return
            bucket.setdefault((origin, key, value), n)

    def observe(self, line, n, scope):
        # Identity is stated explicitly even in older FM builds whose
        # physical wiring is unknown. Never infer a module from GPU ID.
        if 'fabric topology file ' in line:
            self.epoch = (n, scope) if timestamp(line) else None
            return
        if not self.epoch or self.epoch[1] != scope or not FM_DEVICE.search(line):
            return
        key = self.epoch[0]
        match = DEVICE.search(line)
        time = timestamp(line)
        if not match or not time or not valid_id(match[4]):
            return
        if len(self.snapshots) >= 1024 and key not in self.snapshots:
            self.overflow = True
            return
        snapshot = self.snapshots.setdefault(key, {})
        address, uuid = bdf(match[1]), match[4].lower()
        if (address in snapshot and snapshot[address]['uuid'] != uuid or
                any(a != address and v['uuid'] == uuid for a, v in snapshot.items()) or
                len(snapshot) >= 16 and address not in snapshot):
            self.invalid.add(key)
            return
        snapshot.setdefault(address, dict(uuid=uuid, line=n, time=time, address=address, source='fm'))

    def current(self, address):
        # Require a proc record and an independent SMI snapshot. Never promote
        # the last kernel message or a lone historical FM inventory to current.
        bucket = self.samples[address]
        uuids = {value for _, key, value in bucket if key == 'uuid'}
        if len(uuids) != 1:
            return
        uuid = next(iter(uuids))
        proc = bucket.get(('proc_information', 'uuid', uuid))
        smi = bucket.get(('nvidia_smi_snapshot', 'uuid', uuid))
        if not proc or not smi:
            return
        serials = {v for _, key, v in bucket if key == 'serial'}
        result = dict(uuid=uuid, procLine=proc, smiLine=smi)
        if len(serials) == 1:
            sn = next(iter(serials))
            line = bucket.get(('nvidia_smi_snapshot', 'serial', sn))
            if line:
                result.update(sn=sn, serialLine=line)
        return result

    def finish(self, result):
        # Raw parser results are also a public JSON format. Keep only the
        # compact observations that are needed for ambiguous addresses.
        for key in self.invalid:
            self.snapshots.pop(key, None)
        fields = result['gpu_inventory']
        addresses = set(fields).union(*(set(s) for s in self.snapshots.values()))
        gpus = [dict(pci=a, fields=fields.get(a, {}).get('fields', {})) for a in sorted(addresses)]
        events = (dict(kind=e['kind'], address=e['address'], code=e['code'], line=e['evidence']['line'],
                       section=e['evidence']['section'], boot=e['evidence']['boot_marker'])
                  for e in result['event_records'] if e['kind'] == 'xid')
        self.attach(gpus, events, result['complete'], set(fields))
        return {g['pci']: g['identityHistory'] for g in gpus if 'identityHistory' in g}

    def attach(self, gpus, events, complete, present=None):
        if self.overflow or not complete:
            return
        history = defaultdict(list)
        previous = {}
        # Only compare consecutive, dated inventories. A changed BDF is
        # observable, while the reason for that change is not.
        for snapshot in sorted(self.snapshots.values(), key=lambda rows: min(v['time'] for v in rows.values())):
            prior = {v['uuid']: a for a, v in previous.items()}
            for address, row in snapshot.items():
                records = history[address]
                before = prior.get(row['uuid'])
                if before and before != address and previous[before]['time'] < row['time']:
                    row.update(previous=before, previousLine=previous[before]['line'])
                    if address in previous and before in snapshot and previous[address]['uuid'] == snapshot[before]['uuid']:
                        row['swap'] = True
                if records and records[-1]['uuid'] == row['uuid'] and not row.get('previous'):
                    records[-1].update(lastLine=row['line'], lastTime=row['time'])
                else:
                    records.append(row)
            previous = snapshot

        alarms = defaultdict(list)
        for event in events:
            if event['kind'] != 'xid':
                continue
            n = event['line']
            row = self.kernel.get(n - 1) or self.kernel.get(n - 2)
            if (row and row.get('serialLine', row['line']) == n - 1 and row['address'] == event['address']
                    and row['section'] == event['section'] and row['boot'] == event['boot']):
                alarms[row['address']].append(dict(row, eventLine=n, code=event['code'], source='kernel'))

        owners = defaultdict(set)
        for addr, bucket in self.samples.items():
            for _, key, value in bucket:
                if key == 'uuid':
                    owners[value].add(addr)
        for gpu in gpus:
            address = gpu['pci']
            current = self.current(address)
            if current and len(owners[current['uuid']]) != 1:
                current = None
            fm = history[address]
            kernel = alarms[address]
            ids = {r['uuid'] for r in fm + kernel}
            ids.update(t['value'].lower() for t in gpu['fields'].get('uuid', []) if valid_id(t['value']))
            archived = present is not None and address not in present and fm
            if not archived and len(ids) < 2 and not any(r.get('previous') for r in fm):
                continue
            identity = dict(inventory=fm, alarms=kernel)
            if current:
                identity['current'] = current
            gpu['identityHistory'] = identity
