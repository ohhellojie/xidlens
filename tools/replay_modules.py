"""Blind HGX module replay. Only aggregates leave the process."""
import argparse
import gzip
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from replay_fabric import parser
from report_data import normalize_report


def mask(source, output, method):
    """Collect reference rows separately, withholding every copy of the PCI answer."""
    truth = {}
    with source.open('rb') as raw:
        compressed = raw.read(2) == b'\x1f\x8b'
    with (gzip.open(source, 'rb') if compressed else source.open('rb')) as src, gzip.open(output, 'wb', 1) as dst:
        links = False
        for row in src:
            if b'received GPU Probe Request' in row and b'status 0, nodeId 0,' in row:
                m = re.search(rb'gpuGuid (0x[\da-fA-F]+), .*?pciInfo (0x[\da-fA-F]+), UUID .*?, moduleId ([0-7]),', row)
                if m:
                    bus = int(m[2], 16)
                    if not bus or bus & 255 > 31:
                        raise ValueError('Unsupported PCI encoding')
                    key = f'{bus >> 16:04x}:{bus >> 8 & 255:02x}:{bus & 255:02x}.0'
                    expected = int(m[3])+1, int(m[1], 16)
                    if truth.setdefault(key, expected) != expected:
                        raise ValueError('Ambiguous reference')
            if b'START_LINKS' in row:
                links = True
            if links:
                links = b'END_LINKS' not in row
                row = b'\n'
            elif (b'GPU Fabric GUID' in row or b'GPU PDI' in row or b'GPU Probe Response' in row or
                  (method == 'module' and b'GPU Probe Request' in row) or
                  (method == 'uuid' and b'Module Id' in row)):
                row = b'\n'
            elif b'pciInfo ' in row:
                row = re.sub(rb'pciInfo [^,]+, ', b'', row)
            dst.write(row)
    if links or not truth or len(set(truth.values())) != len(truth):
        raise ValueError('Missing or invalid module reference')
    return truth


def replay(source, method):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / 'masked.log.gz'
        truth = mask(source, path, method)
        report, = parser.analyze(path)
        normalize_report(report)
    if not report['complete']:
        raise ValueError('Incomplete replay')
    pred = {}
    history = 0
    for g in report['gpus']:
        p = g.get('modulePosition')
        if not p:
            continue
        if 'fabric' in p['refs'] or (method == 'module' and 'probe' in p['refs']) or (
                method == 'uuid' and ('smi' in p['refs'] or 'uuid' not in p['refs'])):
            raise ValueError('Unmasked identity')
        pred[g['pci']] = (p['slot'], int(p['nodeGuid'] or '0', 16))
        history += p['kind'] == 'history'
    common = truth.keys() & pred.keys()
    correct = sum(pred[k] == truth[k] for k in common)
    return dict(method=method, reference=len(truth), correct=correct, wrong=len(common)-correct,
                history=history, missing=len(truth)-len(common), unverified=len(pred)-len(common))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('logs', nargs='+', type=Path)
    for number, path in enumerate(cli.parse_args().logs, 1):
        for method in ('module', 'uuid'):
            print(json.dumps(dict(case=number, **replay(path, method))), flush=True)
