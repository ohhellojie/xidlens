import assert from 'node:assert/strict';
import { eventView } from '../frontend/src/lib/analysis.js';
import { analyzeSequences, faultSequences } from '../frontend/src/lib/incidents.js';

const gpus = [{ id: 0, pci: '0000:41:00.0', errors: 4 }, { id: 1, pci: '0000:42:00.0' }];
const a = {
  kind: 'xid', code: '120', line: 1, gpu: 0, address: gpus[0].pci, section: 'dmesg',
  time: '120.998765', timeInfo: { kind: 'uptime_seconds' }, raw: 'load access page fault',
};
const b = {
  ...a, code: '154', line: 65, time: '121.000169', raw: 'GPU recovery action changed',
  recoveryAction: { current: { label: 'GPU Reset Required' } },
};
const pair = (events, lifecycleEvents = []) => faultSequences({ gpus, events, lifecycleEvents });

const [incident] = pair([b, a]);
assert.deepEqual(incident.steps, [a, b]);
assert.equal(incident.elapsed, '+1.404 ms');
assert.equal(incident.time, '启动后 120.998765 秒');
assert.deepEqual(incident.descriptions, ['GSP 访问内存时发生页错误', '驱动要求复位 GPU']);

// The calendar label and the precise interval come from separate clocks.
const sys = { section: 'journalctl', time: 'Feb  1 01:02:03', timeInfo: { kind: 'calendar_without_year_or_zone' } };
const c = { ...a, ...sys, line: 100 };
const d = { ...b, ...sys, line: 164 };
assert.equal(pair([c, d])[0].elapsed, '同一秒');
const report = eventView({ gpus, events: [a, b, c, d], xidMirrors: [
  { line: 100, otherLine: 1, section: 'journalctl', otherSection: 'dmesg' },
  { line: 164, otherLine: 65, section: 'journalctl', otherSection: 'dmesg' },
] });
const sequences = faultSequences(report);
assert.equal(sequences.length, 1);
assert.equal(sequences[0].time, '2 月 1 日 01:02:03');
assert.equal(sequences[0].elapsed, '+1.404 ms');
assert.equal(report.events.length, 2);
assert.equal(report.rawReport.events.length, 4);
assert.deepEqual(faultSequences({ ...report, lifecycleEvents: [{ kind: 'driver_load', line: 30 }] }), []);

// Independent devices may interleave, but cannot supply each other's recovery action.
const other = { ...a, gpu: 1, address: gpus[1].pci, line: 2, code: '79' };
const action = { ...b, gpu: 1, address: gpus[1].pci, line: 3 };
assert.deepEqual(pair([a, other, action, b]).map(r => r.steps), [[a, b], [other, action]]);
assert.deepEqual(pair([a, action]), []);
assert.equal(pair([a, b, { ...a, line: 90, time: '130.100' }, { ...b, line: 91, time: '130.110' }]).length, 2);
for (const change of [
  { time: '301.000' }, { time: '120.000' }, { time: '—' }, { source: 'other' }, { section: 'other' },
  { boot: 'boot 2' }, { truncated: true }, { occurrenceCount: 2 }, { code: '79' },
  { recoveryAction: null, raw: 'unrelated' }, { address: gpus[1].pci }, { structured: {} },
]) assert.deepEqual(pair([a, { ...b, ...change }]), []);
for (const kind of ['driver_load', 'reset']) assert.deepEqual(pair([a, b], [{ kind, gpu: 0, line: 5 }]), []);
assert.deepEqual(pair([a, { ...a, line: 3 }, b]), []);
assert.deepEqual(pair([{ ...a, code: '45' }, b]), []);
assert.deepEqual(pair([b]), []);
assert.deepEqual(pair([a, d]), []);
assert.deepEqual(pair([{ ...c, raw: 'Feb  1 01:02:03 hostA kernel: test' },
  { ...d, raw: 'Feb  1 01:02:03 hostB kernel: test' }]), []);

// NVIDIA XID Parsing Policy includes combinations without any recovery notification.
const burst = (...codes) => codes.map((code, i) => ({
  ...(code === 154 ? b : a), code: String(code), line: i + 1, time: '12.10' + i,
  raw: code === 154 ? b.raw : 'pid=305, Channel 0x12',
}));
for (const codes of [
  [119, 120], [120, 119, 154], [183, 119], [183, 62, 120, 45, 154],
  [48, 63], [48, 64], [48, 171], [48, 172], [48, 95, 177],
  [48, 171, 94, 63, 154], [48, 95, 119, 120, 64, 45], [63, 94], [95, 64],
  [31, 32], [31, 32, 45], [13, 31, 43, 45, 154], [94, 137, 13],
]) {
  const events = burst(...codes);
  const flows = pair(events);
  assert.deepEqual(flows.map(r => r.steps), [events], codes.join(','));
  assert.deepEqual(flows[0].offsets, codes.map((_, i) => i ? '+' + i + ' ms' : '起点'));
  assert.equal(flows[0].descriptions.length, codes.length);
}
assert.match(pair(burst(48, 63))[0].basis, /记录成功/);
assert.match(pair(burst(48, 64))[0].basis, /记录失败/);
assert.deepEqual(pair(burst(48, 63, 48, 64, 119, 120, 154)).map(r => r.steps.length), [2, 2, 3]);
for (const codes of [
  [48], [79], [45, 154], [63, 154], [999, 154], [163, 162], [79, 120, 154],
  [63, 48], [48, 119], [171, 172], [94, 95], [48, 149], [119, 79],
]) assert.deepEqual(pair(burst(...codes)), [], codes.join(','));
assert.deepEqual(pair(burst(48, 160).map(e => ({ ...e, raw: 'no qualifier' }))), []);
for (const raw of ['internal pointer error', 'Row already pending remapping']) {
  const events = burst(48, 64);
  events[1].raw = raw;
  assert.deepEqual(pair(events), []);
}
for (const codes of [[31, 32], [13, 43], [119, 120]]) {
  const events = burst(...codes);
  for (const raw of ['pid=312', 'pid=305, Channel 0x13']) {
    assert.deepEqual(pair([events[0], { ...events[1], raw }]), []);
  }
}
assert.deepEqual(pair(burst(13, 43).map(e => ({ ...e, raw: '' }))), []);
const ecc = burst(48, 63);
for (const change of [
  { time: '192.101' }, { source: 'another' }, { gpu: 1, address: gpus[1].pci },
  { boot: 'new' }, { time: '12.099' }, { section: 'other' }, { truncated: true },
]) assert.deepEqual(pair([ecc[0], { ...ecc[1], ...change }]), []);
assert.deepEqual(pair([ecc[0], { ...ecc[1], line: 3 }], [{ kind: 'reset', gpu: 0, line: 2 }]), []);
const slow = burst(48, 171, 63);
slow[1].time = '12.900';
slow[2].time = '13.200';
assert.deepEqual(pair(slow).map(r => r.steps), [slow]);
assert.equal(pair(slow)[0].elapsed, '+1.1 秒');
assert.equal(pair([a, { ...b, line: 10001, time: '300.998765' }])[0].elapsed, '+180 秒');
assert.deepEqual(pair([a, { ...b, time: '300.998766' }]), []);
assert.deepEqual(pair([a, { ...b, time: '120.997' }]), []);
assert.equal(pair([c, { ...d, time: 'Feb  1 01:05:03' }])[0].elapsed, '+180 秒');
assert.deepEqual(pair([c, { ...d, time: 'Feb  1 01:05:04' }]), []);
const rolling = burst(48, 171, 94, 63).map((e, i) => ({ ...e, time: (i * 125) + '.000' }));
assert.equal(pair(rolling)[0].elapsed, '+375 秒');
assert.equal(pair(rolling)[0].priority, 7);
assert.deepEqual(pair(burst(119, 154, 120, 154)).map(r => r.priority), [53, 54]);

// A PMU failure can tear down several processes' channels before the driver
// requests a GPU reset. The cleanup messages remain independently accessible.
const failure = { ...c, code: '62', raw: 'PMU error' };
const cleanup = Array.from({ length: 16 }, (_, i) => ({
  ...c, code: '45', line: 101 + i, raw: 'pid=' + (i < 8 ? 22 : 33) + ', channel 0x' + i.toString(16),
}));
const earlier = { ...c, line: 90, time: 'Feb  1 01:01:50', code: '43' };
const pmu = analyzeSequences({ gpus, events: [earlier, failure, ...cleanup, d] });
assert.deepEqual(pmu.processes.map(p => p.steps), [[failure, d]]);
assert.equal(pmu.processes[0].priority, 51);
assert.equal(pmu.processes[0].channelCount, 16);
assert.deepEqual(pmu.channels.get(failure), cleanup);
for (const e of cleanup) {
  assert.equal(pmu.owner.get(e), failure);
  assert.equal(pmu.byEvent.get(e), pmu.byEvent.get(failure));
}
const scoped = { ...failure, raw: 'pid=22, PMU error' };
assert.deepEqual(pair([scoped, ...cleanup.slice(0, 8), d]).map(p => p.steps), [[scoped, d]]);
assert.deepEqual(pair([scoped, ...cleanup, d]), []);
const rpc = { ...failure, code: '119' };
assert.equal(pair([rpc, ...cleanup, d])[0].priority, 53);
assert.deepEqual(pair([failure, ...cleanup]), []);
assert.deepEqual(pair([failure, ...cleanup, { ...d, recoveryAction: { current: { label: 'None' } } }]), []);
assert.deepEqual(pair([failure, ...cleanup, { ...d, time: 'Feb  1 01:02:04' }]), []);
assert.deepEqual(pair([failure, ...cleanup, d], [{ kind: 'reset', gpu: 0, line: 118 }]), []);
assert.deepEqual(pair([failure, ...cleanup, d, { ...failure, line: 180 }]).map(p => p.steps), [[failure, d]]);
for (const change of [
  { section: 'other' }, { boot: 'boot 2' }, { truncated: true }, { time: '—' },
  { raw: 'pid=22, channel 0x00' }, { raw: 'no channel' }, { code: '999' },
]) {
  const rows = [...cleanup];
  rows[3] = { ...rows[3], ...change };
  assert.deepEqual(pair([failure, ...rows, d]), []);
}
assert.deepEqual(pair([{ ...earlier, time: c.time }, failure, ...cleanup, d]), []);
assert.deepEqual(pair([{ ...failure, mirror: a }, ...cleanup,
  { ...d, mirror: { ...b, time: '124.100' } }]), []);
// Concurrent alerts on another card remain time-only context. Cleanup must
// appear exactly once, even if the single-card sequence joins a node view.
const parallel = { ...failure, gpu: 1, address: gpus[1].pci, line: 135 };
const combined = analyzeSequences({ gpus, events: [failure, ...cleanup, parallel, d] });
assert.equal(combined.processes.length, 1);
assert.equal(combined.processes[0].kind, 'concurrent');
assert.deepEqual(combined.processes[0].steps, [failure, parallel, d]);
assert.equal(combined.processes[0].channelCount, 16);
assert.deepEqual(pair([failure, ...cleanup, { ...d, gpu: 1, address: gpus[1].pci }]), []);
