"""Match isolated bus drops using the local device identity and driver context."""
from collections import defaultdict
from datetime import datetime
import re

from gpu_summary_core import BDF, GPU_AT_RE, XID_RE, bdf
from identity_history import valid_id

_LOGS = {'/var/log/kern.log', '/var/log/messages', '/var/log/syslog'}
_KERNEL = {'dmesg', '/var/log/dmesg'}
_JOURNAL = re.compile(r'journalctl -b -?0|journalctl -b -[1-9]\d?')
_MESSAGE = re.compile(
    r'(?:(?P<wall>(?:[A-Z][a-z]{2}|\d{1,2}月)\s+\d{1,2} \d\d:\d\d:\d\d|\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\S*) '
    r'(?P<host>\S+) kernel:\s+)?(?:\[\s*(?P<tick>\d{1,12}\.\d{6,9})\]\s+(?:kernel:\s+)?)?'
    r'(?P<body>NVRM: .+)')
_DROP = re.compile(r'NVRM: GPU (' + BDF + r'): GPU has fallen off the bus\.')
_MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()


def _calendar(wall):
    if not wall:
        return None
    if ' ' not in wall:
        datetime.fromisoformat(wall)
        return wall
    month, day, clock = wall.split()
    number = int(month[:-1]) if month.endswith('月') else _MONTHS.index(month) + 1
    # Validate the month/day without assuming the collection year.
    datetime(2000, number, int(day), *map(int, clock.split(':')))
    return number, int(day), clock


class DropEvidence:
    """Look for one-to-one copies. A repeated UUID or Xid alone never identifies a drop."""

    def __init__(self, report):
        self.targets = {}
        self.rows = {}
        self.section = ''
        self.loads = defaultdict(list)
        for row in report.get('lifecycleEvents', []):
            if row.get('kind') == 'driver_load':
                self.loads[row['section']].append(row['line'])
        for e in report['events']:
            if (e['kind'] != 'xid' or e.get('code') != '79' or e.get('truncated')
                    or e.get('structured') or e.get('occurrenceCount', 1) != 1
                    or type(e.get('gpu')) is not int or not e.get('address')):
                continue
            self.targets[e['line']] = e
            if len(self.targets) > 512:
                self.targets.clear()
                break
        self.wanted = {i for n in self.targets for i in range(n - 2, n + 4)}

    def feed(self, n, raw):
        if not self.targets:
            return
        text = raw.strip()
        if text.startswith((b'*** ', b'___', b'-- Boot ', b'-- Reboot', b'journalctl', b'/var/log/', b'dmesg')):
            self.section = text[:128].decode('ascii', 'replace').removeprefix('*** ').rstrip(':')
        if n not in self.wanted or len(text) > 1600:
            return
        try:
            value = text.decode('utf8')
        except UnicodeDecodeError:
            return
        if n in self.targets and value != self.targets[n]['raw']:
            return
        m = _MESSAGE.fullmatch(value)
        if not m:
            return
        if not m['wall'] and not m['tick'] and value.startswith('NVRM: nvidia-bug-report.sh '):
            previous = self.rows.get(n - 1)
            if previous and previous[0] == self.section and previous[-1].startswith('NVRM: A GPU crash dump'):
                self.rows[n] = (*previous[:4], value)
            return
        try:
            clock = _calendar(m['wall'])
        except ValueError:
            return
        self.rows[n] = (self.section, m['host'], clock, m['tick'], m['body'])

    def _context(self, n):
        e = self.targets[n]
        section = e['section']
        if section not in _LOGS | _KERNEL and not _JOURNAL.fullmatch(section):
            return
        if n not in self.rows or n - 1 not in self.rows:
            return
        board = self.rows[n - 1][-1].startswith('NVRM: GPU Board Serial Number:')
        start = n - (2 if board else 1)
        rows = [self.rows.get(i) for i in range(start, start + 5)]
        if not all(rows) or len({r[:3] for r in rows}) != 1 or rows[0][0] != section:
            return
        _, host, wall, _, _ = rows[0]
        ticks = tuple(r[3] for r in rows)
        if (section in _KERNEL) != (host is None):
            return
        if any(ticks):
            if not all(ticks) or len(set(ticks)) < 3:
                return
            times = list(map(float, ticks))
            if times != sorted(times) or times[-1] - times[0] >= 1:
                return
        elif not wall:
            return
        uid = GPU_AT_RE.fullmatch(rows[0][-1])
        drop = _DROP.fullmatch(self.rows[n + 1][-1])
        xid = XID_RE.match(self.rows[n][-1])
        if (not uid or not valid_id(uid[2]) or uid[2].lower().startswith('gpu-00000000-')
                or not drop or not xid or xid[2] != '79'
                or any(bdf(m[1]) != e['address'] for m in (uid, drop, xid))):
            return
        if board:
            if not rows[-1][-1].startswith('NVRM: GPU ' + e['address'] + ': GPU '):
                return
        elif not rows[-2][-1].startswith('NVRM: A GPU crash dump') or 'nvidia-bug-report.sh' not in rows[-1][-1]:
            return
        epoch = sum(i > n for i in self.loads[section])
        key = (e.get('boot'), e['gpu'], e['address'], tuple(r[-1] for r in rows))
        return key, (n, section, epoch, host, wall, ticks)

    def matches(self):
        groups = defaultdict(list)
        for n in self.targets:
            item = self._context(n)
            if item:
                groups[item[0]].append(item[1])
        result = []
        for group in groups.values():
            candidates = defaultdict(list)
            for n, section, epoch, host, wall, ticks in group:
                if section not in _LOGS:
                    continue
                for j, source, later, other_host, other_wall, other_ticks in group:
                    if source in _LOGS or later:
                        continue
                    if source in _KERNEL:
                        if epoch or ticks != other_ticks:
                            continue
                    else:
                        if (host != other_host or wall != other_wall or epoch != abs(int(source.split()[-1]))
                                or (ticks[0] and other_ticks[0] and ticks != other_ticks)):
                            continue
                    candidates[n, source].append(j)
                    candidates[j, 'origin'].append(n)
            for (n, source), hits in candidates.items():
                if source == 'origin' or len(hits) != 1 or len(candidates[hits[0], 'origin']) != 1:
                    continue
                result.append(dict(line=n, section=self.targets[n]['section'], otherLine=hits[0],
                                   otherSection=source, matchingLines=5, sequence=True, method='context'))
        return result
