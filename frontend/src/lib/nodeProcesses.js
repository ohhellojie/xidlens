import { adjacent, clock } from './eventTime.js';

// This is a presentation layer above the per-GPU policy. A shared interval
// must never turn into a diagnosis or change the local rule for an event.
const support = e => e.code === '45' || e.code === '154';
const cardsOf = events => new Set(events.map(e => e.gpu));
const byLine = (a, b) => a.line - b.line;
const reboot = e => e.code === '154' && /Node Reboot Required|OS Reboot/i.test(
  e.recoveryAction?.current?.label || e.raw?.split(/\bto\b/i).at(-1) || '');

function isLink(e, byEvent) {
  if (e.code === '74') return true;
  const rule = byEvent.get(e);
  return ['144', '145', '146', '149', '150'].includes(e.code) &&
    rule && !rule.notice && rule.priority >= 26 && rule.priority <= 45;
}

// Drivers sometimes print the all-zero placeholder for every missing UUID.
function identities(cards) {
  return cards.map(g => g.uuid?.toLowerCase()).filter(u => u && u !== '冲突' && !/^(?:gpu-)?(?:0{32}|00000000-0000-0000-0000-000000000000)$/.test(u));
}

function distinct(cards) {
  const uuids = identities(cards);
  return cards.every(g => g.uuid !== '冲突' && g.index !== '冲突') &&
    new Set(uuids).size === uuids.length && new Set(cards.map(g => g.pci)).size === cards.length;
}

// Only primary messages advance the window. Repeated timeouts cannot
// indefinitely connect separate faults. A dropped card can keep reporting
// RPC timeouts before its peers report link errors (one bounded extension).
function intervals({ rows, valid, owner, boundaries, byEvent }) {
  const result = [];
  let batch = [], first, last, previous, mirror, lastLink, lastTimeout;
  const linkDevices = new Set();
  function flush() {
    if (first) result.push(batch);
    batch = [];
    first = last = previous = mirror = lastLink = lastTimeout = null;
    linkDevices.clear();
  }
  for (const e of rows) {
    if (e.kind === 'sxid') continue;
    if (!valid.has(e) || !clock(e)) { flush(); continue; }
    if (owner.has(e)) continue;
    if (previous && (!adjacent(previous, e) || !adjacent(last || batch[0], e))) flush();
    if (mirror && e.mirror && mirror.section === e.mirror.section &&
        (!adjacent(mirror, e.mirror) || boundaries.some(n => n > mirror.line && n < e.mirror.line))) flush();
    if (first && !support(e) && !adjacent(first, e)) {
      // A new link endpoint adds evidence. Repeated messages on an
      // existing endpoint do not keep an interval alive indefinitely.
      const nextLink = lastLink && adjacent(lastLink, e) && (isLink(e, byEvent) || ['62', '94', '95'].includes(e.code));
      const afterTimeout = lastTimeout && adjacent(lastTimeout, e) &&
        isLink(e, byEvent) && e.gpu !== first.gpu;
      if (!nextLink && !afterTimeout) flush();
    }
    if (!support(e)) {
      first ||= e;
      last = e;
      if (isLink(e, byEvent) && !linkDevices.has(e.gpu)) {
        linkDevices.add(e.gpu);
        lastLink = e;
      }
      if (first.code === '79' && e.code === '119' && e.gpu === first.gpu) lastTimeout = e;
    }
    batch.push(e);
    previous = e;
    if (e.mirror) mirror = e.mirror;
  }
  flush();
  return result;
}

function simultaneousStarts(rows) {
  const first = new Map();
  for (const e of rows) if (!first.has(e.gpu)) first.set(e.gpu, e);
  if (first.size < 2) return false;
  const a = clock(rows[0]), b = clock([...first.values()].at(-1));
  return a.precise && b.precise ? b.us - a.us < 1000000n : a.us === b.us;
}

function classify(batch, ctx, switches) {
  // A continuing 158 timeout and informational policies are context only.
  const main = batch.filter(e => !support(e) && e.code !== '158' && !ctx.byEvent.get(e)?.notice);
  if (!main.length) return null;
  const drops = main.filter(e => e.code === '79');
  const links = main.filter(e => isLink(e, ctx.byEvent));
  const relevant = main.filter(e => e.code === '79' || isLink(e, ctx.byEvent));
  const linked = links.length && cardsOf(relevant).size > 1;
  const close = simultaneousStarts(relevant);
  const multiDrop = simultaneousStarts(drops);
  const recovery = batch.filter(reboot);
  // The driver can request a node reboot on all affected cards before
  // later Xid 79 notifications arrive. Require exactly the same device set
  // in the initial recovery burst, within this existing bounded interval.
  const affected = cardsOf(drops);
  const notified = cardsOf(recovery);
  const coordinated = affected.size >= 2 && affected.size === notified.size &&
    [...affected].every(id => notified.has(id)) && simultaneousStarts(recovery) &&
    recovery.every(e => clock(e).us / 1000000n === clock(drops[0]).us / 1000000n) &&
    drops.every(e => adjacent(drops[0], e) || e === drops[0]);
  const impact = cardsOf(main).size === 1 && cardsOf(recovery).size > 1;
  let kind, basis, explanation, primary;
  if (linked && (close || coordinated || switches.length || links.some(e => ctx.fabric.matches.has(e)) || cardsOf(links).size > 1)) {
    kind = 'fabric';
    primary = relevant;
    basis = drops.length ? 'GPU 掉线伴随 NVLink 异常' : '多卡 NVLink 异常';
    explanation = '多张卡在同一时段出现互连相关异常。对端故障和链路本身都可能引发告警，先后顺序不能确定故障源。';
  } else if (multiDrop || coordinated) {
    kind = 'outage';
    primary = drops;
    basis = '多张 GPU 同期掉线';
    explanation = coordinated && !multiDrop ?
      '首张卡掉线时，同组设备均收到节点重启要求，随后相继报 Xid 79。建议核对节点供电、PCIe 路径和系统日志。' :
      '不同 PCI 地址几乎同时报告 Xid 79。建议核对共同上游、供电和节点日志，不能据此认定多张卡损坏。';
  } else if (impact) {
    kind = 'impact';
    primary = main;
    basis = drops.length ? '单卡掉线 · 节点需重启' : '单卡异常 · 节点需重启';
    explanation = '其余设备的恢复通知只说明影响范围。Xid 154 表示驱动要求的恢复动作，不代表已经重启。';
  } else if (cardsOf(main).size > 1) {
    // Avoid burying independent local diagnoses in a time-only group.
    const shared = new Map();
    const repeated = new Set();
    for (const e of main) {
      if (shared.has(e.code) && shared.get(e.code) !== e.gpu) repeated.add(e.code);
      shared.set(e.code, e.gpu);
    }
    const sameFamily = [['13', '31', '43'], ['62', '74', '119', '120'], ['74', '79'], ['94', '95']]
      .some(family => main.every(e => family.includes(e.code)));
    if (!repeated.size && !sameFamily) return null;
    kind = 'concurrent';
    primary = sameFamily ? main : main.filter(e => repeated.has(e.code));
    basis = '多卡同期报错';
    explanation = '这些记录时间接近，缺少共同故障源的证据。各卡仍按各自的错误处理。';
  } else return null;

  const ids = cardsOf(primary);
  const included = new Set(primary);
  const steps = batch.filter(e => support(e) || included.has(e) ||
    (kind === 'fabric' && ids.has(e.gpu) && ['119', '62'].includes(e.code)));
  const cards = [...ids].map(id => ctx.devices.get(id));
  // The same known device must never corroborate itself.
  const uuids = identities(cards);
  if (new Set(uuids).size < uuids.length || new Set(cards.map(g => g.pci)).size < cards.length) return null;
  const uncertain = !distinct([...cardsOf(steps)].map(id => ctx.devices.get(id)));
  if (uncertain) explanation += ' 设备身份有冲突，仅按本段 PCI 地址展示。';
  const evidence = kind === 'fabric' ? switches : [];
  const fm = evidence.find(e => ctx.fabric.switches.has(e));
  const port = kind === 'fabric' && links.find(e => ctx.fabric.matches.has(e));
  const extras = uncertain ? ['仅按 PCI 地址'] : [];
  if (evidence.length) extras.push('NVSwitch 致命错误');
  if (fm || port) extras.push('Fabric Manager 记录吻合');
  const n = cardsOf(recovery).size;
  if (n) extras.push(n + (uncertain ? ' 个地址提示节点重启' : ' 张卡要求重启节点'));
  const counts = new Map();
  for (const e of primary) {
    if (!counts.has(e.code)) counts.set(e.code, new Set());
    counts.get(e.code).add(e.gpu);
  }
  const summary = [...counts].map(([code, set]) => set.size + (uncertain ? ' 个地址报 Xid ' : ' 张卡报 Xid ') + code);
  const repeats = new Map(), compact = [];
  for (const e of steps) {
    const key = e.gpu + ':' + e.code;
    if (!support(e) && !repeats.has(key)) compact.push(e);
    repeats.set(key, (repeats.get(key) || 0) + 1);
  }
  const full = ctx.timeline(steps, true);
  const visible = new Set(compact);
  const indices = steps.flatMap((e, i) => visible.has(e) ? [i] : []);
  return {
    kind, uncertain, basis, summary, extras, explanation, cards, compact, primary, switches: evidence,
    switchEvent: fm || evidence[0], switchRecord: ctx.fabric.switches.get(fm),
    portRecord: ctx.fabric.matches.get(port),
    ...full, indices, repetitions: compact.map(e => repeats.get(e.gpu + ':' + e.code)),
    channelCount: steps.reduce((n, e) => n + (ctx.channels.get(e)?.length || 0), 0),
  };
}


// A whole wall-clock sequence and its uptime copy may lack enough context
// for line-level deduplication. Fold only an unambiguous current-boot pair
// in the overview. Keep both sets of originals in the event browser.
function foldCopies(nodes) {
  const candidates = new Map(), folded = new Set();
  for (const node of nodes) {
    if (!['outage', 'fabric'].includes(node.kind) || node.uncertain ||
        node.steps.some(e => !e.raw?.includes('NVRM:') || e.truncated)) continue;
    const key = JSON.stringify(node.steps.map(e => [e.address, e.raw.slice(e.raw.indexOf('NVRM:'))]));
    if (!candidates.has(key)) candidates.set(key, []);
    candidates.get(key).push(node);
  }
  for (const pair of candidates.values()) {
    if (pair.length !== 2) continue;
    const current = pair.find(n => n.steps.every(e => [e, ...(e.mirrors || [])]
      .some(m => /^journalctl -b -?0\b/.test(m.section))));
    const uptime = pair.find(n => n.steps.every(e => e.section === 'dmesg' && clock(e).domain === 'uptime'));
    if (!current || !uptime || current === uptime || current.kind !== uptime.kind) continue;
    const a = current.steps[0], b = uptime.steps[0];
    if (a.source !== b.source || (a.boot && b.boot && a.boot !== b.boot)) continue;
    const drift = current.steps.map((e, i) => clock(e).us - clock(uptime.steps[i]).us);
    let lo = drift[0], hi = drift[0];
    for (const d of drift) { if (d < lo) lo = d; if (d > hi) hi = d; }
    if (hi - lo >= 1000000n) continue;
    current.copies = [uptime];
    current.copyCount = uptime.steps.length + uptime.channelCount;
    folded.add(uptime);
  }
  return nodes.filter(n => !folded.has(n));
}

export function nodeProcesses(ctx) {
  // Preserve the strict memory and translation matches intact.
  const strict = new Set(ctx.incidents.filter(x => x.peers).flatMap(x => x.steps));
  const used = new Set(), nodes = [];
  const switches = ctx.rows.filter(e => e.kind === 'sxid' && !e.truncated && e.address &&
    e.structured?.severity === 'fatal' && Number.isInteger(e.structured.link) && e.structured.link >= 0);
  let cursor = 0;
  for (const interval of intervals(ctx)) {
    // Residual channel/access reports on a card already in a strict
    // match must not produce a second time-only group for that match.
    const assigned = cardsOf(interval.filter(e => strict.has(e)));
    const batch = interval.filter(e => !assigned.has(e.gpu));
    if (cardsOf(batch).size < 2) continue;
    const first = batch[0], last = batch.at(-1);
    const related = [];
    const begin = clock(first).us / 1000000n, end = clock(last).us / 1000000n;
    while (cursor < switches.length && switches[cursor].line < first.line &&
        !(adjacent(switches[cursor], first) && clock(switches[cursor]).us / 1000000n === begin)) cursor++;
    for (let i = cursor; i < switches.length; i++) {
      const sw = switches[i];
      if (sw.line > last.line && !(adjacent(last, sw) && clock(sw).us / 1000000n === end)) break;
      if (!(adjacent(sw, first) || adjacent(first, sw) || adjacent(sw, last) || adjacent(last, sw))) continue;
      const stamp = clock(sw).us / 1000000n;
      if (stamp < begin || stamp > end) continue;
      if (ctx.boundaries.some(n => n > Math.min(first.line, sw.line) && n < Math.max(last.line, sw.line))) continue;
      related.push(sw);
    }
    const node = classify(batch, ctx, related);
    if (!node) continue;
    const members = new Set(node.steps);
    // Never split an existing local diagnosis to make the display fit.
    if (node.steps.some(e => ctx.byEvent.get(e)?.steps.some(s => !members.has(s)))) continue;
    nodes.push(node);
    for (const e of node.steps) used.add(e);
  }
  return ctx.incidents.filter(row => !used.has(row.steps[0])).concat(foldCopies(nodes))
    .sort((a, b) => byLine(a.steps[0], b.steps[0]));
}
