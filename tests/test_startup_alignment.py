import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from boot_mirrors import BootEvidence
from parser import Parser, convert


LOG = '/var/log/kern.log'
JOURNAL = 'journalctl -b -0'
SAVED = '/var/log/dmesg'
START = 'nvidia-nvlink: Nvlink Core is being initialized, major device number 503'
LOAD = 'NVRM: loading NVIDIA Kernel Module 580.01'
IDENTITY = 'NVRM: GPU at PCI:0000:41:00: GPU-11111111-2222-3333-4444-555555555555'
SERIAL = 'NVRM: GPU Board Serial Number: 1111111111111'
INIT = 'NVRM: GPU 0000:41:00.0: RmInitAdapter failed! (0x22:0x11:123)'
MINOR = 'NVRM: GPU 0000:41:00.0: rm_init_adapter failed, device minor number 2'
XID = 'NVRM: Xid (PCI:0000:41:00): '


def check(lines, alter=None, anchors=True):
    data = '\n'.join(lines).encode()
    report = convert(Parser('demo.log').parse(io.BytesIO(data)))
    report['server']['host'] = 'demo.example'
    if alter:
        alter(report)
    proof = BootEvidence(report)
    for i, raw in enumerate(data.splitlines(), 1):
        proof.feed(i, raw)
    def later(section):
        return [e['line'] for e in report['events'] if e['kind'] == 'xid' and e['section'] == section][1:]
    links = [dict(line=a, otherLine=b) for a, b in zip(later(LOG), later(JOURNAL))] if anchors else []
    return [m for m in proof.matches(links) if m['method'] in ('clock', 'startup', 'archive')]


def wall(t, host='demo'):
    return f'May 15 09:{t//60:02d}:{t%60:02d} {host} kernel: '


def shifted(source):
    live = source == 'dmesg'
    rows = [source + ':']
    if live:
        rows.append('[    1.000000] systemd[1]: Hostname set to <demo>.')
    for t, m in ((2, START), (3, LOAD)):
        rows.append((f'[{t}.000001] ' if live else wall(60+t)) + m)
    if live:
        rows.append('[    4.000000] systemd-journald[11]: Time jumped backwards, rotating.')
    messages = [(15, IDENTITY), (15, SERIAL), (15, XID+'119, Timeout waiting for RPC')]
    for t in (18, 22, 40, 49, *range(52, 66)):
        messages.extend([(t, INIT), (t, MINOR)])
    for i, (t, message) in enumerate(messages):
        prefix = f'[{t+120}.{i:06d}] ' if live else wall(t+120, 'demo.example' if source == JOURNAL else 'demo')
        rows.append(prefix + message)
    return rows


def fsp(source, tail=False, repeated=False):
    rows = [source + ':']
    def emit(t, msg):
        stamp = wall(t) if source == JOURNAL else wall(max(15, t)) if source == LOG else ''
        if source != JOURNAL:
            stamp += f'[{t}.{len(rows):06d}] '
        rows.append(stamp + msg)
    emit(2, START)
    emit(3, LOAD)
    emit(7, IDENTITY)
    for i in range(1 if source == SAVED else 6+int(tail)):
        t = 7+i*10
        emit(t, XID+'143, FSP boot error')
        for j in range(17):
            emit(t, 'NVRM: kfspDumpDebugState_TEST: %d %d' % (int(i == 0 and not repeated), j))
        emit(t, INIT)
        emit(t, MINOR)
    return rows


class AlignmentTests(unittest.TestCase):
    def test_packed_retries_and_idle_driver_loads(self):
        links = check([LOG+':'] + [wall(0)+m for m in (START, LOAD)]*90 +
                      shifted(LOG)[1:] + shifted(JOURNAL) + shifted('dmesg'))
        self.assertEqual(len(links), 34)
        self.assertEqual(sum(m.get('occurrences', 1) for m in links), 38)
        self.assertEqual(sum(m.get('occurrences') == 3 for m in links), 2)

    def test_rejects_incomplete_or_conflicting_streams(self):
        a, b, c = shifted(LOG), shifted(JOURNAL), shifted('dmesg')
        for index, old, new in [(1, '<demo>', '<other>'), (4, 'backwards', 'forwards'),
                                (5, '555555', '666666'), (6, '111111', '222222'),
                                (-4, '123', '124'), (-1, 'number 2', 'number 3'),
                                (-2, '[185.', '[190.')]:
            copy = c.copy()
            copy[index] = copy[index].replace(old, new)
            self.assertNotEqual(copy, c)
            self.assertFalse(check(a+b+copy))
        for lines in [a+b, a+b+c[:-2], a+b+b+c, a+b+c+c, a+b+c+[c[-2], c[-1]],
                      a+b[:10]+['-- Reboot --']+b[10:]+c]:
            self.assertFalse(check(lines))
        self.assertFalse(check(a+b+c, lambda r: r['server'].update(host='demo.other')))
        last = lambda r: next(e for e in r['events'] if e.get('occurrenceCount'))
        self.assertFalse(check(a+b+c, lambda r: last(r).update(occurrenceCount=2)))
        self.assertFalse(check(a+b+c, lambda r: last(r).update(lastLine=last(r)['lastLine']+1)))

    def test_short_archive_and_late_recurrence(self):
        a, b, c, d = fsp(LOG), fsp(JOURNAL, tail=True), fsp('dmesg'), fsp(SAVED)
        links = check(a+b+c+d)
        self.assertEqual([m['method'] for m in links].count('archive'), 2)
        self.assertEqual([m['method'] for m in links].count('startup'), 12)
        self.assertLess(max(m['otherLine'] for m in links if m['method']=='startup'), len(a+b)-18)
        self.assertFalse(check(a+b+c+d, anchors=False))
        d[-2] = d[-2].replace('[7.', '[8.')
        self.assertFalse(any(m['method']=='archive' for m in check(a+b+c+d)))

    def test_no_signature_only_or_ordinal_only_pairing(self):
        a, b = fsp(LOG), fsp(JOURNAL, tail=True)
        self.assertFalse(check(fsp(LOG, repeated=True)+fsp(JOURNAL, tail=True, repeated=True)))
        self.assertFalse(check(a+a+b))
        self.assertFalse(check(a+[b[0].replace('-0', '-1')]+b[1:]))
        for i in [3, 9, 50, -1]:
            copy = b.copy()
            copy[i] += ' changed'
            if i == -1:
                # Unmatched journal tail is independent of the verified prefix.
                self.assertEqual(len(check(a+copy)), 12)
            else:
                self.assertFalse(check(a+copy))


if __name__ == '__main__':
    unittest.main()
