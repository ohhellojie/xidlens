"""Regression checks for local GPU identity and bounded log indexing."""
import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import gpu_summary_core as core
import log_reader
from parser import Parser, convert


def parse(rows):
    return convert(Parser('sample.log').parse(io.BytesIO('\n'.join(rows).encode())))


UID = 'GPU-12345678-1234-1234-1234-123456789000'
CARD = ['20:00.0 3D controller [0302]: NVIDIA Corporation Device [10de:2331]',
        f'[ 1.000] NVRM: GPU at PCI:0000:20:00: {UID}']
ANCHOR = f'[ 2.000] NVRM: GPU at PCI:0000:31:00: {UID}'
XID = '[ 2.001] NVRM: Xid (PCI:0000:31:00): 79, GPU has fallen off the bus.'
INIT = '[ 1.000] NVRM: GPU 0000:31:00.0: RmInitAdapter failed! (0x22:0x33:123)'


class ReplayTests(unittest.TestCase):
    def test_history_links_gpu_not_location(self):
        r = parse([*CARD, ANCHOR, XID])
        self.assertEqual(len(r['gpus']), 1)
        g, e = r['gpus'][0], r['events'][0]
        self.assertEqual((g['pci'], g['errors']), ('0000:20:00.0', 1))
        self.assertEqual((e['gpu'], e['address']), (g['id'], '0000:31:00.0'))
        self.assertEqual(e['historicalIdentity'], {'line': 3, 'uuid': UID.lower()})

    def test_stale_or_ambiguous_identity(self):
        for rows in ([ANCHOR, '-- Reboot --', XID], [ANCHOR, '*** dmesg', XID],
                     [ANCHOR, *(['unrelated'] * 16), XID],
                     [ANCHOR, XID.replace('2.001', '1.999')],
                     [ANCHOR, XID.replace('2.001', '900.000')],
                     [ANCHOR, ANCHOR.replace('9000', '9001'), XID],
                     [ANCHOR.replace('[ 2.000]', 'Jan  8 12:00:00 host1 kernel:'),
                      XID.replace('[ 2.001]', 'Jan  8 12:00:00 host2 kernel:')]):
            with self.subTest(rows=rows):
                self.assertNotIn('historicalIdentity', parse([*CARD, *rows])['events'][0])

    def test_init_bursts_preserve_counts_and_later_xids(self):
        rows = [INIT] * 300 + [XID] + [INIT] * 30 + [INIT.replace('0x22', '0x23'), XID]
        r = parse(rows)
        events = r['events']
        self.assertTrue(r['complete'])
        self.assertEqual(sum(e.get('occurrenceCount', 1) for e in events), len(rows))
        self.assertEqual(r['gpus'][0]['errors'], len(rows))
        self.assertEqual([(e['line'], e['lastLine']) for e in events if 'lastLine' in e],
                         [(16, 300), (317, 331)])
        self.assertEqual([e['line'] for e in events if e['kind'] == 'xid'], [301, 333])
        self.assertEqual(events[-2]['code'], '(0x23:0x33:123)')

    def test_single_file_and_archive_limits(self):
        for name in ('a.log', 'a.LOG.GZ', 'a.txt'):
            self.assertTrue(core.single_report(name))
            self.assertEqual(log_reader.source_limit(name, {}), 3 * 1024**3)
        for name in ('a.TAR.GZ', 'a.zip', 'a.tar', 'a.tgz'):
            self.assertFalse(core.single_report(name))
            self.assertEqual(log_reader.source_limit(name, {}), 512 * 1024**2)
        self.assertEqual(log_reader.source_limit('a.log', {'sourceMember': {'name': 'x'}}), 512 * 1024**2)
