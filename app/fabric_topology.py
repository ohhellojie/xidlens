"""Recover endpoint candidates from Fabric Manager evidence, never as measured ports."""
import re

from gpu_summary_core import bdf

# Physical GPU module -> local Link 0..17 -> (physical switch, port).
# Observed with nvlink -R and FM module IDs. Cross-checked against the
# DGXH100_HGXH100 wiring build below. PCI addresses are always report-local.
H100 = (
    ((1, 36), (1, 37), (0, 40), (0, 41), (3, 58), (3, 59), (2, 62), (2, 63), (3, 63), (3, 62), (2, 45), (1, 40), (0, 44), (0, 45), (2, 43), (2, 42), (1, 46), (1, 47)),
    ((2, 46), (2, 47), (1, 2), (1, 3), (2, 41), (2, 40), (1, 5), (1, 4), (0, 46), (0, 47), (2, 34), (1, 32), (3, 34), (3, 35), (0, 43), (0, 42), (3, 38), (3, 39)),
    ((3, 61), (3, 60), (1, 39), (1, 38), (3, 57), (3, 56), (0, 53), (0, 52), (2, 50), (2, 51), (1, 33), (2, 52), (0, 49), (0, 48), (2, 16), (2, 17), (1, 1), (1, 0)),
    ((3, 47), (3, 46), (1, 50), (1, 51), (3, 43), (3, 42), (2, 3), (2, 2), (0, 33), (0, 32), (1, 53), (2, 35), (0, 37), (0, 36), (1, 62), (1, 63), (2, 38), (2, 39)),
    ((1, 57), (1, 56), (2, 60), (2, 61), (3, 48), (3, 49), (0, 59), (0, 58), (3, 53), (3, 52), (2, 44), (1, 52), (0, 62), (0, 63), (2, 37), (2, 36), (1, 49), (1, 48)),
    ((2, 33), (2, 32), (3, 37), (3, 36), (2, 0), (2, 1), (0, 34), (0, 35), (1, 6), (1, 7), (2, 19), (1, 42), (3, 33), (3, 32), (0, 39), (0, 38), (1, 35), (1, 34)),
    ((1, 54), (1, 55), (3, 45), (3, 44), (1, 58), (1, 59), (3, 41), (3, 40), (2, 56), (2, 57), (1, 43), (2, 53), (0, 55), (0, 54), (2, 49), (2, 48), (0, 51), (0, 50)),
    ((1, 60), (1, 61), (3, 50), (3, 51), (1, 45), (1, 44), (2, 59), (2, 58), (3, 54), (3, 55), (1, 41), (2, 18), (0, 56), (0, 57), (2, 54), (2, 55), (0, 61), (0, 60)),
)
PORTS = {port: (gpu, link) for gpu, links in enumerate(H100) for link, port in enumerate(links)}
MASKS = (0xffffffff00000000, 0xffffffff000000ff, 0xffffffff000f000f, 0xffffffff00000000)
BUILD = ('/dgxh100_hgxh100_topology successfully. topology name: DGXH100_HGXH100, '
         'build time: Mon Feb 27 17:25:17 2023')
# Physical pairs in NVIDIA Fabric Manager 535.86.10, dgxa100_hgxa100_topology.
# The single-baseboard profile uses NVSwitch physical IDs 8..13.
A100 = (
    ((11, 9), (11, 8), (8, 25), (8, 24), (10, 30), (10, 31), (13, 12), (13, 13), (9, 12), (9, 13), (12, 31), (12, 30)),
    ((11, 30), (11, 31), (8, 27), (8, 26), (10, 13), (10, 12), (13, 25), (13, 24), (9, 34), (9, 35), (12, 15), (12, 14)),
    ((11, 29), (11, 28), (8, 34), (8, 35), (10, 34), (10, 35), (13, 26), (13, 27), (9, 8), (9, 9), (12, 12), (12, 13)),
    ((11, 34), (11, 35), (8, 32), (8, 33), (10, 14), (10, 15), (13, 15), (13, 14), (9, 15), (9, 14), (12, 34), (12, 35)),
    ((11, 27), (11, 26), (8, 10), (8, 11), (10, 28), (10, 29), (13, 29), (13, 28), (9, 11), (9, 10), (12, 27), (12, 26)),
    ((11, 10), (11, 11), (8, 29), (8, 28), (10, 8), (10, 9), (13, 10), (13, 11), (9, 24), (9, 25), (12, 29), (12, 28)),
    ((11, 25), (11, 24), (8, 30), (8, 31), (10, 26), (10, 27), (13, 31), (13, 30), (9, 27), (9, 26), (12, 10), (12, 11)),
    ((11, 32), (11, 33), (8, 8), (8, 9), (10, 11), (10, 10), (13, 34), (13, 35), (9, 32), (9, 33), (12, 24), (12, 25)),
)
PCI = r'((?:0000)?[a-f0-9]{4}:[a-f0-9]{2}:[a-f0-9]{2}\.[0-7])'
UUID = r'(gpu-[a-f0-9-]{36})\b'
HEADER = re.compile(r'fabric topology file \S*/dgx([ah])100_hgx\1(?:100_topology) is parsed\.$')
SWITCH = re.compile(r'^\s*Index: +\d+ +Physical Id: (\d{1,2}) +PCI Bus ID: ' + PCI +
                    r' +Enabled Link Mask: ([a-f0-9]{1,16}) +Arch Type: (\d)\b', re.I)
DEVICE = re.compile(r'PCI Bus ID: ' + PCI + r' +Discovered Link Mask: ([a-f0-9]{1,5})'
                    r' +Enabled Link Mask: ([a-f0-9]{1,5}) +UUID: ' + UUID, re.I)
LEGACY = re.compile(r'fid: 0 +Physical ID: ([0-7]) +Index: \d+ +Handle: \S+ +PCI Bus ID:')
COMPUTE = re.compile(r'Compute NodeId: 0 +(?:Partition ID: 0 +)?GPU ID: \d+ +Index: \d+ +Handle: \S+ +PCI Bus ID:')
PROBE = re.compile(r'Probe request: Pci Info:([a-f0-9]{1,8}) Module Id:([0-7]) Uuid:' + UUID +
                   r' Discovered LinkMask:3ffff Enabled LinkMask:3ffff\b', re.I)
ACTIVE = re.compile(r'GPU Physical Id = ([0-7]) Enum Index = \d+ UUID = ' + UUID +
                    r' ((?:LinkActive\[\d{1,2}\]= [01] *){12})(?!LinkActive)', re.I)
BIT = re.compile(r'LinkActive\[(\d{1,2})\]= ([01])', re.I)
RESET = re.compile(r'a fatal error occurred on NVSwitch port\(s\) ([0-9, ]{1,256}) '
                   r'on NVSwitch fid (\d+) physical id: (\d+) pci bus id: ' + PCI + r' and requires', re.I)
IDENTITY = re.compile(r'on (?:fid|NodeId) (\d+) on NVSwitch pci bus id \S+ physical id (\d+) port ')
STAMP = re.compile(r'^\[([A-Z][a-z]{2})\s+(\d{1,2}) (\d{4}) (\d\d:\d\d:\d\d)\] ')
MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()


def timestamp(line):
    m = STAMP.match(line)
    if m and m[1] in MONTHS:
        return f'{m[3]}-{MONTHS.index(m[1])+1:02}-{int(m[2]):02}T{m[4]}'


class FabricTopology:
    def __init__(self):
        self._reset()

    def _reset(self):
        self.start = self.previous = self.pending = None
        self.header = None
        self.profile = None
        self.switches = {}
        self.devices = {}
        self.modules = {}
        self.cache = None

    def observe(self, line, number, scope):
        if ('Fabric Manager Log initializing' in line or 'Fabric Manager version ' in line
                or 'Fabric Manager exiting' in line or 'Fabric Manager is shutting down' in line):
            self._reset()
        elif 'fabric topology file ' in line:
            # Older FM reports both the version and a short confirmation.
            # A rejected explicit build must not be accepted via the latter.
            header = self.header
            self._reset()
            if 'parsed fabric topology file ' in line:
                self.header = (number, scope, line.rstrip().endswith(BUILD))
                if self.header[2]:
                    self.profile = 'legacy'
            else:
                match = HEADER.search(line.rstrip())
                if not match:
                    return
                if header and header[1] == scope and number - header[0] <= 8:
                    if not header[2] or match[1] != 'h':
                        return
                    self.profile = 'legacy'
                    number = header[0]
                else:
                    self.profile = 'H100' if match[1] == 'h' else 'A100'
            if self.profile and timestamp(line):
                self.start = (timestamp(line), number, scope)
        elif self.start:
            if scope != self.start[2]:
                self.start = None
            elif 'Physical Id:' in line and 'Enabled Link Mask:' in line:
                self._switch(SWITCH.search(line), number)
            elif 'Discovered Link Mask:' in line and ('Physical ID:' in line or 'Compute NodeId:' in line):
                self._device(line, number)
            elif self.profile == 'H100' and 'Probe request: Pci Info:' in line:
                match = PROBE.search(line)
                if match:
                    self._add(self.modules, match[3].lower(), (int(match[2]), 0x3ffff, int(match[1], 16)), number)
            elif self.profile == 'A100' and 'GPU Physical Id =' in line:
                match = ACTIVE.search(line)
                if match:
                    bits = {int(i): int(b) for i, b in BIT.findall(match[3])}
                    if bits.keys() == set(range(12)):
                        mask = sum(bit << i for i, bit in bits.items())
                        self._add(self.modules, match[2].lower(), (int(match[1]), mask, None), number)

    def _add(self, records, key, value, number):
        old = records.get(key)
        if old:
            if old[0] != value:
                self.start = None
        elif len(records) >= 8 or any(v[0] == value[0] for v, _ in records.values()):
            self.start = None
        else:
            records[key] = (value, number)
            self.cache = None

    def _switch(self, match, number):
        if match:
            key, address, mask, arch = int(match[1]), bdf(match[2]), int(match[3], 16), int(match[4])
            if self.profile == 'A100':
                valid = 8 <= key <= 13 and arch == 2 and mask == 0xfffffffff
            else:
                valid = key < 4 and arch == 3 and mask == MASKS[key]
            if valid:
                self._add(self.switches, key, (address, mask), number)
                return
        self.start = None

    def _device(self, line, number):
        legacy = self.profile == 'legacy'
        identity = (LEGACY if legacy else COMPUTE).search(line)
        match = DEVICE.search(line)
        if not identity or not match or match[2] != match[3]:
            self.start = None
            return
        uuid, mask = match[4].lower(), int(match[3], 16)
        if not uuid[4:].strip('-0') or mask not in ((0xfff, 0xafa) if self.profile == 'A100' else (0x3ffff,)):
            self.start = None
            return
        self._add(self.devices, uuid, (bdf(match[1]), mask), number)
        if legacy:
            self._add(self.modules, uuid, (int(identity[1]), mask, None), number)

    def routes(self):
        """Use one FM initialization only. GPU ID and enumeration order are not slot numbers."""
        if not self.start:
            return {}
        if self.cache is not None:
            return self.cache
        rows = self.cache = {}
        ampere = self.profile == 'A100'
        if len(self.switches) != (6 if ampere else 4) or (self.profile == 'legacy' and len(self.devices) != 8):
            return rows
        if {d[0] for d, _ in self.devices.values()}.intersection(s[0] for s, _ in self.switches.values()):
            return rows
        for uuid, ((address, mask), gpu_line) in self.devices.items():
            if uuid not in self.modules:
                continue
            (module, active, pci), module_line = self.modules[uuid]
            if mask != active or (pci is not None and address != f'0000:{pci >> 8:02x}:{pci >> 3 & 31:02x}.{pci & 7}'):
                continue
            wiring = (A100 if ampere else H100)[module]
            # nvlink -R numbers the enabled links densely on A800 SXM4.
            enabled = [i for i in range(len(wiring)) if mask & (1 << i)]
            for link, physical in enumerate(enabled):
                switch, port = wiring[physical]
                (remote, _), switch_line = self.switches[switch]
                rows[switch, port] = dict(address=address, uuid=uuid, module=module, link=link,
                    physicalLink=physical, remote=remote, remoteLink=port,
                    profile='A800' if mask == 0xafa else 'A100' if ampere else 'H100',
                    topologyLine=self.start[1], gpuLine=gpu_line, moduleLine=module_line, switchLine=switch_line)
        return rows

    def save(self, report):
        if self.profile:
            report['fabricRoutes'] = list(self.routes().values())

    def alarm(self, row, line):
        if self.pending:
            self.previous = None
        self.pending = None
        m = IDENTITY.search(line)
        if not m or len(m[2]) > 4:
            self.previous = None
            return
        physical = int(m[2])
        if row.get('host'):
            self.pending = (row, m[1], physical, line[:line.index('detected NVSwitch fatal error')])
        if (not self.start or m[1] != '0' or row['time'] < self.start[0] or not timestamp(line)
                or self.start[2] != (row['section'], row['boot'])):
            return
        route = self.routes().get((physical, row['link']))
        # Xid link numbering on sparse masks has no independent alarm validation.
        if route and route['remote'] == row['address'] and route['profile'] != 'A800':
            row['wiring'] = route

    def reset_list(self, line, number):
        """Inline FM prints cumulative port and GPU sets. Do not zip the lists."""
        if not self.pending or len(self.pending) != 4:
            self.previous = self.pending = None
            return
        row, fid, physical, prefix = self.pending
        match = RESET.match(line, len(prefix))
        self.pending = None
        if (not match or not line.startswith(prefix) or number != row['line'] + 1
                or match[2] != fid or match[3] != str(physical) or bdf(match[4]) != row['address']):
            self.previous = None
            return
        if not re.fullmatch(r'\d{1,4}(?:, *\d{1,4})*', match[1]):
            self.previous = None
            return
        ports = [int(p) for p in match[1].split(',')]
        if not ports or len(ports) > 64 or len(set(ports)) != len(ports) or row['link'] not in ports:
            self.previous = None
            return
        self.pending = (row, fid, physical, prefix, set(ports), {})

    def member(self, gpu, line):
        if not self.pending or len(self.pending) != 6:
            if self.previous:
                # More GPU rows than ports invalidate the preceding batch.
                self.previous[-1].pop('delta', None)
                self.previous = None
            return
        row, fid, physical, prefix, ports, members = self.pending
        if (gpu['line'] != row['line'] + len(members) + 2 or gpu['address'] in members
                or not line.startswith(prefix + 'NVSwitch port connected to GPU fid ' + fid + ' ')
                or (gpu['section'], gpu['boot']) != (row['section'], row['boot'])):
            self.previous = self.pending = None
            return
        members[gpu['address']] = gpu['line']
        if len(members) != len(ports):
            return
        self.pending = None
        scope = (row['host'], row['section'], row['boot'], fid, physical, row['address'], row['time'][:-8])
        if len(ports) == 1:
            self.previous = (scope, set(), set(), row)
        if not self.previous:
            return
        old_scope, old_ports, old_gpus, last = self.previous

        def seconds(r):
            h, m, s = map(int, r['time'][-8:].split(':'))
            return h * 3600 + m * 60 + s

        added = set(members) - old_gpus
        if (scope != old_scope or not 0 <= seconds(row) - seconds(last) <= 180
                or ports - old_ports != {row['link']} or not old_ports <= ports
                or len(added) != 1 or not old_gpus <= members.keys()):
            self.previous = None
            return
        address = added.pop()
        row['delta'] = dict(address=address, gpuLine=members[address], listLine=row['line'] + 1,
                            priorLine=last['line'] + 1 if old_ports else None)
        self.previous = (scope, ports, set(members), row)
