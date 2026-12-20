export function shortUuid(uuid) {
  if (!uuid) return '—';
  return uuid.length > 22 ? `${uuid.slice(0, 14)}…${uuid.slice(-4)}` : uuid;
}

export function formatNumber(n) {
  const num = Number(n);
  return Number.isFinite(num) ? num.toLocaleString('en-US') : String(n ?? '');
}

export function formatBytes(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n <= 0) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KiB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MiB`;
}

export function formatTemp(raw) {
  if (!raw) return '—';
  const m = String(raw).trim().match(/^(-?\d+(?:\.\d+)?)\s*(?:C|°C)$/i);
  return m ? `${m[1]} °C` : String(raw).trim();
}

export function formatLink(link) {
  if (!link) return '—';
  return String(link).replace(/\s*·\s*/g, ' ').replace(/\s+/g, ' ').trim();
}

export function isLinkDegraded(gpu, checks = []) {
  if (checks.some((c) => c.address === gpu.pci && (c.rule === 'pcie-link' || c.rule === 'smi-link') &&
    (c.status === 'review' || c.status === 'error'))) {
    return true;
  }
  return Boolean(gpu.link && gpu.linkMax && gpu.link !== '冲突' && gpu.linkMax !== '冲突' && gpu.link !== gpu.linkMax);
}

// Older reports contain both the short and verbose lspci lines. Keep the raw
// rows for source inspection, but compare the same device description once.
function pciModels(rows = []) {
  const models = new Map();
  for (const row of rows) {
    const value = reading(row.value).replace(/\s+\(prog-if [0-9a-f]{2}(?: \[[^\]]*\])?\)$/i, '');
    if (value && !models.has(value)) models.set(value, { ...row, value });
  }
  return [...models.values()];
}

export function identityConflicts(gpu) {
  const fields = gpu.fields || {};
  const pci = gpu.pciFields || {};
  // DMI designations and physical slot numbers are distinct identifiers.
  return [
    ['model', '型号', fields.model?.length ? fields.model : pciModels(pci.pci_model), gpu.model],
    ['serial', 'GPU SN', fields.serial, gpu.sn],
    ['uuid', 'UUID', fields.uuid, gpu.uuid],
    ['index', 'GPU 编号', fields.index, gpu.index],
    ['slot', '物理槽位', pci.slot],
    ['slotDesignation', '槽位名称', pci.slotDesignation],
  ].filter(([, , rows, value]) => rows?.length > 1 || value === '冲突')
    .map(([key, label, rows = []]) => ({ key, label, rows }));
}

const HEALTH_PATHS = {
  ecc: /^ECC Errors\/Volatile\/(?:DRAM Uncorrectable|Double Bit\/Device Memory)$/i,
  aggEcc: /^ECC Errors\/Aggregate\/(?:DRAM Uncorrectable|Double Bit\/Device Memory)$/i,
  remapPending: /^Remapped Rows\/Pending$/i,
  remapFailure: /^Remapped Rows\/(?:Remapping )?Failure(?: Occurred)?$/i,
};

// Keep both generations of the DRAM counter. SRAM and MIG counters have a different scope.
export function healthFieldRows(gpu, key) {
  if (!Object.hasOwn(HEALTH_PATHS, key)) return [];
  const rows = Object.entries(gpu.healthFields || {})
    .filter(([path]) => HEALTH_PATHS[key].test(path))
    .flatMap(([, samples]) => samples);
  const readings = !rows.length && key === 'ecc' ? gpu.metrics?.ecc_dram_volatile || [] : rows;
  return readings.filter(row => reading(row.value)).sort((a, b) => (a.evidence?.line || 0) - (b.evidence?.line || 0));
}

function sampledValue(rows, fallback = '') {
  if (!rows.length) return reading(fallback);
  return rows.length === 1 ? String(rows[0].value) : '多个采集值';
}

export function gpuHealthSummary(gpu, checks = []) {
  const conflicts = identityConflicts(gpu);
  const samples = Object.fromEntries(Object.keys(HEALTH_PATHS).map((key) => [key, healthFieldRows(gpu, key)]));
  const volEcc = sampledValue(samples.ecc, gpu.ecc);
  const aggEcc = sampledValue(samples.aggEcc);
  const remapPending = sampledValue(samples.remapPending);
  const remapFailure = sampledValue(samples.remapFailure);
  const volNum = /^\d+$/.test(volEcc) ? Number(volEcc) : null;
  const aggNum = /^\d+$/.test(aggEcc) ? Number(aggEcc) : null;
  const pendingYes = samples.remapPending.some((row) => /^yes$/i.test(row.value));
  const failureYes = samples.remapFailure.some((row) => /^yes$/i.test(row.value));
  const nonzero = (row) => /^\d+$/.test(row.value) && Number(row.value) > 0;
  const volPositive = volNum > 0 || samples.ecc.some(nonzero);
  const aggPositive = aggNum > 0 || samples.aggEcc.some(nonzero);
  const linkBad = isLinkDegraded(gpu, checks);
  const gpuChecks = checks.filter((c) => c.address === gpu.pci);
  const hasErrorCheck = gpuChecks.some((c) => c.status === 'error');
  const hasReviewCheck = gpuChecks.some((c) => c.status === 'review');

  const abnormal = Boolean(
    gpu.errors > 0 ||
    volPositive ||
    aggPositive ||
    conflicts.length ||
    pendingYes ||
    failureYes ||
    linkBad ||
    hasErrorCheck ||
    hasReviewCheck ||
    gpu.status === '有冲突'
  );

  return {
    conflicts,
    samples,
    volEcc,
    aggEcc,
    volPositive,
    aggPositive,
    volNum,
    aggNum,
    remapPending,
    remapFailure,
    pendingYes,
    failureYes,
    linkBad,
    abnormal,
    gpuChecks,
  };
}

export function eventCodeLabel(e) {
  if (!e) return '';
  if (e.kind === 'xid') return `Xid ${e.code}`;
  if (e.kind === 'sxid') return `SXid ${e.code}`;
  if (e.kind === 'goe') return e.code ? `GOE ${e.code}` : 'GOE';
  if (e.kind === 'aer') return 'PCIe AER';
  if (e.kind === 'init') return '初始化失败';
  if (e.kind === 'fallen') return '总线掉线';
  if (e.kind === 'channel') return '通道超时';
  if (e.kind === 'smi_error') return 'nvidia-smi 访问异常';
  if (e.kind === 'ecc') return 'ECC 错误';
  if (e.kind === 'lockup') return '软死锁';
  return e.code || e.kind || '事件';
}

export function eventDeviceLabel(e, gpus = []) {
  if (e.historicalIdentity && e.address) return '历史 · ' + e.address.replace(/^0000:/, '');
  if (e.deviceNamespace === 'nvswitch') return e.address ? `NVSwitch · ${e.address}` : 'NVSwitch';
  if (e.gpu !== null && e.gpu !== undefined) {
    const found = gpus.find((g) => g.id === e.gpu);
    if (found) return found.label;
  }
  if (e.kind === 'goe' && e.targetUUID) return shortUuid(e.targetUUID);
  return e.address || '系统';
}

export function displayXidActions(entry, lang = 'cn') {
  const normalize = (text) => (text || '').replace(/\s+/g, ' ').trim();
  const groups = new Map();
  for (const [index, action] of (entry.actions || []).entries()) {
    const label = normalize(action.label);
    const text = action.text?.trim() || '';
    if (!label && !text) continue;
    const key = JSON.stringify([label, normalize(text)]);
    const item = groups.get(key) || { label, text, immediate: false, investigative: false };
    if (index === 0) item.immediate = true;
    else item.investigative = true;
    groups.set(key, item);
  }
  const english = lang === 'en';
  const seen = new Set([normalize(entry.description)]);
  return Array.from(groups.values(), ({ label, text, immediate, investigative }) => {
    const normalized = normalize(text);
    const body = !seen.has(normalized) && normalized !== label ? text : '';
    seen.add(normalized);
    const stage = immediate && investigative ? (english ? 'Immediate and investigative actions' : '即时与调查操作')
      : immediate ? (english ? 'Immediate action' : '即时操作') : (english ? 'Investigative action' : '调查操作');
    return { label, text: body, stage };
  });
}

export function matchesEvent(e, device, query) {
  const scope = e.deviceNamespace === 'nvswitch' ? 'switch:' + (e.address || '') : String(e.gpu ?? 'system');
  if (device !== 'all' && scope !== device) return false;
  if (!query) return true;
  const match = v => typeof v === 'string' && v.toLowerCase().includes(query);
  return [eventCodeLabel(e), e.address, e.targetUUID, e.title, e.time, e.raw, e.mirror?.raw].some(match) || e.mirrors?.some(m => match(m.raw) || match(m.time)) ||
    Boolean(e.structured?.representations?.some(row => match(row.text)));
}

// A report keeps every physical line for JSON export and the raw log reader.
// Use the same event projection for overview, timeline, devices, topology and comparison.
export function eventView(report) {
  if (!report?.xidMirrors?.length || report.rawReport) return report;
  const byLine = new Map(report.events.map(e => [e.line, e]));
  const merged = new Map();
  const omitted = new Set();
  const reductions = new Map();
  for (const { line, section, otherLine, otherSection, matchingLines, sequence, method, occurrences = 1 } of report.xidMirrors) {
    const e = byLine.get(line);
    const other = byLine.get(otherLine);
    if (line === otherLine || !['xid', 'init', 'fallen'].includes(e?.kind) || other?.kind !== e.kind ||
        (e.occurrenceCount ?? 1) !== occurrences || (other.occurrenceCount ?? 1) !== occurrences ||
        (occurrences !== 1 && (e.kind !== 'init' || method !== 'clock' || !Number.isSafeInteger(occurrences) ||
          occurrences < 2 || !(e.lastLine > line && other.lastLine > otherLine))) ||
        (e.kind === 'fallen' && (method !== 'companion' || !e.address || e.boot !== other.boot ||
          !section || !otherSection || section === otherSection || e.section !== section || other.section !== otherSection)) ||
        (e.kind === 'init' && (!e.address || !section || !otherSection || section === otherSection ||
          !['boot', 'ticks', 'init', 'clock', 'startup', 'archive'].includes(method))) ||
        e.gpu !== other.gpu || e.address !== other.address || e.code !== other.code ||
        merged.has(other) || omitted.has(e) || omitted.has(other)) continue;
    const item = merged.get(e) || { ...e, section, mirrors: [], matchingLines };
    const copy = { ...other, section: otherSection, matchingLines, sequence, method };
    item.mirrors.push(copy);
    if (!item.mirror || copy.timeInfo?.kind === 'uptime_seconds') item.mirror = copy;
    merged.set(e, item);
    omitted.add(other);
    reductions.set(e.gpu, (reductions.get(e.gpu) || 0) + occurrences);
  }
  if (!omitted.size) return report;
  return {
    ...report,
    rawReport: report,
    events: report.events.filter(e => !omitted.has(e)).map(e => merged.get(e) || e),
    gpus: report.gpus.map(g => reductions.has(g.id)
      ? { ...g, errors: Math.max(0, g.errors - reductions.get(g.id)) } : g),
  };
}

// A single stored row may stand for several physical initialization failures.
export function mirrorCounts(events) {
  let total = 0, init = 0, fallen = 0;
  for (const e of events) {
    if (!e.mirrors) continue;
    for (const copy of e.mirrors) {
      const count = copy.occurrenceCount ?? 1;
      total += count;
      if (e.kind === 'init') init += count;
      if (e.kind === 'fallen') fallen += count;
    }
  }
  return { total, init, fallen };
}

export function groupEvents(events = []) {
  const map = new Map();
  for (const e of events) {
    const unmatched = e.kind === 'goe' && e.gpu == null ? e.targetUUID?.toLowerCase() : '';
    const key = JSON.stringify([e.deviceNamespace || 'gpu', e.gpu, e.address || '', e.kind, String(e.code), unmatched]);
    const existing = map.get(key);
    const occ = Number(e.occurrenceCount) > 0 ? Number(e.occurrenceCount) : 1;
    if (!existing) {
      map.set(key, { key, first: e, last: e, count: occ, items: [e] });
    } else {
      existing.count += occ;
      existing.last = e;
      existing.items.push(e);
    }
  }
  return [...map.values()].sort((a, b) => b.count - a.count || (a.first.line || 0) - (b.first.line || 0));
}

function eventClock(event) {
  const time = event.timeInfo || {};
  if (/^\d+$/.test(time.epochMicroseconds || '')) {
    return { domain: 'calendar', value: BigInt(time.epochMicroseconds) * 1000n };
  }
  const iso = time.utc || time.raw || event.time || '';
  const date = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:?\d{2})$/.exec(iso);
  if (date) {
    const [, day, seconds, fraction = '', zone] = date;
    const milliseconds = Date.parse(`${day}T${seconds}${zone}`);
    if (Number.isFinite(milliseconds)) {
      return { domain: 'calendar', value: BigInt(milliseconds) * 1000000n + BigInt(fraction.padEnd(9, '0').slice(0, 9)) };
    }
  }
  const boot = time.boot || event.boot;
  if (time.kind === 'uptime_seconds' && boot && boot !== '-- Reboot --' && /^\d+(?:\.\d+)?$/.test(iso)) {
    const [seconds, fraction = ''] = iso.split('.');
    return { domain: JSON.stringify([event.source || '', boot]), value: BigInt(seconds) * 1000000000n + BigInt(fraction.padEnd(9, '0').slice(0, 9)) };
  }
  return null;
}

export function sortEventsChronologically(events = []) {
  const rows = [...events].sort((a, b) => (a.line || 0) - (b.line || 0));
  const byClock = new Map();
  rows.forEach((event, index) => {
    const clock = eventClock(event);
    if (!clock) return;
    if (!byClock.has(clock.domain)) byClock.set(clock.domain, []);
    byClock.get(clock.domain).push({ event, index, time: clock.value });
  });
  // Keep positions from unrelated clocks and unknown timestamps in source order.
  for (const group of byClock.values()) {
    const positions = group.map(({ index }) => index);
    group.sort((a, b) => a.time < b.time ? -1 : a.time > b.time ? 1 : a.index - b.index);
    group.forEach(({ event }, index) => { rows[positions[index]] = event; });
  }
  return rows;
}

// ==================== REPORT COMPARISON ====================
const HEALTH_KEYS = new Set(['ecc', 'aggEcc', 'remapPending', 'remapFailure']);
const COMPARE_FIELDS = [
  ['sn', 'GPU SN'],
  ['uuid', 'GPU UUID'],
  ['model', '型号'],
  ['pci_model', 'PCI 设备描述'],
  ['pci', 'PCI 地址'],
  ['physicalSlot', '物理槽位'],
  ['slotDesignation', '槽位名称'],
  ['slot', '槽位参考'],
  ['link', 'PCIe 链路'],
  ['linkMax', '链路上限'],
  ['numa', 'NUMA 节点'],
  ['ecc', '易失未纠 DRAM ECC'],
  ['aggEcc', '累计未纠 DRAM ECC'],
  ['remapPending', '行重映射待生效'],
  ['remapFailure', '行重映射失败'],
  ['errors', '错误记录数'],
];

function reading(value) {
  const text = String(value ?? '').trim();
  return /^(?:—|-|n\/?a|none|unknown|not specified|not available|not supported|to be filled by o\.e\.m\.|default string)$/i.test(text) ? '' : text;
}

function identity(gpu, key) {
  const value = reading(gpu[key]);
  if (value === '冲突' || /^(?:GPU-)?[0-]+$/i.test(value)) return '';
  return key === 'uuid' ? value.toLowerCase() : value;
}

function identityIndex(gpus) {
  const index = { sn: new Map(), uuid: new Map() };
  for (const gpu of gpus) {
    for (const key of ['sn', 'uuid']) {
      const value = identity(gpu, key);
      // Conflicting source values still prevent claiming uniqueness on another card.
      if (gpu[key] === '冲突') {
        for (const row of gpu.fields?.[key === 'sn' ? 'serial' : key] || []) {
          const ambiguous = identity({ [key]: row.value }, key);
          if (ambiguous) index[key].set(ambiguous, null);
        }
      }
      if (!value) continue;
      index[key].set(value, index[key].has(value) ? null : gpu);
    }
  }
  return index;
}

// Resolve candidates in both directions. Split identities must never depend on GPU order.
function candidate(gpu, own, other) {
  const keys = ['sn', 'uuid'];
  const matches = new Set();
  let duplicate = false;
  for (const key of keys) {
    const value = identity(gpu, key);
    if (!value) continue;
    if (own[key].get(value) === null || other[key].get(value) === null) duplicate = true;
    else if (other[key].has(value)) matches.add(other[key].get(value));
  }
  const [peer] = matches;
  if (matches.size > 1 || keys.some((key) => gpu[key] === '冲突' ||
    (peer && identity(gpu, key) && identity(peer, key) && identity(gpu, key) !== identity(peer, key)))) {
    return { reason: '身份冲突' };
  }
  if (peer) return { peer, matchBy: own.sn.get(identity(gpu, 'sn')) && other.sn.get(identity(gpu, 'sn')) ? 'SN' : 'UUID' };
  if (duplicate) return { reason: '标识重复' };
  if (!keys.some((key) => identity(gpu, key))) return { reason: '缺少标识' };
  return {};
}

function fieldValue(gpu, key) {
  if (!gpu) return '';
  // The display values may combine lspci, DMI and NVIDIA data. Compare like sources separately.
  const refs = gpu.pciFields || {};
  if (key === 'slot' && (refs.slot?.length || refs.slotDesignation?.length)) return '';
  if (key === 'model' && !gpu.fields?.model?.length && refs.pci_model?.length) return '';
  if (['physicalSlot', 'slotDesignation', 'pci_model'].includes(key)) {
    const rows = key === 'pci_model' ? pciModels(refs.pci_model) : refs[key === 'physicalSlot' ? 'slot' : key];
    return rows?.length > 1 ? '冲突' : reading(rows?.[0]?.value);
  }
  if ((key === 'uuid' || key === 'sn') && gpu[key] !== '冲突' && !identity(gpu, key)) return '';
  if (HEALTH_KEYS.has(key)) {
    const values = new Set(healthFieldRows(gpu, key).map((row) => reading(row.value)).filter(Boolean));
    if (values.size > 1) return '多个采集值';
    if (values.size) return [...values][0];
  }
  return reading(gpu[key]);
}

export function comparisonSourceLine(report, gpu, key) {
  if (!gpu) return null;
  const line = (item) => item?.evidence?.line;
  const refs = gpu.pciFields || {};
  switch (key) {
    case 'sn': return line(gpu.fields?.serial?.[0]);
    case 'uuid': return line(gpu.fields?.uuid?.[0]);
    case 'model': return line(gpu.fields?.model?.[0]) ?? line(refs.pci_model?.[0]);
    case 'pci_model': return line(refs.pci_model?.[0]);
    case 'pci': return gpu.pciEvidence?.line ?? line(gpu.fields?.pci?.[0]);
    case 'physicalSlot': return line(refs.slot?.[0]);
    case 'slotDesignation': return line(refs.slotDesignation?.[0]);
    case 'slot': return line(refs.slot?.[0]) ?? line(refs.slotDesignation?.[0]);
    case 'link': return line(refs.link?.[0]);
    case 'linkMax': return line(refs.link_max?.[0]);
    case 'numa': return line(refs.numa?.[0]);
    case 'errors': return report.events?.find((e) => e.gpu === gpu.id && e.line > 0)?.line;
    default:
      if (key.startsWith('xid:')) return report.events?.find((e) =>
        e.gpu === gpu.id && e.kind === 'xid' && String(e.code) === key.slice(4) && e.line > 0)?.line;
      if (HEALTH_KEYS.has(key)) return line(healthFieldRows(gpu, key).find((item) => reading(item.value))) ??
        (key === 'ecc' ? line(gpu.metrics?.ecc_dram_volatile?.[0]) : undefined);
      return null;
  }
}

function xidCounts(report) {
  const counts = new Map();
  for (const event of report.events || []) {
    if (event.kind !== 'xid' || event.gpu == null || event.code == null) continue;
    if (!counts.has(event.gpu)) counts.set(event.gpu, new Map());
    const gpu = counts.get(event.gpu);
    const code = String(event.code);
    gpu.set(code, (gpu.get(code) || 0) + 1);
  }
  return counts;
}

function compareField(key, label, a, b) {
  const comparable = (v) => v && v !== '多个采集值' && v !== '冲突';
  const review = !comparable(a) || !comparable(b);
  const normalize = (v) => key === 'uuid' || key === 'pci' ? v.toLowerCase() : v;
  const changed = !review && normalize(a) !== normalize(b);
  let delta = '';
  if (changed && ['ecc', 'aggEcc'].includes(key) && /^\d{1,20}$/.test(a) && /^\d{1,20}$/.test(b)) {
    const diff = BigInt(b) - BigInt(a);
    delta = (diff > 0 ? '+' : '') + diff;
  }
  return { key, label, before: a || '—', after: b || '—', changed, review, delta };
}

export function compareReports(baseReport, curReport) {
  const rows = [];
  const serverDiffs = [];
  if (!baseReport || !curReport) return { rows, serverDiffs };
  const base = baseReport.gpus || [];
  const cur = curReport.gpus || [];
  const baseIndex = identityIndex(base);
  const curIndex = identityIndex(cur);
  const baseXids = xidCounts(baseReport);
  const curXids = xidCounts(curReport);
  const used = new Set();

  function addRow(before, after, matchBy) {
    const gpu = after || before;
    const paired = Boolean(before && after);
    const fields = [];
    for (const [key, label] of COMPARE_FIELDS) {
      const a = fieldValue(before, key);
      const b = fieldValue(after, key);
      if (a || b) fields.push(compareField(key, label, a, b));
    }
    // A constant total can hide a change of error code. Count log records, not inferred incidents.
    if (paired && baseReport.events && curReport.events) {
      const a = baseXids.get(before.id) || new Map();
      const b = curXids.get(after.id) || new Map();
      for (const code of new Set([...a.keys(), ...b.keys()])) {
        fields.push(compareField('xid:' + code, 'Xid ' + code, String(a.get(code) || 0), String(b.get(code) || 0)));
      }
    }
    const diffs = fields.filter((f) => f.changed);
    const reviews = paired ? fields.filter((f) => f.review) : [];
    rows.push({
      id: (after ? 'cur-' : 'base-') + gpu.id, label: gpu.label,
      identity: matchBy === 'UUID' ? shortUuid(gpu.uuid)
        : identity(gpu, 'sn') || (identity(gpu, 'uuid') ? shortUuid(gpu.uuid) : gpu.pci || '—'),
      matchBy, before, after, fields, diffs, reviews, changedCount: diffs.length,
    });
  }

  for (const gpu of cur) {
    const { peer, reason, matchBy } = candidate(gpu, curIndex, baseIndex);
    if (peer && candidate(peer, baseIndex, curIndex).peer === gpu) {
      used.add(peer);
      addRow(peer, gpu, matchBy);
    } else {
      addRow(null, gpu, peer ? '身份冲突' : reason || '仅当前报告');
    }
  }
  for (const gpu of base) {
    if (used.has(gpu)) continue;
    const { peer, reason } = candidate(gpu, baseIndex, curIndex);
    addRow(gpu, null, peer ? '身份冲突' : reason || '仅基准报告');
  }
  for (const [key, label] of [['driver', '驱动版本'], ['sn', '服务器 SN'], ['model', '机型'], ['os', '系统']]) {
    const a = reading(baseReport.server?.[key]);
    const b = reading(curReport.server?.[key]);
    if (a !== b) serverDiffs.push(compareField(key, label, a, b));
  }
  return { rows, serverDiffs };
}

// ==================== TOPOLOGY HELPERS ====================
export const TOPO_RELATION_INFO = {
  X:    { short: '自身',       title: '设备自身' },
  PIX:  { short: '同 PCIe 桥', title: '经过至多一个 PCIe 桥' },
  PXB:  { short: '多级桥',     title: '经过多个 PCIe 桥（未过主桥）' },
  PHB:  { short: '同主桥',     title: '经过同一 PCIe 主桥' },
  NODE: { short: '同 NUMA',    title: '同一 NUMA 内跨 PCIe 主桥' },
  SYS:  { short: '跨 NUMA',    title: '跨 NUMA 节点（CPU 间总线）' },
};

export function describeRelation(code) {
  if (!code) return { short: '未确认', title: '日志信息不足，未确认连接关系' };
  if (TOPO_RELATION_INFO[code]) return TOPO_RELATION_INFO[code];
  if (/^NV\d+$/.test(code)) {
    const n = code.slice(2);
    return { short: `${n} 条 NVLink`, title: `${n} 条聚合 NVLink 连接` };
  }
  return { short: code, title: code };
}

export function formatTopoLabel(label) {
  return String(label || '').replace(/^(GPU|NIC)(\d+)$/, '$1 $2');
}

export function buildPathDiagram(rowA, rowB, rel, nodes = {}) {
  const nameA = formatTopoLabel(rowA?.label);
  const nameB = formatTopoLabel(rowB?.label);
  const addrA = rowA?.path?.at(-1) || rowA?.address || '';
  const addrB = rowB?.path?.at(-1) || rowB?.address || '';
  if (!rowA || !rowB || rel === 'X') return `${nameA}${addrA ? ` (${addrA})` : ''}`;
  if (/^NV\d+$/.test(rel)) {
    return `${nameA} (${addrA || '—'})\n  ↕  ${rel.slice(2)} 条聚合 NVLink\n${nameB} (${addrB || '—'})`;
  }
  const pathA = rowA.path || [];
  const pathB = rowB.path || [];
  const ancA = pathA.slice(0, -1);
  const ancB = pathB.slice(0, -1);
  let lcaIdx = -1;
  for (let i = 0; i < Math.min(ancA.length, ancB.length); i++) {
    if (ancA[i] === ancB[i]) lcaIdx = i;
    else break;
  }
  if (lcaIdx >= 0) {
    const lca = ancA[lcaIdx];
    const tailA = [...ancA.slice(lcaIdx + 1), addrA].filter(Boolean).join(' → ');
    const tailB = [...ancB.slice(lcaIdx + 1), addrB].filter(Boolean).join(' → ');
    const head = rowA.numa ? `NUMA ${rowA.numa} · ` : '';
    return `${head}PCIe 桥 ${lca}\n ├─ ${tailA} (${nameA})\n └─ ${tailB} (${nameB})`;
  }
  if (rel === 'PHB') {
    const rb = rowA.rootBus || 'Host Bridge';
    const head = rowA.numa ? `NUMA ${rowA.numa} · ` : '';
    const branchA = pathA.join(' → ') || addrA;
    const branchB = pathB.join(' → ') || addrB;
    return `${head}主桥 ${rb}\n ├─ ${branchA} (${nameA})\n └─ ${branchB} (${nameB})`;
  }
  if (rel === 'NODE') {
    const branchA = pathA.join(' → ') || addrA;
    const branchB = pathB.join(' → ') || addrB;
    return `NUMA ${rowA.numa || '—'}\n ├─ ${rowA.rootBus ? rowA.rootBus + ' → ' : ''}${branchA} (${nameA})\n └─ ${rowB.rootBus ? rowB.rootBus + ' → ' : ''}${branchB} (${nameB})`;
  }
  if (rel === 'SYS') {
    const endpoint = (row, name) => name + (String(row.numa ?? '') ? ' · NUMA ' + row.numa : '');
    return '跨 NUMA 节点\n ├─ ' + endpoint(rowA, nameA) + (addrA ? '\n │  ' + addrA : '')
      + '\n └─ ' + endpoint(rowB, nameB) + (addrB ? '\n    ' + addrB : '');
  }
  const nA = nodes[addrA]?.address || addrA || nameA;
  const nB = nodes[addrB]?.address || addrB || nameB;
  return `${nameA} (${nA})\n${nameB} (${nB})`;
}

// ==================== EXPORTS ====================
const safeCell = (v) => {
  const text = String(v ?? '').replace(/[\u0000-\u001f]+/g, ' ').trim();
  return /^[=+@＝＋＠－-]/.test(text) ? "'" + text : text;
};

function deviceRows(report) {
  const s = report.server || {};
  const header = ['服务器型号', '服务器 SN', 'GPU 编号', '型号', 'PCI 地址', 'GPU SN', 'GPU UUID', '槽位参考', 'PCIe 链路', '易失未纠 ECC', '错误记录'];
  const rows = (report.gpus || []).map((g) => [
    report.hostPlatform?.model || s.model, s.sn, g.index === 0 ? '0' : g.index || g.label, g.model, g.pci, g.sn, g.uuid, g.slot, g.link, g.ecc, g.errors,
  ]);
  if (report.gpus?.some(g => g.hostPosition || g.modulePosition || g.moduleHint)) {
    header.push('固件标记', 'PCI 槽号', 'CPU 分支', '交换芯片上行口', 'GPU 下行口', '同分支网卡', '网卡标记', 'GPU 模块', '模块依据');
    const paths = { numa: 'NUMA', root: 'PCIe 根端口', rootPort: '根端口号',
      outerUp: '外层上行口', outerUpPort: '外层上行端口号', outerDown: '外层下行口', outerDownPort: '外层下行端口号',
      upstreamPort: '交换芯片上行端口号', downstreamPort: 'GPU 下行端口号',
      outerNic: '外层同支网卡', outerLabel: '外层网卡槽位',
      topBridge: '第三级上游桥', upperBridge: '第二级上游桥', parentBridge: '直接上游桥' };
    const columns = Object.keys(paths).filter(k => report.gpus.some(g => g.hostPosition?.[k]));
    header.push(...columns.map(k => paths[k]));
    const kinds = { snapshot: '单机排除（待核对）', direct: '采集记录', verified: '交叉核对', history: '历史位置', board: '主板推算',
      inferred: '排除推算', local: '历史校准（待核对）', template: '机型模板（待核对）',
      constraint: '约束推算（待核对）' };
    report.gpus.forEach((g, i) => {
      const h = g.hostPosition || {};
      const p = g.modulePosition || g.moduleHint;
      rows[i].push(h.label, h.slot, h.branch, h.upstream, h.downstream, h.nic, h.nicLabel,
        p && (g.modulePosition ? p.slot : '可能是 ' + p.slot), kinds[p?.kind], ...columns.map(k => h[k]));
    });
  }
  return [header, ...rows].map(r => r.map(safeCell));
}

export function buildTsv(report) {
  return deviceRows(report).map(r => r.join('\t')).join('\r\n');
}

export function buildCsv(report) {
  const quote = value => /[",;]/.test(value) ? '"' + value.replaceAll('"', '""') + '"' : value;
  return deviceRows(report).map(r => r.map(quote).join(',')).join('\r\n');
}

export function buildSummaryText(report) {
  const s = report.server || {};
  const lines = [
    report.source && `日志：${report.source}`,
    report.complete === false && '状态：读取不完整',
    s.model && `机型：${s.model}`,
    s.sn && `服务器 SN：${s.sn}`,
    s.driver && `驱动版本：${s.driver}`,
    `GPU 数量：${(report.gpus || []).length}`,
  ].filter(Boolean);
  const groups = groupEvents(report.events || []);
  if (groups.length) {
    lines.push('', '错误记录：');
    for (const g of groups) {
      const dev = eventDeviceLabel(g.first, report.gpus);
      lines.push(`- ${dev}${g.first.address ? ' · ' + g.first.address : ''} · ${eventCodeLabel(g.first)} · ${g.first.title}（${g.count} 次）`);
    }
  } else {
    lines.push('', '错误记录：未见错误记录');
  }
  return lines.join('\n');
}
