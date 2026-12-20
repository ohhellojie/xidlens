import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from parser import Parser, convert
from report_data import normalize_report
from test_slot_history import sample
from test_nvlsm import sample as subnet_sample, G


def parse(text):
    return normalize_report(convert(Parser('sample.log').parse(io.BytesIO(text.encode()))))


def cards(text):
    return {g['pci']: g['modulePosition'] for g in parse(text)['gpus'] if 'modulePosition' in g}


def inventory(hidden=()):
    rows = ['Attached GPUs : 8']
    for i, m in enumerate([3, 1, 5, 4, 8, 7, 2, 6]):
        bus = f'0000:{32+i:02x}:00.0'
        rows += [f'{bus} 3D controller [0302]: NVIDIA Corporation Device [10de:2901]',
                 'GPU '+bus, '    Product Name : NVIDIA B200',
                 f'    GPU UUID : GPU-12345678-1234-1234-1234-12345678900{i}',
                 '    Platform Info']
        if m not in hidden:
            rows += [f'        Module Id : {m}']
        rows += [f'fmMajorVer 1, nodeID 0, moduleId {m-1}, gpuGuid 0x{4096+(m-1)*32:016x}, chipId 0x01']
    return '\n'.join(rows)


PROBE = ('received GPU Probe Request ver 2 MAD: header nodeID 0, header moduleId 2, '
         'status 0, nodeId 0, gpuGuid 0x0000000000001040, requestId 0x2, pciInfo 0x2000, '
         'UUID GPU-12345678-1234-1234-1234-123456789000, moduleId 2, encryptionMode 0')
PCI = '0000:20:00.0'


class ModuleTests(unittest.TestCase):
    def test_filtered_inventory_uses_trailing_bus_and_deduplicates(self):
        rows = ['--- nvidia-smi -q (board data) ---', '    Product Name : NVIDIA B200',
                '    Board ID : 0x2000', '        Module Id : 7', '        Bus Id : 00000000:20:00.0']
        text = '\n'.join(rows)
        r = parse(text + '\n' + text)
        self.assertEqual(len(r['gpus']), 1)
        self.assertEqual(r['gpus'][0]['modulePosition']['refs'], {'smi': 4})
        self.assertEqual(cards(text)[PCI]['slot'], 7)
        self.assertFalse(cards(text + '\n' + text.replace('Id : 7', 'Id : 4')))
        self.assertFalse(cards(text.replace('Board ID', 'Unrelated field')))
        self.assertFalse(cards(text.replace('--- nvidia-smi -q (board data) ---', '')))
        self.assertFalse(cards(text.replace('Bus Id', 'Product Name : NVIDIA B300\n    Bus Id')))
        self.assertFalse(cards(text.replace('Bus Id', '--- end ---\n    Bus Id')))

    def test_non_gpu_pci_address_keeps_old_event_only(self):
        event = 'NVRM: GPU 0000:c1:00.0: RmInitAdapter failed! (0x22:0x56:667)'
        r = parse('c1:00.0 Non-Volatile memory controller [0108]: Example NVMe\n' + event)
        self.assertFalse(r['gpus'])
        self.assertIsNone(r['events'][0]['gpu'])
        self.assertEqual(r['events'][0]['address'], '0000:c1:00.0')
        self.assertEqual(len(parse(event)['gpus']), 1)

    def test_kernel_uuid_alias_is_not_another_live_gpu(self):
        uid = 'GPU-12345678-1234-1234-1234-123456789000'
        text = ('20:00.0 3D controller [0302]: NVIDIA Corporation Device [10de:2331]\n'
                f'NVRM: GPU at PCI:0000:20:00: {uid}\nNVRM: GPU at PCI:0000:31:00: {uid}\n'
                'NVRM: Xid (PCI:0000:31:00): 79, GPU has fallen off the bus.')
        r = parse(text)
        self.assertEqual([g['pci'] for g in r['gpus']], [PCI])
        self.assertIsNone(r['events'][0]['gpu'])
        self.assertEqual(len(parse(text + '\nGPU 0000:31:00.0')['gpus']), 2)
        self.assertEqual(len(parse(text.replace('12345678-', '00000000-'))['gpus']), 2)

    def test_modules_are_not_enumeration(self):
        text = inventory() + '\n' + PROBE
        found = cards(text)
        self.assertEqual(len(found), 8)
        self.assertEqual(found[PCI]['kind'], 'verified')
        self.assertEqual(found[PCI]['slot'], 3)
        self.assertIn('Module Id : 3', text.splitlines()[found[PCI]['refs']['smi']-1])
        self.assertFalse(cards(text.replace('B200', 'H100').replace('2901', '2330')))
        self.assertFalse(cards(text.replace('Module Id : 3', 'Module Id : 4')))
        self.assertFalse(cards(text.replace('pciInfo 0x2000', 'pciInfo 0x2700')))
        self.assertFalse(cards(text.replace('moduleId 2, encryptionMode', 'moduleId 7, encryptionMode')))
        self.assertFalse(cards(text.replace('0x0000000000001040', '0x0000000000000000')))
        self.assertFalse(cards(text.replace('123456789001', '123456789000')))

    def test_one_unknown_not_two(self):
        prediction = cards(inventory([3]))[PCI]
        self.assertEqual((prediction['slot'], prediction['kind']), (3, 'inferred'))
        self.assertEqual(len(cards(inventory([3, 4]))), 6)
        self.assertNotIn(PCI, cards(inventory([3]).replace('moduleId 2,', 'moduleId 8,')))

    def test_only_uuid_can_join_hidden_address(self):
        text = inventory(range(1, 9)) + '\n' + PROBE.replace('pciInfo 0x2000, ', '')
        self.assertEqual(cards(text)[PCI]['kind'], 'history')
        self.assertFalse(cards(text.replace('GPU UUID', 'unavailable')))
        self.assertFalse(cards(text.replace('status 0', 'status 1')))
        self.assertFalse(cards(text.replace('nodeId 0', 'nodeId 1')))
        self.assertEqual(cards(inventory(range(1, 9))+'\n'+PROBE)[PCI]['kind'], 'history')

    def test_generic_history_without_a_supported_board(self):
        text = sample().replace('G894-SD3-AAX7-000', 'Example Server').replace('SXM', 'Bay')
        # No labels, address order or firmware profile used.
        smi = ['Attached GPUs : 8']
        for i, m in enumerate([4, 2, 3, 1, 5, 7, 6, 8]):
            smi += [f'GPU 0000:{32+i:02x}:00.0', '    Platform Info', f'        Module Id : {m}']
        r = parse(text+'\n'+'\n'.join(smi))
        self.assertEqual(len(r['slotHistory']), 8)
        self.assertEqual(r['slotHistory'][3]['address'], PCI)
        self.assertEqual(r['slotHistory'][3]['source'], 'module')
        r['gpus'][0]['modulePosition']['nodeGuid'] = '0x0000000000000001'
        self.assertNotIn('slotHistory', normalize_report(r))

    def test_cache_without_direct_identity_table(self):
        text = inventory() + '\n' + '\n'.join(subnet_sample()[1:])
        r = parse(text)
        row, = r['subnetRoutes']
        self.assertEqual((row['address'], row['kind'], row['moduleGuid']), ('0000:21:00.0', 'cache', G))
        self.assertNotIn('line', row)
        r['gpus'][1].pop('modulePosition')
        self.assertNotIn('subnetRoutes', normalize_report(r))
        self.assertNotIn('subnetRoutes', parse(text.replace('Module Id : 1', 'Module Id : 3')))

    def test_bad_position_does_not_delete_original_fields(self):
        r = parse(inventory())
        r['gpus'][0]['modulePosition']['refs']['smi'] = r['lines'] + 1
        normalize_report(r)
        self.assertFalse(any('modulePosition' in g for g in r['gpus']))
        self.assertTrue(r['gpus'][0]['uuid'])
