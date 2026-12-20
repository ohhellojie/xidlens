"""Verify partial, reordered and multi-day Xid copies from original kernel lines."""
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import re
from typing import NamedTuple

from drop_mirrors import _MESSAGE, _calendar
from gpu_summary_core import GPU_AT_RE, bdf
from identity_history import valid_id


_SYSTEM = {'/var/log/kern.log', '/var/log/syslog', '/var/log/messages'}
_CURRENT = {'journalctl -b -0', 'journalctl -b 0'}
_JOURNAL = re.compile(r'journalctl -b -?\d{1,2}')
# Some drivers print unreadable serial bytes literally, others escape each
# byte. Ignore only this diagnostic, never a valid or conflicting serial.
_FILL = re.compile(rb'NVRM: GPU [0-9a-fA-F:.]+: GPU serial number is (?:\xff|\\x(?:ffffffff|ff)){8,}\.')
_CONTINUATIONS = (b'NVRM: nvidia-bug-report.sh ', b'NVRM: the NVIDIA kernel module is unloaded.')
_CONTEXT = 128
_SECOND = 1_000_000_000
# Local rejection limit, not an estimate of the machine clock. A long
# interval can pass only with matching non-Xid evidence at both ends.
_MAX_PPM = 40


class _Row(NamedTuple):
    line: int
    section: str
    host: str | None
    wall: int | None
    tick: int | None
    digest: bytes
    role: str
    address: str | None


def _has_reset(text):
    return b'GPU reset executed:' in text or b'Time jumped backwards' in text


def _stamp(value):
    if value is None:
        return None
    month, day, clock = _calendar(value)
    hour, minute, second = map(int, clock.split(':'))
    return datetime(2000, month, day).toordinal()*86400 + hour*3600 + minute*60 + second


def _row(n, section, text):
    m = _MESSAGE.fullmatch(text.decode('utf8'))
    if not m or (m['wall'] and ' ' not in m['wall']):
        return None
    wall = _stamp(m['wall'])
    tick = None
    if m['tick']:
        seconds, fraction = m['tick'].split('.')
        tick = int(seconds)*_SECOND + int(fraction.ljust(9, '0'))
    if (wall is None) != (section == 'dmesg') or (wall is None and tick is None):
        return None
    body = m['body']
    addr = None
    if body.startswith(('NVRM: nvidia-bug-report.sh ', 'NVRM: the NVIDIA kernel module is unloaded.')):
        role = 'continuation'
    elif body.startswith('NVRM: Xid '):
        role = 'xid'
    elif body.startswith('NVRM: GPU at PCI:'):
        uid = GPU_AT_RE.fullmatch(body)
        if not uid or not valid_id(uid[2]):
            return None
        addr, role = bdf(uid[1]), 'uuid'
    elif body.startswith('NVRM: GPU Board Serial Number:'):
        role = 'serial' if body.split()[-1].isdigit() else 'unreadable'
    elif body.startswith('NVRM: loading NVIDIA'):
        role = 'load'
    elif 'RC watchdog:' in body:
        role = 'watchdog'
    elif 'RmLogGpuCrash:' in body:
        role = 'crash'
    elif 'rpcSendMessage failed' in body:
        role = 'rpc'
    elif 'fallen off the bus' in body:
        role = 'drop'
    elif body.startswith('NVRM: A GPU crash dump'):
        role = 'dump'
    else:
        role = ''
    return _Row(n, section, m['host'], wall, tick, hashlib.sha256(body.encode()).digest(), role, addr)


def _same_event(a, b):
    return all(a.get(k) == b.get(k) for k in ('address', 'gpu', 'boot', 'code'))


def _wall_key(r):
    return r.wall, r.digest


def _tick_key(r):
    return r.tick, r.digest


def _local_proof(a, b, rows, events):
    # A short rotated log may contain just the watchdog sequence. Require
    # all four messages, including UUID, serial and PID/channel.
    if not re.search(r'\bpid=[1-9]\d*,.*\bchannel 0x[0-9a-fA-F]+', events[a.line]['raw']):
        return False
    last = -1
    for delta, role in enumerate(('watchdog', 'uuid', 'serial', 'xid'), -3):
        x, y = rows.get(a.line+delta), rows.get(b.line+delta)
        if (not x or not y or x.section != a.section or y.section != b.section
                or x.host != a.host or y.host != b.host or x.wall != a.wall or y.wall != b.wall
                or x.role != role or x.digest != y.digest or x.tick is None or x.tick <= last
                or (y.tick is not None and x.tick != y.tick)
                or (role == 'uuid' and x.address != events[a.line]['address'])):
            return False
        last = x.tick
    return True


def _recovery(a, b, same_second, events):
    left, right = same_second[a.section, a.wall], same_second[b.section, b.wall]
    if max(len(left), len(right)) > 512:
        return 0
    cards = [events[r.line]['address'] for r in right if r.role == 'xid' and events[r.line]['code'] == '154']
    if len(set(cards)) != len(cards) or len(cards) < 2:
        return 0
    one, two = (Counter(r.digest for r in block) for block in (left, right))
    lookup = {r.digest: r for r in right if two[r.digest] == 1 and r.host == b.host}
    pairs = [(r, lookup[r.digest]) for r in left if one[r.digest] == 1 and r.host == a.host
             and r.digest in lookup]
    if ((a, b) not in pairs
            or any(x.tick is None or (y.tick is not None and x.tick != y.tick) for x, y in pairs)
            or any(q.line <= p.line or v.tick < u.tick for (u, p), (v, q) in zip(pairs, pairs[1:]))):
        return 0
    witnesses = [x for x, _ in pairs if x.role != 'xid']
    if (len(witnesses) < 6 or not any(x.role == 'crash' and x.line < a.line for x in witnesses)
            or not any(x.role == 'rpc' and x.line > a.line for x in witnesses)
            or pairs[-1][0].tick-pairs[0][0].tick >= _SECOND):
        return 0
    return len(witnesses)


def _elapsed(p, q):
    """Bound elapsed-time disagreement without trusting an absolute UTC offset."""
    wall, kernel = q[0].wall-p[0].wall, q[1].tick-p[1].tick
    if min(wall, kernel) < 0:
        return False
    budget = _SECOND + (kernel*_MAX_PPM//1_000_000 if kernel >= 3600*_SECOND else 0)
    return abs(wall*_SECOND-kernel) < budget


def _current(journal, kernel, events, host):
    if (not journal or len(journal) != len(kernel) or journal[0].role != 'load'
            or sum(r.role == 'load' for r in journal) != 1):
        return []
    pairs = list(zip(journal, kernel))
    ids = {}
    for j, d in pairs:
        if (j.digest != d.digest or j.host != host or (j.tick is not None and j.tick != d.tick)
                or (j.role == 'xid' and not _same_event(events[j.line], events[d.line]))):
            return []
        if j.role == 'uuid' and ids.setdefault(j.address, j.digest) != j.digest:
            return []
        if j.role == 'xid' and events[j.line]['address'] not in ids:
            return []
    if any(a.wall > b.wall or x.tick > y.tick for (a, x), (b, y) in zip(pairs, pairs[1:])):
        return []
    xs = [(j, d) for j, d in pairs if j.role == 'xid']
    if len({d.tick for _, d in xs}) != len(xs):
        return []
    return pairs


def _calibrated(pairs, events, direct):
    # The load timestamp may be buffered with other startup messages.
    # Compare later observations using dated seconds and monotonic ticks.
    # Never estimate drift from the Xid being tested. An independent
    # watchdog, identity or drop message must witness the same instant.
    anchors = [p for p in pairs if p[0].role in ('uuid', 'watchdog', 'drop')]
    xs = [p for p in pairs if p[0].role == 'xid']
    if (len(xs) < 2 or len({r.digest for r, _ in xs}) < 2 or len({r.wall for r, _ in anchors}) < 2
            or any(not _elapsed(a, b) for a, b in zip(anchors, anchors[1:]))
            or any(not _elapsed(a, b) for a, b in zip(xs, xs[1:]))):
        return []
    seen = set()
    signatures = Counter(r.digest for r, _ in xs)
    # For a complete multi-device trace, unique register dumps can be
    # stronger than a PID. Require an independent identity and local clock
    # reference for every card, including the end of a long burst.
    refs = {a.address: (a, b) for a, b in anchors if a.role == 'uuid'}
    if (len(signatures) == len(xs) >= 8 and len({events[j.line]['code'] for j, _ in xs}) >= 2
            and len({events[j.line]['address'] for j, _ in xs}) >= 2
            and all(_elapsed(refs[events[j.line]['address']], (j, d))
                    and j.wall - refs[events[j.line]['address']][0].wall < 3600 for j, d in xs)):
        return [(j, d) for j, d in xs if j.line not in direct]
    result = []
    for i, (j, d) in enumerate(pairs):
        if j.role == 'uuid':
            seen.add(j.address)
        if j.role != 'xid' or j.line in direct or signatures[j.digest] != 1:
            continue
        event = events[j.line]
        if event['address'] not in seen or not re.search(r'\bpid=[1-9]\d*|\bMMU Fault:', event['raw']):
            continue
        nearby = pairs[max(0, i-3):i]
        if any(a.role in ('uuid', 'watchdog') and a.wall == j.wall and d.tick-b.tick < _SECOND
               and (not a.address or a.address == event['address']) for a, b in nearby):
            result.append((j, d))
        elif result and result[-1] == pairs[i-1]:
            # An immediately following task can reuse the preceding UUID
            # line. Require distinct processes, identical device and a
            # directly corroborated predecessor, not a chain of guesses.
            prev, prev_tick = pairs[i-1]
            pid = re.search(r'\bpid=([1-9]\d*)\b', event['raw'])
            old = re.search(r'\bpid=([1-9]\d*)\b', events[prev.line]['raw'])
            if (prev.role == 'xid' and _same_event(events[prev.line], event)
                    and pid and old and pid[1] != old[1] and 0 < j.wall-prev.wall < 3600
                    and any(a.role == 'uuid' and a.address == event['address'] and a.wall == prev.wall
                            and prev_tick.tick-b.tick < _SECOND for a, b in nearby)):
                result.append((j, d))
    return result


def _timed_block(a, d, streams):
    # The leading or trailing Xid can be the only message in its second.
    # Corroborate it with a uniquely timed fragment in the same load,
    # never with a search for the nearest identical error.
    local = [r for r in streams[a.section] if abs(r.line-a.line) <= 24 and r.role != 'continuation']
    live = Counter(_tick_key(r) for r in streams['dmesg'] if abs(r.line-d.line) <= 24)
    if any(r.role == 'load' for r in local):
        local = [r for r in local if r.wall == a.wall]
    if (len(local) < 3 or len({_tick_key(r) for r in local}) != len(local)
            or any(r.host != a.host or r.tick is None or live[_tick_key(r)] != 1 for r in local)):
        return False
    # Missing identity cannot be silently excused by nearby generic
    # messages. A clipped drop can instead have both its distinct follow-up
    # and exact crash-dump timestamp, with identity in the two full streams.
    roles = {x.role for x in local}
    if all(r.wall == a.wall for r in local):
        if 'uuid' in roles:
            return True
        if any(r.role == 'uuid' and abs(r.tick-d.tick) < _SECOND for r in streams['dmesg']):
            return False
        return (not roles.intersection(('serial', 'unreadable')) and {'drop', 'dump'} <= roles
                and len({r.tick for r in local}) >= 3)
    return ('uuid' in roles
            and sum(r.role == 'xid' for r in local) >= 3
            and all(abs((r.wall-a.wall)*_SECOND-(r.tick-a.tick)) < _SECOND for r in local))


class SourceEvidence:
    """Bounded evidence for three-way joins and partial historical journals."""

    def __init__(self, report):
        self.host = (report.get('server') or {}).get('host')
        self.events = {e['line']: e for e in report['events'] if e['kind'] == 'xid'}
        self.wanted = sorted(self.events)
        self.cursor = 0
        self.rows = {}
        self.sections = Counter()
        self.invalid = set()
        self.section = ''
        self.disabled = (not isinstance(self.host, str) or not self.host
                         or not report.get('complete') or len(self.events) > 1024)

    def outside_window(self, first, last, block):
        """Can a header-free span be ignored under the current section?"""
        if self.disabled or not self.section or self.section in self.invalid:
            return True
        if _has_reset(block):
            return False
        if self.section in _CURRENT or self.section == 'dmesg':
            return False
        i = bisect_left(self.wanted, first - _CONTEXT)
        return i == len(self.wanted) or self.wanted[i] > last + _CONTEXT

    def feed(self, n, raw):
        if self.disabled:
            return
        text = raw.strip()
        if text.startswith((b'___', b'*** ', b'-- Boot ', b'-- Reboot', b'journalctl', b'/var/log/', b'dmesg')):
            if text.startswith((b'-- Boot ', b'-- Reboot')):
                self.invalid.add(self.section)
            name = text[:128].decode('ascii', 'replace').removeprefix('*** ').rstrip(':')
            self.section = name if name in _SYSTEM or name == 'dmesg' or _JOURNAL.fullmatch(name) else ''
            if self.section:
                self.sections[name] += 1
            return
        s = self.section
        if not s or s in self.invalid:
            return
        if _has_reset(text):
            self.invalid.add(s)
            return
        if b'NVRM:' not in text:
            return
        if s not in _CURRENT and s != 'dmesg':
            while self.cursor < len(self.wanted) and self.wanted[self.cursor] < n-_CONTEXT:
                self.cursor += 1
            if self.cursor == len(self.wanted) or self.wanted[self.cursor] > n+_CONTEXT:
                return
        if len(self.rows) >= 16384:
            self.disabled = True
            return
        if len(text) > 4096:
            self.invalid.add(s)
            return
        if text.startswith(_CONTINUATIONS) or _FILL.fullmatch(text[text.index(b'NVRM:'):]):
            return
        if not text.startswith((b'[', b'NVRM:')) and b' kernel:' not in text and n not in self.events:
            return
        try:
            r = _row(n, s, text)
        except ValueError:
            r = None
        if not r:
            self.invalid.add(s)
            return
        e = self.events.get(n)
        if (bool(e) != (r.role == 'xid') or e and (
                e.get('section') != s or e.get('truncated') or e.get('structured')
                or type(e.get('gpu')) is not int or not e.get('address')
                or e.get('occurrenceCount', 1) != 1 or e['raw'].encode() != text)):
            self.invalid.add(s)
            return
        self.rows[n] = r

    def matches(self):
        if self.disabled:
            return []
        rows = {n: r for n, r in self.rows.items() if r.section not in self.invalid and self.sections[r.section] == 1}
        streams, same_second = defaultdict(list), defaultdict(list)
        for r in rows.values():
            streams[r.section].append(r)
            same_second[r.section, r.wall].append(r)
        system = [r for r in rows.values() if r.role == 'xid' and r.section in _SYSTEM]
        journals = [r for r in rows.values() if r.role == 'xid' and _JOURNAL.fullmatch(r.section)]
        current = [r for r in rows.values() if r.section in _CURRENT]
        pairs = _current(current, streams['dmesg'], self.events, self.host)
        live = {j.line: d for j, d in pairs}
        one, two = Counter(map(_wall_key, system)), Counter(map(_wall_key, journals))
        by_wall = {_wall_key(r): r for r in journals if two[_wall_key(r)] == 1}
        # A conflicting third source must not fall back to a two-way join.
        system_keys = {_tick_key(r) for r in system if r.tick is not None}
        direct = {r.line for r in journals if _wall_key(r) in one
                  or (r.line in live and _tick_key(live[r.line]) in system_keys)}
        result = []
        for a in system:
            b = by_wall.get(_wall_key(a))
            if (not b or one[_wall_key(a)] != 1 or b.host != self.host
                    or a.host not in (self.host, self.host.partition('.')[0])
                    or not _same_event(self.events[a.line], self.events[b.line])
                    or (a.tick is not None and b.tick is not None and a.tick != b.tick)):
                continue
            code = self.events[a.line]['code']
            if b.line in live and a.tick is not None and a.tick != live[b.line].tick:
                continue
            if code == '8' and _local_proof(a, b, rows, self.events):
                result.append((a, b, 'watchdog', 4))
            elif code == '154' and (count := _recovery(a, b, same_second, self.events)):
                result.append((a, b, 'recovery', count))
            if b.line not in live:
                continue
            d = live[b.line]
            if a.tick is not None:
                # Same-second rows can interleave. Join by exact tick and
                # digest, never by sorting wall times or nearest neighbour.
                if not _timed_block(a, d, streams):
                    continue
            elif not self._loaded(a, b, d, streams):
                continue
            result.extend(((a, b, 'sources', len(pairs)), (a, d, 'sources', len(pairs))))
        for j, d in _calibrated(pairs, self.events, direct):
            result.append((j, d, 'elapsed', len(pairs)))
        return result

    def companion(self, line, events):
        """Find one separate bus-drop notice tied to a verified Xid 79."""
        xid, row = events[line], self.rows[line]
        nearby = range(line-6, line+7)
        found = []
        for n in nearby:
            e = events.get(n)
            if not e or e['section'] != row.section or e.get('address') != xid['address']:
                continue
            if e['kind'] == 'xid' and e['code'] == '79' and n != line:
                return None
            if e['kind'] == 'fallen':
                found.append(e)
        if len(found) != 1:
            return None
        e = found[0]
        r = self.rows.get(e['line'])
        if (not r or r.role != 'drop' or r.section != row.section or r.host != row.host
                or r.wall != row.wall or (r.tick is None) != (row.tick is None)
                or (r.tick is not None and not 0 <= r.tick-row.tick < _SECOND)
                or e.get('structured') or e.get('truncated') or e.get('occurrenceCount', 1) != 1
                or any(e.get(k) != xid.get(k) for k in ('gpu', 'boot'))):
            return None
        return r

    def _loaded(self, a, b, d, streams):
        if not re.search(r'\bpid=[1-9]\d*', self.events[a.line]['raw']):
            return False
        starts = [r for r in streams[a.section] if r.role == 'load']
        if not starts or starts[-1].line >= a.line:
            return False
        x, y, z = starts[-1], streams[b.section][0], streams[d.section][0]
        if (x.host != a.host or _wall_key(x) != _wall_key(y) or a.wall <= x.wall
                or any(v.role in ('serial', 'unreadable') and v.wall == a.wall for v in streams[a.section])
                or abs((a.wall-x.wall)*_SECOND - (d.tick-z.tick)) >= _SECOND):
            return False
        return all((r := self.rows.get(a.line+i)) and r.section == a.section and r.host == a.host
                   and r.role == role and r.wall == a.wall and (s := self.rows.get(b.line+i))
                   and s.section == b.section and s.digest == r.digest
                   for i, role in [(-1, 'uuid'), (1, 'drop')])
