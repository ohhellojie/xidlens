import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from fabric_topology import A100, H100, MASKS, PORTS
from parser import Parser, convert
from report_data import fabric_routes, fabric_switches, nvlink_collection


class FabricTopologyTests(unittest.TestCase):
    def report(self, lines):
        return convert(Parser('test.log').parse(io.BytesIO('\n'.join(lines).encode())))

    def test_wiring(self):
        self.assertEqual(len(PORTS), 144)
        for ports in H100:
            self.assertEqual([sum(s == n for s, _ in ports) for n in range(4)], [4, 5, 5, 4])
        for i, mask in enumerate(MASKS):
            self.assertEqual(sum(1 << p for s, p in PORTS if s == i), mask)

    def test_inventory_and_alarm(self):
        stamp = '[Mar 12 2025 10:10:10] [INFO] [tid 7] '
        lines = [stamp + 'parsed fabric topology file /example/dgxh100_hgxh100_topology successfully. '
                 'topology name: DGXH100_HGXH100, build time: Mon Feb 27 17:25:17 2023']
        for i, mask in enumerate(MASKS):
            lines.append(f'  Index: 0{i}  Physical Id: {i}  PCI Bus ID: 00000000:0{i+1}:00.0  '
                         f'Enabled Link Mask: {mask:x}  Arch Type: 3')
        for i in range(8):
            lines.append(stamp + f'fid: 0  Physical ID: {i}  Index: 99  Handle: abcd  '
                         f'PCI Bus ID: 00000000:4{i}:00.0  Discovered Link Mask: 3ffff  '
                         f'Enabled Link Mask: 3ffff  UUID: GPU-12345678-1234-1234-1234-12345678900{i}')
        lines.append('[Mar 12 2025 10:11:10] [ERROR] [tid 9] detected NVSwitch fatal error 24007 '
                     'on fid 0 on NVSwitch pci bus id 00000000:02:00.0 physical id 1 port 54')

        def alarm(source):
            rows = self.report(source)['fabricSwitches']
            fabric_switches(rows)
            return rows[-1].get('wiring')

        w = alarm(lines)
        self.assertEqual((w['module'], w['address'], w['link']), (6, '0000:46:00.0', 0))
        self.assertEqual((w['topologyLine'], w['switchLine'], w['gpuLine']), (1, 3, 12))
        for a, b in [('17:25:17', '17:25:18'), ('Arch Type: 3', 'Arch Type: 2'),
                     ('3ffff', '3fffe'), ('physical id 1', 'physical id 2'),
                     ('10:11:10', '10:01:10'), ('46:00.0', '44:00.0')]:
            with self.subTest(change=a):
                self.assertIsNone(alarm([x.replace(a, b) for x in lines]))
        for extra in ['Fabric Manager Log initializing at: 2025', '*** new section', lines[0]]:
            self.assertIsNone(alarm(lines[:-1] + [extra, lines[-1]]))
        self.assertIsNone(alarm(lines[1:]))

    def test_reset_sets_are_unordered_and_bounded(self):
        prefix = 'Jul 9 20:32:05 host nv-fabricmanager: '
        def batch(link, ports, cards):
            lines = [prefix + 'detected NVSwitch fatal error 24007 on fid 0 on NVSwitch pci bus id '
                     f'00000000:09:00.0 physical id 12 port {link}',
                     prefix + f'a fatal error occurred on NVSwitch port(s) {ports} on NVSwitch fid 0 '
                     'physical id: 12 pci bus id: 00000000:09:00.0 and requires corresponding ports reset']
            return lines + [prefix + f'NVSwitch port connected to GPU fid 0 index {i} pci bus id '
                            f'00000000:4{i}:00.0 experienced an NVLink fatal error' for i in cards]

        first = batch(28, '28', [2])
        second = batch(11, '11,28', [2, 5])
        def delta(lines):
            rows = self.report(lines)['fabricSwitches']
            fabric_switches(rows)
            return rows[-1].get('delta')
        self.assertEqual(delta(first + second), dict(address='0000:45:00.0', gpuLine=7, priorLine=2, listLine=5))
        for lines in [second, first + batch(11, '11,28', [3, 5]), first + batch(11, '11,28', [2, 2]),
                      first + second[:-1], first + [x.replace('20:32', '20:36') for x in second],
                      first + [x.replace('host ', 'another ') for x in second], first + second + [first[-1]]]:
            self.assertIsNone(delta(lines))

    def inventory(self, ampere=False, mask=0xfff):
        stamp = '[Jul 12 2026 09:57:37] [INFO] [tid 8] '
        family = 'a100' if ampere else 'h100'
        uuid = 'GPU-12345678-1234-1234-1234-123456789001'
        lines = [stamp + f'fabric topology file /example/dgx{family}_hgx{family}_topology is parsed.']
        for key, bits in (enumerate([0xfffffffff] * 6, 8) if ampere else enumerate(MASKS)):
            lines.append(f'  Index: 00  Physical Id: {key}  PCI Bus ID: 00000000:{key+1:02x}:00.0  '
                         f'Enabled Link Mask: {bits:x}  Arch Type: {2 if ampere else 3}')
        mask = mask if ampere else 0x3ffff
        lines.append(stamp + f'Compute NodeId: 0  GPU ID: 7  Index: 5  Handle: 0  PCI Bus ID: 00000000:48:00.0  '
                     f'Discovered Link Mask: {mask:x}  Enabled Link Mask: {mask:x}  UUID: {uuid}')
        if ampere:
            lines.append(f'GPU Physical Id = 0 Enum Index = 6 UUID = {uuid} ' +
                         ' '.join(f'LinkActive[{i}]= {(mask >> i) & 1}' for i in range(12)))
        else:
            lines.append(f'Message payload details: Probe request: Pci Info:4800 Module Id:0 Uuid:{uuid} '
                         'Discovered LinkMask:3ffff Enabled LinkMask:3ffff Cap Mask:2')
        return lines

    def test_inventory_joins_and_history(self):
        lines = self.inventory()
        alarm = ('[Jul 12 2026 10:11:10] [ERROR] [tid 9] detected NVSwitch fatal error 24007 '
                 'on NodeId 0 on NVSwitch pci bus id 00000000:02:00.0 physical id 1 port 36')
        report = self.report(lines + [alarm] + lines[:-1] + [lines[-1].replace('Id:0', 'Id:2'), alarm])
        self.assertEqual(report['fabricSwitches'][0]['wiring']['module'], 0)
        self.assertNotIn('wiring', report['fabricSwitches'][1])
        self.assertEqual(len(report['fabricRoutes']), 18)
        self.assertEqual(report['fabricRoutes'][0]['module'], 2)
        fabric_routes(report['fabricRoutes'])
        with self.assertRaises(ValueError):
            fabric_routes(report['fabricRoutes'] * 2)
        for change in [('4800', '4810'), ('NodeId: 0', 'NodeId: 1'), ('dgxh100', 'dgxa100'),
                       ('Arch Type: 3', 'Arch Type: 2'), ('Module Id:0', 'Module Id:8')]:
            with self.subTest(change=change):
                self.assertNotIn('fabricRoutes', self.report([row.replace(*change) for row in lines]))
        for bad in [lines[:-1], lines + lines[:1], lines + [lines[-1].replace('Id:0', 'Id:1')],
                    lines[:-1] + ['*** new section', lines[-1]]]:
            self.assertNotIn('fabricRoutes', self.report(bad))

    def test_ampere_physical_and_logical_links(self):
        self.assertEqual(len({p for group in A100 for p in group}), 96)
        self.assertEqual(len(self.report(self.inventory(True))['fabricRoutes']), 12)
        lines = self.inventory(True, 0xafa)
        self.assertNotIn('fabricRoutes', self.report(lines))  # no confirmed model
        raw = Parser('test.log').parse(io.BytesIO('\n'.join(lines).encode()))
        routes = raw['fabricRoutes']
        self.assertEqual([w['link'] for w in routes], list(range(8)))
        self.assertEqual([w['physicalLink'] for w in routes], [1, 3, 4, 5, 6, 7, 9, 11])
        self.assertEqual((routes[0]['remote'], routes[0]['remoteLink']), ('0000:0c:00.0', 8))
        bad = self.inventory(True)
        bad[-1] = bad[-1].replace('LinkActive[1]= 1', 'LinkActive[1]= 0')
        self.assertNotIn('fabricRoutes', self.report(bad))

    def test_inactive_links_only_compact_the_inventory(self):
        lines = self.inventory()
        uuid = 'GPU-12345678-1234-1234-1234-123456789001'
        status = ['nvidia-smi nvlink --status', f'GPU 0: H100 (UUID: {uuid})']
        for i in range(18):
            status.append(f' Link {i}: ' + ('<inactive>' if i in (0, 12) else '26.562 GB/s'))
        alarm = ('[Jul 12 2026 10:11:10] [ERROR] [tid 9] detected NVSwitch fatal error 24007 '
                 'on NodeId 0 on NVSwitch pci bus id 00000000:02:00.0 physical id 1 port 36')
        result = self.report(lines + [alarm] + status)
        routes = result['fabricRoutes']
        self.assertEqual(len(routes), 16)
        self.assertEqual((routes[11]['link'], routes[11]['physicalLink']), (11, 13))
        self.assertEqual(routes[0]['statusLine'], len(lines) + 4)
        self.assertEqual(result['fabricSwitches'][0]['wiring']['link'], 0)
        self.assertNotIn('fabricRoutes', self.report(lines + status[:-1]))
        self.assertNotIn('fabricRoutes', self.report(lines + status + [status[-1]]))
        measured = ['nvidia-smi nvlink -R', status[1], ' Link 0: Remote Device 00000000:02:00.0: Link 37']
        result = self.report(lines + status + measured)
        self.assertNotIn('fabricRoutes', result)
        self.assertEqual(result['nvlinkPorts'][0]['remoteLink'], 37)

    def test_capture_status(self):
        failure = 'Unable to determine the device handle for GPU0000:18:00.0: Unknown Error'
        safe = 'Skipping nvidia-smi, vulkaninfo etc. due to --safe-mode argument.'
        self.assertNotIn('nvlinkCollection', self.report(['nvidia-smi nvlink --status', failure]))
        for rows, kind in [([safe], 'safeMode'), (['nvidia-smi nvlink -R', failure], 'handleError')]:
            value = self.report(rows)['nvlinkCollection']
            nvlink_collection(value)
            self.assertEqual(value, dict(kind=kind, line=len(rows)))
