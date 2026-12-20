import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from drop_mirrors import DropEvidence
from parser import Parser, convert


UID = 'GPU-11223344-aaaa-bbbb-cccc-123456789abc'
LOAD = 'NVRM: loading NVIDIA Kernel Module 555.01'
LOG = '/var/log/kern.log:'
JOURNAL = 'journalctl -b -0:'


def burst(stamp='Jun  5 09:41:19', tick=81, host='demo', uid=UID, code=79, board=True):
    rows = [f'GPU at PCI:0000:c1:00: {uid}']
    if board:
        rows.append('GPU Board Serial Number: SAMPLE')
    rows.extend([f'Xid (PCI:0000:c1:00): {code}, GPU has fallen off the bus.',
                 'GPU 0000:c1:00.0: GPU has fallen off the bus.'])
    if board:
        rows.append('GPU 0000:c1:00.0: GPU serial number is SAMPLE.')
    rows.extend(['A GPU crash dump has been created. If possible, please run',
                 'nvidia-bug-report.sh as root to collect this data before'])
    wall = f'{stamp} {host} kernel: ' if stamp else ''
    return [wall + (f'[{tick}.12345{i}] ' if tick else '') + 'NVRM: ' + text
            for i, text in enumerate(rows)]


def matches(lines, altered=None):
    data = '\n'.join(lines).encode()
    report = convert(Parser('test.log').parse(io.BytesIO(data)))
    proof = DropEvidence(report)
    for n, line in enumerate(altered or lines, 1):
        proof.feed(n, line.encode())
    return [(p['line'], p['otherLine']) for p in proof.matches()]


class DropTests(unittest.TestCase):
    def test_same_gpu_same_message_across_three_reboots(self):
        # Four real recurrences, two older journal copies and two current copies.
        days = ['Apr 14', 'May 28', 'May 29', 'Jun  5']
        lines = [LOG]
        for i, day in enumerate(days):
            lines.extend([LOAD, *burst(day + ' 09:41:19', 81 + i)])
        lines.extend([JOURNAL, *burst('Jun 05 09:41:19', None),
                      'journalctl -b -1:', *burst('May 29 09:41:19', None),
                      'journalctl -b -2:', *burst('May 28 09:41:19', None),
                      'dmesg:', *burst(None, 84)])
        self.assertEqual(matches(lines), [(13, 53), (21, 45), (29, 37), (29, 61)])

    def test_no_board_serial_and_localized_month(self):
        log = burst(board=False)
        log[-1] = log[-1].replace('123454', '123453')
        journal = burst('6月 05 09:41:19', None, board=False)
        kernel = burst(None, board=False)
        kernel[-1] = '    NVRM: nvidia-bug-report.sh as root to collect this data before'
        self.assertEqual(matches([LOG, *log, JOURNAL, *journal, 'dmesg:', *kernel]),
                         [(3, 9), (3, 15)])

    def test_identity_and_timing_conflicts(self):
        log = [LOG, *burst()]
        for other in [burst(host='other'), burst('Jun  6 09:41:19'), burst(tick=82),
                      burst(uid=UID[:-1] + 'd'), burst('Jun  5 09:41:20', None),
                      burst()[1:], burst(code=48)]:
            with self.subTest(other=other):
                self.assertFalse(matches([*log, JOURNAL, *other]))
        # Even a precisely matching Xid tick cannot override a conflicting neighbor.
        kernel = burst(None)
        kernel[0] = kernel[0].replace('123450', '123449')
        self.assertFalse(matches([*log, 'dmesg:', *kernel]))
        for uid in ('GPU-00000000-0000-0000-0000-000000000000', 'GPU-missing'):
            self.assertFalse(matches([LOG, *burst(uid=uid), JOURNAL, *burst(uid=uid)]))

    def test_ambiguous_or_wrong_boot(self):
        self.assertFalse(matches([LOG, *burst(), *burst(), JOURNAL, *burst(tick=None)]))
        self.assertFalse(matches([LOG, *burst(), JOURNAL, *burst(), *burst()]))
        self.assertFalse(matches([LOG, *burst(), 'journalctl -b -1:', *burst()]))
        self.assertFalse(matches([LOG, *burst(), LOAD, 'dmesg:', *burst(None)]))
        self.assertFalse(matches([LOG, *burst(), JOURNAL, *burst(), LOAD]))
        self.assertFalse(matches([LOG, *burst(), '-- Reboot --', JOURNAL, *burst()]))

    def test_original_source_is_authoritative(self):
        lines = [LOG, *burst(), JOURNAL, *burst()]
        self.assertEqual(matches(lines), [(4, 12)])
        for n in (0, 1, 2, 3, 4, 5):
            changed = lines.copy()
            changed[n] += ' modified'
            self.assertFalse(matches(lines, changed))
