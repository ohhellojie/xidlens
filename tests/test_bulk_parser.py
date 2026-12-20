import gzip
import hashlib
import io
from pathlib import Path
import re
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import parser
from xid_mirrors import _Windows
from source_mirrors import SourceEvidence


INTRO = b'NVIDIA bug report log file\n' + b'[  2.0] startup\n'*199
PCI = b'ff0:' + b' 00'*16
TRACE = b"Jan 10 00:10:00 demo kernel: NVRM: API mismatch: the client 'demo' (pid 123)"
CONT = b'              NVRM: have the same version.'
EVENT = b'[   31.20] NVRM: Xid (PCI:0000:41:00): 79, GPU has fallen off the bus.'
ROWS = [
    PCI, TRACE, CONT, b'0x12345678 0x00000000', b'A'*76,
    b'[  3.32] (--) NVIDIA(GPU-2): DFP-3: Internal DisplayPort',
    ('10月 14 12:34:56 demo kernel: NVRM: gpuHandleSanityCheckRegReadError_IMPL: '
     'Possible bad register read: addr: 0x10,  regvalue: 0x05,  error code: Unknown TEST').encode(),
    b'Sep 10 10:02:03 demo kernel: NVRM: _issueRpcAndWait: rpcSendMessage failed with status 0x7 for fn 8 sequence 77!',
]
BLOCK = b''.join(row+b'\r\n' for row in ROWS)*100


def ordinary(data, limit=1 << 25):
    with patch.object(parser, '_PLAIN_TEXT', re.compile(r'(?!)')):
        return parser.Parser('sample.log', limit).parse(io.BytesIO(data))


def buffered(data, limit=1 << 25, size=8192):
    with io.BufferedReader(io.BytesIO(data), size) as stream:
        return parser.Parser('sample.log', limit).parse(stream)


class BulkParserTests(unittest.TestCase):
    def test_real_batch_preserves_boundary_lines_digest_and_recurrence(self):
        data = INTRO + BLOCK + EVENT + b'\n' + BLOCK + EVENT
        reference = ordinary(data)
        self.assertEqual(reference['sha256_content'], hashlib.sha256(data).hexdigest())
        self.assertEqual([e['evidence']['line'] for e in reference['event_records']], [1001, 1802])
        for size in (59, 511, 4096, 65536):
            with self.subTest(size=size):
                self.assertEqual(buffered(data, size=size), reference)
        reader = parser.Parser('sample.log')
        with gzip.GzipFile(fileobj=io.BytesIO(gzip.compress(data))) as stream:
            with patch.object(reader, 'consume', wraps=reader.consume) as consume:
                self.assertEqual(reader.parse(stream), reference)
                self.assertLess(consume.call_count, 500)

    def test_stop_before_mixed_or_non_utf8_evidence(self):
        extra = [EVENT, b'pcieport 41:00.0: AER: Uncorrected error',
                 b'-- Boot other --', b'NVRM: GPU at PCI:0000:41:00: GPU-TEST',
                 b'NVRM: GPU Board Serial Number: 1111111', b'Failed: No devices were found',
                 b'\x00'+EVENT, '设备'.encode('gb18030')+EVENT]
        for i, row in enumerate(extra):
            data = INTRO + (PCI+b'\n')*80 + ROWS[i] + b' ' + row + b'\n' + EVENT
            with self.subTest(row=i):
                self.assertEqual(buffered(data), ordinary(data))

    def test_table_transitions_and_hostname(self):
        for before, after in [
            (b'*** hostname', b'*** next'),
            (b'41:00.0 3D controller: NVIDIA GPU', b'    LnkSta: Speed 8GT/s, Width x8'),
            (b'CPU NODE SOCKET', b'0 1 2'),
            (b'index, name, pci.bus_id', b'0, GPU, 0000:41:00.0'),
            (b'GPU 0000:41:00.0', b'    Product Name : unused'),
            (b'[41]-00.0', b'    +-01.0'),
        ]:
            with self.subTest(before=before):
                data = INTRO[:-len(b'[  2.0] startup\n')] + before + b'\n' + (b'A'*76+b'\n')*48 + after
                self.assertEqual(buffered(data), ordinary(data))

    def test_fabric_entries_after_port_request_still_bind_to_module(self):
        guid = '0x123400000000abcd'
        rows = [f'entries[{n}] smPortNum {n+1} portLID 0x{n+1:04x}' for n in range(18)]
        header = [f'fmMajorVer 1, nodeID 0, moduleId 2, gpuGuid {guid},',
                  f'( UID: {guid} ) received general port info response message: '
                  'NodeId 0, moduleId 2, numPortEntries 18']
        prefix = b'NVIDIA bug report log file\n' + b'[  2.0] startup\n'*197
        data = prefix + '\n'.join(header+rows+['']).encode() + BLOCK
        reader = parser.Parser('sample.log')
        history = reader.slot_history
        with io.BufferedReader(io.BytesIO(data)) as stream:
            with patch.object(history, 'accept_entries', wraps=history.accept_entries) as accept:
                reader.parse(stream)
                accept.assert_called_once_with(('\n'.join(rows) + '\n').encode())
        self.assertEqual(history.blocks[guid][1], rows)

    def test_subnet_telemetry_stops_at_unknown_suffix_and_fault(self):
        prefix = b'Jan 01 00:00:00 000000 [ABCD] 0x01 -> '
        rows = [
            b'[Jan 01 2026 00:00:00] [INFO] [tid 1] Processing Topology Update',
            b'      {', b'        "name": "DISCOVERY",',
            b'        "start_time": "2026 Jan 01 00:00:00:000001",',
            b'        "duration": 2', b'      },', b'',
            prefix + b'do_sweep:', b'*'*24 + b' HEAVY SWEEP START ' + b'*'*24,
            b'AR Manager - Configuration cycle (number 1) completed successfully',
            prefix + b'SUBNET UP',
        ]
        batch = b'\r\n'.join(rows) + b'\r\n'
        self.assertEqual(parser._FABRIC_BLOCK.match(batch).end(), len(batch))
        self.assertIsNone(parser._FABRIC_BLOCK.match(b'\n' + batch))
        setup = (b'[Jan 01 2026 00:00:00] [INFO] [tid 1] Received an inband message:  '
                 b'Message header details: magic Id:abcd request Id:10 status:0 type:1 length:4\n')
        self.assertEqual(parser._FABRIC_BLOCK.match(setup).end(), len(setup))
        self.assertIsNone(parser._FABRIC_BLOCK.match(setup.replace(b'status:0', b'status:1')))
        for tail in (EVENT, b'\0', b' Missing GPU node guid', b' Updated links for switch',
                     b' changed state from ACTIVE to DOWN', b' Removed port with GUID:'):
            line = rows[0] + tail + b'\n'
            self.assertEqual(parser._FABRIC_BLOCK.match(batch + line).end(), len(batch))
            data = INTRO + batch*4 + line + EVENT + b'\n' + batch*2
            self.assertEqual(buffered(data), ordinary(data))
        reader = parser.Parser('sample.log')
        reader.structured.json_mode = True
        self.assertEqual(reader.plain_prefix(batch), 0)

    def test_port_batches_match_line_reader_across_interruptions(self):
        guid = b'0x123400000000abcd'
        module = b'fmMajorVer 1, nodeID 0, moduleId 2, gpuGuid ' + guid + b','
        header = (b'( UID: ' + guid + b' ) received general port info response message: '
                  b'NodeId 0, moduleId 2, numPortEntries 18')
        rows = [f'entries[{i}] smPortNum {i+1} portLID 0x{i+1:04x} '.encode() for i in range(18)]
        conflict = module.replace(guid, b'0x123400000000abce')
        for middle in (rows, rows[:7], rows[:3]+[EVENT]+rows[3:], rows[:4]+[rows[3]]+rows[5:],
                       rows[:4]+[b'entries[4] invalid']+rows[5:], rows+[conflict], rows+[header]+rows[:8]):
            data = INTRO + b'\r\n'.join([module, header] + middle + [EVENT])
            reference = parser.Parser('sample.log')
            expected = reference.parse(io.BytesIO(data))
            for size in (61, 501, 8192):
                reader = parser.Parser('sample.log')
                with io.BufferedReader(io.BytesIO(data), size) as stream:
                    self.assertEqual(reader.parse(stream), expected)
                self.assertEqual(vars(reader.slot_history), vars(reference.slot_history))
        self.assertTrue(reference.slot_history.blocks[guid.decode()][1][-1].endswith(' '))

    def test_repeated_tables_keep_current_owner_and_validate_last_port(self):
        guid = '0x123400000000abcd'
        module = f'fmMajorVer 1, nodeID 0, moduleId 2, gpuGuid {guid},'
        header = (f'( UID: {guid} ) received general port info response message: '
                  'NodeId 0, moduleId 2, numPortEntries 18')
        table = [f'entries[{i}] smPortNum {i+1} portLID 0x{i+1:04x}' for i in range(18)]
        other = '0x123400000000abee'
        fresh = [module.replace(guid, other).replace('moduleId 2', 'moduleId 3'),
                 header.replace(guid, other).replace('moduleId 2', 'moduleId 3')]
        for last in (table[-1], table[-1][:-1]+'f', 'entries[17] invalid', EVENT.decode()):
            records = ([module, header]+table)*3 + fresh + table[:-1] + [last, '']
            data = INTRO + (PCI+b'\n')*32 + '\n'.join(records).encode()
            ref = parser.Parser('sample.log')
            expected = ref.parse(io.BytesIO(data))
            reader = parser.Parser('sample.log')
            with io.BufferedReader(io.BytesIO(data), 32768) as stream:
                self.assertEqual(reader.parse(stream), expected)
            self.assertTrue(reader._port_tables)
            self.assertIn(module, reader._module_rows)
            self.assertEqual(vars(reader.slot_history), vars(ref.slot_history))
            self.assertIn(other, reader.slot_history.blocks)

    def test_disabled_collector_cannot_hide_other_checks(self):
        inactive = SourceEvidence(dict(events=[], complete=False))
        active = SourceEvidence(dict(events=[], complete=True, server=dict(host='demo')))
        sink = _Windows((), (), (inactive, active))
        sink.write(b'noise\n'*40 + b'*** dm')
        sink.write(b'esg:\n')
        self.assertEqual(active.section, 'dmesg')
        digest = hashlib.sha256(EVENT).digest()
        link = (2, 'dmesg', 4, '/var/log/messages', 1, digest, digest, '0000:41:00.0', False)
        sink = _Windows((), (link,), (inactive,))
        sink.write(b'dmesg:\n'+EVENT+b'\n')
        sink.write(b'/var/log/messages:\n'+EVENT+b'\n')
        self.assertEqual(sink.verified, 2)
        with patch.object(sink, '_outside_evidence', side_effect=AssertionError):
            sink.write(b'noise\n'*1024)

    def test_fabric_probe_cycles_keep_identity_and_conflicts(self):
        stamp = '[Jan 01 2026 00:00:00] [INFO] [tid 1] '
        uid = 'GPU-12345678-1234-1234-1234-123456789abc'
        header = stamp + 'fabric topology file /test/dgxh100_hgxh100_topology is parsed.'
        request = (f'Message payload details: Probe request: Pci Info:4100 Module Id:2 Uuid:{uid} '
                   'Discovered LinkMask:3ffff Enabled LinkMask:3ffff Cap Mask:1')
        device = (stamp + 'fid: 0  Physical ID: 2  Index: 0  Handle: a123  PCI Bus ID: 00000000:41:00.0  '
                  'Discovered Link Mask: 3ffff  Enabled Link Mask: 3ffff  UUID: ' + uid)
        response = ('Message payload details: Probe response: Handle:123 GfId:0 FM Caps:0 Fabric Partition Id:ffff'
                    ' GPA Address:1 GPA Address Range:2 FLA Address:3 FLA Address Range:4')
        self.assertTrue(parser._FM_OBSERVATION.fullmatch(request))
        self.assertTrue(parser._FM_OBSERVATION.fullmatch(device))
        for tail in (device, device.replace('12345678', '87654321'), device + ' ' + EVENT.decode(),
                     request.replace('Id:2', 'Id:4'), response + ' ' + EVENT.decode()):
            rows = [header] + [request, response, device, '', stamp+'deleted GPU with UUID '+uid+'.']*10
            data = INTRO + '\n'.join(rows+[tail, EVENT.decode()]).encode()
            reader = parser.Parser('sample.log')
            with patch.object(parser, '_FM_OBSERVATION', re.compile(r'(?!)')):
                ref = parser.Parser('sample.log')
                expected = ref.parse(io.BytesIO(data))
            with io.BufferedReader(io.BytesIO(data), 997) as stream:
                self.assertEqual(reader.parse(stream), expected)
            self.assertEqual(reader.identities.snapshots, ref.identities.snapshots)
            self.assertEqual(reader.identities.invalid, ref.identities.invalid)
            self.assertEqual(reader.fabric_topology.modules, ref.fabric_topology.modules)
            self.assertIn(uid.lower(), reader.fabric_topology.modules)
            self.assertEqual(bool(reader.identities.invalid), '87654321' in tail)

    def test_system_rows_preserve_embedded_events_csv_and_table_transitions(self):
        syslog = b'Jan 01 11:11:11 example kubelet: '
        rows = [
            syslog+b'"container, nvidia", cpu',
            syslog+EVENT, syslog+b'pcieport 41:00.0: AER: Uncorrected error',
            syslog+b'NVIDIA-SMI has failed', syslog+b'DMI: test/test, BIOS v2',
            syslog+b'audit: EXECVE argc=1 a0="nvidia-smi" '+EVENT,
            syslog+b'GPU reset executed: GPU-12345678-1234-1234-1234-123456789abc, success: true',
            syslog+b'NVRM: loading NVIDIA UNIX Kernel Module  535.12',
            syslog+b'NVRM: GPU at PCI:0000:41:00.0: GPU-12345678-1234-1234-1234-123456789abc',
            syslog+b'NVRM: GPU Board Serial Number: 123456',
            syslog+b'nvidia-smi topo -m', b'GPU0 GPU1', b'GPU0 X NV2',
            syslog+b'index,pci.bus_id,uuid', b'0,0000:41:00.0,GPU-12345678-1234-1234-1234-123456789abc',
            b'*** lscpu', b'CPU NODE SOCKET', b'0 0 0', syslog+b'end of table', b'1 1 1',
            b'*** nvidia-smi topo -m', b'GPU0 GPU1', b'GPU0 X SYS', syslog+b'info', b'GPU1 SYS X',
            b'2026-01-01 00:00:00 - INFO - GPU0 GPU1', b'GPU0 X SYS',
            b'GPU 0000:41:00.0', syslog+b'end of snapshot', b'    Product Name : ignored',
            b'2026-01-01T00:00:00,000001+00:00 NVRM: GPU0 pmaAllocatePages: Localized contig allocation size is too large',
            syslog+b'NVRM: --- last print repeated 12 times --- '+EVENT,
        ]
        data = INTRO + b'\n'.join(rows)
        with patch.object(parser, 'SYSTEM_ROW', re.compile(r'(?!)')):
            reference = ordinary(data)
        self.assertEqual(sum(r['kind']=='xid' for r in reference['event_records']), 3)
        self.assertEqual([r['kind'] for r in reference['lifecycle_records']], ['reset', 'driver_load'])
        for size in (113, 8192):
            self.assertEqual(buffered(data, size=size), reference)

    def test_exact_limits_partial_lines_and_bad_gzip(self):
        data = INTRO + (PCI+b'\n')*256
        for cut in (0, 1, len(PCI), len(PCI)+1, 2047):
            self.assertEqual(buffered(data, len(data)-cut), ordinary(data, len(data)-cut))
        with gzip.GzipFile(fileobj=io.BytesIO(gzip.compress(data)[:-5])) as stream:
            result = parser.Parser('sample.log').parse(stream)
            self.assertFalse(result['complete'])
            self.assertIsNone(result['sha256_content'])

    def test_gzip_members_and_limits_match_line_reader(self):
        rows = INTRO + (b'0x12345678 0x00000000\n' * 1800) + EVENT + b'\n'
        packed = gzip.compress(rows[:32768]) + gzip.compress(rows[32768:])
        for limit in (32767, 32768, len(rows)-1, len(rows), len(rows)+1):
            with gzip.GzipFile(fileobj=io.BytesIO(packed)) as source:
                chunks = parser.core._GzipChunks(source, limit)
                with io.BufferedReader(chunks, 32768) as stream:
                    result = parser.Parser('sample.log', limit).parse(stream)
                    self.assertEqual(result, ordinary(rows, limit))
                    self.assertLessEqual(source.tell(), limit+1)

    def test_bad_gzip_trailer_preserves_prior_evidence(self):
        data = INTRO + EVENT + b'\n' + BLOCK
        packed = gzip.compress(data)
        for broken in (packed[:-4], packed[:-8] + bytes(8)):
            with gzip.GzipFile(fileobj=io.BytesIO(broken)) as source:
                with io.BufferedReader(parser.core._GzipChunks(source, len(data)), 32768) as stream:
                    result = parser.Parser('sample.log').parse(stream)
            self.assertFalse(result['complete'])
            self.assertIsNone(result['sha256_content'])
            self.assertEqual([e['evidence']['line'] for e in result['event_records']], [201])

    def test_byte_matchers_stop_before_nonstandard_payloads(self):
        header = b'[Jan 01 2026 00:00:00] [ERROR] [tid 1] '
        rows = [
            header + b'Could not lift CnD links on gpus sent to partition 5',
            header + b'fabric manager request with subnet manager to clear contain and drain of links failed with error 1 ()',
            header.replace(b'ERROR', b'WARNING') + b'Could not lift contain and drain for reset GPUs on partition 5',
            b'[  3.32] NVRM: nvGpuOpsReportFatalError: uvm encountered global fatal error 0x1, requiring os reboot to recover.',
            b'0x12345678 0x00000000',
        ]
        for row in rows:
            data = INTRO + (row+b'\r\n')*64 + EVENT + b'\n' + (row+b'\n')*4
            reference = ordinary(data)
            for engine in (None, parser._fast_prefix):
                with patch.object(parser, '_fast_prefix', engine):
                    self.assertEqual(buffered(data), reference)
                    reader = parser.Parser('sample.log')
                    reader.structured.json_mode = False
                    first = row+b'\r\n'
                    for unexpected in (EVENT, b'\x00', b'\xff', b'\rX', b' Missing GPU node guid'):
                        block = first + row + unexpected + b'\n' + first
                        self.assertEqual(reader.plain_prefix(block), len(first))
                        self.assertEqual(reader.plain_prefix(block[len(first):]), 0)
                    self.assertEqual(reader.plain_prefix(first[:-1]), 0)

    @unittest.skipUnless(parser.pcre2, 'optional PCRE2 accelerator')
    def test_native_failure_retries_same_bytes(self):
        self.assertIsNotNone(parser._fast_prefix)
        data = INTRO + BLOCK + EVENT
        with patch.object(parser, '_fast_prefix', side_effect=parser.pcre2.LibraryError(-46)):
            self.assertEqual(buffered(data), ordinary(data))

    def test_batch_is_cancellable(self):
        cancelled = threading.Event()
        def progress(size, lines):
            if lines > 200:
                cancelled.set()
        reader = parser.Parser('sample.log', cancel_event=cancelled, progress=progress)
        with io.BufferedReader(io.BytesIO(INTRO + BLOCK)) as stream:
            with patch.object(parser.core.time, 'monotonic', side_effect=[1., 2., 3.]):
                with self.assertRaises(parser.core.AnalysisCancelled):
                    reader.parse(stream)
            self.assertLess(stream.tell(), len(INTRO + BLOCK))

    def test_verification_respects_context_resets_and_complete_live_streams(self):
        raw = b'Jan 02 01:02:03 demo kernel: NVRM: loading NVIDIA UNIX Kernel Module'
        for section in ('/var/log/messages', 'journalctl -b -1', 'journalctl -b -0', 'dmesg'):
            data = dict(events=[dict(kind='xid', line=400)], complete=True, server=dict(host='demo'))
            proof = SourceEvidence(data)
            sink = _Windows((), (), (proof,))
            sink.write(section.encode()+b':\n')
            row = b'[1.000001] NVRM: loading NVIDIA driver' if section == 'dmesg' else raw
            sink.write(row+b'\n')
            self.assertEqual(2 in proof.rows, section in ('dmesg', 'journalctl -b -0'))
            sink.write(b'noise\n'*269)
            sink.write(row+b'\n')  # exactly 128 lines before an event
            self.assertIn(272, proof.rows)
            sink.write(b'noise\n'*300)
            sink.write(b'GPU reset exec')
            sink.write(b'uted: synthetic\n')
            self.assertIn(section, proof.invalid)

    def test_distant_fingerprints_and_identity_conflicts_are_not_skipped(self):
        a, b = '/var/log/kern.log', 'dmesg'
        digest = hashlib.sha256(EVENT).digest()
        links = [(201, a, 402, b, 1, digest, digest, '0000:41:00.0', True)]
        sink = _Windows((), links)
        for name in (a, b):
            sink.write(name.encode()+b':\n')
            sink.write(b'noise\n'*198)
            sink.write(b'NVRM: GPU at PCI:0000:41:00: GPU-12345678-1234-1234-1234-123456789abc\n')
            sink.write(EVENT+b'\n')
        self.assertEqual(sink.verified, 2)
        self.assertEqual(len(sink.identities), 2)

    def test_no_split_header_lost_while_verifying_sources(self):
        report = dict(events=[], complete=True, server=dict(host='demo'))
        for header in (b'dmesg:', b'*** /var/log/messages:', b'journalctl -b -0:'):
            for split in range(len(header)+1):
                proof = SourceEvidence(report)
                sink = _Windows((), (), (proof,))
                sink.write(BLOCK + b'  ' + header[:split])
                sink.write(header[split:] + b'\r\n')
                self.assertEqual(sink.number, 801)
                self.assertEqual(proof.section, header.decode().removeprefix('*** ').rstrip(':'))


if __name__ == '__main__':
    unittest.main()
