import assert from 'node:assert/strict';
import { compareReports, comparisonSourceLine } from '../frontend/src/lib/analysis.js';

const report = (gpus, events = []) => ({ gpus, events });
const rows = (before, after) => compareReports(report(before), report(after)).rows;
const sample = (value, line) => ({ value, evidence: { line } });

// One report splits a single card's identity across two devices. Neither wins by array order.
{
  const whole = [{ id: 2, sn: 'S1', uuid: 'GPU-A' }];
  const split = [{ id: 0, sn: 'S1' }, { id: 1, uuid: 'gpu-a' }];
  for (const result of [rows(whole, split), rows(whole, [...split].reverse()), rows(split, whole)]) {
    assert.equal(result.length, 3);
    assert.ok(result.every((row) => row.matchBy === '身份冲突' && !row.changedCount));
  }
}

// UUID remains usable when an SN is repeated. Empty placeholders never establish identity.
{
  const gpus = [{ id: 0, sn: 'dup', uuid: 'GPU-X' }, { id: 1, sn: 'dup' }];
  const result = rows(gpus, [{ id: 1, sn: 'dup', uuid: 'gpu-x' }, { id: 2, sn: 'dup' }]);
  assert.deepEqual(result.map((row) => row.matchBy), ['UUID', '标识重复', '标识重复']);
  assert.equal(result[0].changedCount, 0);
  const unknown = [{ id: 1, pci: '0000:41:00.0', sn: 'N/A', uuid: 'GPU-0000-0000' }];
  assert.ok(rows(unknown, unknown).every((row) => row.matchBy === '缺少标识' && row.identity === unknown[0].pci));
}

// Scope, zero, counter precision, multi-sample ambiguity and source references.
{
  const key = 'ECC Errors/Aggregate/DRAM Uncorrectable';
  const gpu = { id: 0, sn: 'S1', ecc: 0, fields: { pci: [sample('0000:41:00.0', 4)] }, healthFields: {
    'ECC Errors/Aggregate/SRAM Uncorrectable': [sample('13', 6)],
    'ECC Errors/Aggregate/Double Bit/Device Memory': [sample('9007199254740993', 7)],
  } };
  const cur = { ...gpu, ecc: '', healthFields: { [key]: [sample('9007199254741000', 9)] } };
  const [row] = rows([gpu], [cur]);
  assert.deepEqual(row.diffs.map((field) => [field.key, field.delta]), [['aggEcc', '+7']]);
  assert.deepEqual(row.reviews.map((field) => [field.key, field.before, field.after]), [['ecc', '0', '—']]);
  assert.equal(comparisonSourceLine({}, gpu, 'aggEcc'), 7);
  assert.equal(comparisonSourceLine({}, gpu, 'pci'), 4);
  cur.healthFields[key].push(sample('15', 12));
  const [ambiguous] = rows([gpu], [cur]);
  assert.equal(ambiguous.changedCount, 0);
  assert.equal(ambiguous.reviews.find((field) => field.key === 'aggEcc').after, '多个采集值');
}

// The display slot concatenates two independent sources. Losing a source is not a slot change.
{
  const gpu = {
    id: 0, sn: 'S1', slot: '7 / A', model: '3D controller: NVIDIA Example',
    pciFields: { slot: [sample('7', 3)], slotDesignation: [sample('A', 5)], pci_model: [sample('3D controller: NVIDIA Example', 2)] },
  };
  const cur = { id: 0, sn: 'S1', slot: '7', model: 'NVIDIA Example', pciFields: { slot: [sample('7', 9)] } };
  const [row] = rows([gpu], [cur]);
  assert.equal(row.changedCount, 0);
  assert.deepEqual(row.reviews.map((field) => field.key), ['model', 'pci_model', 'slotDesignation']);
  assert.equal(comparisonSourceLine({}, gpu, 'slotDesignation'), 5);
  assert.equal(comparisonSourceLine({}, gpu, 'physicalSlot'), 3);
}

// The same number of records can hide a different Xid. Follow the matched card across renumbering.
{
  const gpu = { id: 0, sn: 'S1', errors: 1 };
  const base = report([gpu], [{ gpu: 0, kind: 'xid', code: '79', line: 4 }]);
  const cur = report([{ ...gpu, id: 2 }], [
    { gpu: 0, kind: 'xid', code: '79', line: 8 },
    { gpu: 2, kind: 'sxid', code: '31', line: 12 },
    { gpu: 2, kind: 'xid', code: 31, line: 19 },
  ]);
  const [row] = compareReports(base, cur).rows;
  assert.deepEqual(row.diffs.map((f) => [f.key, f.before, f.after]), [['xid:79', '1', '0'], ['xid:31', '0', '1']]);
  assert.equal(comparisonSourceLine(cur, row.after, 'xid:31'), 19);
  assert.equal(comparisonSourceLine(cur, row.after, 'xid:79'), undefined);
}

// Verbose lspci reports a programming interface in addition to the device name.
{
  const model = '3D controller: NVIDIA Example (rev a1)';
  const old = { id: 0, sn: 'S1', pciFields: { pci_model: [sample(model, 2), sample(model + ' (prog-if 00 [VGA controller])', 20)] } };
  const current = { id: 0, sn: 'S1', pciFields: { pci_model: [sample(model, 3)] } };
  const [row] = rows([old], [current]);
  assert.equal(row.reviews.length, 0);
  assert.equal(row.changedCount, 0);
  old.pciFields.pci_model[1].value = '3D controller: NVIDIA Other';
  assert.deepEqual(rows([old], [current])[0].reviews.map(field => field.key), ['pci_model']);
}
