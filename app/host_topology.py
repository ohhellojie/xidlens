"""Host PCI locations. Never translate a firmware name into an HGX module number."""
from collections import defaultdict
import re


def observe(facts, key, value, line):
    """Only a single, consistent value can supply an evidence line."""
    if (not value or len(value) > 128 or not value.isprintable() or '<' in value or
            value.casefold() in {'null', 'none', 'n/a', 'unknown', 'not specified', 'notavailable',
                                 'system product name', 'system manufacturer', 'default string',
                                 'to be filled by o.e.m.', 'redacted'}):
        return
    old = facts.setdefault(key, (value, line))
    if old and old[0].casefold() != value.casefold():
        facts[key] = None


def kernel_dmi(facts, text, line):
    # Restrict the fallback to a product code after an explicit missing vendor.
    # DMI's free-form "vendor product/board" otherwise has no reliable separator.
    m = re.search(r'(?:^|kernel: |\]\s+)DMI: (?:NULL|Unknown|None) ([\w.-]{3,80})'
                  r'(?:/[^,]{1,120})?, BIOS ([\w.-]{1,64})(?:\s|$)', text)
    if m and any(c.isdigit() for c in m[1]):
        observe(facts, 'model', m[1], line)
        observe(facts, 'bios', m[2], line)
    else:
        # A repeated board/product string delimits the vendor without a
        # vendor list. Do not copy arbitrary kernel message prefixes.
        m = re.search(r'(?:^|kernel: |\]\s+)DMI: ([\w. -]{1,48}?) ([\w. -]{3,80})/\2, BIOS '
                      r'([\w.-]{1,64})(?:\s|$)', text)
        if m and any(c.isdigit() for c in m[2]):
            observe(facts, 'manufacturer', m[1], line)
            observe(facts, 'model', m[2], line)
            observe(facts, 'bios', m[3], line)


class KernelPorts:
    """Fallback for a dmesg inventory without a verbose PCI listing."""
    prefix = re.compile(r'^\[\s*\d+\.\d+\] (?:pci|pcieport) ([\da-f]{4}:[\da-f]{2}:[\da-f]{2}\.[0-7]): (.*)')
    identity = re.compile(r'\[([\da-f]{4}):[\da-f]{4}\] type 0[01] class 0x([\da-f]{6}) PCIe (.+)')
    bridge = re.compile(r'PCI bridge to \[bus ([\da-f]{2})(?:-([\da-f]{2}))?\]')
    hotplug = re.compile(r'pciehp: Slot #([1-9]\d{0,4}) ')

    def __init__(self):
        self.roles = {}
        self.ranges = {}
        self.slots = {}
        self.bad = False

    def consume(self, line, n):
        m = self.prefix.match(line)
        if not m or self.bad:
            return
        addr, desc = m.groups()
        if dev := self.identity.match(desc):
            vendor, code, role = dev.groups()
            if role == 'Endpoint':
                if vendor == '10de' and code.startswith('03'):
                    observe(self.roles, addr, 'gpu', n)
                elif code.startswith('02'):
                    observe(self.roles, addr, 'nic', n)
            elif code == '060400' and role in ('Switch Upstream Port', 'Switch Downstream Port'):
                observe(self.roles, addr, role, n)
        elif bridge := self.bridge.match(desc):
            first, last = bridge[1], bridge[2] or bridge[1]
            if first > last or not addr[5:7] < first:
                self.bad = True
            observe(self.ranges, addr, first + last, n)
        elif slot := self.hotplug.match(desc):
            observe(self.slots, addr, slot[1], n)
        self.bad |= len(self.roles) + len(self.ranges) + len(self.slots) > 8192

    def positions(self):
        # Resolve two consecutive bridge edges, not mere containment in a
        # broad subordinate range. Conflicting observations disqualify reuse.
        if self.bad or None in self.ranges.values() or None in self.roles.values():
            return {}
        parents = {}
        for addr, (buses, line) in self.ranges.items():
            observe(parents, addr[:5] + buses[:2], addr, line)
        paths, peers = {}, defaultdict(list)
        for addr, (kind, _) in self.roles.items():
            if kind not in ('gpu', 'nic'):
                continue
            down = parents.get(addr[:7])
            up = down and parents.get(down[0][:7])
            if (not up or self.roles.get(down[0], ('',))[0] != 'Switch Downstream Port'
                    or self.roles.get(up[0], ('',))[0] != 'Switch Upstream Port'
                    or self.ranges[up[0]][0][2:] < self.ranges[down[0]][0][2:]):
                continue
            if kind == 'gpu':
                paths[addr] = dict(downstream=down, upstream=up, slot=self.slots.get(down[0]))
            else:
                peers[up[0]].append((addr, down))
        for facts in paths.values():
            group = peers[facts['upstream'][0]]
            if len(group) == 1 and group[0][1] != facts['downstream']:
                facts['nic'] = (group[0][0], group[0][1][1])
        return paths


def fields(facts):
    present = {k: v for k, v in facts.items() if v}
    return {**{k: v[0] for k, v in present.items()}, 'refs': {k: v[1] for k, v in present.items()}}


def read(facts, key, rows):
    for row in rows:
        observe(facts, key, row['value'], row['evidence']['line'])


def attach(report, raw):
    if not report['complete'] or not report['gpus']:
        return
    platform = {}
    for key in ('model', 'manufacturer'):
        read(platform, key, raw['server_fields'].get(key, []))
    for key, observation in raw.get('host_firmware', {}).items():
        if observation:
            observe(platform, key, *observation)
    if platform.get('model'):
        report['hostPlatform'] = fields(platform)

    nodes = report['nodes']
    kernel = raw.get('kernel_positions', {}) if not any(
        n.get('kind') in ('bridge', 'gpu') or n.get('bridge') for n in nodes.values()) else {}
    topology = {row['address']: row for row in report.get('diagnostics', {}).get('topology', [])}
    labels = {}
    for row in raw['dmi_slots']:
        observe(labels, row['address'], row['designation'], row['evidence']['line'])
    for address, node in nodes.items():
        read(labels, address, node['fields'].get('deviceName', []))

    def port(child, role):
        edge = topology.get(child)
        if not edge or edge['ambiguous'] or not edge['parent']:
            return
        parent = edge['parent']
        node = nodes.get(parent)
        if not node or not node.get('bridge') or parent.split(':')[0] != child.split(':')[0]:
            return
        f = node['fields']
        secondary = f.get('secondary', [])
        limit = f.get('subordinate', [])
        roles = {v['value'].lower() for v in f.get('pcie_port_type', [])}
        if role is None:
            if roles or not secondary or secondary[0]['origin'] != 'lspci -t':
                return
        elif roles != {role}:
            return
        if (parent[5:7] >= child[5:7] or len(secondary) != 1 or secondary[0]['value'] != child.split(':')[1]
                or len(limit) > 1 or (limit and limit[0]['value'] < secondary[0]['value'])):
            return
        return parent, secondary[0]['evidence']['line']

    # A sibling NIC is useful only across two distinct downstream ports of
    # the same switch. Never widen the search to the NUMA node or root port.
    siblings = defaultdict(list)
    paths = {}
    for address, node in nodes.items():
        if node.get('kind') not in ('gpu', 'nic') or node.get('physicalFunction'):
            continue
        down = port(address, 'downstream port')
        up = down and port(down[0], 'upstream port')
        if up:
            limit = nodes[up[0]]['fields'].get('subordinate')
            if limit and address.split(':')[1] > limit[0]['value']:
                continue
            if node['kind'] == 'nic':
                siblings[up[0]].append((address, down))
        paths[address] = down, up

    def numbered(facts, name, endpoint):
        if not endpoint:
            return
        facts[name] = endpoint
        for cap in nodes[endpoint[0]]['fields'].get('LnkCap', []):
            match = re.match(r'Port #(\d{1,3})(?:,|$)', cap['value'])
            if match and int(match[1]) <= 255:
                observe(facts, name + 'Port', match[1], cap['evidence']['line'])

    def chain(facts, address, down, up):
        if not down:
            # A plain lspci tree proves bridge addresses, not the roles or
            # port numbers of those bridges. Keep these out of calibration.
            child = address
            for key in ('parentBridge', 'upperBridge', 'topBridge'):
                edge = port(child, None)
                if not edge or not contains(edge, address):
                    break
                facts[key] = edge
                child = edge[0]
            return
        numbered(facts, 'downstream', down)
        if not up:
            return
        numbered(facts, 'upstream', up)
        facts['branch'] = labels.get(up[0])
        outer_down = port(up[0], 'downstream port')
        outer_up = outer_down and port(outer_down[0], 'upstream port')
        if outer_up and contains(outer_up, address) and contains(outer_down, address):
            numbered(facts, 'outerDown', outer_down)
            numbered(facts, 'outerUp', outer_up)
            numbered(facts, 'root', port(outer_up[0], 'root port'))
            peers = siblings[outer_up[0]]
            # A NIC on the other leg of a cascade is a wiring landmark.
            # Its backplane connector is never the GPU's module number.
            if len(peers) == 1 and peers[0][1][0] != outer_down[0]:
                nic, edge = peers[0]
                facts['outerNic'] = (nic, edge[1])
                facts['outerLabel'] = labels.get(nic)
        elif not outer_down:
            numbered(facts, 'root', port(up[0], 'root port'))
        if facts.get('root') and not contains(facts['root'], address):
            facts.pop('root')
            facts.pop('rootPort', None)
        peers = siblings[up[0]]
        if len(peers) == 1 and peers[0][1][0] != down[0]:
            nic, edge = peers[0]
            facts['nic'] = (nic, edge[1])
            facts['nicLabel'] = labels.get(nic)

    def contains(edge, address):
        limits = nodes[edge[0]]['fields'].get('subordinate', [])
        return not limits or limits[0]['value'] >= address[5:7]

    for gpu in report['gpus']:
        address = gpu['pci']
        if gpu.get('identityHistory') or gpu.get('status') == '有冲突' or gpu.get('numa') == '冲突':
            continue
        if address in labels and not labels[address]:
            continue
        facts = {'label': labels.get(address), **kernel.get(address, {})}
        for key in ('slot', 'numa'):
            read(facts, key, gpu['pciFields'].get(key, []))
        down, up = paths.get(address, (None, None))
        chain(facts, address, down, up)
        if any(value for key, value in facts.items() if key != 'numa'):
            gpu['hostPosition'] = fields(facts)
