"""Replay a local NVIDIA bug report with the remote-port query withheld.

Only report aggregate counts. No raw lines, UUIDs, serial numbers or file names
are written to the result. Requires Python and Node, as in the project tests.
"""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))

import parser
from diagnostics import RemoteLinks
from xid_mirrors import find_mirrors


def mask(source, output):
    """Blank entire query sections, including headers, while retaining line numbers."""
    active = links = False
    with source.open('rb') as f:
        compressed = f.read(2) == b'\x1f\x8b'
    with (gzip.open(source, 'rb') if compressed else source.open('rb')) as f, gzip.open(output, 'wb', 1) as dst:
        for line in f:
            row = line.strip()
            if row == b'START_LINKS':
                links = True
            if links:
                dst.write(b'\n')
                links = row != b'END_LINKS'
                continue
            if b'nvidia-smi' in row and RemoteLinks.command.fullmatch(row.decode('ascii', 'ignore')):
                active = True
            elif active and row and not row.startswith((b'GPU ', b'Link ', b'Unable to determine', b'Error ', b'Failed ')):
                active = False
            if active or (b'Remote' in row and re.search(rb'Remote Device\s+\S+:\s*Link\s+\d+', row, re.I)):
                line = b'\n'
            dst.write(line)
    if links:
        raise ValueError('Incomplete NVLSM link table')


def analyze(path, blind):
    reports = parser.analyze(path)
    if len(reports) != 1 or not reports[0]['complete']:
        raise ValueError('Expected a single complete report')
    report = reports[0]
    if blind and (report.get('nvlinkPorts') or any(r['kind'] == 'measured' for r in report.get('subnetRoutes', []))):
        raise ValueError('Masking failed')
    report['input'] = {'name': path.name}
    report['revision'] = 2
    report['xidMirrors'] = find_mirrors(report, path)
    result = subprocess.run(['node', '--input-type=module', '-e', ANALYSIS, 'blind' if blind else 'direct'], cwd=ROOT,
                            input=json.dumps(report).encode(), capture_output=True, check=True)
    return json.loads(result.stdout)


ANALYSIS = """
import fs from 'node:fs';
import {eventView} from './frontend/src/lib/analysis.js';
import {analyzeSequences} from './frontend/src/lib/incidents.js';
import {portInventory} from './frontend/src/lib/faultLocation.js';
const report = eventView(JSON.parse(fs.readFileSync(0, 'utf8')));
const {processes} = analyzeSequences(report);
const rows = report.nvlinkPorts?.length ? report.nvlinkPorts : [...portInventory(report).values()].flat();
const blind = process.argv[1] === 'blind';
// Only a current table can serve as a reference. Historical GUIDs without
// PCI bindings and slot inferences are never their own ground truth.
const inventory = rows.filter(r => blind || r.line).map(r =>
  [r.uuid?.toLowerCase() ?? r.card?.uuid ?? r.nodeGuid, r.link, r.remote ?? r.switch, r.remoteLink ?? r.port]);
const traces = processes.filter(p => p.kind === 'fabric').flatMap(p =>
  (p.location?.traces || []).map(t =>
    [p.steps[0].line, t.address, t.link, t.route?.remote ?? (blind ? t.candidate?.fm.address ?? t.history?.switch : null),
     t.route?.remoteLink ?? (blind ? t.candidate?.fm.link ?? t.history?.port : null)]));
console.log(JSON.stringify({inventory, traces, lines:report.lines,
  xids:report.events.filter(e=>e.kind==='xid').map(e=>[e.line,e.code])}));
"""


def compare(actual, predicted):
    def index(rows):
        pairs = {}
        for *parts, address, link in rows:
            if address is None:
                continue
            key = tuple(parts)
            if key in pairs and pairs[key] != (address, link):
                raise ValueError('Conflicting reference or prediction')
            pairs[key] = (address, link)
        return pairs

    ref, pred = index(actual), index(predicted)
    common = ref.keys() & pred.keys()
    correct = sum(ref[k] == pred[k] for k in common)
    return Counter(reference=len(ref), correct=correct, wrong=len(common) - correct,
                   missing=len(ref) - len(common), unverified=len(pred) - len(common))


def replay(source):
    with TemporaryDirectory() as tmp:
        masked = Path(tmp) / 'blind.log.gz'
        mask(source, masked)
        predicted = analyze(masked, True)
    actual = analyze(source, False)
    if any(predicted[key] != actual[key] for key in ('xids', 'lines')):
        raise ValueError('Masking changed Xids or source line numbers')
    return {key: compare(actual[key], predicted[key]) for key in ('inventory', 'traces')}


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('logs', nargs='+', type=Path)
    for number, path in enumerate(cli.parse_args().logs, 1):
        print(json.dumps(dict(case=number, **replay(path))), flush=True)
