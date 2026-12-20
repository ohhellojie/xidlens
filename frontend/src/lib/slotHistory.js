import { clock } from './eventTime.js';

// Preserve the GUID-only source rows. Slot-based links are display evidence,
// never edges in the measured PCI graph or inputs to process grouping.
export function slotRoutes(report) {
  const slots = report.slotHistory;
  if (!report.complete || slots?.length !== 8 || report.gpus?.length !== 8 ||
      report.nvlinkPorts?.length || report.fabricRoutes?.length || report.subnetRoutes?.length !== 144) return null;
  const byGuid = new Map(slots.map(s => [s.nodeGuid, s]));
  if (byGuid.size !== 8) return null;
  const routes = new Map();
  for (const r of report.subnetRoutes) {
    const card = byGuid.get(r.nodeGuid);
    const gpu = card && report.gpus.find(g => g.pci === card.address);
    const proof = card?.ports?.[r.link];
    const position = gpu?.modulePosition;
    if ((card?.source === 'module' && !position) || (position &&
        (position.slot !== card.slot || position.nodeGuid !== card.nodeGuid || position.kind === 'inferred'))) return null;
    if (!gpu || gpu.identityHistory || gpu.uuid?.toLowerCase() !== card.uuid ||
        r.kind !== 'history' || proof?.link !== r.link || r.missingLine !== card.missingLine) return null;
    if (!routes.has(card.address)) routes.set(card.address, []);
    routes.get(card.address).push({ ...r, address: card.address, card, proof });
  }
  if (routes.size !== 8) return null;
  for (const rows of routes.values()) {
    rows.sort((a,b) => a.link - b.link);
    if (rows.length !== 18 || rows.some((r, i) => r.link !== i)) return null;
  }
  return new Map([...routes].sort(([a],[b]) => a.localeCompare(b)));
}

function journalTime(e) {
  if (!/^journalctl -b -?0:?$/.test(e.section)) return null;
  const m = /^([A-Z][a-z]{2})\s+(\d\d?) (\d\d:\d\d:\d\d)$/.exec(e.timeInfo?.raw || e.time);
  return m && m[1] + ' ' + m[2].padStart(2, '0') + ' ' + m[3];
}

// A dated FM loss is only shown on the corresponding current-boot outage.
// Match the first cohort exactly, without assigning a subsecond order to Xids.
function sameOutage(slots, drops, report) {
  if (!slots || drops.length !== 8 || new Set(drops.map(e => e.address)).size !== 8) return false;
  const cards = [...slots.values()].map(rows => rows[0].card);
  const first = cards.map(c => c.when).sort()[0];
  if (!report.server?.time?.endsWith(' ' + cards[0].year) ||
      cards.some(c => c.year !== cards[0].year || c.when.slice(0,6) !== first.slice(0,6))) return false;
  const start = journalTime(drops[0]);
  if (start !== first) return false;
  return drops.every(e => {
    const t = journalTime(e), card = slots.get(e.address)?.[0]?.card;
    return card && t && t.slice(0,6) === first.slice(0,6) && t >= card.when &&
      (t === first) === (card.when === first);
  });
}

export function outageTimeline(process, drops, traces, graph) {
  if (!['outage','fabric'].includes(process.kind) || !drops.length) return [];
  const slots = sameOutage(graph.slots, drops, graph.report) ? graph.slots : null;
  const rows = new Map();
  function add(time, kind, address, line, value = '') {
    const key = [time, kind, value].join('|');
    if (!rows.has(key)) rows.set(key, { time, kind, value, devices: new Set(), line, count: 0 });
    const item = rows.get(key);
    item.devices.add(address);
    item.count++;
  }
  for (const e of drops) {
    const time = slots ? journalTime(e) : clock(e)?.label;
    if (!time) return [];
    add(time, 'drop', e.address, e.line);
    if (slots) {
      const card = slots.get(e.address)[0].card;
      const earliest = card.ports.reduce((a,b) => a.micros <= b.micros ? a : b);
      add(card.when, 'down', e.address, earliest.downLine);
    }
  }
  const responders = new Set();
  for (const t of traces) {
    const time = slots ? journalTime(t.event) : clock(t.event)?.label;
    if (!time) continue;
    add(time, 'link', t.address, t.event.line, t.event.code);
    if (!slots || t.route || t.candidate || !journalTime(t.event)) continue;
    const row = slots.get(t.address)?.[t.link];
    if (!row) continue;
    t.history = row;
    const card = row.card;
    if (!responders.has(t.address) && card.response > journalTime(t.event) && card.response < card.when) {
      responders.add(t.address);
      add(card.response, 'response', t.address, card.responseLine);
    }
  }
  // Preserve the driver's order when calendars are absent. Only the exact
  // day-matched history above can interleave FM records with kernel events.
  const events = [...rows.values()];
  events.sort((a,b) => (slots ? a.time.localeCompare(b.time) : 0) || a.line - b.line);
  if (events.length < 2) return [];
  return events.map(row => ({ ...row, devices: [...row.devices] }));
}
