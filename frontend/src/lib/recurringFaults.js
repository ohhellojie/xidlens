import { clock } from './eventTime.js';
import { eventIdentity } from './deviceHistory.js';

// A recurrence is an index over independent processes. It never adds an
// incident or changes the event that owns a recovery notification.
export function recurringFaults(report, processes) {
  if (!report?.complete) return [];
  const cards = new Map((report.gpus || []).map(g => [g.id, g]));
  const groups = new Map();
  for (const [index, process] of processes.entries()) {
    if (!['fabric', 'outage'].includes(process.kind)) continue;
    const primary = process.primary || [];
    const drops = primary.filter(e => e.code === '79');
    const code = new Set(drops.map(e => e.gpu)).size >= 2 ? '79' : '74';
    const first = new Map();
    for (const e of primary) if (e.code === code && !first.has(e.gpu)) first.set(e.gpu, e);
    if (first.size < 2) continue;
    const occurrences = [];
    for (const e of first.values()) {
      const device = cards.get(e.gpu);
      if (!e.address || !device) break;
      const id = device?.identityHistory ? eventIdentity(device, e)?.uuid : device?.uuid;
      if (!/^gpu-[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(id) || /^gpu-[0-]+$/i.test(id)) break;
      // Prefer dated kernel mirrors. Do not compare uptimes from different
      // boots or assign an invented year to a syslog timestamp.
      const copies = [e, ...(e.mirrors || [])].map(row => ({ row, at: clock(row) }));
      const dated = copies.find(c => c.at?.domain === 'zoned') || copies.find(c => c.at?.domain === 'local');
      if (!dated) break;
      occurrences.push({ id: id.toLowerCase(), address: e.address, ...dated });
    }
    const ids = occurrences.map(c => c.id).sort();
    if (new Set(ids).size !== first.size) continue;
    const domain = occurrences[0].at.domain;
    if (occurrences.some(c => c.at.domain !== domain)) continue;
    occurrences.sort((a, b) => Number(a.at.us - b.at.us));
    const [start, next] = occurrences;
    const key = [code, domain, ...ids].join('|');
    if (!groups.has(key)) groups.set(key, { code, items: [] });
    const pci = process.location?.pci;
    const scope = pci?.shared ? '共同 PCIe 上游 ' + pci.shared :
      process.location?.level === 'separate' && pci?.paths?.length > 1 && pci.paths.every(p => p.complete && !p.ambiguous) ? '掉线设备分属不同 PCIe 分支' : '';
    const peers = occurrences.map(t => new Set((report.subnetRoutes || [])
      .filter(r => r.address === t.address && r.uuid === t.id && r.kind !== 'cache').map(r => r.switch)));
    const shared = [...peers[0]].filter(s => peers.every(links => links.has(s))).sort();
    groups.get(key).items.push({
      scope, shared,
      index, us: start.at.us, time: start.at.label, line: start.row.line,
      order: occurrences.map(t => t.address.replace(/^0000:/, '')).join('、'),
      first: start.at.precise && next.at.precise && start.at.us < next.at.us ? start.id : null,
    });
  }
  const results = [];
  for (const { code, items } of groups.values()) {
    if (items.length < 2) continue;
    items.sort((a, b) => Number(a.us - b.us));
    // Stay outside the existing three-minute incident aggregation window.
    const distinct = [];
    for (const item of items) {
      if (!distinct.length || item.us - distinct.at(-1).us > 180000000n) distinct.push(item);
    }
    if (distinct.length < 2) continue;
    const changed = new Set(distinct.map(t => t.first).filter(Boolean)).size > 1;
    const scope = distinct.every(t => t.scope === distinct[0].scope) ? distinct[0].scope : '';
    const switches = distinct[0].shared.filter(s => distinct.every(t => t.shared.includes(s)));
    results.push({ code, changed, scope, switches, items: distinct.map(({ index, time, line, order }) => ({ index, time, line, order })) });
  }
  return results;
}
