import { localizeProcesses } from './faultLocation.js';
import { classifyXids, record64 } from './xidPolicy.js';
import { findPeerSignals } from './peerSignals.js';

import { clock, adjacent } from './eventTime.js';
import { nodeProcesses } from './nodeProcesses.js';
import { fabricEvidence } from './fabricEvidence.js';

export const xidNames = {
  13: '图形引擎异常', 31: 'GPU 内存访问页错误', 32: 'PBDMA 异常',
  43: 'GPU 任务停止', 45: '通道清理', 48: '不可纠正 ECC 错误', 62: 'PMU 停止运行',
  63: '修复信息记录成功', 94: '错误影响受限', 95: '错误影响未受限',
  137: '远端内存访问异常', 171: '错误位于 DRAM', 172: '错误位于 SRAM', 178: '远端地址转换异常',
  177: '存储区已标记为待重映射', 183: 'GSP 固件堆分配失败',
  160: '修复成功', 161: '修复失败', 162: '功率平滑功能重新启用', 163: '功率平滑功能退出',
  74: 'NVLink 链路异常', 158: 'GPU 致命超时', 79: 'GPU 总线掉线', 119: 'GSP RPC 超时', 120: 'GSP 异常',
};

function describe(event) {
  if (event.code === '154') {
    const action = event.recoveryAction?.current?.label;
    if (/^GPU Reset Required$/i.test(action || '')) return '驱动要求复位 GPU';
    if (/^None$/i.test(action || '')) return '恢复动作已解除';
    return action ? '恢复动作变为 ' + action : '恢复动作已变更';
  }
  if (event.code === '64') {
    return { internal: '驱动内部指针错误', pending: '已在等待重映射', failure: '修复信息记录失败' }[record64(event)];
  }
  if (event.code === '160' || event.code === '161') {
    const part = /\bLTS\b/i.test(event.raw) ? 'L2 缓存分区' : '显存通道';
    return part + (event.code === '160' ? '修复成功' : '修复失败');
  }
  if (event.code === '120' && /load access page fault/i.test(event.raw)) return 'GSP 访问内存时发生页错误';
  return (Object.hasOwn(xidNames, event.code) && xidNames[event.code]) || event.title || 'GPU 异常';
}

function context(event) {
  const pid = event.raw?.match(/\bpid\s*[:=]\s*([1-9]\d*)\b/i)?.[1];
  const channel = event.raw?.match(/\b(?:channel|chid)\s*[:=]?\s*(0x[\da-f]+|\d+)\b/i)?.[1]?.toLowerCase();
  return { pid, channel };
}

function compatible(steps, rule, ambiguous) {
  const codes = steps.map(e => e.code);
  const has = code => codes.includes(code);
  if (ambiguous && steps.length === 2 && has('154')) return false;
  if (has('48') && codes[0] !== '48' && codes.slice(0, codes.indexOf('48')).some(c => ['63', '64', '177', '154', '94', '95'].includes(c))) return false;
  if (has('162') && codes[0] !== '163') return false;
  // A fallback for arbitrary companions must not manufacture a relationship.
  if (rule.priority === 57 && has('13') && !steps.some(e => e.code === '13' && /\bECC\b/i.test(e.raw))) return false;
  if (rule.priority === 3) {
    const primary = steps.filter(e => ['13', '31', '43'].includes(e.code)).map(context);
    if (primary.length > 1 && !['pid', 'channel'].some(k => primary[0][k] && primary.every(c => c[k] === primary[0][k]))) return false;
  }
  return true;
}

function eligible(e, gpu, driver) {
  if (e.kind !== 'xid' || e.deviceNamespace === 'nvswitch' || !e.address || e.address !== gpu.pci ||
      e.truncated || e.structured || (e.occurrenceCount ?? 1) !== 1 || !e.line) return false;
  // Reject explicit product contradictions. An unknown model is not proof
  // of a particular generation, so never infer one from the Xid alone.
  const early = /\b(?:A100|H100|H200|H800)\b/i.test(gpu.model);
  if (early && /^(14[4-9]|150|16[0-3])$/.test(e.code)) return false;
  if (e.code === '143' && /\bA100\b/i.test(gpu.model)) return false;
  if (e.code === '177' && (early || /\bG?B[23]00\b/i.test(gpu.model))) return false;
  if (e.code === '160' || e.code === '161') {
    const major = /^R?(\d{3})(?:\.|$)/i.exec(driver)?.[1];
    if (major && Number(major) < 575) return false;
  }
  if (e.code !== '154') return true;
  return Boolean(e.recoveryAction || /GPU recovery action changed/i.test(e.raw)) &&
    (!e.recoveryAction?.current?.label || typeof e.recoveryAction.current.label === 'string');
}

function offset(first, event) {
  const a = clock(first), b = clock(event);
  const us = Number(b.us - a.us);
  if (!us) return a.precise && b.precise ? '同一时间戳' : '同一秒';
  return '+' + (us < 1_000_000 ? us / 1000 + ' ms' : us / 1_000_000 + ' 秒');
}

// Some journal entries carry both wall time and precise kernel uptime.
// Only refine display offsets when the two complete clocks agree within
// wall-time resolution. Never use embedded numbers to join log sections.
function kernelTicks(steps) {
  let lo, hi, prior;
  const ticks = [];
  for (const e of steps) {
    const value = e.raw?.match(/\bkernel:\s*\[\s*(\d{1,10}\.\d{3,9})\]\s*NVRM:/)?.[1];
    const wall = clock(e);
    if (!value || wall.precise || wall.domain === 'uptime') return null;
    const tick = { time: value, timeInfo: { kind: 'uptime_seconds' } };
    const us = clock(tick).us;
    if (prior != null && us < prior) return null;
    prior = us;
    const diff = wall.us - us;
    if (lo == null || diff < lo) lo = diff;
    if (hi == null || diff > hi) hi = diff;
    if (hi - lo >= 1000000n) return null;
    ticks.push(tick);
  }
  return ticks;
}

function timeline(steps, refine = false) {
  const mirrors = steps.map(e => e.mirror);
  const timed = mirrors.every((e, i) => e && clock(e)?.domain === 'uptime' &&
    (!i || adjacent(mirrors[i - 1], e))) ? mirrors : (refine && kernelTicks(steps)) || steps;
  const offsets = timed.map((e, index) => index ? offset(timed[0], e) : '起点');
  return {
    steps, time: clock(steps[0]).label, offsets, elapsed: offsets.at(-1),
    descriptions: steps.map(describe), timingSource: timed[0].section ?? steps[0].section,
  };
}

// Keep channel notifications as evidence. Only a matching containment header
// can own a run of distinct channels, within the same displayed second or
// less than one second of precise kernel time. This never links faults by time.
function splitChannels(rows, channels, owner) {
  const primary = [];
  let head, seen, pid;
  for (const e of rows) {
    const ch = head && e.code === head.code && /\bCh\s+([\da-f]+)\b/i.exec(e.raw)?.[1].toLowerCase();
    const process = ch && context(e).pid;
    if (ch && process && (!pid || process === pid) && !seen.has(ch) && adjacent(head, e) &&
        clock(e).us - clock(head).us < 1000000n &&
        (!head.mirror || !e.mirror || (adjacent(head.mirror, e.mirror) &&
          clock(e.mirror).us - clock(head.mirror).us < 1000000n))) {
      pid = process;
      seen.add(ch);
      if (!channels.has(head)) channels.set(head, []);
      channels.get(head).push(e);
      owner.set(e, head);
      continue;
    }
    primary.push(e);
    head = ['94', '95'].includes(e.code) && /\b(?:Un)?Contained:\s/i.test(e.raw) ? e : null;
    seen = head ? new Set() : null;
    pid = null;
  }
  return primary;
}

// A device reset can clean up channels belonging to several processes. Treat
// those messages as evidence, never as extra steps in NVIDIA's policy match.
function cleanupRecovery(rows, i, boundaries, driver) {
  const first = rows[i];
  if (rows[i + 1]?.code !== '45' || rows[i + 2]?.code !== '45' ||
      !['48', '62', '74', '79', '109', '119', '120'].includes(first.code)) return null;
  const sameBurst = (a, b) => adjacent(a, b) && clock(b).us - clock(a).us < 1000000n;
  // Two competing faults in the same burst cannot claim a single reset.
  if (i && rows[i - 1].code !== '154' && sameBurst(rows[i - 1], first)) return null;
  const seen = new Set();
  const primary = context(first);
  let j = i + 1;
  while (rows[j]?.code === '45') {
    const { pid, channel } = context(rows[j]);
    if (!pid || !channel || (primary.pid && pid !== primary.pid)) return null;
    const id = Number(channel);
    if (!Number.isSafeInteger(id) || seen.has(id)) return null;
    seen.add(id);
    j++;
  }
  const last = rows[j];
  if (last?.code !== '154' || !sameBurst(first, last) ||
      !/^GPU Reset Required$/i.test(last.recoveryAction?.current?.label || '')) return null;
  const steps = [first, last];
  const rule = classifyXids(steps, driver, { strict: true });
  if (!rule || rule.notice || !compatible(steps, rule, false)) return null;
  const mirrors = new Map();
  for (let n = i; n <= j; n++) {
    const row = rows[n];
    if (n !== i && !adjacent(rows[n - 1], row)) return null;
    for (const m of row.mirrors || (row.mirror ? [row.mirror] : [])) {
      const prior = mirrors.get(m.section);
      if (prior && (!adjacent(prior.last, m) || !sameBurst(prior.first, m) ||
          boundaries.some(line => prior.last.line < line && line < m.line))) return null;
      mirrors.set(m.section, { first: prior?.first || m, last: m });
    }
  }
  return { ...rule, steps, cleanup: rows.slice(i + 1, j) };
}

function correlate(rows, gpu, boundaries, driver, result, byEvent, channels, owner) {
  let ambiguous = false;
  for (let i = 0; i < rows.length;) {
    const first = rows[i];
    const steps = [first];
    let match = null;
    const scope = context(first);
    let lastMirror = first.mirror;
    // Look for the longest supported combination. The 61 rules have fewer
    // than 12 distinct roles, including qualified Link -1 and RXPIPE companions.
    for (let j = i + 1; j < rows.length && j - i < 12; j++) {
      const e = rows[j];
      if (['45', '154', '162'].includes(first.code) || !adjacent(rows[j - 1], e)) break;
      // Do not steal the start of a second, independently signalled recovery.
      if (match && steps.some(s => s.code === '154') && rows[j + 1]?.code === '154' &&
          adjacent(e, rows[j + 1]) && classifyXids([e, rows[j + 1]], driver, { strict: true })) break;
      if (steps.some(s => s.code === e.code) && !['145', '149'].includes(e.code)) break;
      if (e.mirror && lastMirror && lastMirror.section === e.mirror.section && (!adjacent(lastMirror, e.mirror) ||
          boundaries.some(n => n > lastMirror.line && n < e.mirror.line))) break;
      if (e.mirror) lastMirror = e.mirror;
      const next = context(e);
      if (['pid', 'channel'].some(k => scope[k] && next[k] && scope[k] !== next[k])) break;
      scope.pid ||= next.pid;
      scope.channel ||= next.channel;
      steps.push(e);
      const rule = classifyXids(steps, driver, { strict: true });
      if (rule && compatible(steps, rule, ambiguous)) match = { ...rule, steps: steps.slice() };
    }
    if (!match && gpu.uuid !== '冲突' && gpu.index !== '冲突') {
      match = cleanupRecovery(rows, i, boundaries, driver);
    }
    if (!match) {
      const single = classifyXids([first], driver);
      if (single) byEvent.set(first, { ...single, steps: [first] });
      ambiguous = first.code !== '154' && adjacent(first, rows[i + 1]);
      i++;
      continue;
    }
    if (match.cleanup) {
      channels.set(first, match.cleanup);
      for (const row of match.cleanup) owner.set(row, first);
    }
    const sequence = { ...match, gpu, ...timeline(match.steps) };
    for (const step of match.steps) byEvent.set(step, sequence);
    if (!match.notice) result.push(sequence);
    i += match.steps.length + (match.cleanup?.length || 0);
    ambiguous = false;
  }
}

function combinePeers(groups, incidents, byEvent, devices, boundaries) {
  const consumed = new Set(), combined = [];
  for (const { anchors, basis, explanation } of groups) {
    // Carry each contributing card's repair/cleanup/recovery steps along.
    // Retain its policy in byEvent; cross-card inference has no policy number.
    const steps = anchors.flatMap(e => byEvent.get(e)?.steps || [e]).sort((a, b) => a.line - b.line);
    const mirrored = steps.filter(e => e.mirror).map(e => e.mirror);
    const coherent = list => list.length < 2 || (adjacent(list[0], list.at(-1)) &&
      list.every((e, i) => !i || adjacent(list[i - 1], e)) &&
      !boundaries.some(n => n > list[0].line && n < list.at(-1).line));
    if (steps.some(e => consumed.has(e)) || !coherent(steps) || !coherent(mirrored)) continue;
    const cards = anchors.map(e => devices.get(e.gpu));
    if (new Set(cards.map(g => g.pci)).size !== cards.length) continue;
    if (cards.some(g => g.uuid === '冲突' || g.index === '冲突')) continue;
    const ids = cards.map(g => g.uuid?.toLowerCase()).filter(Boolean);
    if (new Set(ids).size !== ids.length) continue;
    const peers = { anchors, cards, explanation };
    combined.push({ peers, basis, ...timeline(steps) });
    for (const step of steps) consumed.add(step);
  }
  return incidents.filter(r => !consumed.has(r.steps[0])).concat(combined);
}

export function analyzeSequences(report, fabric = fabricEvidence(report)) {
  const byEvent = new Map();
  const incidents = [];
  const devices = new Map((report?.gpus || []).map(g => [g.id, g]));
  const valid = new Set();
  const pending = new Map();
  const channels = new Map(), owner = new Map();
  const boundaries = (report?.lifecycleEvents || []).map(e => e.line);
  const driver = report?.server?.driver || '';
  const flush = id => {
    if (pending.has(id)) correlate(splitChannels(pending.get(id), channels, owner), devices.get(id), boundaries, driver, incidents, byEvent, channels, owner);
    pending.delete(id);
  };
  const rows = [...(report?.events || []).filter(e => e.kind === 'xid' || e.kind === 'sxid'), ...(report?.lifecycleEvents || [])]
    .sort((a, b) => a.line - b.line);
  for (const e of rows) {
    if (e.kind === 'sxid') continue;
    if (e.kind === 'driver_load' || (e.kind === 'reset' && e.gpu == null)) {
      pending.forEach((_, id) => flush(id));
      continue;
    }
    const gpu = devices.get(e.gpu);
    if (!gpu) continue;
    if (!eligible(e, gpu, driver)) {
      flush(e.gpu);
      continue;
    }
    if (!pending.has(e.gpu)) pending.set(e.gpu, []);
    valid.add(e);
    pending.get(e.gpu).push(e);
  }
  pending.forEach((_, id) => flush(id));
  for (const [e, head] of owner) {
    if (byEvent.has(head)) byEvent.set(e, byEvent.get(head));
  }
  const { groups, hints } = findPeerSignals(rows.filter(e => !owner.has(e)), byEvent, valid, adjacent, channels);
  const combined = combinePeers(groups, incidents, byEvent, devices, boundaries);
  combined.sort((a, b) => a.steps[0].line - b.steps[0].line);
  for (const row of combined) {
    row.channelCount = row.steps.reduce((n, e) => n + (channels.get(e)?.length || 0), 0);
  }
  const processes = nodeProcesses({ rows, valid, devices, incidents: combined, byEvent,
    owner, channels, boundaries, timeline, fabric });
  return { incidents: combined, processes: localizeProcesses(report, processes, fabric), byEvent, hints, channels, owner };
}

export function faultSequences(report) {
  return analyzeSequences(report).incidents;
}
