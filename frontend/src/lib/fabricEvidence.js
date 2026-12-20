// A Fabric Manager message names the GPU endpoint, not the failed component.
// Do not infer switch ports or replace a missing PCI address with an FM index.
const months = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ');

function calendar(time) {
  const iso = /^(\d{4})-(\d\d)-(\d\d)[T ](\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:?\d\d)?$/.exec(time);
  if (iso) return { year: iso[1], day: +iso[2] + '/' + +iso[3], second: iso[4], zone: iso[5] };
  const sys = /^([A-Z][a-z]{2}|\d{1,2}月)\s+(\d{1,2})\s+(\d\d:\d\d:\d\d)$/.exec(time);
  if (!sys) return null;
  const month = sys[1].endsWith('月') ? parseInt(sys[1], 10) : months.indexOf(sys[1]) + 1;
  return month >= 1 && month <= 12 ? { day: month + '/' + +sys[2], second: sys[3] } : null;
}

export function fabricEvidence(report) {
  const matches = new Map(), batches = new Map(), index = new Map();
  const key = (t, address) => [t.day, t.second, address].join('|');
  for (const row of report?.fabricPorts || []) {
    const t = calendar(row.time);
    if (!t || !row.address || !row.line) continue;
    const scope = JSON.stringify([row.time, row.host, row.section, row.boot]);
    if (!batches.has(scope)) batches.set(scope, { time: row.time, ports: new Map(), matched: new Set(), inline: !!row.host });
    const batch = batches.get(scope);
    const existing = batch.ports.get(row.address);
    if (existing) {
      existing.lines.push(row.line);
      continue;
    }
    batch.ports.set(row.address, { ...row, lines: [row.line] });
    const k = key(t, row.address);
    if (!index.has(k)) index.set(k, []);
    index.get(k).push({ t, row, batch });
  }
  if (index.size) for (const e of report.events || []) {
    if (e.kind !== 'xid' || !['74', '45', '79'].includes(e.code) || e.truncated || e.structured || e.gpu == null) continue;
    const stamp = calendar(e.time);
    if (!stamp) continue;
    const possible = index.get(key(stamp, e.address))?.filter(item => compatible(item, stamp, e));
    if (possible?.length !== 1) continue;
    const { batch, row } = possible[0];
    matches.set(e, row);
    batch.matched.add(row.address);
  }
  // Historical FM logs can span many months. Surface corroborated timestamps
  // and inline reports only. Never add synthetic Xids to the event count.
  const groups = [...batches.values()].filter(b => b.matched.size || b.inline);
  return { groups, matches, switches: switchEvidence(report) };
}

// Match a switch-side alarm to its kernel record, never to a GPU link number.
// A yearless timestamp may not choose between two historical FM entries.
function switchEvidence(report) {
  const matched = new Map(), index = new Map();
  const key = (t, e, link) => [t.day, t.second, e.address, e.code, link].join('|');
  for (const row of report?.fabricSwitches || []) {
    const t = calendar(row.time);
    if (!t || !row.address || !row.line || !Number.isInteger(row.link) || row.link < 0) continue;
    const k = key(t, row, row.link);
    if (!index.has(k)) index.set(k, new Map());
    index.get(k).set(JSON.stringify([row.time, row.host, row.section, row.boot]), { t, row });
  }
  if (!index.size) return matched;
  for (const e of report.events || []) {
    if (e.kind !== 'sxid' || e.truncated || e.structured?.severity !== 'fatal' ||
        !Number.isInteger(e.structured.link) || e.structured.link < 0) continue;
    const t = calendar(e.time);
    const entries = t && index.get(key(t, e, e.structured.link));
    if (!entries) continue;
    const candidates = [...entries.values()].filter(item => compatible(item, t, e));
    if (candidates.length === 1) matched.set(e, candidates[0].row);
    // FM can repeat the exact same switch alarm in the host's yearless
    // syslog. Only prefer one dated inventory-backed row over one such
    // copy. Two possible years or conflicting endpoints stay ambiguous.
    if (candidates.length === 2) {
      const dated = candidates.find(x => x.t.year && x.row.wiring && !x.row.host);
      const copy = candidates.find(x => !x.t.year && x.row.host && !x.row.wiring && !x.row.delta);
      if (dated && copy) matched.set(e, dated.row);
    }
  }
  return matched;
}

function compatible({ t, row }, stamp, e) {
  const host = e.timeInfo?.host || e.raw?.match(/\d\d:\d\d:\d\d\S*\s+(\S+?)\s*kernel:/)?.[1];
  return (!t.year || !stamp.year || t.year === stamp.year) &&
    (t.zone === stamp.zone || (!t.zone && stamp.zone && !row.host && t.year === stamp.year)) &&
    (!row.host || row.host === host) && (!row.boot || !e.boot || row.boot === e.boot);
}
