import { eventCodeLabel, groupEvents, identityConflicts } from './analysis.js';

export const occurrences = event => Number(event.occurrenceCount) > 0 ? Number(event.occurrenceCount) : 1;

export function summarize(report) {
  const { gpus = [], events = [] } = report;
  const byId = new Map(gpus.map(g => [g.id, g]));
  const byPci = new Map();
  for (const gpu of gpus) {
    if (gpu.pci) byPci.set(gpu.pci, byPci.has(gpu.pci) ? undefined : gpu);
  }
  const counts = new Map();
  let total = 0;
  let other = 0;
  for (const e of events) {
    const n = occurrences(e);
    total += n;
    if (e.deviceNamespace === 'nvswitch' || !byId.has(e.gpu)) other += n;
    else counts.set(e.gpu, (counts.get(e.gpu) || 0) + n);
  }
  const conflicts = gpus.flatMap(gpu => identityConflicts(gpu).map(({ label, rows }) => ({
    gpu, title: label + '冲突', observation: [...new Set(rows.map(row => row.value))].join(' / '),
    evidence: rows.map(row => row.evidence).filter(Boolean), status: 'conflict',
  })));
  const checks = report.diagnostics?.checks || [];
  const review = [...conflicts];
  const missing = [];
  const passed = [];
  for (const check of checks) {
    const list = check.status === 'missing' ? missing : check.status === 'ok' ? passed : review;
    list.push({ ...check, gpu: byPci.get(check.address) });
  }
  return { groups: groupEvents(events), total, counts, other, conflicts, review, missing, passed };
}

// Only fixed labels, ordinal numbers and counts leave the report in this format.
// Even the GPU labels and check descriptions can contain source text.
function briefType(event) {
  if (['xid', 'sxid'].includes(event.kind) && /^\d{1,6}$/.test(event.code)) return eventCodeLabel(event);
  if (['aer', 'fallen', 'init', 'channel', 'lockup', 'smi_error', 'ecc'].includes(event.kind)) return eventCodeLabel(event);
  return event.kind === 'goe' ? 'GOE' : '其他事件';
}

export function buildBrief(report, summary = summarize(report)) {
  const gpus = report.gpus || [];
  const unique = new Set(gpus.map(g => g.label)).size === gpus.length;
  const labels = new Map(gpus.map((g, i) => [
    g.id, unique && /^GPU \d{1,4}$/.test(g.label) ? g.label : '清单第 ' + (i + 1) + ' 张卡',
  ]));
  const lines = [
    report.complete === false ? '日志读取不完整，以下仅统计已读取部分。' : '',
    `识别到 ${gpus.length} 张 GPU，记录到 ${summary.total} 次事件，涉及 ${summary.counts.size} 张已关联的 GPU。`,
  ].filter(Boolean);
  const buckets = new Map();
  for (const e of report.events || []) {
    const device = e.deviceNamespace === 'nvswitch' ? 'NVSwitch' : labels.get(e.gpu) || '未关联 GPU';
    const name = device + ' · ' + briefType(e);
    buckets.set(name, (buckets.get(name) || 0) + occurrences(e));
  }
  const sorted = Array.from(buckets).sort((a, b) => b[1] - a[1]);
  for (const [name, n] of sorted.slice(0, 8)) lines.push(`${name} × ${n}`);
  if (sorted.length > 8) lines.push(`另有 ${sorted.length - 8} 组事件未列出。`);
  if (summary.review.length) {
    lines.push(`有 ${summary.review.length} 项需要核对，其中设备字段冲突 ${summary.conflicts.length} 项。`);
  }
  if (summary.missing.length) lines.push(`${summary.missing.length} 项检查缺少数据。`);
  if (report.warnings?.length) lines.push(`解析时有 ${report.warnings.length} 条提示，需核对原文。`);
  lines.push('以上仅为本次日志记录，无法据此单独判定硬件故障。');
  return lines.join('\n');
}
