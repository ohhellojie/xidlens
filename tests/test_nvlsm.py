from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from nvlsm import Subnet
from report_data import subnet_routes

G = '0x0000000000001000'
S = '0x0000000000003000'
A = '0000:41:00.0'
U = 'GPU-12345678-1234-1234-1234-123456789000'
REPORT = dict(complete=True, gpu_inventory={A: dict(fields={'uuid': [dict(value=U)]})})


def dump(name, rows):
    marker = '*** nvlsm-bug-report: {} file /var/log/' + name
    return [marker.format('start'), *rows, marker.format('end')]


def sample(table=None, back=True):
    sm = ['START_SWITCHES', S, 'END_SWITCHES', 'START_GPU_NODES', G, 'END_GPU_NODES',
          'START_PORTS', f'{G}, 1, {G}, 4097, 0, ACT, 2x, 200, VALID, NORMAL, 0, stamp, GPUP0, 0',
          f'{S}, 5, {S}, 10, 0, ACT, 2x, 200, VALID, NORMAL, 0, stamp, P5, 0', 'END_PORTS']
    if table is not None:
        sm += ['START_LINKS', *table, 'END_LINKS']
    peers = [f'{S}:5 {G}:1'] + ([f'{G}:1 {S}:5'] if back else [])
    return [f'GPU Fabric GUID : {G}'] + dump('nvlsm-smdb.dump', sm) + dump('neighbors', peers)


def collect(lines, report=REPORT):
    sub = Subnet()
    for n, line in enumerate(lines, 1):
        sub.observe(line, n, A)
    result = sub.routes(report)
    if result:
        subnet_routes(result)
    return result


class SubnetTests(unittest.TestCase):
    def test_evidence_and_conflicts(self):
        row, = collect(sample([f'{S},5,{G},1']))
        self.assertEqual((row['kind'], row['port'], row['link']), ('measured', 5, 0))
        self.assertTrue(row['line'] < row['cacheLine'])
        with self.assertRaises(ValueError):
            subnet_routes([row, row])
        with self.assertRaises(ValueError):
            subnet_routes([dict(row, switch=A)])
        self.assertFalse(collect(sample([f'{S},5,{G},1', f'{S},6,{G},1'])))
        self.assertFalse(collect(sample([])))
        self.assertFalse(collect(sample(back=False)))
        self.assertEqual(collect(sample())[0]['kind'], 'cache')

    def test_partial_identity_or_invalid_port(self):
        self.assertFalse(collect(sample()[:-1]))
        self.assertFalse(collect(sample(), dict(REPORT, complete=False)))
        self.assertFalse(collect(sample(), dict(REPORT, nvlinkPorts=[{}])))
        self.assertFalse(collect(sample(), dict(REPORT, gpu_inventory={})))
        self.assertFalse(collect([f'GPU Fabric GUID : {S[:-1]}1'] + sample()))
        self.assertFalse(collect([r.replace('GPUP0', 'GPUP1') for r in sample()]))
        self.assertFalse(collect([r.replace('ACT', 'DWN') for r in sample()]))
        self.assertFalse(collect([r.replace(f'1, {G}', '1, not-a-guid') for r in sample()]))

    def test_only_historical_guid_when_all_gpus_are_offline(self):
        switches = [S, '0x0000000000004000']
        lines = dump('nvlsm-smdb.dump', ['START_SWITCHES', *switches, 'END_SWITCHES'])
        peers = []
        for j in range(8):
            base = 4096 + 32*j
            lines.append(f'Missing GPU node guid 0x{base:016x},')
            for i in range(18):
                a = f'0x{base+i:016x}:{i+1}'
                b = f'{switches[i//9]}:{9*j + i%9+1}'
                peers.extend([a + ' ' + b, b + ' ' + a])
        for sw in switches:
            lines.append(f'Updated links for switch ( UID: {sw} ). Active links are [73,74]')
        rows = collect(lines + dump('neighbors', peers))
        self.assertEqual(len(rows), 144)
        self.assertTrue(all(r['kind'] == 'history' and 'address' not in r and 'uuid' not in r for r in rows))
        self.assertFalse(collect(lines + dump('neighbors', peers[:-1])))
        self.assertFalse(collect(lines[:-1] + dump('neighbors', peers)))
        with self.assertRaises(ValueError):
            subnet_routes([dict(rows[0], address=A)])
