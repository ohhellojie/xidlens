import { slotRoutes, outageTimeline } from './slotHistory.js';
import { inventoryDevice } from './deviceHistory.js';
import { fabricCandidates, inferEndpoints } from './fabricCandidates.js';
import { decodedLink } from './linkPolicy.js';
import { adjacent, clock } from './eventTime.js';

const bdf = /^[a-f0-9]{4}:[a-f0-9]{2}:[a-f0-9]{2}\.[0-7]$/;
const uuid = /^gpu-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const short = a => a.replace(/^0000:/, '');
const unique = items => [...new Set(items)];
const endpoint = (address, link) => address + '/' + link;
const nonzeroId = id => uuid.test(id) && !/^gpu-[0-]+$/.test(id);
const getId = gpu => String(gpu.uuid || '').toLowerCase();

// Some A800 bridges expose dense local ordinals and physical remote ports.
// Accept the raw query for display only when both complete directions agree.
// This does not establish which numbering convention a driver uses in an Xid.
function sparsePeers(report, routes, reverse) {
  const ports = [1, 3, 4, 5, 6, 7, 9, 11];
  const cards = new Set((report.gpus || []).filter(g => /\bA800\b/i.test(g.model)).map(g => g.pci));
  const counts = new Map(), peers = new Map();
  if (cards.size < 2) return peers;
  for (const key of routes.keys()) {
    const local = key.split('/')[0];
    counts.set(local, (counts.get(local) || 0) + 1);
  }
  for (const local of cards) {
    const remote = routes.get(endpoint(local, 0))?.remote;
    if (!cards.has(remote) || counts.get(local) !== ports.length || counts.get(remote) !== ports.length) continue;
    if (ports.every((port, link) => {
      const row = routes.get(endpoint(local, link));
      if (row?.remote !== remote || !ports.includes(row.remoteLink)) return false;
      const back = routes.get(endpoint(remote, ports.indexOf(row.remoteLink)));
      return back?.remote === local && back.remoteLink === port &&
        reverse.get(endpoint(remote, row.remoteLink)) === endpoint(local, link) &&
        reverse.get(endpoint(local, port)) === endpoint(remote, back.link);
    })) peers.set(local, remote);
  }
  return peers;
}

// Never bind a route by the ordinal printed by nvidia-smi. A card can
// disappear from that enumeration, and a replacement can reuse the BDF.
export function remoteLinks(report) {
  return measuredLinks(report, false);
}

function measuredLinks(report, inventory) {
  const identities = new Map(), routes = new Map(), reverse = new Map();
  const addresses = new Map();
  for (const gpu of report.gpus || []) addresses.set(gpu.pci, (addresses.get(gpu.pci) || 0) + 1);
  for (const gpu of report.gpus || []) {
    const id = getId(gpu);
    const ids = unique([id, ...(gpu.fields?.uuid || []).map(x => String(x.value).toLowerCase())].filter(nonzeroId));
    for (const candidate of ids) {
      const valid = id === candidate && ids.length === 1 && !identities.has(id) && bdf.test(gpu.pci) && addresses.get(gpu.pci) === 1;
      identities.set(candidate, valid ? gpu.pci : null);
    }
  }
  for (const row of report.nvlinkPorts || []) {
    const local = identities.get(row.uuid?.toLowerCase());
    if (!local || !bdf.test(row.remote) || row.remote === local || !Number.isInteger(row.link) ||
        row.link < 0 || !Number.isInteger(row.remoteLink) || row.remoteLink < 0 || !row.line) continue;
    const from = endpoint(local, row.link), to = endpoint(row.remote, row.remoteLink);
    const prior = routes.get(from);
    if (!routes.has(from)) routes.set(from, { ...row, local });
    else if (prior && endpoint(prior.remote, prior.remoteLink) !== to) routes.set(from, null);
    reverse.set(to, reverse.has(to) && reverse.get(to) !== from ? null : from);
  }
  const result = new Map();
  const sparse = sparsePeers(report, routes, reverse);
  for (const [from, row] of routes) {
    if (!row) continue;
    const to = endpoint(row.remote, row.remoteLink);
    if (reverse.get(to) !== from) continue;
    if (sparse.get(row.local) === row.remote) {
      if (inventory) result.set(from, row);
      continue;
    }
    if (routes.has(to)) {
      const back = routes.get(to);
      if (!back || endpoint(back.remote, back.remoteLink) !== from) continue;
    }
    result.set(from, row);
  }
  return result;
}

// Keep measured routes authoritative, even when the query returned a partial table.
// An initialization can still list a card missing from the current inventory.
export function portInventory(report) {
  const groups = new Map();
  const measured = !!report.nvlinkPorts?.length;
  const inventory = { ...report, gpus: (report.gpus || []).map(inventoryDevice) };
  // Switch GUIDs are not PCI addresses. Keep historical and cached paths
  // out of measuredLinks and the fault propagation graph.
  if (!measured && report.complete && report.subnetRoutes?.length) {
    const historical = slotRoutes(report);
    if (historical) return historical;
    const cards = new Map(inventory.gpus.map(g => [g.pci, g]));
    for (const row of report.subnetRoutes) {
      if (row.nodeGuid && row.kind === 'history') {
        if (!groups.has(row.nodeGuid)) groups.set(row.nodeGuid, []);
        groups.get(row.nodeGuid).push(row);
        continue;
      }
      const gpu = cards.get(row.address);
      if (row.moduleGuid && row.moduleGuid !== gpu?.modulePosition?.nodeGuid) continue;
      if (!gpu || !nonzeroId(row.uuid) || getId(gpu) !== row.uuid ||
          gpu.fields?.uuid?.some(x => String(x.value).toLowerCase() !== row.uuid)) continue;
      if (!groups.has(row.address)) groups.set(row.address, []);
      groups.get(row.address).push(row);
    }
    for (const group of groups.values()) group.sort((a, b) => a.link - b.link);
    return new Map([...groups].sort(([a], [b]) => a.localeCompare(b)));
  }
  const bridge = !measured && !report.fabricRoutes?.length && !!report.bridgeRoutes?.length;
  const rows = measured ? measuredLinks(inventory, true).values() :
    bridge ? report.bridgeRoutes : report.fabricRoutes || [];
  const checks = !measured && fabricCandidates(inventory);
  function owns(address, id) {
    const gpu = checks && checks.devices.get(address);
    return gpu && checks.identities.get(id) === gpu && getId(gpu) === id && nonzeroId(id) &&
      !gpu.fields?.uuid?.some(x => String(x.value).toLowerCase() !== id);
  }
  for (const row of rows) {
    const local = measured ? row.local : row.address;
    if (!measured) {
      if (!bdf.test(local) || !bdf.test(row.remote) || !owns(local, row.uuid)) continue;
      if (bridge) {
        if (local === row.remote || !owns(row.remote, row.remoteUuid)) return new Map();
      } else if (checks.devices.has(row.remote)) continue;
    }
    if (!groups.has(local)) groups.set(local, []);
    groups.get(local).push(row);
  }
  for (const group of groups.values()) group.sort((a, b) => a.link - b.link);
  return new Map([...groups].sort(([a], [b]) => a.localeCompare(b)));
}

// A matrix records aggregate connectivity. It never maps individual ports.
function bondedPairs(report, addresses) {
  const pairs = new Map();
  for (const m of report.diagnostics?.matrices || []) {
    if (!m.complete || m.mode !== 'm') continue;
    const rows = new Map(m.rows.map(row => [row.label, row]));
    const labels = m.labels.filter(l => /^GPU\d+$/.test(l) && addresses.has(m.mapping?.[l]));
    const mapped = labels.map(l => m.mapping[l]);
    if (new Set(mapped).size !== mapped.length) continue;
    const indices = new Map(m.labels.map((l, i) => [l, i]));
    for (const [i, a] of labels.entries()) for (const b of labels.slice(i + 1)) {
      const x = rows.get(a), y = rows.get(b);
      const cell = x?.cells[indices.get(b)];
      const key = [m.mapping[a], m.mapping[b]].sort().join('/');
      const prev = pairs.get(key);
      if (!/^NV[1-9]\d*$/.test(cell) || cell !== y?.cells[indices.get(a)] ||
          (pairs.has(key) && prev?.cell !== cell)) pairs.set(key, null);
      else pairs.set(key, { a: m.mapping[a], b: m.mapping[b], cell, line: x.evidence?.line });
    }
  }
  return [...pairs.values()].filter(Boolean);
}

function pathFor(address, edges, nodes) {
  const path = [address], proof = [], seen = new Set(path);
  let edge = edges.get(address);
  while (edge?.parent && !edge.ambiguous) {
    const parent = edge.parent;
    if (!bdf.test(parent) || seen.has(parent) || !nodes[parent]?.bridge ||
        parent.slice(0, 4) !== address.slice(0, 4) || nodes[edge.address]?.physicalFunction) {
      return { address, path: [address], proof: [], ambiguous: true };
    }
    const line = edge.evidence?.find(e => e.line > 0)?.line;
    if (!line) break;
    path.push(parent);
    proof.push(line);
    seen.add(parent);
    edge = edges.get(parent);
  }
  return { address, path, proof, ambiguous: !!edge?.ambiguous, complete: !!edge?.rootConfirmed };
}

// A bridge bus range is weaker evidence than an actual parent chain. Its
// subordinate bus need not be attached directly to the upstream bridge.
function commonRange(paths, nodes) {
  if (paths.some(p => p.ambiguous || p.complete)) return null;
  const candidates = [];
  for (const n of Object.values(nodes)) {
    if (!n.bridge || !bdf.test(n.address)) continue;
    const { secondary: a, subordinate: b } = n.fields || {};
    if (a?.length !== 1 || b?.length !== 1 || !a[0].evidence?.line || !b[0].evidence?.line) continue;
    const low = parseInt(a[0].value, 16), high = parseInt(b[0].value, 16);
    if (!(low > 0 && low <= high && high < 255)) continue;
    if (paths.every(({ address }) => {
      const bus = parseInt(address.slice(5, 7), 16);
      return n.address.slice(0, 4) === address.slice(0, 4) && low <= bus && bus <= high;
    })) candidates.push({ address: n.address, line: b[0].evidence.line, low, high });
  }
  return candidates.find(c => candidates.every(d => c === d ||
    (c.low >= d.low && c.high <= d.high && (c.low !== d.low || c.high !== d.high))));
}

function pcieContext(drops, graph) {
  const paths = unique(drops.map(e => e.address)).filter(a => bdf.test(a))
    .map(a => graph.paths.get(a) || { address: a, path: [a], proof: [], ambiguous: true });
  if (!paths.length) return null;
  const shared = paths.length > 1 && !paths.some(p => p.ambiguous)
    ? paths[0].path.slice(1).find(p => paths.every(x => x.path.includes(p))) : null;
  const range = !shared && paths.length > 1 && commonRange(paths, graph.nodes);
  // A de-duplicated journal Xid can have its only AER evidence in dmesg.
  // Compare within each proven copy's own clock and branch, never across clocks.
  const alarms = [], status = [];
  for (const a of graph.alarms) {
    for (const drop of drops) {
      const path = graph.paths.get(drop.address);
      if (a.address !== drop.address && (!path || path.ambiguous || !path.path.includes(a.address))) continue;
      const copies = (drop.mirrors || []).filter(e => e.sequence && e.address === drop.address && e.code === '79');
      const match = [drop, ...copies].find(d => {
        const [first, last] = a.line < d.line ? [a, d] : [d, a];
        return adjacent(first, last) && !graph.resets.some(n => first.line < n && n < last.line);
      });
      if (!match) continue;
      if (/\b(?:uncorrectable|uncorrected)\s*\((?:non-)?fatal\)/i.test(a.raw)) alarms.push(a);
      else if (/\bAER:\s*aer_status:\s*0x0*[1-9a-f]/i.test(a.raw)) {
        status.push({ event: a, drop: match, timing: relativeTime(match, a, 'AER') });
      }
      break;
    }
  }
  return { paths, shared, range, alarms, status };
}

// A training failure names the intended peer, not the peer's port or a live bridge.
export function trainingPeers(events) {
  const result = new Map();
  for (const e of events) {
    if (e?.kind !== 'xid' || e.code !== '74' || e.truncated || e.structured ||
        !e.line || !bdf.test(e.address)) continue;
    const match = e.raw?.match(/\bNVLink:\s+Failed to train link (\d{1,3}) to remote PCI:([a-f0-9]{4}:[a-f0-9]{2}:[01][a-f0-9])(?:\.([0-7]))?\s*$/i);
    if (!match) continue;
    const remote = match[2].toLowerCase() + '.' + (match[3] || '0');
    if (remote === e.address) continue;
    const key = [e.address, remote, Number(match[1])].join('/');
    if (!result.has(key)) result.set(key, { local: e.address, link: Number(match[1]), remote, line: e.line });
  }
  return [...result.values()];
}

// NVIDIA GPU Node Triage, Xid 74: only the first DWORD carries these hints.
// Neither a zero nor an unrecognised bit pattern means the link is healthy.
export function linkSymptom(raw) {
  const match = raw?.match(/on link\s+\d+\s*\(\s*(0x[\da-f]{1,8})\s*,/i);
  if (!match) return '';
  const bits = Number(match[1]);
  if (bits & 0x30) return 'ECC / 奇偶校验线索';
  if (bits & 0x600000) return '信号完整性线索';
  if (bits & 0x11031300) return '检查链路物理连接';
  return '';
}

function relativeTime(event, other, label = '交换机') {
  if (!other) return '';
  const a = clock(event), b = clock(other);
  const delta = Number(b.us - a.us);
  if (!delta) return a.precise && b.precise ? '同一时间戳' : '同一显示秒';
  const us = Math.abs(delta);
  const value = us < 1e6 ? us / 1000 + ' ms' : +(us / 1e6).toFixed(3) + ' 秒';
  return label + (delta < 0 ? '早' : '晚') + (a.precise && b.precise ? ' ' : '约 ') + value;
}

function matchedLinks(events, process, graph) {
  const errors = new Map();
  for (const sw of process.switches || []) {
    if (sw.truncated || sw.structured?.severity !== 'fatal' ||
        !Number.isInteger(sw.structured.link) || graph.gpus.has(sw.address)) continue;
    const key = endpoint(sw.address, sw.structured.link);
    if (!errors.has(key)) errors.set(key, []);
    errors.get(key).push(sw);
  }
  const traces = new Map();
  for (const e of events) {
    const link = e.code === '74'
      ? Number(e.raw?.match(/\bon link\s+(\d{1,3})\b/i)?.[1])
      : decodedLink(e, graph.report.server?.driver);
    if (!Number.isInteger(link)) continue;
    const key = endpoint(e.address, link);
    const prior = traces.get(key);
    if (prior?.sw || (prior && !prior.route)) continue;
    const route = graph.routes.get(key);
    const to = route && endpoint(route.remote, route.remoteLink);
    // For standalone errors use only the same displayed second, never
    // open a new cross-device interval based on switch messages.
    const alarms = process.kind ? errors.get(to) : graph.byPort.get(to);
    // Compare the local Xid with the specific remote port. Never take an
    // arbitrary switch from the incident or compare GPU and switch IDs.
    const candidates = (alarms || []).filter(sw =>
      (sw.line < e.line ? adjacent(sw, e) : adjacent(e, sw)) &&
      (process.kind || clock(sw).us / 1000000n === clock(e).us / 1000000n) &&
      !graph.resets.some(n => Math.min(e.line, sw.line) < n && n < Math.max(e.line, sw.line)));
    const sw = candidates.find(s => graph.fabric.switches.has(s)) || candidates[0];
    if (prior && !sw) continue;
    const peer = route && graph.gpus.has(route.remote) && !sw ? route.remote : '';
    const fm = graph.fabric.switches.get(sw);
    traces.set(key, { address: e.address, link, event: e, route, sw, fm, peer, timing: relativeTime(e, sw),
      hint: e.code === '74' ? linkSymptom(e.raw) : '' });
  }
  return [...traces.values()];
}

// A switch may report a link leaving the active state after the last GPU
// Xid. Include only SXid 20034 with a unique reverse mapping to the lost
// device. Do not extend the incident, count it as another Xid or use a
// different report's topology to fill missing links.
function droppedPorts(drops, graph) {
  const found = new Map();
  for (const drop of drops) {
    for (const { sw, route } of graph.down.get(drop.address) || []) {
      if (!adjacent(drop, sw) || graph.resets.some(n => drop.line < n && n < sw.line)) continue;
      if (graph.losses.get(drop.address)?.some(e => drop.line < e.line && e.line < sw.line)) continue;
      const key = endpoint(sw.address, sw.structured.link);
      if (!found.has(key)) found.set(key, { sw, route, timing: relativeTime(drop, sw), fm: graph.fabric.switches.get(sw) });
    }
  }
  return [...found.values()];
}

function locate(process, graph) {
  const main = process.primary || process.peers?.anchors || process.steps;
  const drops = main.filter(e => e.code === '79');
  const links = main.filter(e => e.code === '74' ||
    (['144', '145', '146', '149'].includes(e.code) && decodedLink(e, graph.report.server?.driver) != null));
  const memory = main.find(e => e.code === '48');
  if (!drops.length && !links.length && !memory) return null;
  const affected = new Set(main.map(e => e.address));
  const pci = pcieContext(drops, graph);
  const down = droppedPorts(drops, graph);
  const traces = matchedLinks(links, process, graph);
  const inferred = inferEndpoints(traces, process, graph);
  const inferredSwitches = unique(traces.flatMap(t => t.candidate ? [t.candidate.fm.address] : []));
  for (const t of traces) if (t.candidate) {
    t.timing = relativeTime(t.event, t.candidate.sw || t.candidate.fm, t.candidate.sw ? '交换机' : 'FM');
  }
  const timeline = outageTimeline(process, drops, traces, graph);
  const paired = traces.filter(t => t.sw);
  const switches = unique(paired.map(t => t.sw.address));
  const peers = traces.filter(t => t.peer && affected.has(t.peer));
  const matrix = links.length ? bondedPairs(graph.report, affected) : [];
  const locations = unique(drops.map(e => e.address));
  let level, title, note;
  if (down.length) {
    level = 'down';
    title = '掉线端有 ' + down.length + ' 条链路转为断开';
    note = '交换机随后报告 SXid 20034，端口表指向掉线设备。先核对该设备和 PCIe 路径。链路断开也可能是掉线的结果。';
  } else if (paired.length) {
    level = 'port';
    const concentrated = switches.length === 1 && paired.length === traces.length &&
      new Set(paired.map(t => t.address)).size > 1 && links.every(e =>
        e.code !== '74' || /\bon link\s+\d{1,3}\b/i.test(e.raw));
    title = concentrated ? '优先核对 NVSwitch ' + short(switches[0])
      : paired.length + ' 条链路两端告警 · ' + switches.length + ' 台 NVSwitch';
    note = concentrated
      ? paired.length + ' 条两端告警的路径汇入同一台交换机。先核对该交换机的端口和链路，尚不能确定交换机损坏。'
      : (locations.length ? '先并查掉线设备的 PCIe 路径和下列端口。' : '核对下列链路和两端设备。') +
        '同一链路两端都报错，不能仅凭先后顺序判定故障源。';
  } else if (inferred) {
    const model = traces.every(t => !t.candidate || t.candidate.method === 'model');
    level = model ? 'model' : 'delta';
    title = (model ? '拓扑推算' : '端口候选') + ' · ' + inferred + ' 条链路 · ' +
      (inferredSwitches.length === 1 ? 'NVSwitch ' + short(inferredSwitches[0]) : inferredSwitches.length + ' 台 NVSwitch');
    note = (locations.length ? '先查掉线设备和上游 PCIe 路径。' : '') + (model
      ? '根据故障时的布线和物理模块编号推算，交换机与 Fabric Manager 告警吻合。需用实测端口表确认。'
      : '根据 Fabric Manager 每次新增的端口和 GPU 推测连接。记录未直接给出 GPU 链路号与远端口的对应关系。');
  } else if (peers.length) {
    level = 'peer';
    title = 'NVLink 远端也有异常';
    note = '端口表指向本段另一张报错的 GPU，先核对这条路径及两端设备。';
  } else if (pci?.alarms.length) {
    level = 'aer';
    title = '掉线路径有不可纠正的 PCIe 错误';
    note = '先查 AER 上报端口与下游链路。上报错误的设备未必是故障源。';
  } else if (pci?.shared) {
    level = 'bridge';
    title = '优先核对共同上游 ' + short(pci.shared);
    note = '多张掉线设备的 PCIe 路径在此汇合。检查该桥、上行链路和共同供电，现有证据不能判定桥损坏。';
  } else if (pci?.range) {
    level = 'range';
    title = '共同总线范围 · ' + short(pci.range.address);
    note = '掉线地址均在该桥的总线范围内。中间层级不全，先核对桥下设备和上行链路。';
  } else if (locations.length > 1) {
    level = 'separate';
    const split = pci?.paths.every(p => p.complete && !p.ambiguous);
    title = split ? '掉线设备分属不同 PCIe 分支' : '多卡掉线 · 共同上游待核对';
    note = '先核对节点供电与系统事件，再检查各卡的 PCIe 路径。';
  } else if (locations.length) {
    level = 'drop';
    title = '先查 ' + short(locations[0]) + ' 的 PCIe 路径';
    note = links.length ? '该地址已掉线。其他卡的链路告警可能是连带现象，尚不能确定传播方向。'
      : 'Xid 79 表明设备失去总线连接，需核对设备、供电及上游链路。';
  } else if (links.length) {
    level = 'local';
    title = '先查报错侧 NVLink';
    note = '核对本地链路和远端设备。缺少两端互证，不能判定是哪一端故障。';
  } else {
    level = 'ecc';
    title = '从 ' + short(memory.address) + ' 的 ECC 记录查起';
    note = '这是不可纠正内存错误的上报地址。还需核对系统内存及其他节点，不能推断数据的传播路径。';
  }
  if (paired.length && pci?.alarms.length) note += ' 掉线路径也有不可纠正的 PCIe 错误。';
  const mapped = traces.filter(t => t.history).length;
  if (mapped) {
    title += ' · ' + mapped + ' 条历史链路推算';
    note += ' 根据模块和端口记录推算历史连接，端口断开时间来自 NVLSM。';
  }
  const collection = !mapped && traces.length && !graph.report.nvlinkPorts?.length ? graph.report.nvlinkCollection : null;
  return { level, title, note, pci, traces, down, matrix, inferred, timeline, collection, paired: paired.length,
    switches, locations, memory, historical: main.some(e => /journalctl.*(?:-b|--boot)\s+-[1-9]/.test(e.section)) };
}

export function localizeProcesses(report, processes, fabric = { switches: new Map() }) {
  if (!report || !processes.length) return processes;
  const nodes = report.nodes || {};
  const edges = new Map();
  for (const e of report.diagnostics?.topology || []) {
    edges.set(e.address, edges.has(e.address) ? { ambiguous: true } : e);
  }
  const gpus = new Set((report.gpus || []).map(g => g.pci).filter(a => bdf.test(a)));
  const routes = remoteLinks(report);
  const reverse = new Map([...routes.values()].map(r => [endpoint(r.remote, r.remoteLink), r]));
  const down = new Map(), losses = new Map(), byPort = new Map();
  for (const e of report.events || []) {
    if (e.kind === 'xid' && e.code === '79') {
      if (!losses.has(e.address)) losses.set(e.address, []);
      losses.get(e.address).push(e);
    }
    if (e.kind !== 'sxid' || e.truncated || e.structured?.severity !== 'fatal' ||
        !Number.isInteger(e.structured.link) || gpus.has(e.address)) continue;
    const route = reverse.get(endpoint(e.address, e.structured.link));
    if (!route) continue;
    const key = endpoint(e.address, e.structured.link);
    if (!byPort.has(key)) byPort.set(key, []);
    byPort.get(key).push(e);
    if (e.code !== '20034') continue;
    if (!down.has(route.local)) down.set(route.local, []);
    down.get(route.local).push({ sw: e, route });
  }
  const graph = {
    report, nodes, gpus, fabric, routes, down, losses, byPort, slots: slotRoutes(report), candidates: fabricCandidates(report),
    paths: new Map([...gpus].map(a => [a, pathFor(a, edges, nodes)])),
    resets: (report.lifecycleEvents || []).map(e => e.line),
    alarms: (report.events || []).filter(e => e.kind === 'aer' && !e.truncated && e.address),
  };
  return processes.map(p => {
    const location = locate(p, graph);
    return location ? { ...p, location } : p;
  });
}
