import { adjacent } from './eventTime.js';

const pci = /^[a-f0-9]{4}:[a-f0-9]{2}:[a-f0-9]{2}\.[0-7]$/;
const endpoint = (address, link) => address + '/' + link;
function unique(map, key, value) {
  map.set(key, map.has(key) ? null : value);
}

// Candidates never enter the measured route map. A partially captured or
// conflicting nvlink -R table must not be silently "repaired" by inference.
export function fabricCandidates(report) {
  if (report.nvlinkPorts?.length || !report.complete) return null;
  const devices = new Map(), identities = new Map(), deltas = new Map();
  for (const g of report.gpus || []) {
    unique(devices, g.pci, g);
    if (g.uuid) unique(identities, String(g.uuid).toLowerCase(), g);
  }
  for (const fm of report.fabricSwitches || []) {
    if (!fm.delta || !fm.host || !pci.test(fm.address) || devices.has(fm.address)) continue;
    if (!deltas.has(fm.delta.address)) deltas.set(fm.delta.address, []);
    deltas.get(fm.delta.address).push(fm);
  }
  return { devices, identities, deltas };
}

function compatible(trace, graph, alarm) {
  const { event } = trace;
  const [a, b] = alarm.line < event.line ? [alarm, event] : [event, alarm];
  return adjacent(a, b) && !graph.resets.some(n => a.line < n && n < b.line);
}

function deltaMatch(trace, fm, graph) {
  const e = trace.event;
  const host = e.timeInfo?.host || e.raw?.match(/\d\d:\d\d:\d\d\S*\s+(\S+?)\s*kernel(?:\[\d+\])?:/)?.[1];
  if (fm.host !== host || fm.delta.gpuLine >= e.line || fm.delta.listLine !== fm.line + 1) return false;
  const alarm = { ...fm, source: e.source, timeInfo: { host } };
  return compatible({ event: { ...e, timeInfo: { ...e.timeInfo, host } } }, graph, alarm);
}

// Only correlate within an already formed fabric interval. Neither the
// model nor a reset list may generate a new cross-GPU incident.
export function inferEndpoints(traces, process, graph) {
  if (!graph.candidates || process.kind !== 'fabric' || !traces.length) return 0;
  const { devices, identities, deltas } = graph.candidates;
  const routes = new Map(), singles = new Map(), remote = new Map();
  for (const sw of process.switches || []) {
    const fm = graph.fabric.switches.get(sw);
    const w = fm?.wiring;
    if (!w || sw.truncated || sw.structured?.severity !== 'fatal' || fm.address !== sw.address ||
        fm.link !== sw.structured.link || devices.has(fm.address) || !pci.test(fm.address)) continue;
    const gpu = devices.get(w.address);
    if (!gpu || identities.get(w.uuid) !== gpu || String(gpu.uuid).toLowerCase() !== w.uuid ||
        !/^gpu-[a-f0-9-]{36}$/.test(w.uuid) || /^gpu-[0-]+$/.test(w.uuid) ||
        gpu.fields?.uuid?.some(x => String(x.value).toLowerCase() !== w.uuid)) continue;
    unique(routes, endpoint(w.address, w.link), { method: 'model', sw, fm });
  }
  for (const trace of traces) unique(singles, trace.address, trace);
  for (const t of traces) {
    if (t.event.code !== '74' || !devices.get(t.address)) continue;
    const model = routes.get(endpoint(t.address, t.link));
    const rows = singles.get(t.address) === t ?
      deltas.get(t.address)?.filter(fm => deltaMatch(t, fm, graph)) : null;
    if (model && compatible(t, graph, model.sw)) {
      if (rows?.some(fm => fm.address !== model.fm.address || fm.link !== model.fm.link)) continue;
      t.candidate = model;
    } else if (rows?.length === 1) {
      t.candidate = { method: 'delta', fm: rows[0] };
    }
    if (t.candidate) {
      const { fm } = t.candidate;
      unique(remote, endpoint(fm.address, fm.link), t);
    }
  }
  let count = 0;
  for (const t of traces) {
    if (!t.candidate) continue;
    const { fm } = t.candidate;
    if (remote.get(endpoint(fm.address, fm.link)) !== t) delete t.candidate;
    else count++;
  }
  return count;
}
