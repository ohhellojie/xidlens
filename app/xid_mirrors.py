"""Verify mirrored kernel messages without changing the saved report or raw log."""
from datetime import datetime
from bisect import bisect_right
from collections import defaultdict
from functools import lru_cache
import hashlib
import re
from typing import NamedTuple

from gpu_summary_core import AnalysisCancelled, GPU_AT_RE, bdf
from log_reader import copy_original, MAX_LINE


_HEADER = re.compile(rb'(?:\*\*\* )?(/var/log/(?:dmesg|kern\.log|messages|syslog)|dmesg|journalctl(?: -b -?0)?):?$')
_UTC = 'journalctl --boot 0 --dmesg --utc --output short-iso-precise'
_ISO = 'dmesg --time-format iso'
_EXTRA = re.compile((r'(?:\*\*\* )?(' + _UTC + '|' + _ISO + '):?$').encode())
_SEQUENCE_HEADER = re.compile(rb'(?:\*\*\* )?(journalctl -b -[1-9]\d?):?$')
_UPTIME = re.compile(rb'^\[\s*(\d{1,12}\.\d+)\]\s+(?:kernel:\s+)?(NVRM:.*)$')
_WALL = re.compile(rb'^([A-Z][a-z]{2}\s+\d{1,2} \d\d:\d\d:\d\d|\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)\S* (\S+) kernel:\s+(NVRM:.*)$')
_MARKER = re.compile(rb'(?:@\s*ts:\s*\d{6,}|\bsequence\s+\d{4,}\b)', re.I)
_RADIUS = 72


def _candidates(events):
    groups = defaultdict(list)
    for e in events:
        if (e['kind'] != 'xid' or not isinstance(e.get('address'), str) or not e['address']
                or type(e.get('gpu')) is not int or len(e['raw']) > 1600
                or e.get('truncated') or e.get('structured') or e.get('occurrenceCount', 1) != 1
                or e['line'] < 1 or 'NVRM: Xid ' not in e['raw']):
            continue
        body = e['raw'][e['raw'].index('NVRM: Xid '):]
        groups[(e['gpu'], e['address'], e['code'], body)].append(e)
    pairs = []
    for rows in groups.values():
        # One-to-many matches might be a real recurrence. Never guess which one.
        if len(rows) != 2 or rows[0].get('boot') != rows[1].get('boot'):
            continue
        first, second = sorted(rows, key=lambda e: e['line'])
        if first['line'] != second['line']:
            pairs.append((first['line'], second['line'], first['raw'], second['raw']))
    return tuple(pairs) if len(pairs) <= 256 else ()


# Compare whole, ordered Xid streams, including repeated channel notifications.
# A suffix can match a shorter retained log, but only at one unambiguous position.
_KERNEL = re.compile(r'^(?:(?!\[)(.{1,48}?) (\S+) kernel:\s+)?(?:\[\s*(\d{1,12}\.\d{1,9})\]\s+(?:kernel:\s+)?)?(NVRM: Xid .+)$')
_MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
_DATE = re.compile(r'(?:(\d{4})-(\d\d)-(\d\d)[T ]|([A-Z][a-z]{2}|\d{1,2}月)\s+(\d{1,2}) )'
                   r'(\d\d):(\d\d):(\d\d)(?:\.(\d{1,9}))?(Z|[+-]\d\d:?\d\d)?$')


class _Record(NamedTuple):
    line: int
    section: str
    identity: tuple
    host: str | None
    date: tuple | None
    wall: float | None
    tick: float | None
    precise: bool
    raw_hash: bytes


def _record(e, section):
    if (e.get('truncated') or e.get('structured') or not e.get('address')
            or type(e.get('gpu')) is not int or e.get('occurrenceCount', 1) != 1
            or len(e['raw']) > 1600 or e['line'] < 1):
        return None
    raw = e['raw']
    if section == _ISO:
        raw = raw.replace(',', '.', 1).replace(' NVRM:', ' dmesg kernel: NVRM:', 1)
    m = _KERNEL.fullmatch(raw)
    if not m or bool(m[1]) == (section in ('dmesg', '/var/log/dmesg')):
        return None
    date = wall = None
    precise = False
    if m[1]:
        t = _DATE.fullmatch(m[1])
        if not t:
            return None
        if t[1]:
            month = int(t[2])
        elif t[4].endswith('月'):
            month = int(t[4][:-1])
        elif t[4] in _MONTHS:
            month = _MONTHS.index(t[4]) + 1
        else:
            return None
        date = (month, int(t[3] or t[5]), t[1], t[10])
        wall = int(t[6])*3600 + int(t[7])*60 + int(t[8]) + float('0.' + (t[9] or '0'))
        precise = bool(t[9] and len(t[9]) >= 3)
    elif not m[3]:
        return None
    if date and (not 1 <= date[0] <= 12 or not 1 <= date[1] <= 31 or int(t[6]) > 23 or int(t[7]) > 59 or int(t[8]) > 59):
        return None
    tick = float(m[3]) if m[3] else None
    return _Record(e['line'], section, (e['gpu'], e['address'], e['code'], m[4]),
                   m[2], date, wall, tick, precise, hashlib.sha256(e['raw'].encode()).digest())


def _zoned(row):
    if not row.date or not row.date[3]:
        return None
    month, day, year, zone = row.date
    try:
        start = datetime.fromisoformat(f'{year}-{month:02}-{day:02}T00:00:00{zone}')
        return start.timestamp() + row.wall
    except (ValueError, OSError, OverflowError):
        return None


def _aligned(left, right):
    # Never use a single matching code, or a run of identical messages.
    if len({r.identity for r in right}) < 4:
        # Short streams need exact embedded boot ticks on both copies, or
        # a process-specific crash and its recovery in two wall-clock logs.
        same_ticks = all(a.tick is not None and b.tick is not None for a, b in zip(left, right))
        recovery = (right[-1].identity[2] == '154' and
                    re.search(r'\bpid=[1-9]\d*\b', right[0].identity[3]) and
                    all(a.host and a.host == b.host and (a.tick is not None or b.tick is not None)
                        for a, b in zip(left, right)))
        identified = (len(right) == 2 and right[-1].identity[2] == '154' and
                      right[0].identity[1] == right[1].identity[1] and
                      all(a.host and b.host for a, b in zip(left, right)))
        if len({r.identity[2] for r in right}) < 2 or not (same_ticks or recovery or identified):
            return False
    shifts, offsets = [], []
    for a, b in zip(left, right):
        if a.identity != b.identity:
            return False
        if a.host and b.host and (a.section in (_UTC, _ISO) or b.section in (_UTC, _ISO)):
            x, y = _zoned(a), _zoned(b)
            if x is None or y is None or abs(x - y) >= (1 if _ISO in (a.section, b.section) else 0.1):
                return False
            offsets.append(x - y)
        elif a.host and b.host:
            if a.date[:2] != b.date[:2] or int(a.wall) != int(b.wall):
                return False
            if a.date[2] and b.date[2] and a.date != b.date:
                return False
            if a.precise and b.precise and a.wall != b.wall:
                return False
        if a.tick is not None and b.tick is not None:
            if a.tick != b.tick:
                return False
        elif not (a.host and b.host):
            wall, kernel = (a, b) if a.host else (b, a)
            shifts.append(wall.wall - kernel.tick)
    # Coarse wall clocks quantize to whole seconds. For high-resolution
    # clocks tolerate up to 100 ms of log forwarding jitter, never clock jumps.
    if offsets and (len(offsets) < 8 or max(offsets) - min(offsets) >= 0.1):
        return False
    if shifts:
        if len({r.date for r in left}) != 1 or len({r.date for r in right}) != 1:
            return False
        if max(shifts) - min(shifts) >= (0.1 if left[0].precise or right[0].precise else 1):
            return False
        if len(right) < 8 or len({r.identity[2] for r in right}) < 2:
            return False
    return True


def _streams(report):
    rows = defaultdict(list)
    boundaries = defaultdict(list)
    for e in report.get('lifecycleEvents', ()):
        boundaries[e.get('section')].append(e['line'])
    for cuts in boundaries.values():
        cuts.sort()
    for e in report['events']:
        if e['kind'] != 'xid':
            continue
        section = e.get('section', '').rstrip(':')
        if section == '输入正文' and re.match(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d,\d+[+-]\d\d:\d\d NVRM:', e['raw']):
            section = _ISO  # confirmed against the original section header below
        if not any(pattern.fullmatch(section.encode()) for pattern in (_HEADER, _SEQUENCE_HEADER, _EXTRA)):
            continue
        part = bisect_right(boundaries[section], e['line'])
        rows[section, e.get('boot'), part].append(_record(e, section))
    streams = []
    for (section, boot, part), records in rows.items():
        if len(records) < 2 or None in records:
            continue
        older = len(boundaries[section]) - part
        if _SEQUENCE_HEADER.fullmatch(section.encode()):
            older += int(section.rsplit('-', 1)[-1])
        if len({r.host for r in records}) != 1:
            continue
        if any(a.line >= b.line or (a.tick is not None and b.tick is not None and a.tick > b.tick)
               or (a.date and a.date == b.date and a.wall > b.wall)
               for a, b in zip(records, records[1:])):
            continue
        streams.append((boot, records, older, part > 0))
    return sorted(streams, key=lambda item: (len(item[1]), item[1][0].section not in (_UTC, _ISO), bool(item[1][0].host), item[1][0].precise), reverse=True)


def _host_alias(report, left, right):
    # A current journal can carry the FQDN while rsyslog writes its short
    # name. Only allow this for a unique, already aligned multi-GPU stream.
    journal, syslog = (left, right) if left[0].section.startswith('journalctl') else (right, left)
    host = (report.get('server') or {}).get('host')
    return (host and journal[0].section in ('journalctl -b -0', 'journalctl -b 0')
            and syslog[0].section in ('/var/log/messages', '/var/log/syslog', '/var/log/kern.log')
            and journal[0].host == host and '.' in host and syslog[0].host == host.split('.')[0]
            and len(journal) >= 8 and len({r.identity[1] for r in journal}) >= 2
            and len({r.identity[2] for r in journal}) >= 2 and len({r.wall for r in journal}) >= 2)


def _sequences(report):
    streams = _streams(report)
    if len(streams) > 12:
        return ()
    used = set()
    links = []
    for i, (boot, left, older, _) in enumerate(streams):
        if i in used:
            continue
        for j in range(i + 1, len(streams)):
            other_boot, right, other_older, after_boundary = streams[j]
            if j in used or other_boot != boot or left[0].section == right[0].section:
                continue
            # An older journal is never a candidate for the current dmesg.
            # Wall streams from older boots need corresponding load boundaries.
            if older != other_older or (older and (not left[0].host or not right[0].host)):
                continue
            if left[0].section.startswith('journalctl') and right[0].section.startswith('journalctl'):
                continue
            starts = [n for n in range(len(left)-len(right)+1)
                      if left[n].identity == right[0].identity and left[n+len(right)-1].identity == right[-1].identity]
            if len(starts) != 1 or (after_boundary and starts[0] != 0):
                continue
            part = left[starts[0]:starts[0]+len(right)]
            if _aligned(part, right):
                used.add(j)
                # Calendar-only pairs with no embedded ticks require physical
                # identity. Do not let a matching recovery message suffice.
                require_uuid = (len(right) == 2 and part[0].host and right[0].host and
                                not (re.search(r'\bpid=[1-9]\d*\b', right[0].identity[3]) and
                                     all(a.tick is not None or b.tick is not None for a, b in zip(part, right))))
                conflict = (part[0].host and right[0].host and part[0].host != right[0].host and
                            _ISO not in (part[0].section, right[0].section))
                check = bool(require_uuid or conflict)
                if conflict and not older and _host_alias(report, part, right):
                    check = 'alias'
                links.extend((a.line, a.section, b.line, b.section, len(right), a.raw_hash, b.raw_hash,
                              a.identity[1], check) for a, b in zip(part, right))
    return tuple(links)


class _Message(NamedTuple):
    digest: bytes
    marker: bool
    stream: tuple[bytes, bytes]  # section, hostname (empty for kernel uptime)
    time: float | bytes
    xid: bool


class _Windows:
    """A streaming sink for copy_original. Retain only bounded context fingerprints."""
    def __init__(self, pairs, links):
        self.expected = {n: (sec.encode(), digest) for a, sa, b, sb, _, ha, hb, *_ in links
                         for n, sec, digest in ((a, sa, ha), (b, sb, hb))}
        self.verified = 0
        self.identities = defaultdict(set)
        self.require_uuid = {(a, b) for _, a, _, b, _, _, _, _, needs_id in links if needs_id}
        self.targets = {line: raw for a, b, ra, rb in pairs for line, raw in ((a, ra), (b, rb))}
        self.ranges = sorted(self.targets, reverse=True)
        self.section = b''
        self.sections = {}
        self.rows = {}
        self.number = 0
        self.tail = b''

    def write(self, data):
        if not self.ranges and not self.expected:
            return
        lines = (self.tail + data).split(b'\n')
        self.tail = lines.pop()
        if len(self.tail) > MAX_LINE:
            raise ValueError('line too long')
        for raw in lines:
            self.number += 1
            while self.ranges and self.number > self.ranges[-1] + _RADIUS:
                self.ranges.pop()
            if not self.ranges and not self.expected:
                break
            text = raw.strip()
            if text.startswith((b'___', b'*** ', b'-- Boot ', b'-- Reboot', b'journalctl', b'/var/log/', b'dmesg')):
                header = _HEADER.fullmatch(text) or _SEQUENCE_HEADER.fullmatch(text) or _EXTRA.fullmatch(text)
                self.section = header[1] if header else b''
            if self.require_uuid and self.section and b'GPU at PCI:' in text and len(text) <= 4096:
                gpu = GPU_AT_RE.search(text.decode('ascii', 'replace'))
                if gpu and re.fullmatch(r'GPU-[\da-fA-F]{8}(?:-[\da-fA-F]{4}){3}-[\da-fA-F]{12}', gpu[2]):
                    self.identities[self.section.decode(), bdf(gpu[1])].add(gpu[2].lower())
            if self.number in self.expected:
                section, digest = self.expected.pop(self.number)
                if section == self.section and hashlib.sha256(text).digest() == digest:
                    self.verified += 1
            if not self.ranges or not self.section or self.number < self.ranges[-1] - _RADIUS or len(text) > 4096:
                continue
            uptime = _UPTIME.match(text)
            wall = None if uptime else _WALL.match(text)
            if not (uptime or wall):
                continue
            body = uptime[2] if uptime else wall[3]
            self.rows[self.number] = _Message(
                hashlib.sha256(body).digest(), bool(_MARKER.search(body)),
                (self.section, b'' if uptime else wall[2]),
                float(uptime[1]) if uptime else wall[1], body.startswith(b'NVRM: Xid '))
            if self.number in self.targets and text.decode('utf-8', 'replace') == self.targets[self.number]:
                self.sections[self.number] = self.section.decode('ascii')

    def match(self, a, b):
        if a not in self.sections or b not in self.sections or self.sections[a] == self.sections[b]:
            return None
        if any(not _HEADER.fullmatch(self.sections[n].encode()) for n in (a, b)):
            return None
        left, right = self.rows[a], self.rows[b]
        # Restrict cross-clock matching to a kernel dump and a wall-clock kernel log.
        if bool(left.stream[1]) == bool(right.stream[1]) or left.digest != right.digest:
            return None
        primary, mirror = (a, b) if left.stream[1] else (b, a)
        if self.sections[mirror] not in ('dmesg', '/var/log/dmesg'):
            return None
        if self.sections[primary] in ('dmesg', '/var/log/dmesg'):
            return None
        length, marker = 1, left.marker
        for direction in (-1, 1):
            same_event = True
            for n in range(1, _RADIUS + 1):
                uptime = self.rows.get(mirror + n * direction)
                wall = self.rows.get(primary + n * direction)
                if not uptime or not wall or uptime.digest != wall.digest:
                    break
                if uptime.stream != self.rows[mirror].stream or wall.stream != self.rows[primary].stream:
                    break
                if abs(uptime.time - self.rows[mirror].time) > 1 or wall.time != self.rows[primary].time:
                    break
                length += 1
                # Do not borrow an identifier from an adjacent crash.
                same_event = same_event and not uptime.xid
                marker = marker or (same_event and n <= 8 and uptime.marker)
        if length < 4 or not marker:
            return None
        return (primary, self.sections[primary], mirror, self.sections[mirror], length)


@lru_cache(maxsize=8)
def _verify(path, stamp, name, digest, member, pairs, links, cancel):
    windows = _Windows(pairs, links)
    expected = len(windows.expected)
    source = {'input': {'name': name}, 'source': name, 'contentSha256': digest}
    if member:
        source['sourceMember'] = dict(name=member[0], index=member[1])
    copy_original(path, source, windows, cancel)
    windows.write(b'\n')
    # Hostname conflicts and short calendar-only pairs require an identical
    # GPU UUID for every participating PCI address in both original sections.
    denied = set()
    for _, sa, _, sb, _, _, _, address, needs_id in links:
        if needs_id:
            ids = windows.identities[sa, address]
            other = windows.identities[sb, address]
            if needs_id == 'alias':
                # Verify every address against UUID evidence in the current
                # journal. A conflicting syslog identity always vetoes a join.
                journal = ids if sa.startswith('journalctl') else other
                if len(journal) == 1 and len(ids | other) == 1 and next(iter(journal))[4:].strip('0-'):
                    continue
                denied.add((sa, sb))
            elif len(ids) != 1 or ids != other:
                denied.add((sa, sb))
    result = [dict(line=a, section=sa, otherLine=b, otherSection=sb, matchingLines=n,
                   sequence=True) for a, sa, b, sb, n, *_ in links if (sa, sb) not in denied] if windows.verified == expected else []
    for a, b, *_ in pairs:
        match = windows.match(a, b)
        if match:
            x, sx, y, sy, count = match
            result.append(dict(line=x, section=sx, otherLine=y, otherSection=sy, matchingLines=count))
    return tuple(result)


def find_mirrors(report, path, cancel=None):
    """Optional read-time annotation also works on reports from older parsers."""
    digest = report.get('contentSha256')
    if not path or not report.get('complete') or not isinstance(digest, str) or not digest:
        return []
    name = report['input']['name']
    member = None
    if name.lower().endswith(('.tar', '.tar.gz', '.tgz', '.zip')):
        ref = report.get('sourceMember')
        if not isinstance(ref, dict) or not isinstance(ref.get('name'), str) or type(ref.get('index')) is not int:
            return []
        member = (ref['name'], ref['index'])
    # Bound cached fingerprints on very large logs.
    links = _sequences(report) if len(report['events']) <= 50000 else ()
    linked = {n for a, _, b, *_ in links for n in (a, b)}
    pairs = tuple(p for p in _candidates(report['events']) if p[0] not in linked and p[1] not in linked)
    if not pairs and not links:
        return []
    try:
        stat = path.stat()
        verified = _verify(path, (stat.st_size, stat.st_mtime_ns), name, digest, member, pairs, links, cancel)
    except (ValueError, OSError, RuntimeError, AnalysisCancelled):
        return []
    return [dict(m) for m in verified]
