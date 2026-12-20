"""Inventory-only bridge candidates for known physical slot layouts."""
import re

from identity_history import valid_id

LAYOUTS = {
    'NF5468M6': (re.compile(r'CPU[01]_PE\d+_SLOT([0-7])', re.I), ('A40',)),
    'ThinkSystem SR670 V2': (re.compile(r'Slot (10|[3-9])', re.I), ('A800', 'A100')),
}


def _active(model, links):
    # (index in --status, physical port). A800 can report dense status
    # indices, whereas A100 retains the indices of inactive links.
    ports = {'A40': range(4), 'A800': (1, 3, 4, 5, 6, 7, 9, 11), 'A100': range(12)}[model]
    if set(links) != set(range(len(ports))):
        return ()
    active = tuple((i, port) for i, port in enumerate(ports) if links[i][0])
    if model == 'A100':
        # Require complete groups of four active links at both ends.
        indices = {i for i, _ in active}
        if any(len(indices.intersection(range(i, i + 4))) not in (0, 4) for i in (0, 4, 8)):
            return ()
    elif len(active) != len(ports):
        return ()
    return active


def bridge_candidates(report, status):
    if not report['complete'] or report.get('nvlinkPorts') or report.get('fabricRoutes'):
        return []
    layout = LAYOUTS.get(report['server'].get('model'))
    if not layout or not status:
        return []
    pattern, supported = layout
    slots, seen = {}, set()
    for gpu in report['gpus']:
        uuid = gpu['uuid'].lower()
        if not valid_id(uuid) or uuid in seen:
            return []
        seen.add(uuid)
        links = status.get(uuid)
        if uuid in status and links is None:
            return []
        if not links or not any(active for active, _ in links.values()):
            continue
        model = next((m for m in supported if re.search(r'\b' + m + r'\b', gpu['model'], re.I)), '')
        if not model or (model != 'A40' and 'pcie' not in gpu['model'].lower()):
            return []
        ports = _active(model, links)
        labels = gpu['pciFields'].get('slotDesignation', [])
        match = pattern.fullmatch(labels[0]['value']) if len(labels) == 1 else None
        if not ports or not match or gpu['slot'] == '冲突' or int(match[1]) in slots:
            return []
        slots[int(match[1])] = (gpu, labels[0]['evidence']['line'], links, model, ports)
    if not set(status) <= seen or len(slots) % 2:
        return []
    # The leftmost active card must pair with its immediate neighbour.
    # PCI enumeration order and switch grouping do not establish physical layout.
    active = sorted(slots)
    rows = []
    for a, b in zip(active[::2], active[1::2]):
        if b != a + 1 or slots[a][3:] != slots[b][3:] or slots[a][0]['pci'] == slots[b][0]['pci']:
            return []
        for local, other in ((a, b), (b, a)):
            gpu, line, links, _, ports = slots[local]
            peer, peer_line, peer_links, _, _ = slots[other]
            for link, (i, port) in enumerate(ports):
                rows.append(dict(address=gpu['pci'], uuid=gpu['uuid'].lower(), remote=peer['pci'],
                                 remoteUuid=peer['uuid'].lower(), link=link, remoteLink=port,
                                 slot=local, remoteSlot=other, slotLine=line, peerLine=peer_line,
                                 activeIndex=i, statusCount=len(links),
                                 statusLine=links[i][1], peerStatusLine=peer_links[i][1]))
    return rows
