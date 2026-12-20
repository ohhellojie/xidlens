"""Compare two disjoint sources of host location evidence in one text report.

Both views get PCI class headers and Express port roles, never the other
view's parent edges or labels. A match is corroboration within this report,
not a measurement of HGX module numbers or an independent machine.
"""
import argparse
from collections import Counter
import gzip
import io
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import parser


HEADER = re.compile(rb'^(?:[\da-f]{4,8}:)?[\da-f]{2}:[\da-f]{2}\.[0-7]\s+', re.I)
TREE = re.compile(rb'^[ |+\\-]*(?:\[(?:[\da-f]{4,8}:)?[\da-f]{2}\]|[+\\]-[\da-f]{2}\.[0-7])', re.I)
KEYS = ('label', 'upstream', 'downstream', 'nic', 'nicLabel')
PCI = rb'[\da-f]{4}:[\da-f]{2}:[\da-f]{2}\.[0-7]'
SYSFS = re.compile(rb'/sys/devices/pci[\da-f]{4}:[\da-f]{2}((?:/' + PCI + rb'){3,})(?=/|$)', re.I)


def sources(stream):
    tree, bus = [], []
    type9 = False
    for number, line in enumerate(stream, 1):
        if line.startswith(b'Handle '):
            type9 = b'DMI type 9,' in line
            if type9:
                tree.append((number, line))
        elif line.startswith(b'*** '):
            type9 = False
        elif type9 and line.strip().startswith((b'Designation:', b'Bus Address:', b'System Slot Information')):
            tree.append((number, line))
        elif HEADER.match(line) or (b'Express' in line and line.lstrip().startswith(b'Capabilities:')):
            type9 = False
            bus.append((number, line))
            tree.append((number, line))
        elif TREE.match(line):
            tree.append((number, line))
        elif line.lstrip().startswith((b'Bus: primary=', b'DeviceName:')):
            bus.append((number, line))
        if len(tree) + len(bus) > 150000:
            raise ValueError('Too many PCI records in input')
    return tree, bus


def view(rows, tree):
    stream = io.BytesIO(b''.join(line for _, line in rows))
    raw = parser.Parser('pci.log').parse(stream)
    if not raw['complete']:
        raise ValueError('Incomplete PCI inventory')
    if (not tree and (raw['dmi_slots'] or raw['diagnostic_collector']['tree_paths'])):
        raise ValueError('Unmasked SMBIOS or tree')
    if tree and any('deviceName' in n['fields'] or any(x['origin'] != 'lspci -t'
                    for x in n['fields'].get('secondary', [])) for n in raw['pci_nodes'].values()):
        raise ValueError('Unmasked device name or bridge bus')
    values = {}
    for gpu in parser.convert(raw)['gpus']:
        p = gpu.get('hostPosition', {})
        for field in KEYS:
            if field in p:
                values[gpu['pci'], field] = p[field].casefold(), rows[p['refs'][field]-1][0]
    return values


def replay(source):
    with source.open('rb') as f:
        compressed = f.read(2) == b'\x1f\x8b'
    with (gzip.open(source, 'rb') if compressed else source.open('rb')) as f:
        tree, bus = sources(f)
    a, b = view(tree, True), view(bus, False)
    result = {key: Counter() for key in KEYS}
    for key in a.keys() | b.keys():
        counts = result[key[1]]
        if key not in a or key not in b:
            counts['treeOnly' if key in a else 'busOnly'] += 1
        else:
            if a[key][1] == b[key][1]:
                raise ValueError('Shared evidence line')
            counts['paired'] += 1
            counts['agree' if a[key][0] == b[key][0] else 'disagree'] += 1
    return result


def replay_kernel(source):
    """Compare dmesg parents with separate path strings, including failed sysfs reads.

    A sysfs path corroborates the PCI route only. It cannot establish a physical
    slot number or prove that the requested attribute was readable.
    """
    with source.open('rb') as f:
        compressed = f.read(2) == b'\x1f\x8b'
    inputs, paths = [], {}
    with (gzip.open(source, 'rb') if compressed else source.open('rb')) as stream:
        for line in stream:
            if b'/sys/devices/pci' in line:
                for m in SYSFS.finditer(line):
                    parts = m[1].decode('ascii').lower().split('/')
                    paths.setdefault(parts[-1], set()).add((parts[-3], parts[-2]))
            elif (line.startswith(b'[') and (b'PCI bridge to [bus ' in line or b' class 0x' in line
                                            or b'pciehp: Slot #' in line)
                  or re.fullmatch(rb'GPU (?:[\da-f]{4})?' + PCI + rb'\s*', line, re.I)):
                inputs.append(line)
    raw = parser.Parser('dmesg.log').parse(io.BytesIO(b''.join(inputs)))
    if not raw['complete'] or raw['diagnostic_collector']['paths'] or raw['pci_nodes']:
        raise ValueError('Incomplete or contaminated kernel replay')
    report = parser.convert(raw)
    result = {key: Counter() for key in ('upstream', 'downstream')}
    for gpu in report['gpus']:
        refs = paths.get(gpu['pci'], set())
        for i, key in enumerate(result):
            predicted = gpu.get('hostPosition', {}).get(key)
            if len(refs) != 1:
                if predicted:
                    result[key]['unverified'] += 1
            elif not predicted:
                result[key]['missing'] += 1
            else:
                result[key]['paired'] += 1
                result[key]['agree' if predicted == next(iter(refs))[i] else 'disagree'] += 1
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--kernel', action='store_true', help='Compare dmesg switch edges against sysfs paths')
    cli.add_argument('logs', nargs='+', type=Path)
    args = cli.parse_args()
    run = replay_kernel if args.kernel else replay
    for number, path in enumerate(args.logs, 1):
        print(json.dumps(dict(case=number, **run(path))), flush=True)
