import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from boot_mirrors import BootEvidence
from parser import Parser, convert


START = 'nvidia-nvlink: Nvlink Core is being initialized, major device number 501'
LOAD = 'NVRM: loading NVIDIA Kernel Module 550.01'
XID = 'NVRM: Xid (PCI:0000:41:00): 140, uncorrectable ECC error'
INIT = 'NVRM: GPU 0000:41:00.0: RmInitAdapter failed! (0x22:0x11:123)'
MINOR = 'NVRM: GPU 0000:41:00.0: rm_init_adapter failed, device minor number 2'
UUID = 'NVRM: GPU at PCI:0000:41:00: GPU-11111111-2222-3333-4444-555555555555'
BURST = [START, LOAD, UUID, XID, XID, INIT, MINOR, *([XID, INIT, MINOR] * 9)]
WALL = '/var/log/kern.log'
JOURNAL = 'journalctl -b -0'


def rows(source, messages=BURST, host='demo', prefix=7, shifts=None):
    result = [source + ':']
    for i, m in enumerate(messages):
        second = max(prefix, i) if source == WALL else i
        if source.startswith('journalctl') and i < prefix:
            second -= 3600
        second += (shifts or {}).get(i, 0) + 11*3600
        wall = f'May 15 {second//3600:02d}:{second//60%60:02d}:{second%60:02d} {host} kernel: '
        tick = f'[{i+9}.100001] '
        result.append((wall if source == WALL or source.startswith('journalctl') else '')
                      + ('' if source.startswith('journalctl') else tick) + m)
    return result


def find(lines, modify=None):
    raw = '\n'.join(lines).encode()
    report = convert(Parser('demo.log').parse(io.BytesIO(raw)))
    if modify:
        modify(report)
    proof = BootEvidence(report)
    for i, line in enumerate(raw.splitlines(), 1):
        proof.feed(i, line)
    return proof.matches()


class BootMirrorTests(unittest.TestCase):
    def test_recovers_batched_prefix_and_keeps_each_retry(self):
        links = find(rows(WALL) + rows(JOURNAL))
        self.assertEqual(len(links), 21)
        self.assertEqual(len({m['line'] for m in links}), 21)
        self.assertEqual({m['method'] for m in links}, {'boot'})
        self.assertEqual(links[0]['line'], 5)

    def test_ambiguous_or_inconsistent_run_is_not_a_mirror(self):
        for copy in [rows(JOURNAL, host='other'), rows('journalctl -b -1'),
                     rows(JOURNAL, shifts={12: 1}), rows(JOURNAL, shifts={4: 1}),
                     rows(JOURNAL, BURST[:-1]), rows(JOURNAL, BURST+BURST[-3:]),
                     rows(JOURNAL, [s.replace('55555', '66666') for s in BURST]),
                     rows(WALL) + rows(JOURNAL), rows(JOURNAL)*2]:
            with self.subTest(size=len(copy)):
                self.assertFalse(find(rows(WALL) + copy))
        lines = rows(WALL) + rows(JOURNAL)
        self.assertFalse(find(lines, lambda r: r['events'][0].update(raw='modified')))
        self.assertFalse(find(lines, lambda r: r['events'][0].update(boot='other')))
        self.assertFalse(find(lines, lambda r: r['events'][0].update(occurrenceCount=2)))
        self.assertFalse(find(lines, lambda r: r.update(complete=False)))

    def test_kernel_ticks_do_not_slide_or_swallow_new_occurrences(self):
        data = rows('dmesg', BURST + BURST[-3:])
        links = find(rows(WALL) + data + rows('/var/log/dmesg', BURST[:-3]))
        self.assertEqual(len(links), 21 + 19)
        self.assertEqual({m['method'] for m in links}, {'ticks'})
        data[-5] = data[-5].replace('100001', '100002')
        self.assertFalse(find(rows(WALL) + data))
        self.assertFalse(find(rows(WALL) + rows('dmesg', BURST[3:])))
        self.assertFalse(find(rows(WALL) + rows('dmesg')*2))
        for marker in ['-- Reboot --', 'GPU reset executed: GPU-11111111-2222-3333-4444-555555555555, success: true']:
            copy = rows('dmesg')
            copy.insert(-5, marker)
            self.assertFalse(find(rows(WALL) + copy))

    def test_init_clock_needs_full_live_buffer_and_exact_ending(self):
        messages = [START, LOAD, *([INIT, MINOR, INIT.replace('41:', '42:'),
                                    MINOR.replace('41:', '42:')]*60)]
        def stream(name):
            data = rows(name, messages, prefix=0)
            for n in range(2, len(messages), 2):
                # An init pair occurs in one displayed second.
                data[n+2] = data[n+1].replace(messages[n], messages[n+1]).replace('100001', '100002')
            return data
        source, journal, live = map(stream, (WALL, JOURNAL, 'dmesg'))
        for n in [11, 12]:
            journal[n] = journal[n].replace('11:00:10', '11:00:11')
        self.assertFalse(find(source + journal))
        self.assertEqual(len(find(source + journal + live)), 240)
        tail = journal.copy()
        tail[-1] = tail[-1].replace('11:04:00', '11:04:01')
        self.assertEqual({m['method'] for m in find(source + tail + live)}, {'ticks'})
        journal[-1] += ' altered'
        self.assertEqual({m['method'] for m in find(source + journal + live)}, {'ticks'})


if __name__ == '__main__':
    unittest.main()
