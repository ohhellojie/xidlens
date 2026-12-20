import io
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from parser import Parser, convert
from xid_mirrors import find_mirrors


GPU = 'GPU at PCI:0000:41:00: GPU-11111111-2222-3333-4444-555555555555'
INIT = 'GPU 0000:41:00.0: RmInitAdapter failed! (0x62:0x40:1234)'
LOAD = 'loading NVIDIA UNIX x86_64 Kernel Module 555.01'


def crash(marker):
    return ['Xid (PCI:0000:41:00): 120, GSP task exception: test fault',
            f'    Reported by libos task:0 v2.0 [0] @ ts:{marker}',
            '    RISC-V CSR State:', '    mepc:0x1 mbadaddr:0x2',
            '    RISC-V GPR State:', '    Stack Trace:',
            *[f'    frame 0x{i:04x}' for i in range(10)],
            '    ------------[ end crash report ]------------']


def segment(rows, tick=False, host='demo'):
    return [f'May 15 10:15:{sec:02d} {host} kernel: ' +
            (f'[{sec}.000111] ' if tick else '') + 'NVRM: ' + x
            for sec, messages in rows for x in messages]


class CrashMirrorTests(unittest.TestCase):
    def mirrors(self, a, b, headers=('/var/log/kern.log:', 'journalctl -b -1:')):
        raw = '\n'.join([headers[0], *a, headers[1], *b]).encode()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'sample.log'
            path.write_bytes(raw)
            report = convert(Parser(path.name).parse(io.BytesIO(raw)))
            report['input'] = {'name': path.name}
            return find_mirrors(report, path)

    def test_missing_uuid_but_complete_unique_crash(self):
        rows = [(11, crash(12345678))]
        a, b = segment(rows, True), segment(rows)
        hits = self.mirrors(a, b)
        self.assertEqual([(e['method'], e['matchingLines']) for e in hits], [('gsp', 17)])
        for changed in (b[:-1], b + b, [*b[:6], b[6] + ' changed', *b[7:]],
                        segment([(11, crash(12345679))]), segment(rows, host='other'),
                        segment([(12, crash(12345678))]), [*b[:8], '-- Reboot --', *b[8:]]):
            with self.subTest(size=len(changed)):
                self.assertFalse(self.mirrors(a, changed))

    def test_same_code_on_another_gpu_or_boot_is_not_a_copy(self):
        rows = [(11, crash(12345678))]
        a, b = segment([(10, [GPU]), *rows], True), segment(rows)
        self.assertFalse(self.mirrors(a, segment([(10, [GPU[:-1] + '9'])]) + b))
        self.assertFalse(self.mirrors(a, [s.replace('41:00', '42:00') for s in b]))
        self.assertFalse(self.mirrors(a, [s.replace('11.000111', '12.000111') for s in segment(rows, True)]))
        self.assertFalse(self.mirrors(a, ['-- Boot next --', *b]))

    def test_recurrence_and_anchored_retries(self):
        rows = [(10, [LOAD]), (11, crash(12345678)), *[(s, [INIT]) for s in range(12, 22)],
                (22, crash(87654321))]
        left, right = segment(rows, True), segment(rows)
        hits = self.mirrors(left, right)
        self.assertEqual(sum(e['method'] == 'gsp' for e in hits), 2)
        self.assertEqual(sum(e['method'] == 'init' for e in hits), 10)
        for changed in (segment(rows[:-1]), segment(rows + [(23, [INIT])]),
                        segment([*rows[:6], (15, [LOAD]), *rows[6:]]),
                        [s.replace('10:15:14', '10:15:16') for s in right]):
            self.assertFalse(any(e['method'] == 'init' for e in self.mirrors(left, changed)))


    def test_current_journal_rpc_clock_keeps_all_three_timeouts(self):
        def run(offset=0, last=12347, only_one=False):
            timeout = 'Xid (PCI:0000:41:00): 119, GSP Timeout RPC sequence '
            reset = 'Xid (PCI:0000:41:00): 154, GPU recovery action changed'
            groups = [(3, [GPU, 'GPU Board Serial Number: SAMPLE', timeout+'12345', 'trace']),
                      (18, [timeout+'12346']), (33, [timeout+str(last), reset])]
            wall = segment(groups)
            live = [f'[{t + (offset if t == 18 else 0)}.00000{i}] NVRM: {msg}'
                    for t, lines in groups for i, msg in enumerate(lines)]
            if only_one:
                live = live[2:]
            hits = self.mirrors(wall, live, ('journalctl -b -0:', 'dmesg:'))
            return [m for m in hits if m.get('method') == 'rpc']
        self.assertEqual(len(run()), 3)
        self.assertFalse(run(offset=2))
        self.assertFalse(run(last=12349))
        self.assertFalse(run(only_one=True))

    def test_reset_after_dump_requires_every_intervening_line(self):
        messages = crash(12345678) + ['Xid (PCI:0000:41:00): 154, GPU recovery action changed']
        wall = segment([(1, messages)])
        live = [f'[10.{i:06d}] NVRM: {msg}' for i, msg in enumerate(messages)]
        def resets():
            return [m for m in self.mirrors(wall, live, ('journalctl -b -0:', 'dmesg:'))
                    if m.get('method') == 'gsp']
        self.assertEqual(len(resets()), 1)
        live[9] += ' conflict'
        self.assertFalse(resets())
