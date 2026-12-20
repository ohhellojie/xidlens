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
        with io.BufferedReader(io.BytesIO(data)) as stream:
            reader.parse(stream)
        self.assertEqual(reader.slot_history.blocks[guid][1], rows)

    def test_exact_limits_partial_lines_and_bad_gzip(self):
        data = INTRO + (PCI+b'\n')*256
        for cut in (0, 1, len(PCI), len(PCI)+1, 2047):
            self.assertEqual(buffered(data, len(data)-cut), ordinary(data, len(data)-cut))
        with gzip.GzipFile(fileobj=io.BytesIO(gzip.compress(data)[:-5])) as stream:
            result = parser.Parser('sample.log').parse(stream)
            self.assertFalse(result['complete'])
            self.assertIsNone(result['sha256_content'])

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
