import assert from 'node:assert/strict';
import { classifyXids } from '../frontend/src/lib/xidPolicy.js';
import { analyzeSequences } from '../frontend/src/lib/incidents.js';

const gpu = { id: 0, pci: '0000:41:00.0' };
const report = (steps, model = '', driver = '') => analyzeSequences({
  gpus: [{ ...gpu, model }], server: { driver }, events: steps,
});
const make = specs => specs.map((spec, i) => {
  const [code, raw] = Array.isArray(spec) ? spec : [spec, spec === 154 ? 'GPU recovery action changed' : 'pid=78'];
  return { code: String(code), raw, line: 40 + i * 300, time: String(10 + i * 5) + '.000',
    timeInfo: { kind: 'uptime_seconds' }, section: 'dmesg', kind: 'xid', address: gpu.pci, gpu: 0 };
});
const channel = [160, 'Channel retirement'], lts = [160, 'LTS repair'];
const channelFailed = [161, 'Channel retirement failed'], ltsFailed = [161, 'LTS repair failed'];
const pending = [64, 'already pending remapping'], internal = [64, 'internal pointer error'];
// NVLink priorities 27–45 and 61 have register-level fixtures in test_link_policy.mjs.
const examples = {
  1: [internal, 154], 2: [31, 32, 45], 3: [13, 31, 43, 45, 154], 4: [94, 137, 13],
  5: [92], 6: [63, 154], 7: [48, 171, 94, 63, pending, 154], 8: [48, 63],
  9: [48, 64, 95], 10: [48, 64], 11: [48, 171, channel, 94], 12: [48, channel],
  13: [48, 64, channelFailed, 95], 14: [48, 64, channelFailed],
  15: [48, 172, 94, lts], 16: [48, lts], 17: [48, 95, ltsFailed], 18: [48, ltsFailed],
  19: [48, 94, 172, 119], 20: [48, 172], 21: [48, 177, 95], 22: [48, 171, 177],
  23: [94, 119], 24: [63, 95], 25: [64, 94], 26: [74, 154],
  46: [79, 154], 47: [109, 154], 48: [183, 62, 31, 45, 120, 154],
  49: [183, 119, 120, 45], 50: [183, 154], 51: [62, 154],
  52: [119, 120, 154], 53: [119, 154], 54: [120, 154],
  55: [[163, 'timeout event'], 162], 56: [163, 162], 57: [48, 171], 58: [137, 108, 45],
  59: [137, 154], 60: [143],
};
for (const [id, specs] of Object.entries(examples)) {
  const steps = make(specs);
  const rule = classifyXids(steps, '', { strict: true });
  assert.equal(rule?.priority, Number(id), id);
  assert.ok(rule.basis);
  const { incidents, byEvent } = report(steps);
  assert.equal(byEvent.get(steps[0])?.priority, Number(id), id);
  assert.deepEqual(byEvent.get(steps[0])?.steps, steps, id);
  assert.equal(incidents.length, rule.notice || steps.length === 1 ? 0 : 1, id);
  assert.equal(classifyXids(make([...specs, 999]), '', { strict: true }), null);
}
assert.equal(classifyXids(make([48, 13])).priority, 57);
assert.equal(classifyXids(make([143, 999])).priority, 60);
assert.equal(classifyXids(make([48, 63, 94, 119, 154])).priority, 7);
assert.equal(classifyXids(make([48, 64, 94, channelFailed])).priority, 13);
for (const specs of [
  [48, internal], [48, pending], [48, [160, 'Channel LTS']], [48, 160], [48, 161],
  [48, 172, channel], [48, 171, lts], [48, channelFailed], [48, 171, 172], [48, 94, 95],
  [45, 154], [149, 154], [183], [137, 145], [154], [143, 999], [13, 32],
]) assert.equal(classifyXids(make(specs), '', { strict: true }), null, JSON.stringify(specs));
assert.equal(report(make([48, channel]), 'NVIDIA A100').incidents.length, 0);
assert.equal(report(make([48, ltsFailed]), 'NVIDIA B200', '570.00').incidents.length, 0);
assert.equal(report(make([48, ltsFailed]), 'NVIDIA B200', '580.82').incidents[0].priority, 18);
assert.equal(report(make([48, 177]), 'NVIDIA GB200').incidents.length, 0);
assert.equal(report(make([48, 177]), 'NVIDIA Rubin').incidents[0].priority, 22);
assert.equal(report(make([48, 13])).incidents.length, 0);
assert.equal(report(make([162, 163])).byEvent.size, 1);
