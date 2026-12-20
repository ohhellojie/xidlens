import assert from 'node:assert/strict';
import test from 'node:test';
import { eventView, mirrorCounts } from '../frontend/src/lib/analysis.js';
import { initializationRetries } from '../frontend/src/lib/initializationRetries.js';

const section = '/var/log/kern.log';
const otherSection = 'journalctl -b -0';
const device = { address: '0000:41:00.0', gpu: 0, section, source: 'sample.log', boot: 'one' };
const load = { ...device, kind: 'driver_load', line: 1 };
function attempt(offset = 0) {
  return ['10.101012', '11.101012', '12.101012', '13.101012', '13.102012'].map((tick, i) => ({
    ...device, line: offset + i * 2 + 2, time: 'May 15 11:01:00',
    kind: i === 4 ? 'init' : 'xid', code: i === 4 ? '(0x62:0xb:123)' : '140',
    raw: 'May 15 11:01:00 demo kernel: [ ' + tick + '] NVRM: ' + (i === 4
      ? 'GPU 0000:41:00.0: RmInitAdapter failed! (0x62:0xb:123)'
      : 'Xid (PCI:0000:41:00): 140, synthetic ECC error'),
  }));
}

test('同文重试分开保留，按驱动加载记录计数，不改变 Xid 条数', () => {
  const events = [...attempt(), ...attempt(10), ...attempt(20)];
  const report = { events, lifecycleEvents: [load, { ...load, line: 21 }] };
  const { attempts, sections, xidCount } = initializationRetries(report);
  assert.equal(xidCount, 12);
  assert.deepEqual(attempts.map(a => a.init.line), [10, 20, 30]);
  assert.deepEqual(sections.map(s => s.attempts.length), [2, 1]);
  assert.equal(events.length, 15);
  assert.equal(initializationRetries({ ...report, complete: false }).attempts.length, 0);
  const past = attempt();
  past[4].gpu = null;
  assert.equal(initializationRetries({ events: past }).attempts.length, 1);
  assert.equal(past[4].gpu, null);
});

test('来源、启动、设备、时钟或相邻关系缺少依据时不关联', () => {
  const events = attempt();
  const init = events[4];
  const replace = (a, b) => ({ raw: init.raw.replace(a, b) });
  for (const patch of [
    { boot: 'two' }, { section: otherSection }, { source: 'other.log' },
    { address: '0000:51:00.0' }, { gpu: 1 }, { line: 20 }, { occurrenceCount: 2 },
    { truncated: true }, replace('13.102012', '13.100012'), replace('13.102012', '13.112012'),
    replace('demo', 'other'), replace('[ 13.102012]', ''), replace('failed!', 'succeeded'),
  ]) {
    const result = initializationRetries({ events: [...events.slice(0, 4), { ...init, ...patch }] });
    assert.equal(result.attempts.length, 0, JSON.stringify(patch));
  }
  for (const kind of ['reset', 'driver_load']) {
    assert.equal(initializationRetries({ events, lifecycleEvents: [{ ...load, kind, line: 9 }] }).attempts.length, 0);
  }
  assert.equal(initializationRetries({ events: [...events, { kind: 'xid', code: '79', line: 9 }] }).attempts.length, 0);
  assert.equal(initializationRetries({ events: events.slice(3) }).attempts.length, 0);
  assert.equal(initializationRetries({ events: events.map(e => e.line === 8 ? { ...e, raw: e.raw + ' other' } : e) }).attempts.length, 0);
});

test('只折叠已核验的单条初始化失败，保留原始来源与说明', () => {
  const first = attempt();
  const second = attempt(20).map(e => ({ ...e, section: otherSection }));
  const raw = { events: [...first, ...second], gpus: [{ id: 0, errors: 10 }],
    xidMirrors: first.map(({ line }) => ({ line, otherLine: line + 20,
      matchingLines: 10, section, otherSection, method: 'boot', sequence: true })) };
  const view = eventView(raw);
  assert.equal(view.events.length, 5);
  assert.equal(view.gpus[0].errors, 5);
  assert.equal(view.events.at(-1).mirror.method, 'boot');
  assert.equal(view.events.at(-1).mirror.line, 30);
  assert.equal(view.rawReport.events.length, 10);
  assert.equal(initializationRetries(view).attempts.length, 1);
  for (const method of ['init', 'ticks']) {
    const link = { ...raw.xidMirrors[4], method };
    assert.equal(eventView({ ...raw, xidMirrors: [link] }).events.length, 9);
  }
  for (const patch of [{ method: 'gsp' }, { otherSection: section }, { otherLine: 22 }]) {
    const link = { ...raw.xidMirrors[4], ...patch };
    assert.equal(eventView({ ...raw, xidMirrors: [link] }).events.length, 10);
  }
  second[4].occurrenceCount = 2;
  assert.equal(eventView(raw).events.length, 6);
});

test('压缩记录按完整次数去重，冲突或缺少末行时全部保留', () => {
  const init = { ...attempt().at(-1), line: 10, lastLine: 14, occurrenceCount: 3 };
  const copy = { ...init, line: 30, lastLine: 34, section: otherSection };
  const link = { line: 10, otherLine: 30, section, otherSection, method: 'clock', occurrences: 3 };
  const report = { events: [init, copy], gpus: [{ id: 0, errors: 6 }], xidMirrors: [link] };
  const view = eventView(report);
  assert.equal(view.events.length, 1);
  assert.equal(view.events[0].mirrors[0].lastLine, 34);
  assert.deepEqual(mirrorCounts(view.events), { total: 3, init: 3, fallen: 0 });
  assert.equal(view.gpus[0].errors, 3);
  assert.equal(report.gpus[0].errors, 6);
  for (const patch of [{ occurrenceCount: 2 }, { lastLine: undefined }]) {
    assert.equal(eventView({ ...report, events: [init, { ...copy, ...patch }] }).events.length, 2);
  }
  for (const patch of [{ method: 'ticks' }, { occurrences: 2 }, { occurrences: undefined }]) {
    assert.equal(eventView({ ...report, xidMirrors: [{ ...link, ...patch }] }).events.length, 2);
  }
});

test('bus notices keep their own count and all original lines', () => {
  const row = { ...device, line: 2, kind: 'fallen' };
  const copy = { ...row, line: 8, section: 'dmesg' };
  const link = { line: 2, otherLine: 8, section, otherSection: 'dmesg', method: 'companion' };
  const input = { gpus: [{ id: 0, errors: 2 }], events: [row, copy], xidMirrors: [link] };
  const view = eventView(input);
  assert.equal(view.events.length, 1);
  assert.equal(view.gpus[0].errors, 1);
  assert.equal(view.rawReport.events.length, 2);
  assert.equal(view.events[0].mirrors[0].line, 8);
  assert.deepEqual(mirrorCounts(view.events), { total: 1, init: 0, fallen: 1 });
  for (const patch of [{ section }, { address: null }, { boot: 'another' }]) {
    assert.equal(eventView({ ...input, events: [row, { ...copy, ...patch }] }).events.length, 2);
  }
  assert.equal(eventView({ ...input, xidMirrors: [{ ...link, method: 'sources' }] }).events.length, 2);
});
