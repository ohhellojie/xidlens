"""Additional boot proofs. Never infer duplicates within one source."""
from collections import Counter

from identity_history import valid_id

_SECOND = 1_000_000_000
_SYSTEM = ('/var/log/messages', '/var/log/kern.log', '/var/log/syslog')
_CURRENT = ('journalctl -b -0', 'journalctl -b 0')


def _same(a, b):
    return (a.digest == b.digest and a.event == b.event
            and (a.tick is None or b.tick is None or a.tick == b.tick))


def _pairs(primary, other, method):
    count = min(len(primary.rows), len(other.rows))
    for a, b in zip(primary.rows, other.rows):
        if a.event:
            link = dict(line=a.line, section=primary.section, otherLine=b.line,
                        otherSection=other.section, matchingLines=count, sequence=True, method=method)
            if a.event[-1] > 1:
                link['occurrences'] = a.event[-1]
            yield link


def _xids(run):
    return [i for i, r in enumerate(run.rows) if r.event and r.event[0] == 'xid']


def _identity(run, index):
    address = run.rows[index].event[2]
    return valid_id(run.identities.get(address, ''))


def _clock(log, journal, kernel, short, hosts):
    # Require three independent copies of the *whole* current run. Resolve
    # a short name only from the report header and the kernel's hostname.
    a, b, c = log.rows, journal.rows, kernel.rows
    if (not all(r.complete for r in (log, journal, kernel)) or len(a) != len(b) or len(a) != len(c)
            or hosts != {short} or log.origin != journal.origin or log.origin[1] != short
            or len(kernel.jumps) != 1 or journal.rename is None
            or any(not _same(x, y) or not _same(x, z) or not _same(y, z) or x.wall != y.wall
                   or z.tick is None for x, y, z in zip(a, b, c))):
        return False
    split = kernel.jumps[0]
    if (split < 2 or split != journal.rename or _xids(log) != [split+2]
            or split+1 not in log.serial or not _identity(log, split+2)
            or any(r.event for r in a[:split])):
        return False
    if any(r.event and r.event[2:5] != a[split+2].event[2:5] for r in a[split:]):
        return False
    before = [x.wall * _SECOND - z.tick for x, z in zip(a[:split], c[:split])]
    after = a[split].wall*_SECOND - c[split].tick
    if max(before)-min(before) >= _SECOND or after >= min(before)-_SECOND:
        return False
    # Wall times have whole-second precision. Compare successive intervals,
    # never fit one average offset through a time correction.
    gaps = set()
    for i in range(split+1, len(a)):
        delta = a[i].wall - a[i-1].wall
        if abs(delta*_SECOND - (c[i].tick - c[i-1].tick)) >= _SECOND:
            return False
        if delta > 1:
            gaps.add(delta)
    return len(gaps) >= 4


def _fingerprint(run, i):
    # Include the diagnostic dump through the actual adapter failure.
    # Identical dumps may be produced hundreds of times in a single boot.
    rows = run.rows
    if i+1 not in run.dumps:
        return None
    for j in range(i+2, min(i+129, len(rows))):
        if rows[j].event:
            if rows[j].event[0] == 'init' and rows[i].event[2:5] == rows[j].event[2:5] and j-i >= 16:
                return tuple(r.digest for r in rows[i:j+1])
            break
    return None


def _prefix(log, journal, frequencies, anchors):
    a, b = log.rows, journal.rows
    if (not log.complete or not journal.complete or log.packed or journal.packed
            or journal.rename is not None or log.origin != journal.origin
            or len(a) > len(b) or not a[-1].minor
            or any(x.tick is None or not _same(x, y) for x, y in zip(a, b))):
        return False
    xs = _xids(log)
    if len(xs) < 5 or not _identity(log, xs[0]):
        return False
    signature = _fingerprint(log, xs[0])
    if not signature or frequencies[signature] != 1:
        return False
    # Existing verified pairs pin the boot and ordinal even if the journal
    # continues after syslog stopped. Never pair any event beyond the prefix.
    if (any((a[i].line, b[i].line) not in anchors or a[i].wall != b[i].wall for i in xs[1:])
            or len({a[i].wall for i in xs[1:]}) != len(xs)-1
            or (len(b) > len(a) and b[len(a)].wall <= a[-1].wall)):
        return False
    end = xs[0] + len(signature)
    if (a[0].wall != a[end-1].wall or b[0].wall == b[end-1].wall
            or a[end-1].tick >= 60*_SECOND or b[end-1].wall >= a[end-1].wall):
        return False
    offsets = [y.wall*_SECOND-x.tick for x, y in zip(a[:end], b[:end])]
    if max(offsets)-min(offsets) >= _SECOND:
        return False
    # The first later verified Xid must agree with the boot clock, too.
    i = xs[1]
    offset = b[i].wall*_SECOND-a[i].tick
    if not min(offsets)-_SECOND < offset < max(offsets)+_SECOND:
        return False
    return all(x.wall == y.wall for x, y in zip(a[i:], b[i:]))


def _archive(log, saved, live):
    a, b, c = log.rows, saved.rows, live.rows
    if (not saved.complete or not live.complete or saved.packed or live.packed
            or not _xids(saved) or len(b) > len(a) or len(c) != len(a)):
        return False
    return all(x.tick is not None and x.tick == y.tick and _same(x, y)
               for copy in (b, c) for x, y in zip(a, copy))


def startup_matches(runs, short, hosts, verified):
    logs = [r for name in _SYSTEM for r in runs.get(name, ())]
    live = runs.get('dmesg', [])
    current = [r for name in _CURRENT for r in runs.get(name, ())]
    result = []
    if len(current) == len(live) == 1 and current[0].rename is not None:
        matches = [r for r in logs if _clock(r, current[0], live[0], short, hosts)]
        if len(matches) == 1 and matches[0] is runs[matches[0].section][-1]:
            for other in (current[0], live[0]):
                result.extend(_pairs(matches[0], other, 'clock'))
    if not verified or not any(r.dumps for r in logs):
        return result
    anchors = {(m['line'], m['otherLine']) for m in verified}
    anchors |= {(b, a) for a, b in anchors}
    frequencies = Counter(_fingerprint(r, i) for r in logs for i in _xids(r))
    saved = runs.get('/var/log/dmesg', [])
    for name, copies in runs.items():
        if not name.startswith('journalctl -b ') or len(copies) != 1:
            continue
        journal = copies[0]
        ordinal = -int(name.split()[-1])
        candidates = [group[-1-ordinal] for key, group in runs.items()
                      if key in _SYSTEM and 0 <= ordinal < len(group)]
        matches = [r for r in candidates if _prefix(r, journal, frequencies, anchors)]
        if len(matches) != 1:
            continue
        log = matches[0]
        result.extend(_pairs(log, journal, 'startup'))
        if (not ordinal and len(saved) == len(live) == 1
                and _archive(log, saved[0], live[0])):
            result.extend(_pairs(log, saved[0], 'archive'))
    return result
