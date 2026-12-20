import test from 'node:test';
import assert from 'node:assert/strict';
import { recurringFaults } from '../frontend/src/lib/recurringFaults.js';
import { portInventory } from '../frontend/src/lib/faultLocation.js';

const gpus = [1,2].map(id => ({id, pci: '0000:0' + id + ':00.0', uuid: 'gpu-12345678-1234-1234-1234-12345678900' + id}));
const report = {complete:true, gpus, subnetRoutes:gpus.map(g => ({
  address:g.pci, uuid:g.uuid, link:0, switch:'0x000000001234abcd', port:g.id, kind:'history',
}))};
function outage(min, swap = false) {
  const primary = gpus.map(({id,pci}) => ({gpu:id, address:pci, line:100 + min + id, code:'79',
    time:'2026-12-12T01:' + String(min).padStart(2,'0') + ':00.00' + (swap ? 3-id : id) + 'Z'}));
  return {kind:'outage', primary, location:{pci:{shared:'0000:00:01.1'}}};
}

test('共同掉线按身份和时间比对，跨镜像找有日期的证据，保留过程索引', () => {
  const first = outage(1);
  const e = first.primary[0];
  e.mirrors = [{time:e.time, line:42}];
  e.time = 'Dec 12 01:01:00';
  const [result] = recurringFaults(report,[outage(5,true),first]);
  assert.equal(result.changed,true);
  assert.equal(result.scope,'共同 PCIe 上游 0000:00:01.1');
  assert.deepEqual(result.switches,['0x000000001234abcd']);
  assert.deepEqual(result.items.map(t=>t.index),[1,0]);
  assert.equal(result.items[0].line,42);
  assert.equal(result.items[1].order,'02:00.0、01:00.0');
});

test('拒绝不完整、时间不明、身份冲突、仅时间接近和同一窗口的重复证据', () => {
  const pair = [outage(0),outage(5)];
  assert.deepEqual(recurringFaults({...report,complete:false},pair),[]);
  assert.deepEqual(recurringFaults({...report,gpus:[gpus[0],{...gpus[1],uuid:gpus[0].uuid}]},pair),[]);
  assert.deepEqual(recurringFaults({...report,gpus:[gpus[0],{...gpus[1],identityHistory:{alarms:[]}}]},pair),[]);
  assert.deepEqual(recurringFaults(report,[outage(1),outage(4)]),[]);
  assert.deepEqual(recurringFaults(report,[pair[0],{...pair[1],kind:'concurrent'}]),[]);
  pair[1].primary[1].time='Sep 23 12:59:00';
  assert.deepEqual(recurringFaults(report,pair),[]);
});

test('NVLink 同时上报不判先后，缓存推算不作共用交换机证据', () => {
  const pair = [outage(1),outage(9,true)];
  for (const p of pair) {
    p.kind = 'fabric';
    for (const e of p.primary) { e.code = '74'; e.time = p.primary[0].time; }
  }
  const [result] = recurringFaults({...report,subnetRoutes:report.subnetRoutes.map(r=>({...r,kind:'cache'}))},pair);
  assert.equal(result.code,'74');
  assert.equal(result.changed,false);
  assert.deepEqual(result.switches,[]);
});

test('历史节点独立于 PCI，身份不匹配时拒绝关联', () => {
  assert.equal(portInventory(report).size,2);
  const unbound = {kind:'history',nodeGuid:'0x0000000000123456',link:0};
  const ports = portInventory({...report,gpus:[],subnetRoutes:[...report.subnetRoutes,unbound]});
  assert.deepEqual([...ports.keys()],[unbound.nodeGuid]);
});
