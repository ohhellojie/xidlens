"""Leave one machine out. Count only observed SMI positions as the answer."""
import argparse
import gzip
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from replay_fabric import mask, parser
from report_data import normalize_report
from slot_calibration import profile, suggest, shared, single_machine


def read(path):
    report, = parser.analyze(path)
    normalize_report(report)
    if not report['complete']:
        raise ValueError('Incomplete input')
    return report


def withheld(path, hide_slot=None):
    with TemporaryDirectory() as folder:
        intermediate = Path(folder) / 'ports.gz'
        blind = Path(folder) / 'masked.log.gz'
        mask(path, intermediate)
        with gzip.open(intermediate, 'rb') as src, gzip.open(blind, 'wb', 1) as dst:
            for row in src:
                module = b'Module Id' in row
                if module and hide_slot is not None:
                    found = re.fullmatch(rb'Module Id\s*:\s*([1-8])', row.strip())
                    module = not found or int(found[1]) == hide_slot
                if module or any(key in row for key in (b'GPU Probe', b'GPU probe', b'pciInfo',
                                                         b'GPU Fabric GUID', b'GPU PDI')):
                    row = b'\n'
                dst.write(row)
        report = read(blind)
    # Exclude firmware guesses and the parser's separate FM elimination.
    # Both can survive a partial mask but neither is an SMI observation.
    for gpu in report['gpus']:
        if gpu.get('modulePosition', {}).get('kind') in ('board', 'inferred'):
            gpu.pop('modulePosition')
    if hide_slot is not None:
        for gpu in report['gpus']:
            p = gpu.get('modulePosition')
            if p and (p['slot'] == hide_slot or 'smi' not in p['refs']):
                raise ValueError('Another module source survived the partial mask')
    elif any('modulePosition' in g for g in report['gpus']):
        raise ValueError('Unexpected position after masking')
    return report


def score(target, truth, others):
    current = profile(target)
    # Exclude other captures of this machine, not just this file.
    if current:
        suggest(target, current, [r for r in others if r and not shared(current, r)])
    single_machine(target)
    guesses = {g['pci']: g['moduleHint']['slot'] for g in target['gpus'] if g.get('moduleHint')}
    matches = guesses.keys() & truth.keys()
    correct = sum(guesses[k] == truth[k] for k in matches)
    kinds = [g['moduleHint']['kind'] for g in target['gpus'] if g.get('moduleHint')]
    return dict(reference=len(truth), correct=correct, wrong=len(matches)-correct,
                template=kinds.count('template'), constraint=kinds.count('constraint'),
                snapshot=kinds.count('snapshot'),
                ambiguous=sum(bool(g.get('moduleCandidates')) for g in target['gpus']),
                missing=len(truth)-len(matches), unverified=len(guesses)-len(matches))


def isolated(path, hide_slot=None):
    """One report only. Count traceable PCI paths separately from module matches."""
    original = read(path)
    answers = {g['pci']: g['modulePosition']['slot'] for g in original['gpus']
               if 'smi' in g.get('modulePosition', {}).get('refs', {})}
    if hide_slot is not None:
        answers = {p: slot for p, slot in answers.items() if slot == hide_slot}
        if not answers:
            raise ValueError('Requested module not present in SMI capture')
    target = withheld(path, hide_slot)
    if target['lines'] != original['lines']:
        raise ValueError('Mask changed line count')
    hosts = [g.get('hostPosition', {}) for g in target['gpus'] if g['pci'] in answers]
    return dict(**score(target, answers, []),
                paths=sum(bool(h.get('upstream') or h.get('upperBridge')) for h in hosts),
                cascade=sum('outerUp' in h for h in hosts), numa=sum('numa' in h for h in hosts))


def replay(paths):
    profiles, truths = [], []
    for path in paths:
        report = read(path)
        profiles.append(profile(report))
        truths.append({g['pci']: g['modulePosition']['slot'] for g in report['gpus']
                       if 'smi' in g.get('modulePosition', {}).get('refs', {})})
    for i, path in enumerate(paths):
        yield dict(case=i+1, **score(withheld(path), truths[i], profiles[:i]+profiles[i+1:]))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('logs', nargs='+', type=Path)
    modes = cli.add_mutually_exclusive_group()
    modes.add_argument('--single', action='store_true', help='No other reports, hide all module numbers')
    modes.add_argument('--hide-slot', type=int, choices=range(1, 9),
                       help='No other reports, hide only this SMI module and all probe bindings')
    args = cli.parse_args()
    rows = replay(args.logs)
    if args.single or args.hide_slot:
        rows = (dict(case=i, **isolated(p, args.hide_slot)) for i, p in enumerate(args.logs, 1))
    for row in rows:
        print(json.dumps(row), flush=True)
