import gzip
import io
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'app'))
import parser

SAMPLE = """NVIDIA bug report log file
Handle 0x0001, DMI type 1, 27 bytes
System Information
    Product Name: Demo Server
    Serial Number: DEMO-SERVER-001
Handle 0x0002, DMI type 2, 15 bytes
Base Board Information
    Serial Number: DEMO-BOARD-002
00:01.0 PCI bridge: Demo
    Physical Slot: 88
    Bus: primary=00, secondary=41, subordinate=41
41:00.0 3D controller: NVIDIA Demo GPU
    NUMA node: 0
Handle 0x0090, DMI type 9, 17 bytes
System Slot Information
    Designation: DEMO_SLOT_A
    Bus Address: 0000:41:00.0
Handle 0x0091, DMI type 9, 17 bytes
System Slot Information
    Designation: DEMO_NIC_SLOT
    Bus Address: 0000:42:00.0
__________
*** /proc/driver/nvidia/gpus/0000:41:00.0/information
Model: Demo GPU
Serial Number: DEMO-GPU-001
GPU UUID: GPU-DEMO-001
__________
[ 12.345] NVRM: Xid (PCI:0000:41:00): 79, GPU has fallen off the bus.
[ 12.346] NVRM: Xid (PCI:0000:41:00): 999, unknown
"""

def parse(text):
    return parser.convert(parser.Parser('synthetic.txt').parse(io.BytesIO(text.encode())))

class ParserTests(unittest.TestCase):
    def test_verbose_pci_description_and_kernel_sections(self):
        from report_data import PCI_CONFLICT, normalize_report
        device = '41:00.0 3D controller: NVIDIA Demo GPU (rev a1)'
        verbose = '0000:' + device + ' (prog-if 00 [VGA controller])'
        log = '\n'.join([device, verbose, '*** /sys/bus/pci/devices/0000:41:00.0/numa_node',
                         '0', '__________', '  journalctl -b -0:', 'NVRM: Xid (PCI:0000:41:00): 79, test'])
        report = parse(log)
        self.assertNotIn(PCI_CONFLICT, report['warnings'])
        self.assertEqual(report['events'][0]['section'], 'journalctl -b -0')
        models = report['gpus'][0]['pciFields']['pci_model']
        self.assertEqual(len(models), 1)
        models.append({'value': verbose.split(' ', 1)[1]})
        report['warnings'].append(PCI_CONFLICT)
        self.assertNotIn(PCI_CONFLICT, normalize_report(report)['warnings'])
        self.assertIn(PCI_CONFLICT, parse(log.replace('0000:' + device, '0000:' + device.replace('Demo', 'Other')))['warnings'])

    def test_background_messages_preserve_mixed_evidence_and_section_state(self):
        noise = '[ 300.010] systemd[1]: Started daily timer\n'
        events = [
            'NVRM: Xid (PCI:0000:41:00): 79, GPU has fallen off the bus.',
            'NVRM: GPU 0000:41:00.0: RmInitAdapter failed!',
            'pcieport 0000:42:00.0: AER: Uncorrected error',
            'pcieport 0000:42:00.0: PCIe Bus Error: severity=Corrected',
            'watchdog: BUG: soft lockup',
            'Unable to determine the device handle for GPU 0000:41:00.0',
            'Failed: No devices were found',
            'NVIDIA-SMI has failed',
            'GPU reset executed: GPU-11111111-2222-3333-4444-555555555555, success: true',
            'NVRM: loading NVIDIA UNIX x86_64 Kernel Module  580.65.06  synthetic',
            'nvidia-nvswitch0: SXid (PCI:0000:03:00.0): 12028, Non-fatal, synthetic',
        ]
        for prefix in ('[ 301.001] ', 'Dec 18 11:05:07 demo kernel: ',
                       '2026-12-18T11:05:07Z demo kernel: ', 'kernel: '):
            with self.subTest(prefix=prefix):
                text = (noise * 220 + prefix + 'heartbeat\n-- Boot synthetic --\n' +
                        ''.join(prefix + message + '\n' for message in events) +
                        'NVRM: GPU at PCI:0000:41:00: GPU-A\n' + noise +
                        'NVRM: GPU Board Serial Number: NOT-ADJACENT\n' +
                        '41:00.0 3D controller: NVIDIA GPU\n' + noise +
                        '    LnkSta: Speed 8GT/s, Width x8\n' +
                        'GPU 0000:41:00.0\n' + noise + '    Product Name : WRONG\n' +
                        'CPU NODE SOCKET\n' + noise + '0 0 0\n' +
                        'index, name, pci.bus_id\n' + prefix + 'heartbeat\n0, Ignore, 0000:61:00.0\n' +
                        '[12]-00.0\n' + noise + '    +-01.0\n' +
                        '2026-12-18 11:05:07 - INFO - GPU0 GPU1 CPU Affinity\n' +
                        'GPU0 X PHB 0-7\nGPU1 PHB X 8-15\n')
                actual = parse(text)
                with patch.object(parser.Parser, '_background_message', return_value=False):
                    self.assertEqual(actual, parse(text))
                self.assertEqual(actual['events'][0]['line'], 223)
                self.assertEqual(len(actual['lifecycleEvents']), 2)

    def test_cancellation_stops_active_read(self):
        cancelled=threading.Event()
        class Stream(io.BytesIO):
            def readline(self,*args):
                cancelled.set()
                return super().readline(*args)
        stream=Stream(SAMPLE.encode())
        with self.assertRaises(parser.core.AnalysisCancelled):
            parser.Parser('cancelled.log',cancel_event=cancelled).parse(stream)
        self.assertLess(stream.tell(),len(SAMPLE.encode()))

    def test_identity_and_slot_sources(self):
        c = parse(SAMPLE)
        self.assertEqual(c['server']['sn'], 'DEMO-SERVER-001')
        g = c['gpus'][0]
        self.assertEqual(g['sn'], 'DEMO-GPU-001')
        self.assertEqual(g['uuid'], 'GPU-DEMO-001')
        self.assertEqual(g['slot'], 'DEMO_SLOT_A')
        self.assertNotIn('DEMO_NIC_SLOT', g['slotRaw'])
        self.assertEqual(g['parent'], '0000:00:01.0')
        self.assertEqual(g['numa'], '0')
        self.assertEqual(g['index'], '')

    def test_consumer_csv_keeps_uuid_without_serial(self):
        c=parse('index, name, serial, uuid, pci.bus_id\n0, NVIDIA GeForce RTX 4090, N/A, GPU-11111111-2222-3333-4444-555555555555, 00000000:41:00.0\n1, NVIDIA GeForce RTX 5090, N/A, GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee, 00000000:61:00.1\n')
        self.assertEqual(len(c['gpus']),2)
        first,second=c['gpus']
        self.assertEqual(first['sn'],'')
        self.assertEqual(first['uuid'],'GPU-11111111-2222-3333-4444-555555555555')
        self.assertEqual(first['index'],'0')
        self.assertEqual(second['pci'],'0000:61:00.1')
        self.assertEqual(second['uuid'],'GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee')
        self.assertEqual(second['fields']['uuid'][0]['evidence']['line'],3)

    def test_uuid_conflict_is_not_silently_selected(self):
        c=parse(SAMPLE+'\n*** /proc/driver/nvidia/gpus/0000:41:00.0/information\nGPU UUID: GPU-OTHER\n')
        self.assertEqual(c['gpus'][0]['uuid'],'冲突')
        self.assertEqual(len(c['gpus'][0]['fields']['uuid']),2)

    def test_uuid_case_keeps_first_spelling_and_line(self):
        c = parse('pci.bus_id,uuid\n41:00.0,GPU-AbcDef\n41:00.0,gpu-aBCdef\n')
        gpu = c['gpus'][0]
        self.assertEqual(gpu['uuid'], 'GPU-AbcDef')
        self.assertEqual(gpu['fields']['uuid'][0]['evidence']['line'], 2)
        self.assertEqual(gpu['status'], '已读取')

    def test_nested_identity_is_not_physical_gpu_identity(self):
        gpu = parse('''Attached GPUs : 1
GPU 0000:41:00.0
    GPU UUID : GPU-PHYSICAL
    MIG Device
        Index : 0
        GPU UUID : GPU-INSTANCE
        Serial Number : CHILD-SERIAL
    Serial Number : PARENT-SERIAL
''')['gpus'][0]
        self.assertEqual(gpu['uuid'], 'GPU-PHYSICAL')
        self.assertEqual(gpu['sn'], 'PARENT-SERIAL')

    def test_model_conflict_in_demo_has_two_sources(self):
        demo = Path(__file__).resolve().parents[1] / 'app' / 'demo.txt'
        report = parse(demo.read_text(encoding='utf-8'))
        gpu = report['gpus'][2]
        self.assertEqual(gpu['status'], '有冲突')
        self.assertEqual(gpu['model'], '冲突')
        self.assertEqual([(v['value'], v['evidence']['line']) for v in gpu['fields']['model']],
                         [('NVIDIA A100', 32), ('NVIDIA H100', 42)])
        self.assertEqual(gpu['fields']['index'][0]['evidence']['line'], 19)

    def test_conflicting_gpu_numbers_keep_both_evidence_lines(self):
        gpu = parse('index,pci.bus_id,uuid\n0,41:00.0,GPU-A\n1,41:00.0,GPU-A\n')['gpus'][0]
        self.assertEqual(gpu['status'], '有冲突')
        self.assertEqual(gpu['index'], '冲突')
        self.assertEqual([v['evidence']['line'] for v in gpu['fields']['index']], [2, 3])

    def test_bracketed_unavailable_identity_is_not_a_serial_or_conflict(self):
        for marker in ('[N/A]', '[ n/a ]', '[Not Supported]', 'Not Supported'):
            with self.subTest(marker=marker):
                c=parse(SAMPLE.replace('Serial Number: DEMO-GPU-001', f'Serial Number: {marker}'))
                self.assertEqual(c['gpus'][0]['sn'], '')
                self.assertEqual(c['gpus'][0]['uuid'], 'GPU-DEMO-001')
                c=parse(SAMPLE+'\n*** /proc/driver/nvidia/gpus/0000:41:00.0/information\nSerial Number: '+marker+'\n')
                self.assertEqual(c['gpus'][0]['sn'], 'DEMO-GPU-001')

    def test_report_header_drops_bracketed_serial(self):
        c=parse('NVIDIA bug report log file\nNVIDIA GPU Details | NVIDIA GeForce RTX 4090, 575.64.03, 24564 MiB, 95.02, 00000000:41:00.0, [N/A]\n')
        self.assertEqual(len(c['gpus']), 1)
        self.assertEqual(c['gpus'][0]['sn'], '')

    def test_smi_identity_stays_with_explicit_gpu_address(self):
        c=parse('Attached GPUs : 2\nGPU 00000000:41:00.0\n    Product Name : NVIDIA A800\n    Serial Number : 001234\n    GPU UUID : GPU-FIRST\nGPU 00000000:61:00.0\n    Product Name : NVIDIA GeForce RTX 4090\n    Serial Number : N/A\n    GPU UUID : GPU-SECOND\n')
        self.assertEqual([(g['sn'],g['uuid']) for g in c['gpus']],[('001234','GPU-FIRST'),('','GPU-SECOND')])

    def test_system_uuid_never_becomes_gpu_uuid(self):
        c=parse(SAMPLE.replace('GPU UUID: GPU-DEMO-001','').replace('    Product Name: Demo Server','    UUID: SERVER-UUID\n    Product Name: Demo Server'))
        self.assertEqual(c['server']['uuid'],'SERVER-UUID')
        self.assertEqual(c['gpus'][0]['uuid'],'')

    def test_conflicting_serials_are_preserved(self):
        c = parse(SAMPLE + '\n*** /proc/driver/nvidia/gpus/0000:41:00.0/information\nSerial Number: DEMO-GPU-OTHER\n')
        self.assertEqual(c['gpus'][0]['sn'], '冲突')
        self.assertEqual(len(c['gpus'][0]['fields']['serial']), 2)

    def test_unknown_xid_retains_original_line(self):
        c = parse(SAMPLE)
        e = c['events'][1]
        self.assertEqual(e['code'], '999')
        self.assertIsNone(e['manual'])
        self.assertIn('unknown', e['raw'])
        self.assertGreater(e['line'], 0)

    def test_nul_does_not_hide_later_event(self):
        c = parse(SAMPLE.replace('fallen off the bus.', 'fallen off the bus.\x00'))
        self.assertEqual(len(c['events']), 2)

    def test_missing_fields_are_not_inferred(self):
        c = parse('NVIDIA bug report log file\n[ 1.0] NVRM: Xid (PCI:0000:41:00): 79, lost\n')
        self.assertEqual(c['server']['sn'], '')
        self.assertEqual(c['gpus'][0]['sn'], '')
        self.assertEqual(c['gpus'][0]['slot'], '')

    def test_compressed_input_keeps_reports_separate(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)/'synthetic.gz'
            p.write_bytes(gzip.compress(SAMPLE.encode()))
            self.assertEqual(len(parser.analyze(p)[0]['gpus']), 1)
            p = Path(temp)/'synthetic.zip'
            with zipfile.ZipFile(p, 'w') as z:
                z.writestr('first.txt', SAMPLE)
                z.writestr('second.txt', SAMPLE.replace('DEMO-SERVER-001', 'DEMO-SERVER-002'))
            cases = parser.analyze(p)
            self.assertEqual(len(cases), 2)
            self.assertEqual({c['server']['sn'] for c in cases}, {'DEMO-SERVER-001', 'DEMO-SERVER-002'})

if __name__ == '__main__':
    unittest.main()
