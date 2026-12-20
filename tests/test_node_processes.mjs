import assert from 'node:assert/strict';
import { analyzeSequences } from '../frontend/src/lib/incidents.js';
import { fabricEvidence } from '../frontend/src/lib/fabricEvidence.js';

const gpus = [0, 1, 2, 3].map(id => ({ id, pci: '0000:4' + id + ':00.0', uuid: 'GPU-' + id }));
const event = (gpu, code, line, time, extra = {}) => ({
  id: 'e' + line, kind: 'xid', gpu, address: gpus[gpu].pci, code: String(code), line,
  source: 'report', section: 'dmesg', raw: 'NVRM: Xid ' + code, time: time.toFixed(6),
  timeInfo: {kind: 'uptime_seconds'}, ...extra,
});
const sw = (line, t, extra = {}) => event(0, 24007, line, t, {kind: 'sxid', gpu: null,
  address: '0000:05:00.0', structured: {severity:'fatal',link:0}, ...extra});
const run = (events, options = {}) => analyzeSequences({events,gpus,...options});
const nodes = (...args) => run(...args).processes.filter(n => n.kind);
const drop = event(0,79,1,10), link = event(1,74,4,10.5);
const reboot = (gpu,line,time) => event(gpu,154,line,time,{raw:'GPU recovery action changed to 0x2 (Node Reboot Required)'});
const series = [drop,sw(2,10.1),sw(3,10.2),link,event(1,74,5,11.5),event(2,74,6,12),
  ...Array.from({length:250},(_,i)=>event(1,45,i+7,13)),reboot(3,257,13)];
const snapshot = structuredClone(series);
const {processes:[node],byEvent} = run(series);
assert.equal(node.kind,'fabric');
assert.equal(node.cards.length,3);
assert.equal(node.compact.length,3);
assert.equal(node.steps.length,255);
assert.equal(node.switches.length,2);
assert.deepEqual(node.indices, [0,1,3]);
assert.equal(byEvent.get(link).priority,26);
assert.deepEqual(series,snapshot);
assert.equal(nodes([event(1,74,1,10),event(0,79,2,10.9)])[0].kind,'fabric');
assert.equal(nodes([drop,event(1,79,2,10.00011)])[0].kind,'outage');
assert.equal(nodes([drop,event(1,79,2,50)])[0].kind,'concurrent');
assert.equal(nodes([drop,event(1,74,2,50)])[0].kind,'concurrent');
assert.equal(nodes([drop,event(1,74,2,50),sw(3,70)])[0].switches.length,0);
assert.equal(nodes([event(1,74,1,1),event(2,74,2,61)])[0].kind,'fabric');
assert.equal(nodes([event(1,95,1,1),event(2,95,2,26)])[0].kind,'concurrent');
assert.equal(nodes([drop,reboot(0,2,10),reboot(1,3,10)])[0].kind,'impact');
assert.equal(nodes([drop,reboot(0,2,10),reboot(1,3,10)])[0].cards.length,1);
assert.deepEqual(nodes([reboot(0,1,1),reboot(1,2,1)]),[]);
assert.deepEqual(nodes([event(0,45,1,1),event(1,45,2,1)]),[]);
assert.deepEqual(nodes([drop,event(0,74,2,10),event(1,45,3,10)]),[]);
assert.deepEqual(nodes([drop,event(0,45,2,80),event(1,74,3,200)]),[]);
assert.deepEqual(nodes([drop,event(1,74,2,190.000001)]),[]);
assert.deepEqual(nodes([event(0,62,1,10),...Array.from({length:144},(_,i)=>event(0,158,i+2,20+i*30)),
  event(1,62,146,4330)]),[]);
const rpc = [drop,event(0,119,2,55),event(0,119,3,100),event(0,119,4,145),sw(5,190),event(1,74,6,192)];
assert.equal(nodes(rpc)[0].kind,'fabric');
assert.deepEqual(nodes(rpc,{lifecycleEvents:[{kind:'reset',line:4.5,gpu:0}]}),[]);
for(const kind of ['reset','driver_load'])assert.deepEqual(nodes([drop,link],{lifecycleEvents:[{kind,line:2}]}),[]);
for(const patch of [{truncated:true},{address:'wrong'},{boot:'x'},{section:'next'},{source:'next'},{time:'—'},
  {time:'9.999'},{timeInfo:{host:'other',kind:'uptime_seconds'}},{occurrenceCount:12}])
  assert.deepEqual(nodes([drop,{...link,...patch}]),[]);
const sameUuid = [gpus[0],{...gpus[1],uuid:gpus[0].uuid}];
assert.deepEqual(nodes([drop,link],{gpus:sameUuid}),[]);
assert.equal(nodes([drop,link],{gpus:[gpus[0],{...gpus[1],uuid:'冲突'}]})[0].uncertain,true);
assert.equal(run([drop,link]).incidents.filter(n=>n.peers).length,0);
const stamp = 'Apr 10 10:39:35', alarm = sw(5,12,{time:stamp});
const record = {line:23,code:'24007',link:0,address:alarm.address,time:'2026-04-10T10:39:35'};
const match = (...fabricSwitches)=>fabricEvidence({events:[alarm],fabricSwitches}).switches.get(alarm);
assert.equal(match(record),record);
for(const patch of [{link:1},{code:'24008'},{address:link.address},{time:'2026-04-10T10:39:34'},{host:'other'}])
  assert.equal(match({...record,...patch}),undefined);
assert.equal(match(record,{...record,time:'2025-04-10T10:39:35'}),undefined);
const journal = [drop,link].map(e=>({...e,time:stamp,section:'journalctl -b -0'}));
const second = [drop,link].map(e=>({...e,line:e.line+10}));
assert.equal(nodes([...journal,...second])[0].copies.length,1);
assert.equal(nodes([...journal,...second.map(e=>({...e,raw:e.raw+' different'}))]).length,2);
assert.equal(nodes([...journal.map(e=>({...e,section:'journalctl -b -1'})),...second]).length,2);

assert.deepEqual(nodes([drop,event(1,48,2,10.1),event(1,63,3,10.2)]),[]);
assert.deepEqual(node.repetitions,[1,2,1]);

const placeholder = gpus.map(g => ({...g, uuid:'GPU-00000000-0000-0000-0000-000000000000'}));
assert.equal(nodes([event(0,95,1,1),event(1,95,2,45)],{gpus:placeholder})[0].kind,'concurrent');
const endpoints = [event(0,74,1,0),event(1,74,2,54),event(2,62,3,208),event(2,74,4,208)];
assert.equal(nodes(endpoints).length,1);
assert.equal(nodes(endpoints)[0].cards.length,3);
assert.equal(nodes([event(0,74,1,0),event(0,74,2,54),event(1,74,3,208)]).length,0);

const sys = [drop,link].map((e,i) => ({...e,time:stamp,raw:'Apr 10 10:39:35 host kernel: [100.' + (i ? '611000' : '000000') + '] NVRM: Xid'}));
assert.equal(nodes(sys)[0].offsets[1],'+611 ms');
assert.equal(nodes(sys.map((e,i) => i ? {...e,raw:e.raw.replace('100.', '105.')} : e))[0].offsets[1],'同一秒');

// Staggered drops can share the original node recovery request.
const staggered = [drop, reboot(0,2,10), reboot(1,3,10), event(1,79,4,13)];
assert.equal(nodes(staggered)[0].kind,'outage');
assert.notEqual(nodes([drop,reboot(0,2,10),reboot(2,3,10),staggered[3]])[0]?.kind,'outage');
assert.notEqual(nodes([drop,reboot(0,2,11),reboot(1,3,11),staggered[3]])[0]?.kind,'outage');
assert.notEqual(nodes([...staggered.slice(0,3),event(1,79,4,191)])[0]?.kind,'outage');

const withLink = [...staggered.slice(0,3),event(1,145,4,10.2,{raw:'RLW_SRC_TRACK Nonfatal XC1 i0 Link 00 (0x04080107 0x00000008)'}),
  event(1,45,5,10.3),event(1,79,6,13)];
const grouped = nodes(withLink);
assert.equal(grouped.length,1);
assert.equal(grouped[0].steps.length,6);
assert.equal(grouped[0].kind,'fabric');
