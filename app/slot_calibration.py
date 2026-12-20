"""Local HGX wiring references. Hints never enter the measured topology graph."""
from datetime import datetime
from itertools import combinations, permutations
import re
from module_slots import device_type, node_id
from identity_history import valid_id


def prepare(report, evidence, snapshots=()):
    """Remember eligible inputs separately from the result of resolving positions."""
    cards = report['gpus']
    if (not evidence or not report['complete'] or len(cards) not in (6, 7, 8) or
            not all(device_type(g) for g in cards)):
        return
    # A resolver can return an empty result on contradiction. Such a case
    # must not look like a collection with no module data.
    resolved = [g.get('modulePosition', {}) for g in cards]
    refs = {k for p in resolved for k in p.get('refs', {})}
    for key, source in (('smi', 'smi'), ('probes', 'probe'), ('guids', 'fabric')):
        if evidence[key] and (source not in refs or any(not row for row in evidence[key].values())):
            return
    modules = evidence['modules']
    if modules and (len(modules) < len(cards) or not all(modules.values())):
        return
    report['calibrationInput'] = {'nodes': [modules.get(n, ('',))[0] for n in range(1, 9)] if modules else []}
    if (len(cards) == 8 and len(snapshots) == 1 and snapshots[0]['attached'] == 8
            and set(snapshots[0]['gpus']) == {g['pci'] for g in cards}
            and set(evidence['smi']) <= set(snapshots[0]['gpus'])):
        report['calibrationInput']['fullSmi'] = True

PCI = re.compile(r'[0-9a-f]{4}:[0-9a-f]{2}:[01][0-9a-f]\.[0-7]')
BRIDGES = {'root', 'outerUp', 'outerDown', 'upstream', 'downstream'}
ADDRESSES = BRIDGES | {'nic', 'outerNic', 'parentBridge', 'upperBridge', 'topBridge'}
PORTS = {k + 'Port' for k in BRIDGES}
FIELDS = ADDRESSES | PORTS | {'label', 'slot', 'branch', 'nicLabel', 'outerLabel', 'numa'}
PLATFORM = {'manufacturer', 'model', 'bios'}


def _valid(record, keys, lines):
    if not isinstance(record, dict) or not isinstance(record.get('refs'), dict):
        return False
    values = set(record) - {'refs'}
    return (bool(values) and values <= keys and values == record['refs'].keys()
            and all(isinstance(record[k], str) and 0 < len(record[k]) <= 128
                    and record[k].isprintable() and record[k] != '冲突'
                    and (k not in ADDRESSES or PCI.fullmatch(record[k]))
                    and (k not in PORTS or (k[:-4] in values and re.fullmatch('[0-9]{1,3}', record[k])
                                            and int(record[k]) <= 255))
                    and type(n) is int and 0 < n <= lines for k, n in record['refs'].items()))


def validate(report):
    """Hints are ephemeral, including when an exported report is reloaded."""
    ok = report['complete']
    if 'hostPlatform' in report and not (ok and _valid(report['hostPlatform'], PLATFORM, report['lines'])):
        report.pop('hostPlatform')
        ok = False
    for g in report['gpus']:
        g.pop('moduleHint', None)
        g.pop('moduleCandidates', None)
        if 'hostPosition' in g and (not report['complete'] or g.get('identityHistory')
                                    or not _valid(g['hostPosition'], FIELDS, report['lines'])):
            g.pop('hostPosition')
            ok = False
    data = report.get('calibrationInput')
    nodes = data.get('nodes') if isinstance(data, dict) else None
    if not (ok and type(nodes) is list and len(nodes) in (0, 8)
            and all(isinstance(g, str) and re.fullmatch(r'0x[0-9a-f]{16}', g)
                    and node_id(g) for g in nodes if g != '')
            and (not nodes or len(set(nodes) - {''}) == sum(bool(g) for g in nodes) >= len(report['gpus']))):
        report.pop('calibrationInput', None)


def collected(time):
    # Compare wall clocks only within the same zone, never by import order.
    match = re.fullmatch(r'(?:[A-Z][a-z]{2}\s+)?([A-Z][a-z]{2})\s+(\d{1,2})\s+'
                         r'(\d\d?):(\d\d):(\d\d)(?: (AM|PM))?(?: ([A-Z]{2,6}|[+-]\d{4}))? (\d{4})', time)
    if not match:
        # Locale used by French Linux bug reports.
        fr = re.fullmatch(r'[a-zéû.]+ +(\d\d?) +([a-zéû]+)\.? +(\d{4}) +(\d\d:\d\d:\d\d) +([A-Z]{2,6})', time)
        months = 'janv févr mars avril mai juin juil août sept oct nov déc'.split()
        if fr and fr[2] in months:
            try:
                return fr[5], datetime(int(fr[3]), months.index(fr[2])+1, int(fr[1]), *map(int, fr[4].split(':')))
            except ValueError:
                return None
    if match:
        month, day, hour, minute, sec, period, zone, year = match.groups()
        h = int(hour)
        if period:
            if not 1 <= h <= 12:
                return None
            h = h % 12 + 12 * (period == 'PM')
        try:
            m = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split().index(month) + 1
            return zone, datetime(int(year), m, int(day), h, int(minute), int(sec))
        except ValueError:
            return None


def _serial(value):
    if isinstance(value, str) and re.fullmatch(r'[\w.-]{6,64}', value) and len(set(value)) >= 4:
        if not re.search(r'unknown|default|invalid|serial|redact|xxxx|none|placeholder|sample|notavailable|12345678', value, re.I):
            return value.casefold()
    return ''


def profile(report):
    """Compact index of local primary evidence, independent of presentation hints."""
    platform = report.get('hostPlatform', {})
    server = report['server']
    time = server.get('time')
    when = collected(time) if isinstance(time, str) else None
    if not (when and report.get('contentSha256') and report['complete'] and len(report['gpus']) in (6, 7, 8) and 'calibrationInput' in report
            and platform.get('model') and platform.get('bios') and not report.get('identityArchive')):
        return
    nodes = tuple(report['calibrationInput']['nodes'])
    cards = sorted(report['gpus'], key=lambda g: g['pci'])
    paths, devices, slots, families = [], [], [], set()
    for g in cards:
        host = g.get('hostPosition', {})
        if (not isinstance(g.get('pci'), str) or not PCI.fullmatch(g['pci']) or not host.get('downstream')
                or not host.get('upstream') or g.get('identityHistory') or g.get('status') == '有冲突'
                or '冲突' in (g.get('slot'), g.get('sn'), g.get('uuid'))):
            return
        models = [g.get('model', '')] + [r['value'] for r in g['pciFields'].get('pci_model', [])]
        family = {f for f, pat in [('B200', r'\bB200\b|10de:2901'), ('B300', r'\bB300\b|10de:3182')]
                  if any(re.search(pat, v, re.I) for v in models)}
        if len(family) != 1:
            return
        families.update(family)
        paths.append((g['pci'], *(host.get(k, '') for k in sorted(FIELDS))))
        uid = g.get('uuid', '').lower()
        devices.append(uid if valid_id(uid) else '')
        position = g.get('modulePosition', {})
        if position.get('kind') in ('inferred', 'board'):
            return
        slot = position.get('slot')
        if slot and nodes and position.get('nodeGuid') and position['nodeGuid'] != nodes[slot-1]:
            return
        slots.append(slot)
    if (len(families) != 1 or len({p[0] for p in paths}) != len(cards) or
            len({g['hostPosition']['downstream'] for g in cards}) != len(cards) or
            (any(devices) and (not all(devices) or len(set(devices)) != len(cards)))):
        return
    # A redaction tool may generate the very same placeholders in unrelated logs.
    if any(d.startswith('gpu-00000000-0000-') for d in devices):
        return
    counts = report.get('smiCounts', [])
    if not isinstance(counts, list) or any(type(n) is not int or n != len(cards) for n in counts):
        return
    smi = tuple(slot if 'smi' in g.get('modulePosition', {}).get('refs', {}) else None
                for g, slot in zip(cards, slots))
    live = all(g.get('modulePosition', {}).get('kind') in ('direct', 'verified') for g in cards)
    serial = _serial(server.get('sn'))
    # Do not learn a portable template from anonymous probes or partial labels.
    template = bool(platform.get('manufacturer') and all(devices)
                    and len({g['hostPosition'].get('label') or g['hostPosition'].get('branch')
                             or g['hostPosition'].get('slot') for g in cards} - {None, ''}) == len(cards))
    return dict(layout=(tuple(platform.get(k, '').casefold() for k in sorted(PLATFORM)),
                        next(iter(families)), tuple(paths)),
                devices=tuple(devices), nodes=nodes, serial=serial, slots=tuple(slots),
                smi=smi, snapshot=bool(counts), when=when, time=time, live=live, template=template, digest=report.get('contentSha256'))


def shared(a, b):
    return any((set(a[k]) & set(b[k])) - {''} for k in ('nodes', 'devices')) or (
        a['serial'] and a['serial'] == b['serial'])


def consistent(a, b):
    return all(not x or not y or x == y for x, y in zip(a, b))


def single_machine(report):
    """Non-persistent last resort on one complete eight-GPU SMI snapshot."""
    cards = report['gpus']
    if (not report['complete'] or len(cards) != 8 or report.get('smiCounts') != [8]
            or report.get('calibrationInput', {}).get('fullSmi') is not True
            or report.get('identityArchive') or any(g.get('moduleHint') for g in cards)):
        return
    models, devices, addresses, slots = set(), set(), set(), set()
    unresolved = []
    for gpu in cards:
        uid = gpu.get('uuid', '').lower()
        model = gpu.get('model', '')
        if (not valid_id(uid) or uid.startswith('gpu-00000000-') or not PCI.fullmatch(gpu['pci'])
                or gpu.get('identityHistory') or gpu.get('status') != '已读取'
                or not re.search(r'\bB[23]00\b', model, re.I)):
            return
        devices.add(uid)
        models.add(model.casefold())
        addresses.add(gpu['pci'])
        position = gpu.get('modulePosition')
        if not position:
            unresolved.append(gpu)
        elif position['kind'] in ('direct', 'verified') and 'smi' in position['refs']:
            slots.add(position['slot'])
        else:
            return
    if (len(models) != 1 or len(devices) != 8 or len(addresses) != 8 or
            len(slots) + len(unresolved) != 8 or len(unresolved) not in (1, 2)):
        return
    free = sorted(set(range(1, 9)) - slots)
    if len(free) == 1:
        unresolved[0]['moduleHint'] = dict(kind='snapshot', slot=free[0], anchors=7)
    else:
        for gpu in unresolved:
            gpu['moduleCandidates'] = free


def suggest(report, current, references):
    """Transfer only position hints. Never use a hint as an identity or a new reference."""
    if not current or all(current['slots']):
        return
    local, remote = [], []
    for old in references:
        if not old or not all(old['slots']) or old['digest'] == current['digest']:
            continue
        if shared(current, old):
            zone, stamp = old['when']
            if zone != current['when'][0] or stamp >= current['when'][1]:
                continue
            if (old['layout'] != current['layout'] or old['serial'] != current['serial']
                    or old['devices'] != current['devices']
                    or (old['nodes'] and current['nodes'] and old['nodes'] != current['nodes'])):
                return
            if all(old['devices']) or (old['nodes'] and old['nodes'] == current['nodes']):
                local.append(old)
        elif (current['template'] and old['template'] and old['live']
              and current['layout'][:2] == old['layout'][:2]):
            remote.append(old)
    cards = sorted(report['gpus'], key=lambda g: g['pci'])
    if local:
        if len({r['slots'] for r in local}) != 1:
            return
        latest = max(local, key=lambda r: r['when'][1])
        if consistent(current['slots'], latest['slots']):
            for g, slot in zip(cards, latest['slots']):
                if 'modulePosition' not in g:
                    g['moduleHint'] = dict(kind='local', slot=slot, time=latest['time'], count=1)
    elif remote:
        template(cards, current, remote)


def template(cards, current, references):
    # Holes may differ across all three hosts. Check each shared path, then
    # require six exact target matches across the combined layout.
    paths = {p[0]: p for p in current['layout'][2]}
    original = set(paths)
    known = {p: slot for p, slot in zip(paths, current['slots']) if slot}
    observations = []
    votes = {p: [] for p in paths}
    for old in references:
        previous = old['layout'][2]
        layout = {p[0]: p for p in previous}
        common = original & layout.keys()
        if len(original | layout.keys()) > 8 or any(paths[p] != layout[p] for p in common):
            continue
        observations.append(old)
        for p, slot in zip(layout, old['slots']):
            if paths.setdefault(p, layout[p]) != layout[p] or known.setdefault(p, slot) != slot:
                return
            if p in votes:
                votes[p].append(old)
    downstream = 1 + sorted(FIELDS).index('downstream')
    if (len(paths) > 8 or len({path[downstream] for path in paths.values()}) != len(paths)
            or len(set(known.values())) != len(known) or sum(bool(rows) for rows in votes.values()) < 6):
        return
    for g in cards:
        rows = votes[g['pci']]
        if 'modulePosition' in g or len(rows) < 2:
            continue
        first = rows[0]
        other = next((r for r in rows[1:] if independent(first, r)), None)
        if other:
            g['moduleHint'] = dict(kind='template', slot=known[g['pci']], count=2,
                                   time=first['time'], otherTime=other['time'])
    if any(not g.get('modulePosition') and not g.get('moduleHint') for g in cards):
        constraints(cards, current, known, observations)


def solve(paths, fixed, inventories):
    """Use unordered live module sets. Never bind a singleton by its own lookup."""
    if len(paths) != 8 or not 6 <= len(fixed) <= 7 or not fixed.keys() <= paths:
        return []
    free = sorted(paths - fixed.keys())
    slots = set(range(1, 9)) - set(fixed.values())
    if len(free) != len(slots):
        return []
    solutions = []
    for order in permutations(sorted(slots)):
        assignment = fixed | dict(zip(free, order))
        if all({assignment[p] for p in visible} == modules for visible, modules in inventories):
            solutions.append(assignment)
    return solutions


def independent(a, b):
    return a['digest'] != b['digest'] and not shared(a, b)


def constraints(cards, current, measured, observations):
    # A complete SMI snapshot provides an unordered set, even when its FM
    # history mentions additional (now absent) GPUs. A partial target can
    # supply its own direct anchors but cannot supply a full module set.
    if not current['snapshot'] or not observations:
        return
    target = {p[0] for p in current['layout'][2]}
    groups = {}
    for row in observations:
        if row['snapshot'] and row['smi'] == row['slots']:
            visible = frozenset(p[0] for p in row['layout'][2])
            groups.setdefault(visible, []).append(row)
    # First try two independent inventories that cover the whole baseboard.
    # At most 37 distinct subsets of six to eight paths on an eight-way board.
    proofs = []
    for a, b in combinations(groups, 2):
        if len(a | b) != 8 or len(a & b) < 6:
            continue
        pair = next(((x, y) for x in groups[a] for y in groups[b] if independent(x, y)), None)
        if pair:
            proofs.append((a & b, [(a, pair[0]), (b, pair[1])]))
    direct = {p[0]: s for p, s in zip(current['layout'][2], current['smi']) if s}
    if len(direct) >= 6:
        for visible, rows in groups.items():
            if len(visible | target) == 8 and len(visible & direct.keys()) >= 6:
                proofs.append((direct.keys(), [(visible, rows[0])]))
    for anchors, sources in sorted(proofs, key=lambda x: -len(x[0])):
        fixed = {p: measured[p] for p in anchors} | direct
        inventories = [(visible, set(r['slots'])) for visible, r in sources]
        solutions = solve(target.union(*(v for v, _ in sources)), fixed, inventories)
        if not solutions:
            continue
        for g in cards:
            if 'modulePosition' in g or 'moduleHint' in g:
                continue
            pci = g['pci']
            possible = {s[pci] for s in solutions}
            if len(possible) == 1:
                slot, = possible
                # A sole observation may veto but never select a solution.
                if measured.get(pci, slot) != slot:
                    continue
                g.pop('moduleCandidates', None)
                g['moduleHint'] = dict(kind='constraint', slot=slot, anchors=len(fixed),
                                       count=len(sources), time=sources[0][1]['time'],
                                       otherTime=sources[1][1]['time'] if len(sources) > 1 else '')
            else:
                g['moduleCandidates'] = sorted(possible)
