import io
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from parser import Parser, convert
from replay_calibration import isolated
from report_data import normalize_report
from slot_calibration import collected, profile, solve, suggest, single_machine
from test_module_slots import inventory


def record(values):
    return dict(values, refs={k: 1 for k in values})


def sample(machine, day=2, missing=(), observed=True, family='B200'):
    gpus = []
    for i, slot in enumerate((4, 1, 7, 5, 6, 8, 3, 2)):
        if i in missing:
            continue
        position = record(dict(label=f'#GPU{i}', slot=str(100+i), branch=f'PE{i}',
                               downstream=f'0000:{i+16:02x}:01.0', upstream=f'0000:{i:02x}:00.0'))
        gpu = dict(id=i, pci=f'0000:{i+32:02x}:00.0', model='NVIDIA '+family,
                   uuid=f'GPU-12345678-aaaa-bbbb-cccc-{machine:010x}{i:02x}', hostPosition=position)
        if observed:
            gpu['modulePosition'] = dict(kind='direct', slot=slot, nodeGuid='', refs=dict(smi=2))
        gpus.append(gpu)
    return normalize_report(dict(source='test', lines=30, events=[], gpus=gpus, smiCounts=[len(gpus)],
                                 contentSha256=f'{machine}-{day}-{missing}-{observed}',
                                 server=dict(time=f'Mon Jan {day} 11:00:00 UTC 2026'),
                                 hostPlatform=record(dict(manufacturer='Example', model='HX8', bios='1.2')),
                                 calibrationInput=dict(nodes=[])))


def hints(report, *references):
    report = normalize_report(deepcopy(report))
    suggest(report, profile(report), map(profile, references))
    return [(g['id'], g['moduleHint']['slot'], g['moduleHint']['kind'])
            for g in report['gpus'] if 'moduleHint' in g]


class CalibrationTests(unittest.TestCase):
    def test_time_and_live_identity(self):
        self.assertIsNotNone(collected('jeu 12 nov 2026 14:07:14 CET'))
        self.assertEqual(collected('Dec 12 4:37:20 PM CST 2026')[1].hour, 16)
        self.assertIsNone(collected('Dec 32 04:37:20 UTC 2026'))
        current = sample(1, observed=False)
        old = sample(1, 1)
        self.assertEqual(hints(current, old)[0], (0, 4, 'local'))
        self.assertFalse(hints(current, sample(1, 3)))
        old['gpus'][0]['uuid'] = sample(2)['gpus'][0]['uuid']
        self.assertFalse(hints(current, old, sample(2), sample(3)))

    def test_anonymous_nodes_must_all_match(self):
        current, previous = sample(1, observed=False), sample(1, 1)
        for r in (current, previous):
            r['calibrationInput']['nodes'] = [f'0x{i+17:016x}' for i in range(8)]
            for g in r['gpus']:
                g['uuid'] = ''
        self.assertEqual(len(hints(current, previous)), 8)
        current['calibrationInput']['nodes'].reverse()
        self.assertFalse(hints(current, previous))

    def test_partial_references_do_not_shift_positions(self):
        for family in ('B200', 'B300'):
            target = sample(1, observed=False, family=family)
            left = sample(2, missing=(1,), family=family)
            right = sample(3, missing=(2,), family=family)
            right['gpus'].reverse()
            expected = [(i, slot, 'constraint' if i in (1, 2) else 'template')
                        for i, slot in enumerate([4, 1, 7, 5, 6, 8, 3, 2])]
            self.assertEqual(hints(target, left, right), expected)
            self.assertFalse(hints(target, left, left))
            self.assertFalse(hints(target, left, sample(2, 1, family=family)))
            self.assertFalse(hints(target, left, sample(3, family='B300' if family == 'B200' else 'B200')))
            self.assertFalse(hints(sample(1), left, right))

    def test_unordered_sets_are_enough_without_singleton_bindings(self):
        paths = set('abcdefgh')
        fixed = dict(zip('abcdef', (4, 1, 7, 5, 6, 8)))
        left = (paths - {'g'}, {1, 2, 4, 5, 6, 7, 8})
        right = (paths - {'h'}, {1, 3, 4, 5, 6, 7, 8})
        self.assertEqual(solve(paths, fixed, [left, right]), [fixed | {'g': 3, 'h': 2}])
        self.assertEqual(len(solve(paths, fixed, [])), 2)
        self.assertFalse(solve(paths, fixed, [left, (right[0], left[1])]))
        self.assertFalse(solve(paths, dict(list(fixed.items())[:5]), [left, right]))

    def test_one_reference_requires_direct_target_anchors(self):
        ref = sample(2, missing=(1,))
        target = sample(1)
        for i in (1, 2):
            del target['gpus'][i]['modulePosition']
        self.assertEqual(hints(target, ref), [(1, 1, 'constraint'), (2, 7, 'constraint')])
        self.assertFalse(hints(target, sample(2)))  # no set difference
        del target['gpus'][3]['modulePosition']
        self.assertFalse(hints(target, ref))
        self.assertFalse(hints(sample(1, observed=False), ref))

    def test_ambiguous_candidates_never_become_evidence(self):
        target = sample(1, observed=False)
        refs = [sample(2), sample(3, missing=(1, 2))]
        suggest(target, profile(target), map(profile, refs))
        for i in (1, 2):
            self.assertEqual(target['gpus'][i]['moduleCandidates'], [1, 7])
            self.assertNotIn('moduleHint', target['gpus'][i])
        self.assertFalse(any(profile(target)['slots']))
        normalize_report(target)
        self.assertFalse(any('moduleCandidates' in g or 'moduleHint' in g for g in target['gpus']))

    def test_complementary_holes_cover_six_paths_together(self):
        target = sample(1, missing=(0, 7), observed=False)
        left, right = sample(2, missing=(1,)), sample(3, missing=(2,))
        # Each source matches only five of the six target paths.
        self.assertEqual(hints(target, left, right), [
            (1, 1, 'constraint'), (2, 7, 'constraint'), (3, 5, 'template'),
            (4, 6, 'template'), (5, 8, 'template'), (6, 3, 'template')])
        self.assertFalse(hints(target, left, sample(4, missing=(1,))))
        # Duplicate downstream ports can hide where the target has no GPU.
        right['gpus'][0]['hostPosition']['downstream'] = right['gpus'][1]['hostPosition']['downstream']
        self.assertFalse(hints(target, left, right))

    def test_missing_and_inconsistent_inventories(self):
        left, right = sample(2, missing=(1,)), sample(3, missing=(2,))
        absent = sample(1, missing=(1,), observed=False)
        self.assertEqual(len(hints(absent, right, sample(4))), 7)
        self.assertNotIn(1, [i for i, _, _ in hints(absent, right, sample(4))])
        self.assertEqual(len(hints(sample(1, missing=(1, 2), observed=False), left, right)), 6)
        target = sample(1, observed=False)
        self.assertEqual(len(hints(target, left, sample(4, missing=(1,)))), 7)
        right['smiCounts'] = []
        self.assertEqual(len(hints(target, left, right)), 6)
        right['smiCounts'] = [8, 7]
        self.assertFalse(hints(target, left, right))
        self.assertIsNone(profile(sample(1, missing=(1, 2, 3))))

    def test_replay_distinguishes_all_hidden_from_one_hidden(self):
        with TemporaryDirectory() as folder:
            file = Path(folder) / 'test.log'
            file.write_text(inventory(), encoding='utf-8')
            strict = isolated(file)
            self.assertEqual((strict['reference'], strict['missing']), (8, 8))
            partial = isolated(file, 4)
            self.assertEqual((partial['reference'], partial['correct'], partial['snapshot']), (1, 1, 1))
            file.write_text(inventory(hidden=(4,)), encoding='utf-8')
            with self.assertRaises(ValueError):
                isolated(file, 4)

    def test_single_machine_exclusion_needs_full_snapshot(self):
        def isolated(text):
            text = '\n'.join(l for l in text.splitlines() if not l.startswith('fmMajorVer'))
            r = normalize_report(convert(Parser('sample.log').parse(io.BytesIO(text.encode()))))
            single_machine(r)
            return r

        text = inventory(hidden=(3,))
        report = isolated(text)
        first = report['gpus'][0]
        self.assertEqual(first['moduleHint'], dict(kind='snapshot', slot=3, anchors=7))
        self.assertNotIn('modulePosition', first)
        self.assertNotIn('moduleHint', normalize_report(report)['gpus'][0])
        double = isolated(inventory(hidden=(3, 1)))
        self.assertEqual(double['gpus'][1]['moduleCandidates'], [1, 3])
        for variant in [text.replace('Attached GPUs : 8', 'Attached GPUs : 7'), text + '\n' + text,
                        text.replace('123456789000', '123456789001'),
                        text.replace('B200', 'B300', 1), text.replace('Module Id : 1', 'Module Id : 5'),
                        text + '\n    Virtualization Mode : Pass-Through', inventory(hidden=(3, 1, 5))]:
            self.assertFalse(any(g.get('moduleHint') or g.get('moduleCandidates')
                                 for g in isolated(variant)['gpus']))

    def test_conflicts_and_malformed_input(self):
        target = sample(1, observed=False)
        for change in ('model', 'bios', 'manufacturer'):
            x = sample(3)
            x['hostPlatform'][change] = 'another'
            self.assertFalse(hints(target, sample(2), x))
        for key in ('slot', 'label', 'branch', 'downstream'):
            x = sample(3)
            x['gpus'][0]['hostPosition'][key] = '0000:47:00.0'
            self.assertFalse(hints(target, sample(2), x))
        x = sample(3)
        a, b = x['gpus'][:2]
        a['modulePosition'], b['modulePosition'] = b['modulePosition'], a['modulePosition']
        self.assertFalse(hints(target, sample(2), sample(4), x))
        target['gpus'][0]['hostPosition']['refs']['slot'] = 100
        target['gpus'][3]['moduleHint'] = {'slot': 1}
        normalize_report(target)
        self.assertNotIn('hostPosition', target['gpus'][0])
        self.assertNotIn('moduleHint', target['gpus'][3])
        self.assertFalse(hints(target, sample(2), sample(4)))

    def test_guest_and_conflicting_modules_not_eligible(self):
        for text in [inventory().replace('Module Id : 3', 'Module Id : 1'),
                     inventory()+'\n    GPU Virtualization Mode\n        Virtualization Mode : Pass-Through']:
            r = convert(Parser('sample.log').parse(io.BytesIO(text.encode())))
            self.assertNotIn('calibrationInput', r)
