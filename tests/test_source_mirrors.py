import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from parser import Parser, convert
from source_mirrors import SourceEvidence
from xid_mirrors import _extend


A = '/var/log/kern.log'
B = 'journalctl -b -0'
C = 'dmesg'
LOAD = 'loading NVIDIA UNIX Kernel Module'
UUID = 'GPU at PCI:0000:41:00: GPU-11111111-2222-3333-4444-555555555555'
SN = 'GPU Board Serial Number: 1111111111111'
WATCH = 'krcWatchdog_IMPL: RC watchdog: timeout'
TASK = 'Xid (PCI:0000:41:00): 8, pid=123, channel 0xdead'
DROP = 'Xid (PCI:0000:41:00): 79, pid=112, GPU has fallen off the bus.'
DOWN = 'GPU 0000:41:00.0: GPU has fallen off the bus.'
DUMP = 'A GPU crash dump has been created.'
RECOVER = 'Xid (PCI:0000:41:00): 154, GPU recovery action changed'


def stream(name, data, host='demo'):
    result = [name+':']
    for day, second, tick, message in data:
        stamp = '' if name == C else f'May {day} 12:00:{second:02} {host} kernel: '
        mono = '' if name.startswith('journal') or tick is None else f'[{tick}] '
        result.append(stamp + mono + 'NVRM: ' + message)
    return result


def verify(lines, previous=(), host='demo'):
    blob = '\n'.join(lines).encode()
    report = convert(Parser('demo.log').parse(io.BytesIO(blob)))
    report['server']['host'] = host
    proof = SourceEvidence(report)
    for i, row in enumerate(blob.splitlines(), 1):
        proof.feed(i, row)
    return _extend(previous, [proof], report)


def day(day, sec, tick, *messages):
    return [(day, sec, f'{tick}.{i:06d}', m) for i, m in enumerate(messages)]


class TestSourceMirrors(unittest.TestCase):
    def test_ordered_clocks_and_third_source_keep_recurrence(self):
        load = day(10, 1, 1, LOAD)
        rows = day(10, 3, 3, UUID, SN, DROP, DOWN, DUMP)
        # Two output queues have interleaved within one second.
        data = stream(A, rows[3:]+rows[:3]) + stream(B, load+rows) + stream(C, load+rows)
        links = verify(data)
        self.assertEqual([(l['line'], l['otherLine']) for l in links], [(6, 11), (6, 18), (2, 12), (2, 19)])
        anchor = dict(line=11, otherLine=6, section=B, otherSection=A, matchingLines=3)
        self.assertEqual([(l['line'], l['otherLine']) for l in verify(data, [anchor])], [(11, 6), (11, 18), (2, 12), (2, 19)])
        for bad in [rows[1:], rows[2:], rows+rows, rows[:2]+[rows[2]]+rows[2:]]:
            self.assertFalse(verify(stream(A, bad)+stream(B, load+rows)+stream(C, load+rows)))
        changed = data.copy()
        changed[-3] = changed[-3].replace('.000002', '.000003')
        self.assertFalse(verify(changed))
        changed = data.copy()
        changed[3] = changed[3].replace('2222', 'eeee')
        self.assertFalse(verify(changed))

    def test_ambiguous_drop_notices_do_not_hide_recurrence(self):
        load = day(10, 1, 1, LOAD)
        for notices in [(DOWN, DOWN), (DOWN.replace('41:', '42:'),), ()]:
            rows = day(10, 3, 3, UUID, SN, DROP, *notices, DUMP)
            links = verify(stream(A, rows)+stream(B, load+rows)+stream(C, load+rows))
            self.assertEqual([m['method'] for m in links], ['sources', 'sources'])

    def test_current_watchdog_vetoes_conflicting_kernel_time(self):
        load = day(10, 1, 1, LOAD)
        rows = day(10, 2, 2, WATCH, UUID, SN, TASK)
        c = stream(C, load+rows)
        c[-1] = c[-1].replace('.000003', '.000004')
        self.assertFalse(verify(stream(A, rows)+stream(B, load+rows)+c))

    def test_empty_serial_does_not_substitute_for_missing_uuid(self):
        load = day(10, 1, 1, LOAD)
        rows = day(10, 3, 3, UUID, 'GPU Board Serial Number:', DROP, DOWN, DUMP)
        self.assertFalse(verify(stream(A, rows[1:])+stream(B, load+rows)+stream(C, load+rows)))

    def test_clipped_log_and_unreadable_serial(self):
        load = day(10, 1, 1, LOAD, UUID)
        rows = day(11, 3, 86403, DROP, DOWN, DUMP)
        extra = (11, 3, '86403.000001', 'GPU 0000:41:00.0: GPU serial number is '+r'\xff'*10+'.')
        a = stream(A, rows)
        b = stream(B, load+rows)
        c = stream(C, load+rows[:2]+[extra]+rows[2:])
        self.assertEqual(len(verify(a+b+c)), 4)
        self.assertFalse(verify(a+b+[s.replace(r'\xff', '9') for s in c]))

    def test_dated_elapsed_time_accepts_drift_but_not_a_clock_step(self):
        data = day(10, 1, 1, LOAD) + day(11, 2, 86402, WATCH, UUID, SN, TASK)
        data += day(24, 21, 1209604, WATCH, TASK.replace('123', '234'))
        j, d = stream(B, data), stream(C, data)
        self.assertEqual([l['method'] for l in verify(j+d)], ['elapsed', 'elapsed'])
        for bad in [d[:-1], d+d, [x.replace('1209604.', '1209904.') for x in d],
                    [x.replace('3333', 'eeee') for x in d], d[:3]+['-- Reboot --']+d[3:],
                    d[:4]+['GPU reset executed: GPU-1']+d[4:]]:
            self.assertFalse(verify(j+bad))
        self.assertFalse(verify(j+stream(C, data+[data[-1]])))
        # A missing task on one side must not shift the sequence.
        self.assertFalse(verify(j+d[:5]+d[6:]))

    def test_watchdog_requires_local_identity_and_order(self):
        rows = day(10, 2, 2, WATCH, UUID, SN, TASK)
        a, b = stream(A, rows), stream('journalctl -b -1', rows)
        self.assertEqual(verify(a+b)[0]['method'], 'watchdog')
        for bad in [b+b, stream(B, rows, 'other'), stream(B, rows[1:]),
                    [line.replace('1111111111111', '2222222222222') for line in b]]:
            self.assertFalse(verify(a+bad))

    def test_multiday_register_bursts_require_separate_device_clocks(self):
        fields = [f'Xid (PCI:0000:41:00): 13, register {i}' for i in range(10)]
        other = UUID.replace('41:', '42:').replace('2222', 'aaaa')
        data = day(10, 1, 1, LOAD) + day(11, 2, 86402, UUID, *fields)
        data += day(24, 21, 1209604, other, RECOVER.replace('41:', '42:'))
        a, b = stream(B, data), stream(C, data)
        self.assertEqual(len(verify(a+b)), 11)
        self.assertFalse(verify(a+b[:-1]))
        b[5], b[6] = b[6], b[5]
        self.assertFalse(verify(a+b))

    def test_partial_multicard_journal_needs_independent_witnesses(self):
        msgs = ['RmLogGpuCrash: start', RECOVER, RECOVER.replace('41:', '42:'),
                'rpcSendMessage failed', *[f'step {i}' for i in range(5)]]
        a = stream(A, day(10, 2, 10, *msgs))
        b = stream('journalctl -b -2', day(10, 2, 10, *msgs[:2], RECOVER.replace('41:', '43:'),
                                          *msgs[2:]), 'demo.example')
        self.assertEqual(len(verify(a+b, host='demo.example')), 2)
        self.assertFalse(verify(a+b, host='unknown'))
        self.assertFalse(verify(a[:-4]+b, host='demo.example'))
        b[-2], b[-1] = b[-1], b[-2]
        self.assertFalse(verify(a+b, host='demo.example'))


if __name__ == '__main__':
    unittest.main()
