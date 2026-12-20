import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from bridge_candidates import bridge_candidates
from diagnostics import LinkStatus
from identity_history import IdentityHistory
from parser import Parser, convert
from report_data import bridge_routes, identity_history, identity_archive

U = ['GPU-12345678-1234-1234-1234-12345678900' + str(i) for i in range(4)]
A, B = '0000:41:00.0', '0000:42:00.0'


class BridgeTests(unittest.TestCase):
    def inventory(self, a800=True):
        model, device, count, slots = ('ThinkSystem SR670 V2', 'NVIDIA A800 80GB PCIe', 8, ['Slot 3', 'Slot 4']) if a800 else (
            'NF5468M6', 'NVIDIA A40', 4, ['CPU0_PE1_SLOT0', 'CPU0_PE1_SLOT1'])
        report = dict(server=dict(model=model), complete=True, gpus=[])
        status = LinkStatus()
        status.consume('/usr/bin/nvidia-smi nvlink --status', 1)
        for i, slot in enumerate(slots):
            label = dict(value=slot, evidence=dict(line=i + 1))
            report['gpus'].append(dict(uuid=U[i], pci=[B, A][i], parent=f'0000:30:0{i}.0', model=device,
                                       pciFields=dict(slotDesignation=[label]), slot=slot))
            status.consume(f'GPU {i}: {device} (UUID: {U[i]})', 10 + i * 20)
            for j in range(count):
                status.consume(f'Link {j}: 25 GB/s', 11 + i * 20 + j)
            status.consume('NVML: Unable to retrieve NVLink information as all links are inActive', 20 + i * 20)
        return report, status.rows

    def test_dense_and_sparse(self):
        for sparse, ports in [(True, [1, 3, 4, 5, 6, 7, 9, 11]), (False, list(range(4)))]:
            report, state = self.inventory(sparse)
            rows = bridge_candidates(report, state)
            bridge_routes(rows)
            self.assertEqual([t['remoteLink'] for t in rows if t['remote'] == A], ports)
            with self.assertRaises(ValueError):
                bridge_routes(rows[1:])

    def test_partial_bridge_across_pcie_branches(self):
        report, state = self.inventory()
        report['gpus'][0]['parent'] = '0000:a1:01.0'
        for gpu in report['gpus']:
            gpu['model'] = 'NVIDIA A100 80GB PCIe'
            state[gpu['uuid'].lower()] = {i: (i >= 8, 5 + i) for i in range(12)}
        rows = bridge_candidates(report, state)
        self.assertEqual([row['remoteLink'] for row in rows], [8, 9, 10, 11] * 2)
        self.assertEqual(rows[0]['statusLine'], 13)
        state[U[0].lower()][8] = (False, 13)
        self.assertEqual(bridge_candidates(report, state), [])

    def test_unknown_conditions_and_partial_tables(self):
        for key, value in [('complete', False), ('nvlinkPorts', [{}]), ('fabricRoutes', [{}]),
                           ('server', {'model': 'Other'})]:
            report, state = self.inventory()
            report[key] = value
            self.assertEqual(bridge_candidates(report, state), [])
        for key, value in [('uuid', U[0]), ('slot', '冲突'), ('model', 'NVIDIA A800-SXM4'),
                           ('pciFields', {}),
                           ('pciFields', dict(slotDesignation=[dict(value='Slot 5', evidence={'line': 3})]))]:
            report, state = self.inventory()
            report['gpus'][1][key] = value
            self.assertEqual(bridge_candidates(report, state), [])
        report, state = self.inventory()
        state[U[0].lower()][2] = (False, 33)
        self.assertEqual(bridge_candidates(report, state), [])


class TimelineTests(unittest.TestCase):
    def test_changed_uuid_separate_from_kernel(self):
        history = IdentityHistory()
        def observe(value, origin, line, key='uuid'):
            history.field(A, key, value, origin, dict(line=line, time={'raw':'Mar 21 10:01:20'},
                                                     section='journalctl -b -1', boot_marker=None))
        observe(U[0], 'kernel_history', 4)
        observe('123456', 'kernel_history_adjacent', 5, 'serial')
        observe(U[1], 'nvidia_smi_snapshot', 21)
        self.assertIsNone(history.current(A))
        observe(U[1].lower(), 'proc_information', 19)
        gpu = dict(pci=A, fields={'uuid':[dict(value=x)for x in U[:2]]})
        event = dict(kind='xid', address=A, line=6, code='79', section='journalctl -b -1', boot=None)
        history.attach([gpu], [event, dict(event, line=7), dict(event, section='journalctl -b')], True)
        value = gpu['identityHistory']
        identity_history(value)
        self.assertEqual(value['current']['uuid'], U[1].lower())
        self.assertEqual([(x['uuid'], x['sn'])for x in value['alarms']], [(U[0].lower(), '123456')])
        observe(U[2], 'proc_information', 50)
        self.assertIsNone(history.current(A))

    def snapshots(self):
        lines = []
        for day, uuids in [(1, U[:2]), (2, U[:2][::-1]), (3, U[:2][::-1])]:
            stamp = f'[Jan 0{day} 2025 10:01:01] [INFO] '
            lines.append(stamp + 'fabric topology file /test/dgxh100_hgxh100_topology is parsed.')
            for i, address in enumerate([A, B]):
                lines.append(stamp + f'Compute NodeId: 0  GPU ID: {i}  Index: 5  Handle: 0  PCI Bus ID: {address}  '
                             f'Discovered Link Mask: 3ffff  Enabled Link Mask: 3ffff  UUID: {uuids[i]}')
        return lines

    def test_old_fm_unlisted_addresses_are_archived(self):
        data = '\n'.join(self.snapshots()).replace('Compute NodeId: 0  GPU ID:', 'fid: 0  Partition ID: 0  Physical ID:')
        report = convert(Parser('history.log').parse(io.BytesIO(data.encode())))
        self.assertEqual(report['gpus'], [])
        archive = report['identityArchive']
        identity_archive(archive)
        self.assertEqual(set(archive), {A, B})
        self.assertTrue(archive[A]['inventory'][-1]['swap'])
        self.assertNotIn('current', archive[B])

    def test_adjacent_fm_inventories_swap(self):
        lines = self.snapshots()
        lines += [f'NVRM: GPU at PCI:{addr}: {uid}' for addr, uid in zip([A, B], U)]
        report = convert(Parser('swap.log').parse(io.BytesIO('\n'.join(lines).encode())))
        self.assertEqual(len(report['gpus']), 2)
        for gpu in report['gpus']:
            history = gpu['identityHistory']
            identity_history(history)
            self.assertEqual(len(history['inventory']), 2)
            latest = history['inventory'][-1]
            self.assertTrue(latest['swap'])
            self.assertNotEqual(latest['previous'], gpu['pci'])
            self.assertIn('lastLine', latest)
