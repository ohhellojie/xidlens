"""Independent synthetic FM, NVLSM, DMI and PCI streams. No customer identifiers."""
import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from parser import Parser, convert
from report_data import normalize_report


def sample():
    lines = ['/sbin/dmidecode', 'Handle 0x0001, DMI type 1, 27 bytes', 'System Information',
             '    Product Name: G894-SD3-AAX7-000']
    peers, lids, state, lost = [], [], [], []
    switches = ['0x0000000000030000', '0x0000000000040000']
    fm = '[Oct 12 2026 12:15:04] [INFO] '
    sm = 'Oct 12 12:15:04 123456 [1] 0x02 -> '
    for m, index in enumerate([3, 1, 2, 0, 4, 6, 5, 7]):
        bus = f'0000:{32 + index:02x}:00.0'
        lines += [f'Handle 0x000{m}, DMI type 9, 17 bytes', 'System Slot Information',
                  f'    Designation: SXM{m+1}_GPU{index}', f'    Bus Address: {bus}']
    for i in range(8):
        bus = f'0000:{32+i:02x}:00.0'
        lines += [f'*** /proc/driver/nvidia/gpus/{bus}/information', 'Model: NVIDIA B300 SXM6 AC',
                  'GPU UUID: GPU-12345678-1234-1234-1234-12345678900' + str(i), 'Bus Location: '+bus, '']
    for m in range(8):
        base = 4096 + m*32
        guid = f'0x{base:016x}'
        lines += [f'fmMajorVer 1, nodeID 0, moduleId {m}, gpuGuid {guid}, chipId 0x01',
                  fm + f'( UID: {guid} ) received general port info response message: NodeId 0, moduleId {m}, numPortEntries 18']
        lost.append(fm + f'Missing GPU node guid {guid}, chassisId 0, slotNumber 255, hostId 1, deviceId {m+1} in the last update.')
        for i in range(18):
            port, sw = 9*m+i//2+1, switches[i%2]
            pg, lid = f'0x{base+i:016x}', 256+m*18+i
            lines.append(f'entries[{i}] smPortNum {i+1} portLID {lid:#x}')
            peers += [f'{sw}:{port} {pg}:{i+1}', f'{pg}:{i+1} {sw}:{port}']
            state += [sm + f'Switch {sw} Test port {port} (Access) changed state from ACTIVE to DOWN',
                      sm + f'Removed port with GUID:{pg} LID range [{lid}, {lid}]']
            lids.append(f'{pg} {lid:#x} {lid:#x}')
    lines += lost + [fm + f'Updated links for switch ( UID: {s} ). Active links are [73,74]' for s in switches]
    lines += state
    for name, rows in [('nvlsm-smdb.dump', ['START_SWITCHES', *switches, 'END_SWITCHES']),
                       ('neighbors', peers), ('guid2nvlid', lids)]:
        lines += ['*** nvlsm-bug-report: start file /var/cache/' + name, *rows,
                  '*** nvlsm-bug-report: end file /var/cache/' + name]
    return '\n'.join(lines)


def report(text):
    return convert(Parser('test.log').parse(io.BytesIO(text.encode())))


class SlotHistoryTests(unittest.TestCase):
    def test_physical_order_and_source_lines(self):
        text = sample()
        r = normalize_report(report(text))
        self.assertEqual(len(r['slotHistory']), 8)
        self.assertTrue(all('address' not in row for row in r['subnetRoutes']))
        card = r['slotHistory'][3]
        self.assertEqual(card['address'], '0000:20:00.0')
        self.assertEqual(card['slot'], 4)
        self.assertIn('SXM4_GPU0', text.splitlines()[card['slotLine']-1])
        for p in card['ports']:
            self.assertIn('ACTIVE to DOWN', text.splitlines()[p['downLine']-1])
            self.assertIn(f"entries[{p['link']}]", text.splitlines()[p['fmLine']-1])
        card['ports'][1]['lid'] = card['ports'][0]['lid']
        self.assertNotIn('slotHistory', normalize_report(r))
        self.assertEqual(len(r['subnetRoutes']), 144)

    def test_missing_or_conflicting_proofs_keep_only_guids(self):
        for old, new in [('G894-SD3-AAX7', 'other'), ('SXM4_GPU0', 'SXM1_GPU0'),
                         ('deviceId 8', 'deviceId 5'), ('0x100 0x100', '0x100 0x101'),
                         ('[256, 256]', '[257, 257]'), ('ACTIVE to DOWN', 'DOWN to ACTIVE'),
                         ('entries[3]', 'entries[0]'), ('moduleId 0, gpuGuid', 'moduleId 1, gpuGuid'),
                         ('12:15:04 123456', '12:15:03 123456'),
                         ('end file /var/cache/guid2nvlid', 'truncated')]:
            with self.subTest(old=old):
                data = sample()
                self.assertIn(old, data)
                r = report(data.replace(old, new, 1))
                self.assertNotIn('slotHistory', r)
                self.assertEqual(len(r['subnetRoutes']), 144)
