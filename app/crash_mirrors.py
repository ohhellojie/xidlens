"""Match complete GSP crash dumps within a verified report.

A GPU can raise the same fault at the same program counter repeatedly. Only
a unique, byte-identical diagnostic payload in two independent log sources
is evidence here. A report timestamp by itself is never a crash ID.
"""
from collections import defaultdict
import hashlib
import re

from gpu_summary_core import GPU_AT_RE, bdf

HEADER = re.compile(rb'(?:\*\*\* )?(/var/log/(?:kern\.log|messages|syslog)|journalctl -b -?\d{1,2}):?')
STAMP = re.compile(rb'([A-Z][a-z]{2} +\d{1,2} \d\d:\d\d:\d\d|\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:?\d\d)?)'
                   rb' (\S{1,128}) kernel: +(?:\[ *(\d{1,12}\.\d{1,9})\] +)?(NVRM:.*)')
END = re.compile(rb'NVRM: +-+\[ end crash report \]-+')
MARKER = re.compile(rb'Reported by .+ @ ts:\s*\d{6,}\b')
UUID = re.compile(r'GPU-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', re.I)


def _seconds(stamp):
    match = re.search(rb'[T ](\d\d):(\d\d):(\d\d)', stamp)
    h, m, s = map(int, match.groups())
    return stamp[:match.start()], 3600 * h + 60 * m + s


def _pair(a, b, count, method):
    return dict(line=a['line'], section=a['section'], otherLine=b['line'], otherSection=b['section'],
                matchingLines=count, method=method, sequence=True)


class CrashEvidence:
    def __init__(self, report):
        self.rows = {e['line']: e for e in report['events']
                     if e['kind'] == 'init' or (e['kind'] == 'xid' and e['code'] == '120')}
        self.loads = {e['line']: e for e in report.get('lifecycleEvents', [])}
        self.section = self.epoch = self.active = None
        self.identities = defaultdict(set)
        self.epochs = {}
        self.dumps = defaultdict(list)
        self.count = 0
        self.invalid = False

    def feed(self, n, raw):
        if self.invalid:
            return
        s = raw.strip()
        if s.startswith((b'*** ', b'___', b'-- Boot ', b'-- Reboot', b'journalctl', b'/var/log/', b'dmesg')):
            header = HEADER.fullmatch(s)
            self.section = header[1].decode() if header else None
            self.active = self.epoch = None
            return
        if not self.section:
            return
        if b'GPU at PCI:' in s and len(s) <= 4096:
            match = GPU_AT_RE.search(s.decode('ascii', 'replace'))
            if match and UUID.fullmatch(match[2]):
                self.identities[self.section, bdf(match[1])].add(match[2].lower())
                self.count += 1
                if self.count > 20000:
                    self.invalid = True
                    return
        e = self.rows.get(n) or self.loads.get(n)
        if not e and not self.active:
            return
        m = STAMP.fullmatch(s) if len(s) <= 4096 else None
        if e:
            self.active = None
            if (not m or self.section != e.get('section') or e.get('truncated')
                    or e.get('occurrenceCount', 1) != 1 or e.get('structured')
                    or e['raw'].encode() != s):
                self.epoch = None
                return
            stamp, host, tick, body = m.groups()
            if n in self.loads:
                self.epoch = n if e['kind'] == 'driver_load' and b'NVRM: loading' in body else None
                if self.epoch:
                    self.epochs[n] = [(e, stamp, host, tick, body)]
            elif e['kind'] == 'init':
                if self.epoch:
                    self.epochs[self.epoch].append((e, stamp, host, tick, body))
            elif (b'GSP task exception' in body and e.get('address')
                  and type(e.get('gpu')) is int and b'NVRM: Xid ' in body):
                self.active = (e, stamp, host, tick, [body])
            return
        event, stamp, host, tick, payload = self.active
        if (not m or m[1] != stamp or m[2] != host or len(payload) >= 128
                or m[4].startswith((b'NVRM: Xid ', b'NVRM: GPU ', b'NVRM: loading'))):
            self.active = None
            return
        payload.append(m[4])
        if END.fullmatch(m[4]):
            self.active = None
            if (len(payload) >= 15 and MARKER.search(payload[1])
                    and all(any(field in line for line in payload)
                            for field in (b'mepc:', b'mbadaddr:', b'RISC-V GPR State:', b'Stack Trace:'))):
                digest = hashlib.sha256(b'\n'.join(payload)).digest()
                self.dumps[digest].append((event, stamp, host, tick, self.epoch, len(payload)))

    def compatible(self, a, b):
        if (a.get('boot') != b.get('boot') or a.get('gpu') != b.get('gpu')
                or a.get('address') != b.get('address') or a['code'] != b['code']):
            return False
        ids = self.identities[a['section'], a['address']] | self.identities[b['section'], b['address']]
        return len(ids) <= 1

    def matches(self):
        if self.invalid:
            return []
        pairs = []
        anchors = defaultdict(list)
        for rows in self.dumps.values():
            if len(rows) != 2:
                continue
            (a, sa, ha, ta, ea, length), (b, sb, hb, tb, eb, _) = sorted(rows, key=lambda row: row[0]['section'])
            if (not a['section'].startswith('/var/log/') or not b['section'].startswith('journalctl')
                    or sa != sb or ha != hb or (ta and tb and ta != tb) or not self.compatible(a, b)):
                continue
            pairs.append(_pair(a, b, length, 'gsp'))
            if ea and eb:
                anchors[ea, eb].append((a['line'], b['line'], sa, ha))
        # An isolated crash never authorizes collapsing a run of retries.
        for (ea, eb), proof in anchors.items():
            if (len({p[2] for p in proof}) < 2 or len({p[3] for p in proof}) != 1
                    or sorted(proof) != sorted(proof, key=lambda p: p[1])
                    or any((ea == x or eb == y) and (ea, eb) != (x, y) for x, y in anchors)):
                continue
            pairs.extend(self._init_matches(self.epochs[ea], self.epochs[eb], proof[0][3]))
        return pairs

    def _init_matches(self, left, right, host):
        """Match two complete ordered initialisation streams, never a subset."""
        if len(left) != len(right) or len(left) < 9:
            return []
        aligned = set()
        prev_tick = -1
        prev_time = -1
        for (a, sa, ha, ta, ma), (b, sb, hb, tb, mb) in zip(left, right):
            if (ha != host or hb != host or ma != mb or not ta or (tb and ta != tb)
                    or not self.compatible(a, b) or float(ta) < prev_tick):
                return []
            date_a, t = _seconds(sa)
            date_b, other = _seconds(sb)
            if date_a != date_b or t < prev_time:
                return []
            prev_tick, prev_time = float(ta), t
            if sa == sb:
                aligned.add(sa)
            # At boot only, buffered messages can share the load time.
            elif (aligned or sa != left[0][1] or sb != right[0][1]
                  or not 0 < t - other < 60 or prev_tick >= 60):
                return []
        if len(aligned) < 8:
            return []
        return [_pair(a[0], b[0], len(left) - 1, 'init') for a, b in zip(left[1:], right[1:])]
