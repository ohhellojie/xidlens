import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from parser import Parser, convert
from xid_mirrors import find_mirrors


MESSAGES = [
    'Xid (PCI:0000:41:00): 120, pid=887, GSP exception',
    'Reported by test @ ts:12345678',
    'register dump',
    'GPU response sequence 123456',
    'Xid (PCI:0000:41:00): 154, GPU recovery action changed',
]


def fixture(second=MESSAGES, section='journalctl -b -0:', first=MESSAGES):
    rows = ['  /var/log/dmesg:']
    rows += [f'[120.0000{i}] kernel: NVRM: {m}' for i, m in enumerate(first)]
    rows += ['  ' + section]
    rows += ['May 15 11:00:00 demo kernel: NVRM: ' + m for m in second]
    return '\n'.join(rows).encode()


class MirrorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'sample.log'

    def report(self, raw):
        self.path.write_bytes(raw)
        report = convert(Parser('sample.log').parse(io.BytesIO(raw)))
        report['input'] = {'name': self.path.name}
        self.assertEqual(report['contentSha256'], hashlib.sha256(raw).hexdigest())
        return report

    def test_short_hostname_requires_matching_current_journal_and_card_evidence(self):
        def section(host):
            return [f'May 15 11:00:0{i} {host} kernel: NVRM: Xid (PCI:0000:4{i%2}:00): {code}, tag={i}'
                    for i, code in enumerate([79,154,145,45,45,45,79,154])]
        ids = [f'NVRM: GPU at PCI:0000:4{i}:00: GPU-11111111-2222-3333-4444-55555555555{i}' for i in [0,1]]
        def mirrors(host='node.lab', prefix=(), evidence=ids, short='node'):
            raw = ['*** /var/log/messages:', *prefix, *section(short),
                   '*** journalctl -b -0:', *evidence, *section('node.lab')]
            report = self.report('\n'.join(raw).encode())
            report['server']['host'] = host
            return find_mirrors(report, self.path)
        self.assertEqual(len(mirrors()), 8)
        self.assertEqual(mirrors(host='node.other'), [])
        self.assertEqual(mirrors(short='node2'), [])
        self.assertEqual(mirrors(evidence=ids[1:]), [])
        self.assertEqual(mirrors(prefix=[ids[0][:-1]+'9']), [])

    def test_two_distinct_codes_and_four_source_lines(self):
        report = self.report(fixture())
        for e in report['events']:
            e['section'] = 'stale section from old report'
        mirrors = find_mirrors(report, self.path)
        self.assertEqual([(m['line'], m['otherLine'], m['matchingLines']) for m in mirrors],
                         [(8, 2, 5), (12, 6, 5)])
        self.assertEqual(len(report['events']), 4)
        self.assertEqual(report['gpus'][0]['errors'], 4)
        self.assertEqual(mirrors[0]['section'], 'journalctl -b -0')

    def test_uncertain_or_repeated_messages_are_not_merged(self):
        no_id = [MESSAGES[0], 'one', 'two', 'three', MESSAGES[-1]]
        for raw in (fixture(section='journalctl -b -1:'), fixture(section='/var/log/dmesg:'),
                    fixture(first=no_id, second=no_id), fixture(second=MESSAGES * 2),
                    fixture(second=[m.replace('41:00', '42:00') for m in MESSAGES]),
                    fixture(second=[m.replace('123456', '654321') for m in MESSAGES]),
                    fixture().replace(b'demo kernel: NVRM:', b'demo kernel: [980.00001] NVRM:'),
                    fixture().replace(b'May 15 11:00:00 demo kernel: NVRM: Xid', b'May 15 11:09:13 demo kernel: NVRM: Xid')):
            with self.subTest(raw=raw):
                self.assertEqual(find_mirrors(self.report(raw), self.path), [])

    def test_boot_truncation_incomplete_or_changed_source(self):
        for key, value in [('boot', 'different boot'), ('truncated', True), ('gpu', 99)]:
            report = self.report(fixture())
            for event in report['events'][:2]:
                event[key] = value
            self.assertEqual(find_mirrors(report, self.path), [])
        report = self.report(fixture())
        self.assertFalse(find_mirrors(dict(report, complete=False), self.path))
        self.assertFalse(find_mirrors(report, None))
        self.path.write_bytes(fixture() + b'\nchanged')
        self.assertFalse(find_mirrors(report, self.path))

    def test_only_the_selected_archive_member_is_used(self):
        report = self.report(fixture())
        path = self.path.with_suffix('.zip')
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('other.log', 'unrelated')
            archive.writestr('test.log', fixture())
        report.update(input={'name': path.name}, sourceMember={'index': 1, 'name': 'test.log'})
        self.assertEqual(len(find_mirrors(report, path)), 2)
        report['sourceMember']['index'] = 0
        self.assertFalse(find_mirrors(report, path))

    def test_multi_source_order_time_and_identity(self):
        msg = [f'NVRM: Xid (PCI:0000:41:00): {79 if n == 0 else 45}, pid={100 + n}' for n in range(8)]
        rows = ['/var/log/kern.log:'] + [f'May 15 11:00:00 demo kernel: {m}' for m in msg]
        rows += ['journalctl -b -0:'] + [f'5月 15 11:00:00 demo kernel: {m}' for m in msg]
        rows += ['dmesg:'] + [f'[123.00{i}] {m}' for i, m in enumerate(msg)]
        def mirrors(lines):
            return find_mirrors(self.report('\n'.join(lines).encode()), self.path)
        matches = mirrors(rows)
        self.assertEqual(len(matches), 16)
        self.assertTrue(all(x['sequence'] for x in matches))
        self.assertEqual({m['otherLine'] for m in matches if m['line'] == 2}, {11, 20})
        for old, new in [('5月 15', '5月 16'), ('demo kernel:', 'other kernel:'), ('-0:', '-2:')]:
            changed = rows[:9] + [s.replace(old, new) for s in rows[9:18]]
            self.assertEqual(mirrors(changed), [])
        self.assertEqual(mirrors(rows[:9] + rows[9:10] + rows[10:18][::-1]), [])
        self.assertEqual(mirrors(rows[:9] + rows[18:-1] + [rows[-1].replace('123.', '125.')]), [])
        self.assertEqual(mirrors(rows[:9] + ['-- Reboot --'] + rows[9:18]), [])
        self.assertEqual(mirrors(rows[:9] + rows[9:14] +
                                 ['NVRM: loading NVIDIA Kernel Module 555.01'] + rows[14:18]), [])
        uid = 'NVRM: GPU at PCI:0000:41:00: GPU-11111111-2222-3333-4444-555555555555'
        named = rows[:1] + ['May 15 11:00:00 demo kernel: ' + uid] + rows[1:10]
        named += ['5月 15 11:00:00 other kernel: ' + uid] + [s.replace('demo', 'other') for s in rows[10:18]]
        self.assertEqual(len(mirrors(named)), 8)
        named[11] = named[11].replace('11111111', '11111112')
        self.assertEqual(mirrors(named), [])

    def test_fm_evidence_and_time_formats(self):
        line = 'NVSwitch port connected to GPU fid 0 index 3 pci bus id 00000000:41:00.0 experienced an NVLink fatal error'
        report = self.report(('\n'.join([
            '4月 10 10:39:35 host kernel: NVRM: Xid (PCI:0000:41:00): 74, fatal error',
            '192.0.2.1: kern: warning: [2026-04-22T21:25:20.505406921Z]: NVRM: Xid (PCI:0000:41:00): 45, Ch 002',
            '[Apr 10 2026 10:39:35] [ERROR] [tid 7] ' + line,
            'Apr 10 10:39:35 host nv-fabricmanager: ' + line,
            '[Apr 10 2026 10:39:35] [ERROR] ' + line.replace('00000000:41:00.0', ''),
            '[Apr 10 2026 10:39:35] [ERROR] ' + line.replace('fatal', 'non-fatal'),
        ])).encode())
        self.assertEqual([x['time'] for x in report['events']], ['4月 10 10:39:35', '2026-04-22T21:25:20.505406921Z'])
        self.assertEqual(report['events'][1]['timeInfo']['host'], '192.0.2.1')
        self.assertEqual([x['line'] for x in report['fabricPorts']], [3, 4])
        self.assertEqual(report['fabricPorts'][0]['address'], '0000:41:00.0')
        self.assertEqual(report['fabricPorts'][1]['host'], 'host')

    def test_remote_link_info_requires_a_scoped_uuid(self):
        uid = 'GPU-12345678-1234-1234-1234-123456789000'
        header = f'GPU 3: NVIDIA Example (UUID: {uid})'
        route = '    Link 0: Remote Device 00000000:06:00.0: Link 57'
        lines = [header, route, '/usr/bin/nvidia-smi nvlink --remotelinkinfo', '', header, route,
                 'GPU 4: invalid', route, header, 'Link 2: <inactive>', 'Link 5: Remote Device unknown',
                 'nvidia-smi nvlink --status', header, route]
        r = self.report('\n'.join(lines).encode())
        self.assertEqual(r['nvlinkPorts'], [dict(uuid=uid, link=0, remote='0000:06:00.0',
                                                remoteLink=57, headerLine=5, line=6)])
        self.assertEqual(r['gpus'], [])

    def test_lspci_nested_domain_bus_does_not_move_following_siblings(self):
        rows = ['lspci -t', '-[0000:00]-+-00.0', '           +-01.0-[01-04]--+-[0000:04]---00.0',
                '           |               +-[0000:03]---00.0', '           +-1b.0-[05]----00.0']
        r = self.report('\n'.join(rows).encode())
        self.assertEqual(r['nodes']['0000:00:01.0']['fields']['subordinate'][0]['value'], '04')
        self.assertIn('0000:00:1b.0', r['nodes'])
        self.assertNotIn('0000:03:1b.0', r['nodes'])

    def test_switch_fatal_port_is_not_a_gpu(self):
        msg = 'detected NVSwitch fatal error 24007 on NodeId 0 on NVSwitch pci bus id 00000000:05:00.0 physical id 0 port 58'
        rows = ['[Apr 10 2026 10:39:35] [ERROR] [tid 7] ' + msg,
                'Apr 10 10:39:35 host nv-fabricmanager: ' + msg.replace('NodeId', 'fid'),
                '[Apr 10 2026 10:39:35] [ERROR] ' + msg.replace('port 58', 'port -1'),
                '[Apr 10 2026 10:39:35] [ERROR] ' + msg.replace('fatal', 'non-fatal')]
        report = self.report(('\n'.join(rows)).encode())
        self.assertNotIn('fabricPorts', report)
        self.assertEqual(report['gpus'], [])
        self.assertEqual([(x['line'], x['code'], x['address'], x['link']) for x in report['fabricSwitches']],
                         [(1, '24007', '0000:05:00.0', 58), (2, '24007', '0000:05:00.0', 58)])

    def test_precise_clocks_including_utc_and_dmesg_iso(self):
        messages = [f'NVRM: Xid (PCI:0000:41:00): {79 if n == 0 else 45}, pid={100+n}' for n in range(8)]
        rows = ['/var/log/kern.log:'] + [f'2026-02-02T16:00:00.80{i}+08:00 demo kernel: {m}' for i, m in enumerate(messages)]
        rows += ['journalctl --boot 0 --dmesg --utc --output short-iso-precise:']
        rows += [f'2026-02-02T08:00:00.80{i}+00:00 demo kernel: {m}' for i, m in enumerate(messages)]
        rows += ['dmesg --time-format iso:'] + [f'2026-02-02T16:00:00,40{i}+08:00 {m}' for i, m in enumerate(messages)]
        report = self.report('\n'.join(rows).encode())
        self.assertEqual(report['events'][-1]['time'], '2026-02-02T16:00:00.407+08:00')
        self.assertEqual(len(find_mirrors(report, self.path)), 16)
        rows[-1] = rows[-1].replace(',407', ',907')
        report = self.report('\n'.join(rows).encode())
        self.assertEqual(len(find_mirrors(report, self.path)), 8)

    def test_short_calendar_recovery_requires_physical_identity(self):
        uid = 'NVRM: GPU at PCI:0000:41:00: GPU-11111111-2222-3333-4444-555555555555'
        messages = ['NVRM: Xid (PCI:0000:41:00): 79, GPU has fallen off the bus.',
                    'NVRM: Xid (PCI:0000:41:00): 154, GPU recovery action changed']
        for rows, expected in [(messages, 0), ([uid, *messages], 2)]:
            lines = ['/var/log/kern.log:'] + ['2026-01-06T12:52:25.213+08:00 demo kernel: ' + m for m in rows]
            lines += ['journalctl -b -0:'] + ['Jan 06 12:52:25 demo kernel: ' + m for m in rows]
            report = self.report('\n'.join(lines).encode())
            self.assertEqual(len(find_mirrors(report, self.path)), expected)

    def test_repeated_rpc_cross_clock_preserves_genuine_recurrences(self):
        uid = 'GPU at PCI:0000:41:00: GPU-11111111-2222-3333-4444-555555555555'
        messages = [uid] + ['Xid (PCI:0000:41:00): 119, timeout'] * 4
        times = [0, 1, 3, 5, 8]
        def mirrors(ticks, second=messages, boot='-0'):
            rows = ['/var/log/kern.log:']
            rows += [f'May 15 11:00:0{i} demo kernel: [22{i}.000111] NVRM: {m}'
                     for i, m in zip(times, messages)]
            rows += ['journalctl -b ' + boot + ':']
            rows += [f'May 15 11:00:0{i} demo kernel: NVRM: {m}' for i, m in zip(times, second)]
            rows += ['dmesg:'] + [f'[22{i}.000111] NVRM: {m}' for i, m in zip(ticks, messages)]
            return find_mirrors(self.report('\n'.join(rows).encode()), self.path)
        matches = mirrors(times)
        self.assertEqual(len(matches), 8)
        self.assertEqual(len({m['line'] for m in matches}), 4)
        self.assertEqual(len({m['otherLine'] for m in matches}), 8)
        self.assertEqual(len(mirrors(times[:-1] + [9])), 4)
        self.assertEqual(len(mirrors(times, [uid[:-1] + '6', *messages[1:]])), 4)
        self.assertEqual(len(mirrors(times, boot='-1')), 4)

    def test_short_drop_requires_boot_context_and_uuid(self):
        uid = 'GPU at PCI:0000:41:00: GPU-11111111-2222-3333-4444-555555555555'
        messages = [uid, 'Xid (PCI:0000:41:00): 79, dropped',
                    *[f'kernel detail {i}' for i in range(6)], MESSAGES[-1]]
        def mirrors(first, second, boot='-0', boundary=True):
            start = ['NVRM: loading NVIDIA Kernel Module 555.01'] if boundary else []
            rows = ['journalctl -b ' + boot + ':', *start]
            rows += [f'May 15 11:00:00 demo kernel: NVRM: {m}' for m in first]
            rows += ['dmesg:', *start]
            rows += [f'[124.000{i}] NVRM: {m}' for i, m in enumerate(second)]
            return find_mirrors(self.report('\n'.join(rows).encode()), self.path)
        self.assertEqual(len(mirrors(messages, messages)), 2)
        self.assertFalse(mirrors(messages, messages, boot='-1'))
        self.assertFalse(mirrors(messages, messages, boundary=False))
        self.assertFalse(mirrors(messages[1:], messages[1:]))
        self.assertFalse(mirrors(messages, [uid, messages[1], 'other', *messages[3:]]))
        self.assertFalse(mirrors(messages * 2, messages))

    def test_forwarded_startup_does_not_erase_a_later_recurrence(self):
        uid = 'NVRM: GPU at PCI:0000:41:00: GPU-11111111-2222-3333-4444-555555555555'
        load = 'NVRM: loading NVIDIA Kernel Module 555.01'
        text = 'NVRM: Xid (PCI:0000:41:00): 143, sample'
        def matches(seconds, boot='-0', device=uid):
            rows = ['/var/log/kern.log:', load, uid]
            rows += [f'May 15 11:00:{t:02d} demo kernel: [{t - 1}.001] {text}'
                     for t in [2, 10, 20, 30, 40, 50]]
            rows += ['journalctl -b ' + boot + ':', load, device]
            rows += [f'May 15 11:00:{t:02d} demo kernel: {text}' for t in seconds]
            return find_mirrors(self.report('\n'.join(rows).encode()), self.path)
        times = [1, 10, 20, 30, 40]
        self.assertEqual([m['line'] for m in matches(times)], [5, 6, 7, 8])
        self.assertFalse(matches(times, '-1'))
        self.assertFalse(matches(times, device=uid[:-1] + '6'))
        self.assertFalse(matches([1, 10, 20, 29, 40]))
        self.assertFalse(matches([1, 10, 10, 20, 30, 40]))

    def test_archived_log_tail_needs_unique_clock_interval_and_uuid(self):
        uid = 'NVRM: GPU at PCI:0000:41:00: GPU-11111111-2222-3333-4444-555555555555'
        load = 'NVRM: loading NVIDIA Kernel Module 555.01'
        def mirrors(identity=uid, times=range(2, 10), extra=(), host='demo'):
            rows = ['/var/log/kern.log:', uid]
            for n in range(2, 10):
                rows.append(f'May 15 11:00:0{n} demo kernel: [10{n}.123] NVRM: Xid (PCI:0000:41:00): 119, fn={n}')
            rows.extend([load, load, 'journalctl -b -1:', load, identity])
            burst = [f'May 15 11:00:0{t} {host} kernel: NVRM: Xid (PCI:0000:41:00): 119, fn={n}'
                     for n, t in enumerate([1, *times], 1)]
            rows.extend(burst)
            if extra:
                rows.extend([*extra, load, identity, *burst])
            return find_mirrors(self.report('\n'.join(rows).encode()), self.path)
        self.assertEqual(len(mirrors()), 8)
        self.assertFalse(mirrors(identity=uid[:-1] + '6'))
        self.assertFalse(mirrors(times=[2, 3, 4, 4, 6, 7, 8, 9]))
        self.assertFalse(mirrors(host='other'))
        self.assertFalse(mirrors(extra=['journalctl -b -3:']))

    def test_coarse_clock_jitter_requires_independent_identity(self):
        uid = 'NVRM: GPU at PCI:0000:41:00: GPU-11111111-2222-3333-4444-555555555555'
        def matches(start, identity):
            bodies = [f'NVRM: Xid (PCI:0000:41:00): {79 if i == 0 else 45}, pid={i}' for i in range(8)]
            rows = ['journalctl -b -0:', uid]
            rows += [f'May 15 11:00:0{i} demo kernel: {body}' for i, body in enumerate(bodies)]
            rows += ['dmesg:', identity]
            rows += [f'[{t:.4f}] {body}' for t, body in zip([start, 100.95, 102, 103, 104, 105, 106, 107], bodies)]
            return find_mirrors(self.report('\n'.join(rows).encode()), self.path)
        self.assertEqual(len(matches(98.95, uid)), 8)
        self.assertFalse(matches(98.8, uid))
        self.assertFalse(matches(98.95, uid[:-1] + '6'))
