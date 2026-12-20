import { test } from 'node:test';
import assert from 'node:assert/strict';
import { portInventory, remoteLinks } from '../frontend/src/lib/faultLocation.js';
import { slotRoutes, outageTimeline } from '../frontend/src/lib/slotHistory.js';

const list = (n, fn) => Array.from({length:n}, (_, i) => fn(i));
const gpus = list(8, id => ({ id, pci: '0000:2' + id + ':00.0', uuid: 'gpu-11111111-1111-1111-1111-11111111111' + id }));
const start = 'Oct 12 11:05:00';
const slotHistory = gpus.map(({pci, uuid}, i) => ({
  address:pci, uuid, slot:i + 1, nodeGuid:'0x100000000000000' + i, year:'2026',
  missingLine:200+i, when:i ? 'Oct 12 11:05:02' : start,
  response:'Oct 12 11:05:01', responseLine:100+i,
  ports:list(18, link => ({ link, downLine:500+i*18+link, micros:'000012' })),
}));
const subnetRoutes = slotHistory.flatMap(({nodeGuid,missingLine}) =>
  list(18,link => ({ nodeGuid, link, missingLine, kind:'history', switch:'0x200000000000000' + link%2, port:link+1 })));
const report = { gpus, slotHistory, subnetRoutes, complete:true, server:{time:'Oct 12 12:45:00 CST 2026'} };
const drops = gpus.map(({pci},i) => ({ address:pci, line:10+i*3, section:'journalctl -b -0', time:i ? 'Oct 12 11:05:03' : start }));
const graph = { slots:slotRoutes(report), report };
function trace() {
  return {address:gpus[7].pci, link:0, event:{code:'145', line:11, section:'journalctl -b -0', time:start}};
}

test('历史推算保留原始 GUID 且不能形成实测边', () => {
  const before = structuredClone(report);
  assert.equal(portInventory(report).get(gpus[7].pci)[0].card.nodeGuid,slotHistory[7].nodeGuid);
  assert.equal(remoteLinks(report).size,0);
  assert.deepEqual(before,report);
  const mismatch = structuredClone(report);
  mismatch.gpus[7].uuid = gpus[0].uuid;
  assert.equal(slotRoutes(mismatch),null);
  assert.equal(portInventory(mismatch).size,8);
  assert.equal(portInventory(mismatch).get(gpus[7].pci),undefined);
  assert.equal(slotRoutes({...report,complete:false}),null);
});

test('首批掉线和当前启动匹配后，交叉展示响应与实际端口断开记录', () => {
  const t = trace();
  const timeline = outageTimeline({kind:'fabric'},drops,[t],graph);
  assert.equal(t.history.port,1);
  assert.deepEqual(timeline.map(x=>x.kind),['drop','link','down','response','down','drop']);
  assert.equal(timeline[3].line,107);
  assert.equal(timeline[4].devices.length,7);
  assert.equal(timeline[4].line,518);
});

test('旧启动、首报冲突、缺卡和其他年份均不推断对端', () => {
  for (const change of [d=>d.pop(),d=>{d[0].section='journalctl -b -1';},
    d=>{[d[0].address,d[1].address]=[d[1].address,d[0].address];},
    (_,g)=>{g.report.server.time='Oct 12 12:45:00 CST 2025';}]) {
    const d=structuredClone(drops), g=structuredClone(graph), t=trace();
    change(d,g);
    const rows = outageTimeline({kind:'fabric'},d,[t],g);
    assert.equal(t.history,undefined);
    assert.ok(!rows.some(r=>r.kind==='down'));
    assert.equal(rows[1].kind,'link');
  }
});

test('跨厂商历史链路必须匹配同一模块和 GUID，排除法不参与关联', () => {
  const r = structuredClone(report);
  const card = r.slotHistory[0];
  card.source = 'module';
  assert.equal(slotRoutes(r), null);
  const position = { slot: card.slot, kind: 'verified', nodeGuid: card.nodeGuid };
  r.gpus[0].modulePosition = position;
  assert.equal(slotRoutes(r).size, 8);
  position.kind = 'inferred';
  assert.equal(slotRoutes(r), null);
  position.kind = 'history';
  position.nodeGuid = r.slotHistory[1].nodeGuid;
  assert.equal(slotRoutes(r), null);
});
