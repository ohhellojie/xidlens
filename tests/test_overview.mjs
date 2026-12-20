import assert from 'node:assert/strict';
import { collectionTime } from '../frontend/src/lib/collectionTime.js';
import { buildBrief, summarize } from '../frontend/src/lib/overview.js';
import { buildTsv, compareReports, groupEvents, matchesEvent } from '../frontend/src/lib/analysis.js';

const address = '0000:c1:00.0';
const a = { gpu: 0, kind: 'xid', code: '79', address, raw: 'PRIVATE', line: 12 };
const b = { gpu: null, kind: 'sxid', deviceNamespace: 'nvswitch', code: '42', address,
  structured: { representations: [{ text: 'Data { 0xFACE }' }] } };
const report = {
  complete: false,
  source: 'PRIVATE.log',
  server: { host: 'PRIVATE', sn: 'PRIVATE' },
  gpus: [{
    id: 0, label: 'GPU 2', model: '冲突', pci: address, uuid: 'GPU-PRIVATE',
    fields: { model: [{ value: 'A', evidence: { line: 2 } }, { value: 'B', evidence: { line: 5 } }] },
  }],
  warnings: ['PRIVATE'],
  events: [a, { ...a, occurrenceCount: 3 }, b, { kind: 'PRIVATE', code: 'PRIVATE', gpu: null }],
  diagnostics: { checks: [
    { status: 'error', address, title: 'PRIVATE' },
    { status: 'missing', address }, { status: 'ok' },
  ] },
};
const summary = summarize(report);
assert.equal(summary.total, 6);
assert.equal(summary.counts.get(0), 4);
assert.equal(summary.other, 2);
assert.equal(summary.review.length, 2);
assert.equal(summary.missing.length, 1);
assert.equal(summary.passed.length, 1);
assert.deepEqual(summary.conflicts[0].evidence.map(e => e.line), [2, 5]);
assert.equal(summarize({}).total, 0);
const text = buildBrief(report);
assert.match(text, /不完整/);
assert.match(text, /GPU 2 · Xid 79 × 4/);
assert.match(text, /NVSwitch · SXid 42/);
assert.doesNotMatch(text, /PRIVATE|0000|0xFACE/);
assert.doesNotMatch(buildBrief({ gpus: [{ id: 0, label: 'PRIVATE' }], events: [{ ...a, code: 'PRIVATE' }] }), /PRIVATE/);

assert.ok(matchesEvent(b, 'switch:' + address, 'face'));
assert.ok(!matchesEvent(a, 'switch:' + address, ''));
assert.ok(matchesEvent(a, '0', 'xid 79'));
assert.ok(!matchesEvent(b, '0', ''));
const goe = { kind: 'goe', gpu: null, targetUUID: 'GPU-One' };
assert.equal(groupEvents([goe, { ...goe, targetUUID: 'GPU-Two' }]).length, 2);
assert.equal(groupEvents([goe, { ...goe, targetUUID: 'gpu-one' }]).length, 1);

const ambiguous = { gpus: [
  { id: 0, uuid: 'GPU-One' },
  { id: 1, uuid: '冲突', fields: { uuid: [{ value: 'GPU-ONE' }, { value: 'GPU-Two' }] } },
] };
assert.ok(compareReports(ambiguous, { gpus: [ambiguous.gpus[0]] }).rows.every(r => !r.before || !r.after));
assert.ok(buildTsv({ gpus: [{ index: 0, model: ' \t=1+2', uuid: '@example' }] }).includes("\t0\t'=1+2\t\t\t'@example"));

assert.equal(collectionTime('Thu Sep 24 03:15:51 PM CST 2026'), '2026-09-24 15:15:51 CST');
assert.equal(collectionTime('Thu Sep 24 12:15:51 AM UTC 2026'), '2026-09-24 00:15:51 UTC');
assert.equal(collectionTime('Mon Feb  5 12:00:00 PM 2024'), '2024-02-05 12:00:00');
assert.equal(collectionTime('Tue Jan  3 23:12:21 +0800 2023'), '2023-01-03 23:12:21 +0800');
for (const value of ['', 'unknown', 'Feb 30 00:00:00 2024', 'Sep 24 13:15:51 PM CST 2026',
                     'Thu Sep 24 15:15:51 2026 / Fri Sep 25 15:15:51 2026']) {
  assert.equal(collectionTime(value), value);
}
