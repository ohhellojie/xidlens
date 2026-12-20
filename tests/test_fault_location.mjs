import { inventoryDevice, eventIdentity } from '../frontend/src/lib/deviceHistory.js';
import assert from 'node:assert/strict';
import { analyzeSequences } from '../frontend/src/lib/incidents.js';
import { trainingPeers, portInventory, remoteLinks, linkSymptom, localizeProcesses } from '../frontend/src/lib/faultLocation.js';

const A = '0000:41:00.0', B = '0000:42:00.0', C = '0000:43:00.0';
const hub = '0000:20:01.0', sw = '0000:07:00.0';
const gpus = [A,B,C].map((pci, id) => ({id,pci,uuid:'GPU-12345678-1234-1234-1234-12345678900'+id}));
function xid(gpu, code, line, t = '11:00:00') {
  return {kind:'xid',code:String(code),gpu,address:gpus[gpu].pci,line,section:'journalctl -b -1',
    raw:code === 74 ? 'NVLink: fatal error detected on link 0(0x10000000, 0x0)' : '',
    time:'Mar 11 '+t,source:'demo',id:'e'+line};
}
const sx = {...xid(1,24007,2),address:sw,gpu:null,kind:'sxid',structured:{severity:'fatal',link:57}};
const fm = {code:'24007',address:sw,link:57,time:'2026-03-11T11:00:00',line:87};
const port = {uuid:gpus[1].uuid,link:0,remote:sw,remoteLink:57,headerLine:99,line:100};
const base = {gpus,events:[xid(0,79,1),sx,xid(1,74,3)],fabricSwitches:[fm],nvlinkPorts:[port]};
const locate = patch => analyzeSequences({...base,...patch}).processes[0]?.location;
const exact = locate({});
assert.equal(exact.level,'port');
assert.equal(exact.paired,1);
assert.equal(exact.traces[0].fm.line,87);
assert.equal(exact.historical,true);
for (const change of [{remoteLink:0},{remote:B},{remote:'0001:07:00.0'},{uuid:gpus[0].uuid},{link:1}]) {
  assert.equal(locate({nvlinkPorts:[{...port,...change}]}).paired,0);
}
const other = {...port,uuid:gpus[2].uuid,remoteLink:55};
const many = locate({events:[...base.events,xid(2,74,4),{...sx,line:5,structured:{severity:'fatal',link:55}}],
  nvlinkPorts:[port,other]});
assert.equal(many.paired,2);
assert.match(many.title,/07:00.0/);
assert.equal(locate({nvlinkPorts:[port,{...port,remoteLink:1}]}).paired,0);
assert.equal(locate({nvlinkPorts:[port,{...other,remoteLink:57}]}).paired,0);
assert.equal(locate({nvlinkPorts:[port,port]}).paired,1);
assert.equal(remoteLinks({...base,gpus:[...gpus,{...gpus[1],pci:C}]}).size,0);
assert.equal(remoteLinks({...base,gpus:[{...gpus[1],uuid:'冲突'}]}).size,0);
assert.equal(locate({events:base.events.map(e=>e===sx?{...e,section:'other'}:e)}).paired,0);
assert.equal(locate({events:base.events.map(e=>e===sx?{...e,structured:{severity:'non-fatal',link:57}}:e)}).paired,0);
assert.equal(locate({nvlinkPorts:[{...port,remote:A}]}).level,'peer');
assert.equal(locate({nvlinkPorts:[{...port,remote:A},{...port,uuid:gpus[0].uuid,link:57,remote:B,remoteLink:1}]}).level,'drop');
assert.equal(linkSymptom('on link 5(0, 0x10000)'),'');
assert.equal(linkSymptom('on link 5(0x0, 0x200000)'),'');
assert.match(linkSymptom('on link 2(0x20, 0x0)'),/ECC/);
assert.match(linkSymptom('on link 2(0x200000, 0x0)'),/信号/);
assert.match(linkSymptom('on link 2(0x10010000, 0x0)'),/物理/);

const matrix = {mode:'m',complete:true,mapping:{GPU0:A,GPU1:B},labels:['GPU0','GPU1'],
  rows:[{label:'GPU0',cells:['X','NV4'],evidence:{line:20}},{label:'GPU1',cells:['NV4','X']}]};
const aggregate = m => locate({nvlinkPorts:[],diagnostics:{matrices:[m]}});
assert.equal(aggregate(matrix).matrix.length,1);
assert.equal(aggregate(matrix).paired,0);
assert.equal(aggregate({...matrix,mode:'mp'}).matrix.length,0);
assert.equal(aggregate({...matrix,complete:false}).matrix.length,0);
assert.equal(aggregate({...matrix,rows:[matrix.rows[0],{label:'GPU1',cells:['PXB','X']}]}).matrix.length,0);

const events = [xid(0,79,1),xid(1,79,3)];
const edge = (address,parent) => ({address,parent,evidence:[{line:17}]});
const topology = [edge(A,hub),edge(B,hub)];
const nodes = {[hub]:{address:hub,bridge:true}};
const pci = changes => locate({events,nodes,diagnostics:{topology},...changes});
assert.equal(pci({}).pci.shared,hub);
assert.equal(pci({}).level,'bridge');
assert.equal(pci({diagnostics:{topology:[topology[0],{...topology[1],ambiguous:true}]}}).pci.shared,null);
assert.equal(pci({diagnostics:{topology:[...topology,edge(hub,hub)]}}).level,'separate');
assert.equal(pci({nodes:{...nodes,[A]:{physicalFunction:hub}}}).level,'separate');
const aer = {...xid(0,0,2),kind:'aer',address:hub,raw:'PCIe Bus Error: severity=Uncorrectable (Fatal)'};
assert.equal(pci({events:[...events,aer]}).level,'aer');
for (const patch of [{raw:'PCIe Bus Error: severity=Corrected'},{boot:'new'},{address:C},
  {time:'Mar 11 11:10:00'},{section:'another'},{truncated:true}]) {
  assert.equal(pci({events:[...events,{...aer,...patch}]}).level,'bridge');
}
const field = value => [{value, evidence:{line:19}}];
const range = {address:hub,bridge:true,fields:{secondary:field('41'),subordinate:field('44')}};
assert.equal(pci({diagnostics:{},nodes:{[hub]:range}}).level,'range');
assert.equal(pci({diagnostics:{},nodes:{[hub]:{...range,address:'0001:20:00.0'}}}).level,'separate');
assert.equal(pci({diagnostics:{},nodes:{[hub]:range,[C]:{...range,address:C}}}).level,'separate');
assert.equal(localizeProcesses(null,[]).length,0);

const lossRoute = {...port,uuid:gpus[0].uuid,remoteLink:7};
const loss = {...sx,code:'20034',line:8,time:'Mar 11 11:00:15',structured:{severity:'fatal',link:7}};
const after = {events:[...base.events,loss],nvlinkPorts:[port,lossRoute]};
assert.equal(locate(after).down[0].route.local,A);
assert.equal(locate(after).paired,1);
assert.equal(locate({...after,lifecycleEvents:[{kind:'reset',line:6}]}).down.length,0);
assert.equal(locate({...after,nvlinkPorts:[port]}).down.length,0);
assert.equal(locate({...after,events:[...base.events,{...loss,time:'Mar 11 11:04:00'}]}).down.length,0);
assert.equal(remoteLinks({...base,gpus:[...gpus,{...gpus[0],pci:B}]}).size,0);
assert.equal(locate({events:[...base.events,{...sx,line:7}]}).paired,1);
assert.equal(exact.traces[0].timing,'同一显示秒');
assert.equal(locate(after).down[0].timing,'交换机晚约 15 秒');
const encoded = {...xid(1,149,3),raw:'NETIR_LINK_DOWN Link 00 (0x00a00011 0x0 0x0)'};
const single = (event,patch) => localizeProcesses({...base,events:[sx,event],server:{driver:'580.1'},...patch},
  [{steps:[event]}])[0].location;
assert.equal(single(encoded).paired,1);
assert.equal(single(encoded,{server:{driver:'570.1'}}),undefined);
assert.equal(single({...encoded,raw:encoded.raw.replace('00 ', '-1 ')}),undefined);
assert.equal(single({...encoded,time:'Mar 11 11:00:01'}).paired,0);
assert.equal(single(encoded,{events:[{...sx,line:1},encoded],lifecycleEvents:[{line:2}]}).paired,0);
const incomplete = locate({events:[...base.events,xid(2,74,4),
  {...sx,line:5,structured:{severity:'fatal',link:55}},
  {...xid(2,74,6),raw:'NVLink: fatal error detected on link 3(0x0, 0x0)'}],nvlinkPorts:[port,other]});
assert.equal(incomplete.paired,2);
assert.doesNotMatch(incomplete.title,/优先核对 NVSwitch/);

const uptime = (e, line, time) => ({...e, line, time, section:'dmesg',timeInfo:{kind:'uptime_seconds'}});
const mirror = {...uptime(events[0],88,'200.150'),sequence:true};
const rawStatus = uptime({...aer,raw:'AER: aer_status: 0x00000041'},87,'200.100');
function statusAt(copy, status=rawStatus) {
  return pci({events:[{...events[0],mirrors:[copy]},events[1],status]}).pci;
}
assert.equal(statusAt(mirror).status[0].timing,'AER早 50 ms');
assert.equal(statusAt(mirror).alarms.length,0);
assert.equal(statusAt(mirror,{...rawStatus,raw:aer.raw}).alarms.length,1);
assert.equal(statusAt({...mirror,sequence:false}).status.length,0);
assert.equal(statusAt({...mirror,address:B}).status.length,0);
assert.equal(statusAt(mirror,{...rawStatus,address:B}).status.length,0);
assert.equal(statusAt(mirror,{...rawStatus,raw:'AER: aer_status: 0x00000000'}).status.length,0);

const wiring={address:B,uuid:gpus[1].uuid.toLowerCase(),module:4,link:0,topologyLine:21,gpuLine:35,switchLine:26};
const dated={...fm,wiring};
const backed={complete:true,nvlinkPorts:[],fabricSwitches:[dated]};
assert.equal(locate(backed).level,'model');
assert.equal(locate(backed).inferred,1);
assert.equal(locate(backed).paired,0);
assert.equal(locate({...backed,nvlinkPorts:[port]}).inferred,0);
assert.equal(locate({...backed,nvlinkPorts:[port]}).paired,1);
for(const change of [{address:A},{link:1},{uuid:gpus[2].uuid.toLowerCase()}]){
  assert.equal(locate({...backed,fabricSwitches:[{...dated,wiring:{...wiring,...change}}]}).inferred,0);
}
assert.equal(locate({...backed,complete:false}).inferred,0);
assert.equal(locate({...backed,events:[base.events[0],base.events[2]]}).inferred,0);
const withHost=base.events.map(e=>({...e,timeInfo:{host:'demo'}}));
const copy={...fm,line:99,time:'Mar 11 11:00:00',host:'demo'};
const duplicated={...backed,events:withHost,fabricSwitches:[dated,copy]};
assert.equal(locate(duplicated).inferred,1);
assert.equal(locate({...duplicated,fabricSwitches:[...duplicated.fabricSwitches,
  {...dated,line:88,time:'2025-03-11T11:00:00'}]}).inferred,0);
const inline={...copy,line:2,section:'journalctl -b -1',delta:{address:B,gpuLine:4,listLine:3,priorLine:null}};
const delayed={...withHost[2],line:6,time:'Mar 11 11:00:30'};
const deltaCase={...backed,events:[withHost[0],delayed],fabricSwitches:[inline]};
assert.equal(locate({...deltaCase,events:[withHost[0],{...delayed,time:'Mar 11 11:00:00'}]}).level,'delta');
assert.equal(locate({...deltaCase,events:[withHost[0],{...delayed,time:'Mar 11 11:00:00'}],
  fabricSwitches:[{...inline,host:'other'}]}).inferred,0);
assert.equal(locate({...deltaCase,events:[withHost[0],{...delayed,time:'Mar 11 11:00:00'},
  {...delayed,raw:'on link 1(0x0, 0x0)',line:7}]}).inferred,0);

// A predicted inventory never supplements a partial measured table, nor a conflicting device.
{
  const route = { address: B, uuid: gpus[1].uuid.toLowerCase(), link: 0, remote: sw, remoteLink: 17 };
  const report = { gpus, complete: true, fabricRoutes: [route] };
  assert.equal(portInventory(report).get(B)[0].remoteLink, 17);
  assert.equal(portInventory({ ...report, nvlinkPorts: [port] }).get(B)[0].remoteLink, 57);
  assert.equal(portInventory({ ...report, complete: false }).size, 0);
  assert.equal(portInventory({ ...report, gpus: [gpus[0]] }).size, 0);
  assert.equal(portInventory({ ...report, gpus: [...gpus, { ...gpus[1], pci: A }] }).size, 0);
  assert.equal(remoteLinks(report).size, 0);
}

// Dense A800 query ordinals and sparse remote identifiers must not cancel one another.
{
  const physical = [1, 3, 4, 5, 6, 7, 9, 11];
  const cards = gpus.slice(0, 2).map(g => ({ ...g, model: 'A800 PCIe' }));
  const rows = cards.flatMap((g, index) => physical.map((remoteLink, link) => ({
    uuid: g.uuid, link, remote: cards[1-index].pci, remoteLink, line: index * 10 + link + 1
  })));
  const report = { gpus: cards, nvlinkPorts: rows };
  assert.deepEqual(portInventory(report).get(A).map(t => t.remoteLink), physical);
  assert.equal(remoteLinks(report).size, 0);
  assert.equal(portInventory({ ...report, gpus }).get(A).length, 2);
  rows[0].remoteLink = 3;
  assert.ok((portInventory(report).get(A)?.length || 0) < 8);
}

// Address reuse: restore the display only. Never use the new card for a historical fault.
{
  const [old, now] = gpus.map(g => g.uuid.toLowerCase());
  const gpu = { pci: B, uuid: '冲突', sn: '冲突', fields: { uuid: [{value: old}, {value: now}] },
    identityHistory: { current: { uuid: now, sn: '123', procLine: 33, smiLine: 34 },
      alarms: [{uuid: old, eventLine: 5, code: '79'}, {uuid: now, eventLine: 21, code: '79'}] } };
  const report = { gpus: [gpu], complete: true, nvlinkPorts: [port] };
  assert.equal(portInventory(report).get(B)[0].remote, sw);
  assert.equal(remoteLinks(report).size, 0);
  assert.equal(inventoryDevice(gpu).sn, '123');
  assert.equal(gpu.uuid, '冲突');
  assert.equal(eventIdentity(gpu, {line: 5, code: '79'}).uuid, old);
  assert.equal(eventIdentity(gpu, {line: 21, code: '79', mirrors: [{line: 5}]}), null);
  assert.equal(eventIdentity(gpu, {line: 8, code: '79'}), null);
}
{
  const routes = [0, 1].map(i => ({ address: gpus[i].pci, uuid: gpus[i].uuid.toLowerCase(),
    remote: gpus[1 - i].pci, remoteUuid: gpus[1 - i].uuid.toLowerCase(), link: 0, remoteLink: 8 }));
  const report = { complete: true, gpus, bridgeRoutes: routes };
  assert.equal(portInventory(report).size, 2);
  assert.equal(remoteLinks(report).size, 0);
  assert.equal(portInventory({ ...report, nvlinkPorts: [port] }).size, 1);
  assert.equal(portInventory({ ...report, complete: false }).size, 0);
  assert.equal(portInventory({ ...report, gpus: [gpus[0]] }).size, 0);
}

{
  const one = { ...xid(0, 74, 5), raw: 'NVLink: Failed to train link 0 to remote PCI:0000:42:00' };
  const two = { ...one, line: 8, raw: one.raw.replace('link 0', 'link 1') };
  assert.deepEqual(trainingPeers([one, { ...one, line: 6 }, two]), [
    { local: A, remote: B, link: 0, line: 5 }, { local: A, remote: B, link: 1, line: 8 },
  ]);
  assert.deepEqual(trainingPeers([{ ...one, code: '79' }, { ...one, address: B },
    { ...one, raw: one.raw + '.77' }, { ...one, truncated: true }]), []);
}
