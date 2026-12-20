import assert from 'node:assert/strict';
import { analyzeSequences } from '../frontend/src/lib/incidents.js';

const cards = [0, 1, 2, 3].map(id => ({ id, pci: '0000:4' + id + ':00.0', uuid: 'GPU-' + id }));
function event(gpu, code, line, change = {}) {
  return {
    id: 'e' + line, gpu, address: cards[gpu].pci, line, kind: 'xid', code: String(code),
    time: '20.' + String(line).padStart(3, '0'), timeInfo: { kind: 'uptime_seconds' },
    source: 'report', section: 'dmesg', raw: code === 154 ? 'GPU recovery action changed' : '', ...change,
  };
}
const run = (events, lifecycleEvents = [], gpus = cards) => analyzeSequences({ events, lifecycleEvents, gpus });
const cross = (...args) => run(...args).incidents.filter(r => r.peers);
const ecc = event(0, 48, 1), impacted = event(1, 94, 3);
const oneToMany = [
  ecc, event(0, 171, 2), impacted, event(2, 95, 4), event(1, 154, 5), event(0, 63, 6),
];
const snapshot = structuredClone(oneToMany);
const { incidents, byEvent } = run([...oneToMany, event(3, 120, 7), event(3, 154, 8)]);
assert.equal(incidents.length, 2);
assert.deepEqual(incidents[0].steps, oneToMany);
assert.deepEqual(incidents[0].peers.cards, cards.slice(0, 3));
assert.equal(incidents[0].elapsed, '+5 ms');
assert.equal(incidents[1].priority, 54);
assert.equal(byEvent.get(ecc).priority, 8);
assert.equal(byEvent.get(impacted).priority, 23);
assert.deepEqual(oneToMany, snapshot);
assert.equal(cross([ecc, impacted]).length, 1);
assert.equal(cross([ecc, { ...impacted, time: '200.001' }]).length, 1);
for (const change of [
  { time: '200.002' }, { time: '19.901' }, { time: '—' }, { section: 'journalctl' },
  { source: 'other' }, { boot: '2' }, { address: cards[2].pci }, { gpu: null },
  { truncated: true }, { occurrenceCount: 2 }, { structured: {} }, { deviceNamespace: 'nvswitch' },
]) assert.deepEqual(cross([ecc, { ...impacted, ...change }]), []);
for (const kind of ['reset', 'driver_load']) {
  assert.deepEqual(cross([ecc, impacted], [{ line: 2, kind, gpu: 1 }]), []);
}
const differentHost = (e, host) => ({ ...e, time: 'Feb 12 11:12:30', raw: 'Feb 12 11:12:30 ' + host + ' kernel: NVRM:' });
assert.deepEqual(cross([differentHost(ecc, 'one'), differentHost(impacted, 'two')]), []);
assert.deepEqual(cross([ecc, impacted], [], [cards[0], { ...cards[1], uuid: cards[0].uuid }]), []);
assert.deepEqual(cross([ecc, impacted], [], [cards[0], { ...cards[1], uuid: '冲突' }]), []);
for (const other of [event(2, 48, 2), event(2, 140, 2), event(2, 172, 2), event(1, 95, 2), event(1, 63, 2)]) {
  assert.deepEqual(cross([ecc, other, impacted]), []);
}
assert.deepEqual(cross([event(1, 94, 1), event(0, 48, 2)]), []);
assert.deepEqual(cross([event(0, 120, 1), event(1, 154, 2)]), []);
assert.deepEqual(cross([event(0, 79, 1), event(1, 79, 2)]), []);
assert.deepEqual(cross([event(0, 48, 1), event(0, 94, 2)]), []);
const a = event(0, 137, 1), b = event(2, 178, 2);
assert.deepEqual(cross([a, b])[0].steps, [a, b]);
assert.deepEqual(cross([a, b])[0].peers.anchors, [a, b]);
assert.equal(cross([event(2, 178, 1), event(0, 137, 2)]).length, 1);
assert.deepEqual(cross([a, event(0, 178, 2)]), []);
assert.deepEqual(cross([a, b, event(1, 137, 3)]), []);
assert.deepEqual(cross([a, b, event(0, 108, 3)]), []);
const mirrored = [{ ...ecc, mirror: event(0, 48, 10) }, { ...impacted, mirror: event(1, 94, 13) }];
assert.equal(cross(mirrored)[0].elapsed, '+3 ms');
assert.deepEqual(cross(mirrored, [{ kind: 'reset', line: 12, gpu: 0 }]), []);
assert.deepEqual(cross([mirrored[0], { ...impacted, mirror: event(1, 94, 9) }]), []);

// No FM port map: surface related evidence without assigning an affected GPU.
const sw = event(0, 22003, 1, { kind: 'sxid', gpu: null, deviceNamespace: 'nvswitch',
  address: '0000:c1:00.0', structured: { severity: 'fatal', link: 0 } });
const link = event(1, 74, 2, { boot: null, timeInfo: { kind: 'uptime_seconds', boot: null } });
const fabric = run([sw, link]);
assert.equal(fabric.incidents.length, 0);
assert.deepEqual(fabric.hints.get(sw), [link]);
assert.deepEqual(fabric.hints.get(link), [sw]);
assert.equal(run([sw, event(1, 45, 2)]).hints.size, 0);
assert.equal(run([sw, link, { ...sw, line: 4, time: '20.004' }]).hints.size, 0);
for (const structured of [{ severity: 'non-fatal', link: 0 }, { severity: 'fatal', link: null }]) {
  assert.equal(run([{ ...sw, structured }, link]).hints.size, 0);
}

// Channel-level impact reports must not become independent ECC sources.
const head = (id, n) => event(id, 94, n, {raw: 'Contained: SM (0x1)'});
const channel = (id, n) => event(id, 94, n, {raw: 'pid=73, name=app, Ch 000' + n});
const stream = [ecc, event(0, 63, 2), head(0, 3), channel(0, 4), channel(0, 5), event(0, 154, 6),
  event(1, 137, 7), head(1, 8), channel(1, 9), event(2, 137, 10), head(2, 11), channel(2, 12),
  event(0, 48, 13, {time: '129.000'}), event(0, 63, 14, {time: '129.010'})];
const fanout = run(stream);
assert.equal(fanout.incidents.length, 2);
assert.equal(fanout.incidents[0].channelCount, 4);
assert.deepEqual(fanout.incidents[0].peers.cards, cards.slice(0, 3));
assert.equal(fanout.byEvent.get(stream[8]).priority, 58);
assert.equal(fanout.owner.get(stream[3]), stream[2]);
assert.deepEqual(fanout.incidents[1].steps, stream.slice(-2));
assert.equal(cross(stream.slice(0,9)).length, 0);
assert.equal(cross([...stream, event(3, 178, 9)]).length, 0);
assert.equal(run([head(1, 1), channel(1, 2), {...channel(1, 3),time:'22.001'}]).owner.size, 1);
assert.equal(run([head(1, 1), channel(1, 2), {...channel(1, 3),raw:'pid=72, Ch 00ff'}]).owner.size, 1);
assert.equal(run([channel(1, 1), channel(1, 2)]).owner.size, 0);
assert.equal(run([channel(0, 1), event(0, 154, 2), event(0, 48, 3), event(0, 63, 4)])
  .incidents.some(i => i.steps.some(e => e.code === '48') && i.steps.some(e => e.code === '94')), false);
assert.equal(cross([ecc, impacted].map(e => ({...e, time:'4月 10 10:39:35'}))).length, 1);
assert.equal(cross([ecc, impacted].map(e => ({...e, time:'2026-04-22T21:25:20.505406921Z',timeInfo:{host:String(e.gpu)}}))).length, 0);

import { fabricEvidence } from '../frontend/src/lib/fabricEvidence.js';
const x74 = event(1, 74, 1, {time: '4月 10 10:39:35',raw:'4月 10 10:39:35 demo kernel: NVRM: Xid'});
const port = {address:cards[1].pci, time:'2026-04-10T10:39:35', line:24};
const check = (...fabricPorts) => fabricEvidence({events:[x74], fabricPorts});
assert.equal(check(port).matches.get(x74),port);
assert.equal(check(port, {...port,line:25}).matches.size,1);
assert.equal(check(port, {...port,time:'2025-04-10T10:39:35'}).matches.size,0);
for (const patch of [{address:cards[0].pci},{host:'other'},{time:'2026-04-10T10:39:34'},{time:'2026-04-10T10:39:35Z'}]) {
  assert.equal(check({...port,...patch}).matches.size,0);
}
assert.equal(check({...port,host:'demo'}, {...port,address:cards[3].pci,host:'demo'}).groups[0].ports.size,2);

const dropped = {...x74, code:'79',time:'2026-04-10T10:39:35+08:00'};
const portReport = { events:[dropped], fabricPorts:[port, {...port,line:27}] };
const linked = fabricEvidence(portReport);
assert.equal(linked.matches.get(dropped),port);
assert.deepEqual(linked.groups[0].ports.get(port.address).lines,[24,27]);
assert.equal(fabricEvidence({...portReport,events:[{...dropped,time:'2026-04-10T10:39:36+08:00'}]}).matches.size,0);
