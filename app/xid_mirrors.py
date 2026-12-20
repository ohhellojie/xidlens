"""Verify mirrored kernel messages without changing the saved report or raw log."""
from datetime import datetime
from bisect import bisect_right
from collections import Counter, defaultdict
from functools import lru_cache
import hashlib
import re
from typing import NamedTuple

from gpu_summary_core import AnalysisCancelled, GPU_AT_RE, XID_RE, bdf
from log_reader import copy_original, MAX_LINE
from boot_mirrors import BootEvidence
from crash_mirrors import CrashEvidence
from drop_mirrors import DropEvidence
from source_mirrors import SourceEvidence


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


def _corroboration(left, right, bounded):
    """Extra proofs for complete, one-to-one streams rejected by the general rule.

    The second pass must verify the physical identity on BOTH sources. Never
    relax the clock checks just because two messages report the same fault.
    """
    a, b = left[0], right[0]
    if a.section in (_UTC, _ISO) or b.section in (_UTC, _ISO):
        return None
    if len(left) != len(right) or any(x.identity != y.identity for x, y in zip(left, right)):
        return None
    if any(x.tick is not None and y.tick is not None and x.tick != y.tick
           for x, y in zip(left, right)):
        return None
    if a.host and b.host:
        if a.host != b.host:
            return None
        for x, y in zip(left, right):
            if x.date[:2] != y.date[:2] or (x.date[2] and y.date[2] and x.date != y.date):
                return None
            if x.precise and y.precise and x.wall != y.wall:
                return None
        offsets = {int(x.wall) - int(y.wall) for x, y in zip(left, right)}
        if offsets == {0} and len({(x.date, int(x.wall)) for x in left}) >= 2:
            return 'uuid'
        # Early kernel output can be forwarded together when syslog starts.
        # Require matching load epochs, an actual uptime stamp, an explicit
        # boot journal, and an independent multi-line fingerprint below.
        if (bounded and len(offsets) == 1 and abs(next(iter(offsets))) < 60
                and any(r.section.startswith('journalctl -b ') for r in (a, b))
                and any(r.tick is not None and r.tick < 60 for r in (a, b))
                and len({x.identity for x in left}) >= 3):
            return 'context'
        return None
    if not (a.host or b.host):
        return None
    wall, uptime = (left, right) if a.host else (right, left)
    if all(x.tick is not None for x in wall) and len({x.tick for x in wall}) >= 2:
        return 'uuid'
    # A second-resolution syslog can quantize both the event and the
    # forwarding delay. Keep the same 100 ms jitter budget as _aligned,
    # but only with a whole current-boot stream and independent UUIDs.
    if (uptime[0].section == 'dmesg' and len(wall) >= 8
            and len({x.identity for x in wall}) >= 4
            and len({x.identity[2] for x in wall}) >= 2
            and len({x.wall for x in wall}) >= 3 and len({x.date for x in wall}) == 1
            and all(not x.precise and x.tick is None for x in wall)):
        shifts = [x.wall - y.tick for x, y in zip(wall, uptime)]
        if max(shifts) - min(shifts) < 1.1:
            return 'uuid'
    if (wall[0].section in ('journalctl -b -0', 'journalctl -b 0')
            and uptime[0].section == 'dmesg' and bounded and len(left) == 2
            and left[0].identity[1] == left[1].identity[1]
            and left[0].identity[2] != '154' and left[1].identity[2] == '154'
            and wall[0].date == wall[1].date and wall[0].wall == wall[1].wall
            and 0 <= uptime[1].tick - uptime[0].tick < 1):
        return 'context'
    return None


def _common_epoch(left, right):
    """Match only the aligned portion after a syslog startup delay.

    Logs must start at the same driver load, with exactly the same ordered
    messages. Leave the first (conflicting) time and any trailing rows alone.
    No best-fit alignment of repeated codes or search across reboots.
    """
    a, b = left[0], right[0]
    if (len(right) < 5 or not a.host or a.host != b.host
            or not any(r.section.startswith('journalctl -b ') for r in (a, b))
            or not any(r.section.startswith('/var/log/') for r in (a, b))
            or not any(r.tick is not None and r.tick < 60 for r in (a, b))
            or a.date[:2] != b.date[:2] or not 0 < abs(a.wall - b.wall) < 60
            or a.identity != b.identity):
        return False
    # Reject runs with ambiguous times, extra occurrences within the
    # matched interval, or a clock correction beyond the first record.
    if (len({(x.date, x.wall) for x in left}) != len(left)
            or len({(x.date, x.wall) for x in right}) != len(right)):
        return False
    return _corroboration(left[1:len(right)], right[1:], False) == 'uuid'


def _rotated_tail(streams, journal, log):
    """A rotated log may start mid-boot. Driver reload counts are not boot IDs."""
    if (not _SEQUENCE_HEADER.fullmatch(journal[0].section.encode())
            or log[0].section not in ('/var/log/kern.log', '/var/log/messages', '/var/log/syslog')
            or not 8 <= len(log) < len(journal) or not log[0].host
            or log[0].host != journal[0].host or any(row.tick is None for row in log)
            or len({row.identity for row in log}) < 4):
        return False
    tail = journal[-len(log):]
    if not _aligned(tail, log):
        return False
    # Demand a unique calendar interval in both sources. Never slide over a
    # repeated sequence, another boot or an extra record at the cut.
    def stamp(row):
        return row.date[:2], int(row.wall)
    stamps = {stamp(row) for row in log}
    if len(stamps) != len(log) or any(stamp(row) in stamps for row in journal[:-len(log)]):
        return False
    return not any(stamp(row) in stamps for _, rows, _, _ in streams
                   if rows is not journal and rows is not log and rows[0].host == log[0].host
                   and (rows[0].section == log[0].section or rows[0].section.startswith('journalctl -b '))
                   for row in rows)


def _sequences(report):
    streams = _streams(report)
    if len(streams) > 64:
        return ()
    used = set()
    links = []
    for i, (boot, left, older, left_boundary) in enumerate(streams):
        if i in used:
            continue
        for j in range(i + 1, len(streams)):
            other_boot, right, other_older, after_boundary = streams[j]
            if j in used or other_boot != boot or left[0].section == right[0].section:
                continue
            # An older journal is never a candidate for the current dmesg.
            # Wall streams from older boots need corresponding load boundaries.
            if older != other_older:
                if (older and other_older and left_boundary and not after_boundary
                        and _rotated_tail(streams, left, right)):
                    links.extend((a.line, a.section, b.line, b.section, len(right), a.raw_hash,
                                  b.raw_hash, a.identity[1], 'uuid')
                                 for a, b in zip(left[-len(right):], right))
                    used.add(j)
                continue
            if older and (not left[0].host or not right[0].host):
                continue
            if left[0].section.startswith('journalctl') and right[0].section.startswith('journalctl'):
                continue
            starts = [n for n in range(len(left)-len(right)+1)
                      if left[n].identity == right[0].identity and left[n+len(right)-1].identity == right[-1].identity]
            part = None
            if len(starts) == 1 and (not after_boundary or starts[0] == 0):
                part = left[starts[0]:starts[0]+len(right)]
            standard = part and _aligned(part, right)
            extra = None
            if not standard and part and len(left) == len(right):
                extra = _corroboration(part, right, left_boundary and after_boundary)
            if not standard and not extra and left_boundary and after_boundary and _common_epoch(left, right):
                part, right = left[1:len(right)], right[1:]
                extra = 'uuid'
            if standard or extra:
                used.add(j)
                # Calendar-only pairs with no embedded ticks require physical
                # identity. Do not let a matching recovery message suffice.
                require_uuid = (len(right) == 2 and part[0].host and right[0].host and
                                not (re.search(r'\bpid=[1-9]\d*\b', right[0].identity[3]) and
                                     all(a.tick is not None or b.tick is not None for a, b in zip(part, right))))
                conflict = (part[0].host and right[0].host and part[0].host != right[0].host and
                            _ISO not in (part[0].section, right[0].section))
                check = extra or bool(require_uuid or conflict)
                if conflict and not older and _host_alias(report, part, right):
                    check = 'alias'
                links.extend((a.line, a.section, b.line, b.section, len(right), a.raw_hash, b.raw_hash,
                              a.identity[1], 'uuid' if check == 'context' and n else check)
                             for n, (a, b) in enumerate(zip(part, right)))
    return tuple(links)


class _Message(NamedTuple):
    digest: bytes
    marker: bool
    stream: tuple[bytes, bytes]  # section, hostname (empty for kernel uptime)
    time: float | bytes
    xid: bool


_SECTION_MARKERS = (b'___', b'*** ', b'-- Boot ', b'-- Reboot', b'journalctl', b'/var/log/', b'dmesg')


class _Windows:
    """A streaming sink for copy_original. Retain only bounded context fingerprints."""
    def __init__(self, pairs, links, collectors=()):
        self.collectors = collectors
        self.expected = {n: (sec.encode(), digest) for a, sa, b, sb, _, ha, hb, *_ in links
                         for n, sec, digest in ((a, sa, ha), (b, sb, hb))}
        self.next_expected = min(self.expected, default=None)
        self.verified = 0
        self.identities = defaultdict(set)
        self.require_uuid = {(a, b) for _, a, _, b, _, _, _, _, needs_id in links if needs_id}
        self.targets = {line: raw for a, b, ra, rb in pairs for line, raw in ((a, ra), (b, rb))}
        anchors = {line for a, _, b, *rest in links if rest[-1] == 'context' for line in (a, b)}
        self.ranges = sorted(set(self.targets) | anchors, reverse=True)
        self.section = b''
        self.sections = {}
        self.rows = {}
        self.number = 0
        self.tail = b''

    def _outside_evidence(self, block, last):
        # Header-free blocks may still contain identity conflicts, a target
        # line or a collector's context window. Each is an independent veto.
        while self.ranges and self.number + 1 > self.ranges[-1] + _RADIUS:
            self.ranges.pop()
        if self.ranges and self.ranges[-1] - _RADIUS <= last:
            return False
        if self.expected and self.next_expected <= last:
            if self.next_expected not in self.expected:
                self.next_expected = min(self.expected)
            if self.next_expected <= last:
                return False
        for collector in self.collectors:
            if isinstance(collector, SourceEvidence):
                if not collector.outside_window(self.number + 1, last, block):
                    return False
            elif not isinstance(collector, (BootEvidence, CrashEvidence)) or collector.section:
                return False
        if self.section and self.require_uuid and b'GPU at PCI:' in block:
            return False
        return not any(token in block for token in _SECTION_MARKERS)

    def write(self, data):
        if not self.ranges and not self.expected and not self.collectors:
            return
        block = self.tail + data
        end = block.rfind(b'\n') + 1
        self.tail = block[end:]
        if len(self.tail) > MAX_LINE:
            raise ValueError('line too long')
        if not end:
            return
        # A source collector that reached its evidence limit permanently
        # rejects all matches. Still hash the entire input in copy_original,
        # and never short-circuit a pending target or a live collector.
        if (not self.ranges and not self.expected and
                all(isinstance(c, SourceEvidence) and c.disabled for c in self.collectors)):
            return
        # Include the previous tail when checking for split headers.
        # copy_original still hashes the entire input.
        last = self.number + block.count(b'\n')
        if self._outside_evidence(block, last):
            self.number = last
            return
        lines = block.split(b'\n')
        lines.pop()
        for raw in lines:
            self.number += 1
            for collector in self.collectors:
                collector.feed(self.number, raw)
            while self.ranges and self.number > self.ranges[-1] + _RADIUS:
                self.ranges.pop()
            if not self.ranges and not self.expected:
                if self.collectors:
                    continue
                break
            text = raw.strip()
            if text.startswith(_SECTION_MARKERS):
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
            # Embedded kernel ticks have already been compared by the sequence
            # verifier. Never discard them for the older line-marker fallback.
            direct = bool(uptime or wall)
            if not (uptime or wall) and b' kernel:' in text:
                wall = _WALL.match(re.sub(rb' kernel:\s*\[\s*\d+\.\d+\]\s+', b' kernel: ', text))
            if not (uptime or wall):
                continue
            body = uptime[2] if uptime else wall[3]
            self.rows[self.number] = _Message(
                hashlib.sha256(body).digest(), bool(_MARKER.search(body)),
                (self.section, b'' if uptime else wall[2]),
                float(uptime[1]) if uptime else wall[1], body.startswith(b'NVRM: Xid '))
            if direct and self.number in self.targets and text.decode('utf-8', 'replace') == self.targets[self.number]:
                self.sections[self.number] = self.section.decode('ascii')

    def corroborated(self, a, b):
        """Match neighboring driver detail, not just generic Xid boilerplate."""
        if a not in self.rows or b not in self.rows:
            return False
        context = set()
        for direction in (-1, 1):
            for n in range(1, _RADIUS + 1):
                x, y = self.rows.get(a + n * direction), self.rows.get(b + n * direction)
                if (not x or not y or x.digest != y.digest or x.stream != self.rows[a].stream
                        or y.stream != self.rows[b].stream):
                    break
                if not x.xid:
                    context.add(x.digest)
        return len(context) >= 6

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


def _verify(path, stamp, name, digest, member, pairs, links, cancel, collectors=()):
    windows = _Windows(pairs, links, collectors)
    expected = len(windows.expected)
    source = {'input': {'name': name}, 'source': name, 'contentSha256': digest}
    if member:
        source['sourceMember'] = dict(name=member[0], index=member[1])
    copy_original(path, source, windows, cancel)
    windows.write(b'\n')
    # Hostname conflicts and short calendar-only pairs require an identical
    # GPU UUID for every participating PCI address in both original sections.
    denied = set()
    for a, sa, b, sb, _, _, _, address, needs_id in links:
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
            elif (len(ids) != 1 or ids != other or not next(iter(ids))[4:].strip('0-')
                  or (needs_id == 'context' and not windows.corroborated(a, b))):
                denied.add((sa, sb))
    result = [dict(line=a, section=sa, otherLine=b, otherSection=sb, matchingLines=n,
                   sequence=True) for a, sa, b, sb, n, *_ in links if (sa, sb) not in denied] if windows.verified == expected else []
    for a, b, *_ in pairs:
        match = windows.match(a, b)
        if match:
            x, sx, y, sy, count = match
            result.append(dict(line=x, section=sx, otherLine=y, otherSection=sy, matchingLines=count))
    direct = frozenset((a, b) for a, b, *_ in pairs
                       if windows.sections.get(a) in ('journalctl -b -0', 'journalctl -b 0')
                       and windows.sections.get(b) == 'dmesg')
    # A recovery record can be the last line of the very same crash dump.
    # Verify the entire gap; the reset wording alone is not an identifier.
    anchored = {m['line']: m['otherLine'] for m in result if not m.get('sequence')}
    claimed = {n for m in result for n in (m['line'], m['otherLine'])}
    for a, b in sorted(direct):
        if a in claimed or b in claimed:
            continue
        recovery = XID_RE.search(windows.targets[a])
        if not recovery or recovery[2] != '154' or 'GPU recovery action changed' not in windows.targets[a]:
            continue
        for gap in range(1, _RADIUS + 1):
            x, y = windows.rows.get(a - gap), windows.rows.get(b - gap)
            if (not x or not y or x.stream != windows.rows[a].stream or y.stream != windows.rows[b].stream
                    or x.digest != y.digest or x.time != windows.rows[a].time
                    or not 0 <= windows.rows[b].time - y.time < 1):
                break
            if not x.xid:
                continue
            if anchored.get(a - gap) == b - gap and gap >= 15:
                crash = XID_RE.search(windows.targets[a - gap])
                if (crash and crash[2] == '120' and crash[1] == recovery[1]
                        and 'GSP task exception' in windows.targets[a - gap]):
                    result.append(dict(line=a, section=windows.sections[a], otherLine=b,
                                       otherSection='dmesg', matchingLines=gap + 1, method='gsp', sequence=True))
            break
    return tuple(result), direct


def _rpc_continuations(report, verified, direct):
    """Extend a verified timeout along consecutive RPC IDs, never by time alone."""
    if not direct or not verified:
        return []
    accepted = {(m['line'], m['otherLine']) for m in verified}
    busy = {n for pair in accepted for n in pair}
    result = []
    # The first marker pair supplies a local clock reference. Driver loads,
    # section changes, other Xids and gaps in sequence numbers end the run.
    streams = _streams(report)
    live = [rows for _, rows, older, _ in streams if not older and rows[0].section == 'dmesg']
    wall = [rows for _, rows, older, _ in streams if not older and rows[0].section in
            ('journalctl -b -0', 'journalctl -b 0')]
    if len(live) != 1 or len(wall) != 1 or len(live[0]) != len(wall[0]):
        return []
    if any(x.identity != y.identity for x, y in zip(wall[0], live[0])):
        return []
    run = []
    for x, y in zip(wall[0], live[0]):
        pair = x.line, y.line
        if (pair not in direct or x.tick is not None or y.tick is None
                or (pair not in accepted and (x.line in busy or y.line in busy))):
            run = []
            continue
        if run:
            start, tick, _ = run[0]
            if (x.identity[:2] != start.identity[:2] or x.date != start.date
                    or abs((x.wall - start.wall) - (y.tick - tick.tick)) >= 1):
                run = []
        marker = re.search(r'\bsequence (\d{4,18})\b', x.identity[3])
        if x.identity[2] == '119' and 'GSP' in x.identity[3] and marker:
            number = int(marker[1])
            if run and number != run[-1][2] + 1:
                run = []
            if run or pair in accepted:
                run.append((x, y, number))
            continue
        if (len(run) >= 3 and x.identity[2] == '154' and 'GPU recovery action changed' in x.identity[3]
                and x.line == run[-1][0].line + 1 and y.line == run[-1][1].line + 1
                and x.wall == run[-1][0].wall and 0 <= y.tick - run[-1][1].tick < 1):
            shifts = [a.wall - b.tick for a, b, _ in run] + [x.wall - y.tick]
            if max(shifts) - min(shifts) < 1:
                for a, b, _ in [*run, (x, y, None)]:
                    if (a.line, b.line) not in accepted:
                        result.append(dict(line=a.line, section=a.section, otherLine=b.line,
                                           otherSection=b.section, matchingLines=len(run)+1,
                                           method='rpc', sequence=True))
        run = []
    return result


_cached_verify = lru_cache(maxsize=8)(_verify)


def _collectors(report, linked):
    # Most reports have only one copy. Avoid a second read of the original
    # file unless the report contains events from independent sources.
    system = {'/var/log/kern.log', '/var/log/messages', '/var/log/syslog'}
    counts = defaultdict(Counter)
    for e in report['events']:
        if e['kind'] not in ('xid', 'init') or e.get('occurrenceCount', 1) != 1:
            continue
        section = e.get('section') or ''
        counts[section][e['code'] if e['kind'] == 'xid' else 'init'] += 1
    primary = system.intersection(counts)
    others = [s for s in counts if s in ('dmesg', '/var/log/dmesg') or s.startswith('journalctl -b ')]
    journal = {code for s in others if s.startswith('journalctl -b ') for code in counts[s] if code != 'init'}
    if journal and (any(journal.intersection(counts[s]) for s in primary)
                    or journal.intersection(counts.get('dmesg', {}))):
        yield SourceEvidence(report)
    if not primary or not others:
        return
    loads = {e['section'] for e in report.get('lifecycleEvents', ()) if e['kind'] == 'driver_load'}
    if (any(s in loads and counts[s]['init'] >= 2 for s in primary)
            and any(s in loads and counts[s]['init'] >= 2 for s in others)):
        yield BootEvidence(report)
    if (any(counts[s]['120'] for s in primary)
            and any(counts[s]['120'] for s in others if s.startswith('journalctl'))):
        yield CrashEvidence(report)
    if (any(counts[s]['79'] for s in primary) and any(counts[s]['79'] for s in others)
            and any(e['kind'] == 'xid' and e['code'] == '79' and e['line'] not in linked
                    for e in report['events'])):
        yield DropEvidence(report)


def _extend(verified, collectors, report):
    # Keep the original canonical line. A new source cannot replace it, join
    # two existing groups, or supply two copies of the same event.
    result = [dict(m) for m in verified]
    if not collectors:
        return result
    owners = {m['otherLine']: m['line'] for m in verified}
    sections = defaultdict(set)
    for m in verified:
        sections[m['line']].update((m['section'], m['otherSection']))
    events = {e['line']: e for e in report['events'] if e['kind'] in ('xid', 'init', 'fallen')}
    for collector in sorted(collectors, key=lambda item: isinstance(item, SourceEvidence)):
        if isinstance(collector, SourceEvidence):
            matches = _additional(collector, owners, sections, events)
        else:
            matches = collector.matches(verified) if isinstance(collector, BootEvidence) else collector.matches()
        for m in matches:
            a, b = m['line'], m['otherLine']
            if a == b or b in owners or b in sections or a in owners:
                continue
            src, dst = events.get(a), events.get(b)
            if (not src or not dst or src['section'] != m['section'] or dst['section'] != m['otherSection']
                    or m['section'] == m['otherSection'] or m['otherSection'] in sections[a]
                    or any(src.get(k) != dst.get(k) for k in ('gpu', 'boot', 'kind', 'code', 'address'))
                    or any(e.get('occurrenceCount', 1) != m.get('occurrences', 1)
                           or e.get('truncated') for e in (src, dst))
                    or src['raw'].partition('NVRM:')[2] != dst['raw'].partition('NVRM:')[2]):
                continue
            owners[b] = a
            sections[a].update((m['section'], m['otherSection']))
            result.append(m)
    return result


def _additional(collector, owners, sections, events):
    # Two streams may already be paired in either direction. Resolve both
    # endpoints to the existing owner before adding a third source.
    drops = defaultdict(set)
    for left, right, method, count in collector.matches():
        if method == 'sources' and events[left.line]['code'] == '79':
            drops[left.line].add(right.line)
        a = owners.get(left.line, left.line)
        b = owners.get(right.line, right.line)
        if a == b or (a in sections and b in sections):
            continue
        if b in sections:
            a, b = b, a
        yield dict(line=a, otherLine=b, section=events[a]['section'], otherSection=events[b]['section'],
                   matchingLines=count, method=method, sequence=True)
    # Only attach companion notices after all three parent Xids have
    # actually joined. An ambiguous notice never changes the Xid result.
    for start, others in drops.items():
        lines = [start, *sorted(others)]
        if len(lines) != 3 or len({owners.get(n, n) for n in lines}) != 1:
            continue
        rows = [collector.companion(n, events) for n in lines]
        if (not all(rows) or len({r.digest for r in rows}) != 1
                or len({r.tick for r in rows if r.tick is not None}) != 1
                or len({r.wall for r in rows if r.wall is not None}) != 1):
            continue
        for other in rows[1:]:
            yield dict(line=rows[0].line, otherLine=other.line, section=rows[0].section,
                       otherSection=other.section, matchingLines=3, method='companion', sequence=True)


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
    collectors = tuple(_collectors(report, linked))
    if not pairs and not links and not collectors:
        return []
    try:
        stat = path.stat()
        args = (path, (stat.st_size, stat.st_mtime_ns), name, digest, member, pairs, links, cancel)
        # Cache only immutable fingerprints. Never cache a report or a
        # collector containing device identities and original messages.
        verified, direct = _verify(*args, collectors) if collectors else _cached_verify(*args)
        if len(direct) >= 4:
            verified += tuple(_rpc_continuations(report, verified, direct))
        return _extend(verified, collectors, report)
    except (ValueError, OSError, RuntimeError, AnalysisCancelled):
        return []
