import React, { useEffect, useMemo, useState } from 'react';
import { compareReports, eventView } from '../lib/analysis';
import { apiRequest } from '../lib/api';
import { collectionTime } from '../lib/collectionTime';
import ReportPicker from '../components/ReportPicker';
import { Icon } from '../lib/icons';
import '../styles/compare.css';

const reportName = (report) => [report.source, collectionTime(report.collected || report.server?.time)].filter(Boolean).join(' · ');

function displayField(field) {
  const labels = { ecc: '易失未纠正 ECC', aggEcc: '累计未纠正 ECC', remapPending: '行重映射' };
  const label = field.key.startsWith('xid:') ? field.label + ' 记录' : labels[field.key] || field.label;
  const value = (v) => field.key !== 'remapPending' ? v
    : /^yes$/i.test(v) ? '待生效' : /^no$/i.test(v) ? '无待处理项' : v;
  return { ...field, label, before: value(field.before), after: value(field.after) };
}

function ComparisonRows({ rows, baseReport, currentReport, onlyDiff, onOpenCompareSource }) {
  const [page, setPage] = useState(0);
  const items = useMemo(() => rows.flatMap(row => {
    const paired = row.before && row.after;
    const selected = onlyDiff && paired ? [...row.diffs, ...row.reviews] : row.fields;
    // Suppress a redundant total when a single Xid covers every record on both sides.
    const codes = row.fields.filter(field => field.key.startsWith('xid:'));
    const fields = selected.filter(field => !(onlyDiff && field.key === 'errors' && codes.length === 1 &&
      codes[0].before === field.before && codes[0].after === field.after)).map(displayField);
    if (!paired && !fields.length) fields.push({ key: 'pci', before: '—', after: '—', label: '缺少可用字段' });
    return fields.map(field => ({ row, fields, field }));
  }), [rows, onlyDiff]);
  const start = Math.min(page * 100, Math.max(0, Math.floor((items.length - 1) / 100) * 100));

  if (!items.length) return <div className="comparison-empty">
    {!rows.length ? '两份报告均未识别到 GPU。'
      : onlyDiff ? '未发现设备字段差异。取消勾选“仅看差异”可查看全部字段。' : '没有可对比的设备字段。'}
  </div>;

  return <>
    <div className="comparison-scroll">
      <div className="comparison-row comparison-labels">
        <span>设备</span><span>字段</span><span>基准</span><span>当前</span><span>原文</span>
      </div>
      {items.slice(start, start + 100).map(({ row, field, fields }) => {
        const paired = row.before && row.after;
        return (
          <button key={row.id + field.key} className="comparison-row"
            title={paired ? '对照原文' : '查看原文'}
            onClick={() => onOpenCompareSource({ baseReport, currentReport, row, fields, fieldKey: field.key })}>
            <b title={row.matchBy + ' · ' + row.identity}>{row.label}
              {!paired && <small>{row.matchBy.startsWith('仅') ? row.matchBy : (row.before ? '基准' : '当前') + ' · ' + row.matchBy}</small>}
              {paired && row.before.label !== row.after.label && <small>基准 {row.before.label}</small>}
            </b>
            <span>{field.label}{paired && field.review && <small>待核对</small>}</span>
            <span>{field.before}</span>
            <b className={field.changed ? 'fault-text' : ''}>
              {field.after}{field.delta && <small title="当前减基准">（{field.delta}）</small>}
            </b>
            <span className="compare-open" title={paired ? '对照原文' : '查看原文'}>
              <Icon name="chevron" size={17} />
            </span>
          </button>
        );
      })}
    </div>
    {items.length > 100 && <div className="comparison-pages">
      <button className="btn" disabled={!start} onClick={() => setPage(start / 100 - 1)}>上一页</button>
      {start / 100 + 1} / {Math.ceil(items.length / 100)}
      <button className="btn" disabled={start + 100 >= items.length} onClick={() => setPage(start / 100 + 1)}>下一页</button>
    </div>}
    {items.some(({ field }) => field.delta) && <p className="muted">ECC 差值 = 当前值 − 基准值。请核对采集时间、统计周期和重置记录。</p>}
  </>;
}

export default function CompareView({
  cases, currentReport, onOpenCompareSource, onSelectReport,
  preferredBaseId = '', onBaseApplied,
}) {
  const otherCases = (cases || []).filter((c) => c.id !== currentReport?.id);
  const [selection, setSelection] = useState('');
  const [base, setBase] = useState(null);
  const [onlyDiff, setOnlyDiff] = useState(true);
  const selected = otherCases.find((c) => c.id === (preferredBaseId || selection)) || otherCases.at(-1);
  const baseId = selected?.id;
  const modified = selected?.modified;
  const ready = baseId && base?.baseId === baseId && base.modified === modified;
  const baseReport = ready ? base.report : null;
  const { rows, serverDiffs } = useMemo(() => compareReports(baseReport, currentReport), [baseReport, currentReport]);

  useEffect(() => {
    if (!preferredBaseId) return;
    setSelection(preferredBaseId);
    onBaseApplied?.();
  }, [preferredBaseId, onBaseApplied]);

  useEffect(() => {
    if (!baseId) return;
    const controller = new AbortController();
    const { signal } = controller;
    apiRequest(`/api/case/${baseId}`, { signal })
      .then((report) => { if (!signal.aborted) setBase({ baseId, modified, report: eventView(report) }); })
      .catch((error) => { if (!signal.aborted) setBase({ baseId, modified, error: error.message || '基准报告读取失败' }); });
    return () => controller.abort();
  }, [baseId, modified]);

  const paired = rows.filter(r => r.before && r.after);
  const methods = [...new Set(paired.map(r => r.matchBy))].join(' 或 ') || '唯一 SN 或 UUID';
  const unmatched = rows.filter(r => !r.before).length;
  const baseUnmatched = rows.filter(r => !r.after).length;
  const summary = [
    paired.length ? '按 ' + methods + ' 配对 ' + paired.length + ' 张 GPU' : '未找到可唯一配对的 GPU',
    unmatched && '当前报告有 ' + unmatched + ' 张未配对',
    baseUnmatched && '基准报告有 ' + baseUnmatched + ' 张未配对',
  ].filter(Boolean);

  async function swap() {
    if (await onSelectReport(baseId) !== false) setSelection(currentReport.id);
  }

  return (
    <div className="comparison-page">
      <header>
        <div>
          <h1>报告对比</h1>
          <p role="status">{!baseId ? '再导入一份日志，就能对比两次采集的设备状态和事件。' : !ready ? '加载基准报告…'
            : base.error || summary.join('　/　')}</p>
        </div>
        {baseReport && <button className="btn" onClick={swap}><Icon name="compare" />交换报告</button>}
      </header>
      {baseId && <div className="comparison-filter">
        基准
        <ReportPicker cases={otherCases} value={baseId} onSelect={setSelection} label="选择基准报告" />
        当前 <b title={reportName(currentReport)}>{currentReport.source}</b>
        <label title="保留待核对字段和未配对设备">
          <input type="checkbox" checked={onlyDiff} onChange={(e) => setOnlyDiff(e.target.checked)} /> 仅看差异
        </label>
      </div>}
      {baseReport && <>
        {(baseReport.complete === false || currentReport.complete === false) &&
          <p className="note">报告读取不完整，无法判断事件数量的变化。</p>}
        {serverDiffs.map(d => <p className="comparison-server" key={d.key}>
          {d.label}　{d.before} → {d.after}{d.review ? '（待核对）' : ''}
        </p>)}
        {rows.length !== paired.length && <p className="note">
          未配对设备仅列出单侧记录，无法据此判断设备增减。
        </p>}
        <ComparisonRows key={baseId + currentReport.id + onlyDiff} rows={rows} onlyDiff={onlyDiff}
          baseReport={baseReport} currentReport={currentReport}
          onOpenCompareSource={onOpenCompareSource} />
      </>}
    </div>
  );
}
