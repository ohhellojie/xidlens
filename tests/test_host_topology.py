import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from parser import Parser, convert
from report_data import normalize_report
from replay_host import replay, replay_kernel


def parse(data):
    return normalize_report(convert(Parser('host.log').parse(io.BytesIO(data.encode()))))


def location(text):
    return parse(text)['gpus'][0].get('hostPosition', {})


def slot(bus, name):
    return f"""Handle 0x0037, DMI type 9, 24 bytes
System Slot Information
    Designation: {name}
    Bus Address: 0001:{bus}:00.0
"""


def bridge(bdf, role, secondary, last):
    return f"""0001:{bdf}.0 PCI bridge [0604]: Example bridge
    Bus: primary={bdf[:2]}, secondary={secondary}, subordinate={last}
    Capabilities: [68] Express (v2) {role} Port
"""


FIRMWARE = """kernel: DMI: NULL SERVER-100/NULL, BIOS 1.11 01/01/2026
Handle 0x0001, DMI type 1, 27 bytes
System Information
    Manufacturer: <HOST_MANUFACTURER_001>
    Product Name: <HOST_PRODUCT_NAME_001>
"""
GPU = """0001:23:00.0 3D controller [0302]: NVIDIA Corporation Device [10de:2901]
    DeviceName: #GPU4
    Physical Slot: 101
    NUMA node: 0
"""
NIC = """0001:22:00.0 Infiniband controller [0207]: Example
    DeviceName: #Slot7
"""
SWITCH = (bridge('20:00', 'Upstream', '21', '24') +
          bridge('21:02', 'Downstream', '23', '23') +
          bridge('21:01', 'Downstream', '22', '22'))
SAMPLE = FIRMWARE + slot('20', 'CPU0_PE5') + slot('23', '#GPU4') + SWITCH + GPU + NIC
KERNEL = """[    0.000000] DMI: OEM Server X10/Server X10, BIOS 1.23 01/02/2026
[    1.010000] pci 0001:20:00.0: [1000:c030] type 01 class 0x060400 PCIe Switch Upstream Port
[    1.020000] pci 0001:20:00.0: PCI bridge to [bus 21-24]
[    1.030000] pci 0001:21:02.0: [1000:c030] type 01 class 0x060400 PCIe Switch Downstream Port
[    1.040000] pci 0001:21:02.0: PCI bridge to [bus 23]
[    1.050000] pci 0001:21:01.0: [1000:c030] type 01 class 0x060400 PCIe Switch Downstream Port
[    1.060000] pci 0001:21:01.0: PCI bridge to [bus 22]
[    1.070000] pci 0001:22:00.0: [15b3:1021] type 00 class 0x020700 PCIe Endpoint
[    1.080000] pci 0001:23:00.0: [10de:2901] type 00 class 0x030200 PCIe Endpoint
[    1.090000] pcieport 0001:21:02.0: pciehp: Slot #42 AttnBtn-
GPU 00000001:23:00.0
    Product Name : NVIDIA B200
"""


class HostTopologyTests(unittest.TestCase):
    def test_dmesg_without_lspci(self):
        r = parse(KERNEL)
        self.assertEqual(r['hostPlatform'], dict(model='Server X10', manufacturer='OEM', bios='1.23',
                                                  refs=dict(model=1, manufacturer=1, bios=1)))
        pos = r['gpus'][0]['hostPosition']
        self.assertEqual(pos.pop('refs'), dict(upstream=3, downstream=5, slot=10, nic=7))
        self.assertEqual(pos, dict(upstream='0001:20:00.0', downstream='0001:21:02.0',
                                   slot='42', nic='0001:22:00.0'))
        self.assertNotIn('modulePosition', r['gpus'][0])
        self.assertFalse(location(KERNEL.replace('[bus 21-24]', '[bus 21-22]')))
        self.assertFalse(location(KERNEL.replace('Switch Upstream Port', 'Root Port')))
        self.assertFalse(location(KERNEL + KERNEL.replace('[bus 23]', '[bus 24]')))
        self.assertNotIn('slot', location(KERNEL + KERNEL.replace('#42 ', '#43 ')))
        self.assertEqual(location(KERNEL + GPU)['slot'], '101')

    def test_indented_smi_table(self):
        text = '    |  6  NVIDIA B200   On |   00000001:23:00.0 Off | N/A |\n'
        self.assertEqual(parse(text + GPU)['gpus'][0]['index'], '6')

    def test_host_replay_separates_sources(self):
        tree = '-[0001:1f]-01.0-[20-24]----00.0-[21-24]--+-02.0-[23]----00.0\n'
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / 'input.log'
            source.write_text(tree + SAMPLE.replace('DeviceName: #GPU4', 'DeviceName: #GPU5'))
            result = replay(source)
            self.assertEqual(result['label'], dict(paired=1, disagree=1))
            self.assertEqual(result['upstream'], dict(paired=1, agree=1))
            self.assertEqual(result['downstream'], dict(paired=1, agree=1))
            self.assertEqual(result['nic'], dict(busOnly=1))
            path = '/sys/devices/pci0001:1f/0001:1f:01.0/0001:20:00.0/0001:21:03.0/0001:23:00.0/\n'
            source.write_text(path + KERNEL)
            result = replay_kernel(source)
            self.assertEqual(result['upstream'], dict(paired=1, agree=1))
            self.assertEqual(result['downstream'], dict(paired=1, disagree=1))

    def test_direct_evidence_without_module_guess(self):
        result = parse(SAMPLE)
        self.assertEqual(result['hostPlatform'], dict(model='SERVER-100', bios='1.11',
                                                      refs=dict(model=1, bios=1)))
        gpu, = result['gpus']
        self.assertNotIn('modulePosition', gpu)
        proof = gpu['hostPosition'].pop('refs')
        self.assertEqual(gpu['hostPosition'], dict(
            label='#GPU4', slot='101', branch='CPU0_PE5', numa='0',
            upstream='0001:20:00.0', downstream='0001:21:02.0',
            nic='0001:22:00.0', nicLabel='#Slot7'))
        self.assertEqual(set(proof), set(gpu['hostPosition']))
        self.assertIn('CPU0_PE5', SAMPLE.splitlines()[proof['branch']-1])

    def test_no_cpu_or_bus_order_shortcut(self):
        for change in (SAMPLE.replace('Upstream Port', 'Root Port'),
                       SAMPLE.replace('subordinate=24', 'subordinate=22'),
                       SAMPLE.replace('0001:20:', '0000:20:'),
                       SAMPLE + bridge('21:03', 'Downstream', '23', '23')):
            with self.subTest(change=change):
                pos = location(change)
                self.assertEqual(pos['label'], '#GPU4')
                self.assertNotIn('branch', pos)
                self.assertNotIn('nic', pos)

    def test_numbered_cascade_has_separate_nic_location(self):
        prefix = (bridge('10:00', 'Root', '11', '24') + '    LnkCap: Port #9, Speed 32GT/s, Width x16\n'
                  + bridge('11:00', 'Upstream', '12', '24')
                  + bridge('12:02', 'Downstream', '20', '24')
                  + '    LnkCap: Port #1, Speed 32GT/s, Width x16\n'
                  + bridge('12:00', 'Downstream', '13', '13') + NIC.replace(':22:', ':13:'))
        text = prefix + SWITCH + GPU
        h = location(text)
        self.assertEqual(h['rootPort'], '9')
        self.assertEqual(h['outerDownPort'], '1')
        self.assertEqual(h['outerNic'], '0001:13:00.0')
        self.assertEqual(h['outerLabel'], '#Slot7')
        self.assertNotIn('nic', h)
        self.assertNotIn('modulePosition', parse(text)['gpus'][0])
        self.assertIn('Port #1', text.splitlines()[h['refs']['outerDownPort']-1])
        self.assertNotIn('outerNic', location(text.replace('secondary=20, subordinate=24', 'secondary=20, subordinate=21')))
        self.assertNotIn('rootPort', location(text.replace('Port #9', 'Port #999')))
        self.assertNotIn('rootPort', location(text.replace('    LnkCap: Port #9', '    LnkCap: Port #3,\n    LnkCap: Port #9')))

    def test_tree_bridges_are_not_assumed_to_be_switch_ports(self):
        text = ('-[0001:1f]-01.0-[20-24]----00.0-[21-24]--+-02.0-[23]----00.0\n'
                + GPU.splitlines()[0] + '\n0001:23:00.0 class=0x030200 numa=0')
        r = parse(text)
        self.assertEqual(r['nodes']['0001:23:00.0']['kind'], 'gpu')
        h = r['gpus'][0]['hostPosition']
        self.assertEqual(h['parentBridge'], '0001:21:02.0')
        self.assertEqual(h['upperBridge'], '0001:20:00.0')
        self.assertEqual(h['topBridge'], '0001:1f:01.0')
        self.assertEqual(h['numa'], '0')
        self.assertNotIn('upstream', h)
        self.assertNotIn('numa', location(text.replace('numa=0', 'numa=-1')))
        self.assertFalse(location(text + '\n0001:23:00.0 class=0x030200 numa=1'))

    def test_only_one_sibling_nic(self):
        multi = SAMPLE + bridge('21:03', 'Downstream', '24', '24') + NIC.replace(':22:', ':24:')
        pos = location(multi)
        self.assertEqual(pos['branch'], 'CPU0_PE5')
        self.assertNotIn('nic', pos)
        self.assertNotIn('nicLabel', pos)

    def test_conflicts_are_not_positions(self):
        self.assertFalse(location(SAMPLE + slot('23', '#GPU7')))
        self.assertFalse(location(SAMPLE + GPU.replace('#GPU4', 'Bay 4')))
        self.assertFalse(location(SAMPLE + GPU.replace('101', '102')))
        self.assertNotIn('hostPlatform', parse(SAMPLE + FIRMWARE.replace('SERVER-100', 'ALT-99')))
        self.assertNotIn('hostPlatform', parse(SAMPLE.replace('<HOST_PRODUCT_NAME_001>', 'ALT-99')))

    def test_independent_host_labels_and_firmware(self):
        self.assertEqual(location(GPU)['label'], '#GPU4')
        self.assertEqual(location(slot('23', 'Bay 3') + GPU.replace('    DeviceName: #GPU4\n', ''))['label'], 'Bay 3')
        self.assertFalse(location(GPU.splitlines()[0] + '\n    NUMA node: 0'))
        vendor = FIRMWARE.split('\n', 1)[1].replace('<HOST_PRODUCT_NAME_001>', 'R10')
        vendor = vendor.replace('<HOST_MANUFACTURER_001>', 'Example Systems')
        bios = 'Handle 0x0000, DMI type 0, 26 bytes\nBIOS Information\n    Version: V2.10\n'
        info = parse(bios + vendor + GPU)['hostPlatform']
        self.assertEqual((info['model'], info['manufacturer'], info['bios']), ('R10', 'Example Systems', 'V2.10'))
