"""Confirm whole driver-start sequences across early-boot clock changes."""
from collections import defaultdict
from dataclasses import dataclass, field
import hashlib
import re
from typing import NamedTuple

from gpu_summary_core import GPU_AT_RE, bdf
from startup_alignment import startup_matches


_HEADER = re.compile(rb'(?:\*\*\* )?(/var/log/(?:kern\.log|syslog|messages|dmesg)|'
                     rb'dmesg|journalctl -b -?\d{1,2}):?')
_WALL = re.compile(rb'([A-Z][a-z]{2}\s+\d{1,2}) ([01]\d|2[0-3]):([0-5]\d):([0-5]\d) '
                   rb'(\S{1,128}) kernel:\s+')
_TICK = re.compile(rb'\[\s*(\d{1,10})\.(\d{6,9})\]\s+(?:kernel:\s+)?')
_DUMPS = ('dmesg', '/var/log/dmesg')
_START = b'nvidia-nvlink: Nvlink Core is being initialized'
_SECOND = 1_000_000_000


class _Row(NamedTuple):
    line: int
    digest: bytes
    wall: int | None
    tick: int | None
    event: tuple | None
    minor: bool


@dataclass(eq=False)
class _Run:
    section: str
    origin: tuple
    rows: list = field(default_factory=list)
    identities: dict = field(default_factory=dict)
    loaded: bool = False
    valid: bool = True
    rename: int | None = None
    jumps: list = field(default_factory=list)
    serial: set = field(default_factory=set)
    dumps: set = field(default_factory=set)
    packed: bool = False
    pending: tuple | None = None

    @property
    def complete(self):
        return self.valid and self.loaded and self.pending is None

    def add(self, n, message, wall, tick, event):
        if self.rows:
            last = self.rows[-1]
            if ((tick is not None and last.tick is not None and tick < last.tick)
                    or (wall is not None and wall < last.wall)):
                self.valid = False
        if message.startswith(b'NVRM: loading NVIDIA'):
            if self.loaded or len(self.rows) > 128:
                self.valid = False
            self.loaded = True
        if b'GPU at PCI:' in message:
            m = GPU_AT_RE.search(message.decode('ascii', 'replace'))
            if not m or self.identities.setdefault(bdf(m[1]), m[2].lower()) != m[2].lower():
                self.valid = False
        if message.startswith(b'NVRM: GPU Board Serial Number: ') and message.split()[-1].isdigit():
            self.serial.add(len(self.rows))
        if message.startswith(b'NVRM: kfspDumpDebugState_'):
            self.dumps.add(len(self.rows))
        self.rows.append(_Row(n, hashlib.sha256(message).digest(), wall, tick, event,
                              b'rm_init_adapter failed, device minor number' in message))


def _calibrated(rows, copy):
    # Only a single early batch may have been forwarded together. After that
    # every message must agree, including independent non-Xid driver details.
    split = next((i for i, (a, b) in enumerate(zip(rows, copy)) if a.wall == b.wall), len(rows))
    if split:
        if (rows[split - 1].tick >= 60 * _SECOND
                or rows[0].wall != rows[split - 1].wall
                or copy[0].wall == copy[split - 1].wall):
            return False
        offsets = [b.wall * _SECOND - a.tick for a, b in zip(rows[:split], copy[:split])]
        if max(offsets) - min(offsets) >= _SECOND:
            return False
    tail = rows[split:]
    if len({r.wall for r in tail if r.event and r.event[0] == 'xid'}) < 8:
        return False
    if any(a.wall != b.wall for a, b in zip(tail, copy[split:])):
        return False
    offsets = [r.wall * _SECOND - r.tick for r in tail]
    return max(offsets) - min(offsets) < _SECOND


def _init_clock(rows, copy):
    # Only for a third, current-boot copy of an init-only stream already
    # verified against the live kernel buffer down to the individual tick.
    if any(r.event and r.event[0] != 'init' for r in rows):
        return False
    split = next((i for i, (a, b) in enumerate(zip(rows, copy)) if a.wall == b.wall), len(rows))
    if split and (rows[split-1].tick >= 60 * _SECOND or rows[0].wall != rows[split-1].wall
                  or copy[0].wall != copy[split-1].wall or abs(rows[0].wall - copy[0].wall) >= 60):
        return False
    if len({r.wall for r in rows[split:] if r.event}) < 8:
        return False
    offsets = []
    shifted = set()
    for i in range(split, len(rows)):
        a, b = rows[i], copy[i]
        offsets.extend((a.wall * _SECOND - a.tick, b.wall * _SECOND - a.tick))
        if a.wall != b.wall:
            if abs(a.wall - b.wall) != 1 or i == len(rows)-1:
                return False
            shifted.add(i)
    # A short scheduling delay can straddle a displayed second. Require
    # both lines of an init failure to move together, never a changed tail.
    if max(offsets) - min(offsets) >= 2 * _SECOND or len(shifted)*100 > len(rows)-split:
        return False
    for i in shifted:
        j = i+1 if rows[i].event else i-1
        if (j not in shifted or not rows[max(i, j)].minor or not rows[min(i, j)].event
                or rows[i].wall != rows[j].wall or copy[i].wall != copy[j].wall):
            return False
    return True


def _aligned(primary, other, live=False):
    if not (primary.complete and other.complete) or any(
            r.packed or r.rename is not None for r in (primary, other)):
        return False
    a, b = primary.rows, other.rows
    if len(a) != len(b):
        # A saved dmesg can end early. A live dump can include extra
        # messages generated during collection. Never consume the extra tail.
        if other.section not in _DUMPS:
            return False
        a, b = a[:len(b)], b[:len(a)]
    if (any(x.tick is None or x.digest != y.digest or x.event != y.event
            or (y.tick is not None and x.tick != y.tick) for x, y in zip(a, b))
            or not any(r.event and r.event[0] == 'init' for r in a)):
        return False
    if other.section in _DUMPS:
        return all(r.tick is not None for r in b) and len({r.tick for r in a if r.event}) >= 8
    return primary.origin == other.origin and (_calibrated(a, b) or (live and _init_clock(a, b)))


class BootEvidence:
    """Stream driver messages, retaining bounded fingerprints, never whole logs."""

    def __init__(self, report):
        self.events = {e['line']: e for e in report['events'] if e['kind'] in ('xid', 'init')}
        self.section = ''
        self.run = None
        self.runs = defaultdict(list)
        self.starts = self.rows = 0
        self.host = ((report.get('server') or {}).get('host') or '').encode()
        self.short = self.host.split(b'.')[0]
        self.hosts = set()
        self.disabled = not report.get('complete') or len(self.events) > 50000

    def feed(self, n, raw):
        if self.disabled:
            return
        text = raw.strip()
        if self.section == 'dmesg':
            if b'systemd[1]: Hostname set to <' in text and len(text) <= 4096 and len(self.hosts) < 2:
                self.hosts.add(text.split(b'Hostname set to <', 1)[1].partition(b'>')[0])
            if self.run and self.run.valid and b'systemd-journald[' in text and b'Time jumped backwards' in text:
                self.run.jumps.append(len(self.run.rows))
                if len(self.run.jumps) > 1:
                    self.run.valid = False
        if self.run and (text.startswith((b'-- Boot ', b'-- Reboot')) or b'GPU reset executed:' in text):
            # An explicit reset cannot masquerade as a short saved dump.
            self.run.valid = False
        if text.startswith((b'*** ', b'___', b'-- Boot ', b'-- Reboot', b'/var/log/',
                            b'dmesg', b'journalctl')):
            header = _HEADER.fullmatch(text)
            self.section = header[1].decode('ascii') if header else ''
            self.run = None
            return
        if not self.section or (b'NVRM:' not in text and b'nvidia' not in text):
            return
        if len(text) > 4096:
            if self.run:
                self.run.valid = False
            return
        wall = tick = None
        origin = ()
        message = text
        if self.section not in _DUMPS:
            m = _WALL.match(text)
            if not m:
                if self.run and (n in self.events or b' kernel:' in text):
                    self.run.valid = False
                return
            origin = m[1], m[5]
            wall = int(m[2])*3600 + int(m[3])*60 + int(m[4])
            message = text[m.end():]
        m = _TICK.match(message)
        if m:
            tick = int(m[1]) * _SECOND + int(m[2].ljust(9, b'0'))
            message = message[m.end():]
        elif self.section in _DUMPS or message.startswith(b'[ ') or (message.startswith(b'[') and message[1:2].isdigit()):
            if self.run:
                self.run.valid = False
            return
        if not message.startswith((b'NVRM:', b'nvidia-', b'[drm')):
            return
        if message.startswith(_START):
            self.starts += 1
            # Long-lived syslogs can contain hundreds of empty driver starts.
            # Retain their order but still bound the number of messages.
            if self.starts > 512:
                self.disabled = True
                return
            self.run = _Run(self.section, origin)
            self.runs[self.section].append(self.run)
        run = self.run
        if not run or not run.valid:
            return
        if (origin != run.origin and run.rename is None and self.section in ('journalctl -b -0', 'journalctl -b 0')
                and self.short and self.short != self.host and origin == (run.origin[0], self.host)
                and run.origin[1] == self.short and run.loaded):
            run.rename = len(run.rows)
        expected = (run.origin[0], self.host) if run.rename is not None else run.origin
        if origin != expected or b'Unloading' in message:
            run.valid = False
            return
        self.rows += 1
        if self.rows > 65536:
            self.disabled = True
            return
        event = None
        e = self.events.get(n)
        if e:
            if (e.get('truncated') or e.get('structured') or run.pending
                    or e.get('section', '').rstrip(':') != self.section or not e.get('address')
                    or (e['kind'] == 'xid' and type(e.get('gpu')) is not int)
                    or e['raw'].encode() != text):
                run.valid = False
                return
            count = e.get('occurrenceCount', 1)
            event = (e['kind'], e['code'], e['address'], e.get('gpu'), e.get('boot'), count)
            if count != 1:
                end = e.get('lastLine')
                if (e['kind'] != 'init' or type(count) is not int or not 2 <= count <= 4096
                        or type(end) is not int or not n < end <= n + 4*(count-1)):
                    run.valid = False
                    return
                run.packed = True
                run.pending = (end, count-1, n, message)
        elif run.pending and b'RmInitAdapter failed!' in message:
            end, remaining, last, first = run.pending
            if (message != first or n-last > 4 or n > end or (n == end) != (remaining == 1)):
                run.valid = False
                return
            run.pending = None if n == end else (end, remaining-1, n, first)
        elif message.startswith(b'NVRM: Xid ') or b'RmInitAdapter failed!' in message:
            run.valid = False
            return
        run.add(n, message, wall, tick, event)

    def matches(self, verified=()):
        if self.disabled:
            return []
        extra = startup_matches(self.runs, self.short, self.hosts, verified)
        if self.starts > 64:
            return extra
        logs = [r for key, group in self.runs.items() if key.startswith('/var/log/')
                and key not in _DUMPS for r in group]
        live = self.runs.get('dmesg', [])
        confirmed = [r for r in logs if len(live) == 1 and len(live[0].rows) >= len(r.rows)
                     and _aligned(r, live[0])]
        candidates = defaultdict(list)
        for name, copies in self.runs.items():
            if name not in _DUMPS and not name.startswith('journalctl -b '):
                continue
            for other in copies:
                # Check uniqueness *before* considering the boot ordinal.
                possible = [r for r in logs if _aligned(r, other, live=confirmed == [r])]
                if len(possible) != 1:
                    continue
                primary = possible[0]
                current = primary is self.runs[primary.section][-1]
                if name in _DUMPS:
                    if not current or len(copies) != 1:
                        continue
                elif current != (int(name.split()[-1]) == 0):
                    continue
                candidates[primary, name if name in _DUMPS else 'boot'].append(other)
        result = []
        for (primary, kind), copies in candidates.items():
            if len(copies) != 1:
                continue
            other = copies[0]
            for a, b in zip(primary.rows, other.rows):
                if a.event:
                    result.append(dict(line=a.line, section=primary.section, otherLine=b.line,
                                       otherSection=other.section, matchingLines=min(len(primary.rows), len(other.rows)),
                                       sequence=True, method='boot' if kind == 'boot' else 'ticks'))
        return result + extra
