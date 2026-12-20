import { primaryTopic } from '../manuals';
import ModulePosition from '../components/ModulePosition';
import { EventIdentity } from '../components/IdentityTimeline';
import { initializationRetries } from '../lib/initializationRetries';
import { localizeProcesses, trainingPeers } from '../lib/faultLocation.js';
import LocationEvidence from '../components/LocationEvidence';
import MemoryReadings, { ReadFailure } from '../components/MemoryReadings';
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  displayXidActions,
  eventCodeLabel,
  eventDeviceLabel,
  formatNumber,
  groupEvents,
  gpuHealthSummary,
  matchesEvent,
  mirrorCounts,
  sortEventsChronologically,
} from '../lib/analysis';

import { apiRequest, waitForLog } from '../lib/api';
import { Icon } from '../lib/icons';
import { DeviceIdentity } from '../components/Identity';
import ChoiceMenu from '../components/ChoiceMenu';
import '../styles/events.css';

const labels = { 13: '图形引擎异常', 48: '双比特 ECC 错误', 63: '页退役或行重映射', 79: '总线掉线' };
const description = (event) => (event.kind === 'xid' && Object.hasOwn(labels, event.code) && labels[event.code]) || event.title || '—';

// Fetch only the visible group page. Adjacent ±2-line windows share a single request.
async function loadContext(id, matches, signal) {
  const meta = await waitForLog(id, { signal });
  const spans = [];
  for (const line of matches) {
    if (!line || line > meta.lines) throw new Error('部分记录缺少有效行号，无法读取前后文。');
    const start = Math.max(1, line - 2);
    const end = Math.min(meta.lines, line + 2);
    if (spans.length && start <= spans.at(-1).end + 1) spans.at(-1).end = end;
    else spans.push({ start, end });
  }
  const lines = [];
  for (const span of spans) {
    let start = span.start;
    while (start <= span.end) {
      const params = new URLSearchParams({ id, revision: meta.revision, start, count: span.end - start + 1 });
      const data = await apiRequest('/api/log/lines?' + params, { signal });
      if (!data.lines.length || start !== data.start) throw new Error('无法定位原文。');
      data.lines.forEach((text, i) => lines.push({ line: start + i, raw: text }));
      start += data.lines.length;
    }
  }
  return lines;
}

function mirrorBasis(copy) {
  switch (copy.method) {
    case 'boot': return '驱动加载段与内核消息顺序一致';
    case 'clock': return '已核对主机名、设备身份和时钟回拨后的消息间隔';
    case 'startup': return '已核对启动时的 FSP 转储与后续重试顺序';
    case 'archive': return '启动存档与当前内核的时间和消息逐行一致';
    case 'companion': return '三份来源的掉线消息均与同一条 Xid 79 对应';
    case 'sources': return '已核对系统日志、journal 和 dmesg 三份来源';
    case 'elapsed': return '已核对同次启动的设备身份、消息顺序和相对时间';
    case 'watchdog': return '看门狗消息、设备身份和进程信息一致';
    case 'recovery': return '恢复动作前后有 ' + formatNumber(copy.matchingLines) + ' 条独立消息按顺序吻合';
    case 'ticks': return '内核时间与消息正文一致';
    case 'rpc': return '已核对 GSP 请求序号、超时间隔和恢复动作';
    case 'gsp': return formatNumber(copy.matchingLines) + ' 行 GSP 异常转储一致';
    case 'init': return '已核对 GSP 转储及 ' + formatNumber(copy.matchingLines) + ' 条初始化失败记录的顺序';
    case 'context': return '已核对 UUID、时间和邻近原文';
    default: return copy.sequence ? '已核对 Xid 正文、顺序和时间' : '连续 ' + copy.matchingLines + ' 行内核消息正文相同';
  }
}

function EventLines({ report, retryIndex, group, event, onOpen, context, onContext, item, onItem }) {
  const [result, setResult] = useState(null);
  const start = Math.floor(item / 24) * 24;
  const slice = useMemo(() => group ? group.items.slice(start, start + 24) : [event], [group, event, start]);
  const [expanded, setExpanded] = useState(false);
  const retries = [...new Set(slice.map(e => retryIndex.get(e)).filter(Boolean))];
  const mirrors = slice.flatMap(e => e.mirrors || []);
  const shown = useMemo(() => expanded ? slice.flatMap(e => [e, ...(e.mirrors || [])]) : slice, [slice, expanded]);
  const hits = useMemo(() => new Set(shown.map(e => e.line).sort((a, b) => a - b)), [shown]);
  useEffect(() => {
    if (!context) return;
    const controller = new AbortController();
    const { signal } = controller;
    loadContext(report.id, hits, signal)
      .then(lines => { if (!signal.aborted) setResult({ hits, lines }); })
      .catch(e => { if (!signal.aborted) setResult({ hits, error: e.message }); });
    return () => controller.abort();
  }, [report, hits, context]);
  const ready = context && result?.hits === hits;
  const lines = ready && result.lines ? result.lines : shown;
  const nearby = ready && result.lines ? result.lines.length - hits.size : 0;
  const lineDigits = Math.max(3, ...lines.map(row => String(row.line || '').length));
  const paged = group?.items.length > 24;
  return <>
    <div className="events-line events-source-title">
      <div className="events-line">
        <h2>日志原文</h2>
        {mirrors.length > 0 && <button className="link-btn" aria-expanded={expanded}
          onClick={() => setExpanded(v => !v)}>
          {expanded ? '收起重复原文' : '展开重复原文（' + mirrors.length + '）'}
        </button>}
      </div>
      <div className="segmented" role="group" aria-label="原文范围">
        <button className={!context ? 'is-active' : ''} aria-pressed={!context} onClick={() => onContext(false)}>仅看匹配</button>
        <button className={context ? 'is-active' : ''} aria-pressed={context} onClick={() => onContext(true)}>查看前后文</button>
      </div>
    </div>
    {retries.length > 0 && <details className="incident-basis">
      <summary>本页关联 {retries.length} 次初始化失败</summary>
      {retries.map(({ init, xids }) => <div key={init.line}>
        <button className="link-btn" onClick={() => onOpen(xids[0].line)}>Xid 140 × {xids.length} · 第 {xids[0].line} 行起</button>
        <button className="link-btn" onClick={() => onOpen(init.line)}>初始化失败 · 第 {init.line} 行</button>
      </div>)}
    </details>}
    {expanded && slice.filter(e => e.mirror).map(e => <div className="mirror-evidence" key={e.id}>
      <button className="link-btn" onClick={() => onOpen(e.line)}>{e.section} · 第 {e.line} 行</button>
      {e.mirrors.map(m => <button className="link-btn" title={mirrorBasis(m)} key={m.line} onClick={() => onOpen(m.line)}>
        {m.section} · 第 {m.line} 行
      </button>)}
      <span>{[...new Set(e.mirrors.map(mirrorBasis))].join(' · ')}</span>
    </div>)}
    {context && !ready && <p role="status">正在读取前后文…</p>}
    {ready && result.error && <p role="alert" className="fault-text">{result.error}</p>}
    <div className={'events-log' + (nearby ? ' with-context' : '')} key={start + ':' + context + ':' + event.line}
      style={{ '--line-digits': lineDigits + 'ch' }} aria-label={eventCodeLabel(event) + ' 原文'} role="group">
      {lines.map(({ line, raw }, i) => (
        <button key={line || i} data-gap={nearby > 0 && i > 0 && line > lines[i - 1].line + 1 || undefined}
          className={hits.has(line) ? 'matched' : ''} disabled={!line || (context && !ready)}
          title={line ? '在原始日志中查看第 ' + line + ' 行' : undefined} onClick={() => onOpen(line)}>
          <span>{line || '—'}</span><code>{raw}</code>
        </button>
      ))}
    </div>
    {shown.filter(e => e.lastLine > e.line && e.occurrenceCount > 1 && e.kind === 'init').map(e =>
      <div key={e.id} className="events-line">
        <span>第 {e.line} 行起，相同初始化错误共 {formatNumber(e.occurrenceCount)} 条</span>
        <button className="link-btn" onClick={() => onOpen(e.lastLine)}>末条 · 第 {e.lastLine} 行</button>
      </div>)}
    {paged && <div className="events-buttons" role="group" aria-label="原文分页">
      <button className="link-btn" disabled={!start} onClick={() => onItem(start - 24)}>上一页</button>
      {start / 24 + 1} / {Math.ceil(group.items.length / 24)}
      <button className="link-btn" disabled={start + 24 >= group.items.length} onClick={() => onItem(start + 24)}>下一页</button>
    </div>}
    {slice.some(e => e.truncated) && <p className="fault-text">片段已截断，请核对原始文件。</p>}
  </>;
}

function EventDevice({ gpu, event, peers, checks, onOpenDevice, onOpenLine, onOpenTopology, onNotify }) {
  const health = gpuHealthSummary(gpu, checks);
  const pciLine = gpu.fields?.pci?.[0]?.evidence?.line || gpu.pciEvidence?.line;
  return <aside aria-label="关联设备">
    <section>
      <h2>{gpu.index != null && gpu.index !== '' ? gpu.label : '关联 GPU'}</h2>
      {gpu.model === '冲突' ? <>
        <h3 className="fault-text">型号不一致</h3>
        {(gpu.fields?.model || gpu.pciFields?.pci_model || []).map((entry, index) =>
          <div key={index} className="events-line">{entry.value}
            {entry.evidence?.line && <button className="link-btn" onClick={() => onOpenLine(entry.evidence.line)}>第 {entry.evidence.line} 行</button>}
          </div>)}
      </> : gpu.model && <p className="events-model">{gpu.model}</p>}
      {event.historicalIdentity && <div className="gpu-past">
        <div className="events-line"><span>事发地址</span><code>{event.address}</code></div>
        <button className="link-btn" onClick={() => onOpenLine(event.historicalIdentity.line)}>
          按 UUID 关联 · 第 {event.historicalIdentity.line} 行
        </button>
      </div>}
      {gpu.pci && <div className="events-line events-address">
        <span>{event.historicalIdentity ? '采集时地址' : 'PCI 地址'}</span>
        {pciLine ? <button title={'查看地址来源 · 第 ' + pciLine + ' 行'} onClick={() => onOpenLine(pciLine)}>
          <code>{gpu.pci}</code><Icon name="file" size={16} />
        </button> : <code>{gpu.pci}</code>}
      </div>}
      {peers.length > 0 && <div className="gpu-past training-peers">
        <b>NVLink 训练失败</b>
        {peers.map(row => <div className="events-line" key={row.line}>
          <span>Link {row.link} → {row.remote.replace(/^0000:/, '')}</span>
          <button className="link-btn" onClick={() => onOpenLine(row.line)}>第 {row.line} 行</button>
        </div>)}
        <small>日志记录了目标地址，远端端口未确认。</small>
      </div>}
      {!event.historicalIdentity && <ModulePosition gpu={gpu} onOpenLine={onOpenLine} />}
      {gpu.identityHistory ? <EventIdentity gpu={gpu} event={event} onOpenLine={onOpenLine} onNotify={onNotify}/>
        : <DeviceIdentity gpu={gpu} onNotify={onNotify} />}
      <ReadFailure checks={health.gpuChecks} onOpenLine={onOpenLine} />
    </section>
    <MemoryReadings health={health} onOpenLine={onOpenLine} />
    <div className="events-device-links">
      <button className="link-btn" onClick={() => onOpenDevice(gpu.id)}><Icon name="devices" />设备详情</button>
      {gpu.pci && <button className="link-btn" onClick={() => onOpenTopology(gpu.pci)}><Icon name="topology" />{event.historicalIdentity ? '采集时拓扑' : '连接拓扑'}</button>}
    </div>
  </aside>;
}

export default function ErrorsView({
  incidents,
  byEvent,
  hints, channels, owner, portMatches, fabricEvidence,
  report,
  knowledge,
  view,
  onViewChange,
  gpuFilter,
  onGpuFilterChange,
  onOpenFullReader,
  onOpenLine,
  onOpenDevice,
  onOpenXid,
  onOpenManual,
  onOpenTopology,
  onNotify,
}) {
  const { mode = 'grouped', query = '', selectedKey = '', index = 0, item: requestedItem = 0 } = view;
  const context = Boolean(view.context);
  const setContext = value => onViewChange({ ...view, context: value });
  const [lang, setLang] = useState('cn');
  const table = useRef(null);
  const incident = incidents[view.incident];
  const peers = incident?.peers;
  const node = incident?.kind ? incident : null;
  const openEvidence = onOpenFullReader || onOpenLine;
  const compact = node && !view.expanded && node.compact.length < node.steps.length;
  const events = compact ? node.compact : incident?.steps || report?.events || [];
  const tableIndex = i => compact ? node.indices[i] : i;
  const multiple = peers || node;
  const gpus = report?.gpus || [];
  const deviceOptions = useMemo(() => {
    const switches = new Set();
    let hasSystem = false;
    for (const e of events) {
      if (e.deviceNamespace === 'nvswitch') switches.add(e.address || '');
      else if (e.gpu == null) hasSystem = true;
    }
    return [
      { value: 'all', label: '全部设备' },
      ...gpus.map(g => ({ value: String(g.id), label: g.label })),
      ...[...switches].map(address => ({ value: 'switch:' + address, label: 'NVSwitch ' + address })),
      ...(hasSystem ? [{ value: 'system', label: '系统及未关联设备' }] : []),
    ];
  }, [events, gpus]);
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return events.filter(e => matchesEvent(e, gpuFilter, q) ||
      (q && matchesEvent(e, gpuFilter, '') && description(e).toLowerCase().includes(q)));
  }, [events, gpuFilter, query]);
  const groups = useMemo(() => groupEvents(filtered), [filtered]);
  const retryIndex = useMemo(() => {
    const result = new Map();
    for (const attempt of initializationRetries(report).attempts) {
      for (const e of [...attempt.xids, attempt.init]) result.set(e, attempt);
    }
    return result;
  }, [report]);
  const grouped = mode === 'grouped';
  const chrono = useMemo(() => grouped ? [] : incident ? filtered : sortEventsChronologically(filtered), [filtered, grouped, incident]);
  const rows = grouped ? groups : chrono;
  const position = selectedKey ? groups.findIndex(g => g.key === selectedKey)
    : !grouped && view.eventId != null ? chrono.findIndex(e => e.id === view.eventId) : index;
  const current = Math.max(0, Math.min(position, rows.length - 1));
  const pageSize = 100;
  const start = Math.floor(current / pageSize) * pageSize;
  const visible = rows.slice(start, start + pageSize);
  const activeGroup = grouped ? rows[current] : null;
  const item = activeGroup?.items[requestedItem] ? requestedItem : 0;
  const activeEvent = grouped ? activeGroup?.items[item] : chrono[current];
  const training = useMemo(() => activeEvent?.code === '74'
    ? trainingPeers(activeGroup?.items || [activeEvent]) : [], [activeEvent, activeGroup]);
  const policy = byEvent.get(activeEvent);
  const fabric = hints.get(activeEvent);
  const port = portMatches.get(activeEvent);
  const anchor = owner.get(activeEvent) || activeEvent;
  const notifications = channels.get(anchor);
  const where = useMemo(() => {
    if (incident) return incident.location;
    if (activeEvent?.kind !== 'xid' || !['48', '74', '79', '144', '145', '146', '149'].includes(activeEvent.code) ||
        activeEvent.gpu == null || activeEvent.truncated || activeEvent.structured ||
        (activeGroup && activeGroup.items.length > 1)) return null;
    const row = incidents.find(i => i.steps.includes(activeEvent));
    if (row) return row.location;
    return localizeProcesses(report, [{ steps: [activeEvent], switches: fabric }], fabricEvidence)[0]?.location;
  }, [incident, activeEvent, activeGroup, incidents, report, fabric, fabricEvidence]);
  const jumpToEvent = e => {
    onGpuFilterChange('all');
    onViewChange({ mode: 'timeline', eventId: e.id });
  };
  const select = (n, offset = 0) => onViewChange({ mode, query, index: n, item: offset, context, incident: view.incident, expanded: view.expanded });
  const related = useMemo(() => incident || !activeEvent || (activeGroup && activeGroup.items.length > 1)
    ? -1 : incidents.findIndex(row => row.steps.includes(anchor)), [incidents, incident, activeEvent, activeGroup, anchor]);
  function showIncident(number, index) {
    onGpuFilterChange('all');
    const row = incidents[number];
    const at = index == null ? 0 : row.compact?.indexOf(row.steps[index]);
    onViewChange({ mode: 'timeline', incident: number, index: at >= 0 ? at : index, expanded: at === -1 });
  }
  const reset = (q) => onViewChange({ mode, query: q });

  function switchMode(next) {
    if (mode === next) return;
    if (next === 'timeline') {
      onViewChange({ mode: next, query, eventId: activeEvent?.id });
    } else {
      const n = groups.findIndex(g => g.items.includes(activeEvent));
      onViewChange({ mode: next, query, index: Math.max(0, n), item: groups[n]?.items.indexOf(activeEvent) || 0 });
    }
  }

  useLayoutEffect(() => {
    const selected = table.current?.querySelector('.is-selected');
    if (selected) table.current.scrollTop = selected.offsetTop - 44;
  }, [start, mode, selectedKey, report, query, gpuFilter, incident, compact]);

  const xidCatalog = knowledge?.xid?.content;
  const xidCode = activeEvent?.kind === 'xid' ? String(activeEvent.code || '') : '';
  const xidEntry = xidCode && xidCatalog?.[lang]?.codes?.[xidCode]
    ? xidCatalog[lang].codes[xidCode]
    : (xidCode && xidCatalog?.cn?.codes?.[xidCode] ? xidCatalog.cn.codes[xidCode] : null);
  const actions = xidEntry ? displayXidActions(xidEntry, lang) : [];

  const manualTopics = knowledge?.manual?.content?.topics || [];
  const relatedTopic = useMemo(() => {
    if (!activeEvent || !manualTopics.length) return null;
    const byId = (id) => manualTopics.find((t) => t.id === id) || null;
    if (xidCode) {
      const primary = primaryTopic(manualTopics, xidCode);
      if (primary) return primary;
      if (['48', '63', '64', '92', '94', '95', '140'].includes(xidCode)) return byId('48') || byId('triage-xid');
      if (['8', '11', '13', '25', '31', '32', '43', '68', '69', '80', '137'].includes(xidCode)) return byId('13');
      if (['45', '61', '62', '74', '79', '123'].includes(xidCode)) return byId('triage-xid');
      return (
        manualTopics.find((t) => !['triage', 'reset'].includes(t.id) && (t.related || []).includes(xidCode)) ||
        manualTopics.find((t) => (t.related || []).includes(xidCode)) ||
        byId('xid-catalog')
      );
    }
    if (activeEvent.kind === 'sxid') return byId('xid-intro');
    if (activeEvent.kind === 'aer' || activeEvent.kind === 'fallen') return byId('triage-xid');
    if (activeEvent.kind === 'init' || activeEvent.kind === 'channel' || activeEvent.kind === 'lockup') return byId('triage');
    return null;
  }, [activeEvent, manualTopics, xidCode]);

  if (!report) {
    return <div className="empty-state">请先导入日志</div>;
  }
  if (!events.length) return <div className="events-page">
    <header><h1>事件分析</h1></header>
    <div className="events-empty" role="status">
      <h2>{report.complete === false ? '已读取部分未识别到事件' : '这份报告未识别到事件'}</h2>
      <p>{report.complete === false ? '报告读取不完整，请先核对原始日志。' : '可以在排障概览中查看设备检查结果。'}</p>
      {report.lines > 0 && <button className="btn" onClick={() => (onOpenFullReader || onOpenLine)(1)}>
        <Icon name="log" />查看原始日志
      </button>}
    </div>
  </div>;

  const aerPort = activeEvent?.kind === 'aer'
    ? (activeEvent.raw?.match(/pcieport\s+((?:[\da-f]{4}:)?[\da-f]{2}:[\da-f]{2}\.[0-7])/i)?.[1] || '')
    : '';
  const aerSeverity = activeEvent?.kind === 'aer'
    ? (activeEvent.raw?.match(/severity=([^,]+)|(Corrected|Uncorrected)/i)?.[1] || activeEvent.raw?.match(/(Corrected|Uncorrected)/i)?.[1] || '')
    : '';

  const mergedCount = mirrorCounts(filtered).total;
  const totalCount = filtered.reduce((sum, e) => sum + (Number(e.occurrenceCount) > 0 ? Number(e.occurrenceCount) : 1), 0);

  const gpu = activeEvent && gpus.find(g => g.id === activeEvent.gpu);
  const showGuide = activeEvent && (xidEntry || xidCode || activeEvent.kind === 'aer' ||
    activeEvent.description || activeEvent.structured?.representations?.length > 1);
  return (
    <div className="events-page">
      <header>
        <h1>{node ? node.basis : incident ? '第 ' + (view.incident + 1) + ' 次故障经过' : '事件分析'}</h1>
        {incident ? <p role="status">{incident.time}　·　{node ? [node.summary.join(' · '), ...node.extras].join(' · ') : peers ? incident.basis + ' · ' + peers.cards.length + ' 张 GPU' : incident.gpu.label}</p> : <p role="status">
          {filtered.length !== events.length ? formatNumber(filtered.length) + ' / ' + formatNumber(events.length) : formatNumber(filtered.length)} {report.rawReport ? '条事件' : '条记录'}
          {totalCount !== filtered.length && ' · ' + formatNumber(totalCount) + ' 次'}
          {grouped && ' · ' + formatNumber(groups.length) + ' 组'}
          {mergedCount > 0 && ' · 已合并 ' + mergedCount + ' 条重复记录'}
        </p>}
        {node && node.compact.length < node.steps.length && <button className="link-btn" aria-expanded={!!view.expanded}
          onClick={() => onViewChange({ mode: 'timeline', incident: view.incident, expanded: !view.expanded,
            index: compact ? tableIndex(current) : Math.max(0, node.compact.indexOf(activeEvent)) })}>
          {compact ? '展开全部 ' + node.steps.length + ' 条' : '仅看关键事件'}
        </button>}
        {incident && <button className="link-btn all-events" onClick={() => onViewChange({ mode: 'timeline', eventId: activeEvent.id })}>全部事件</button>}
      </header>
      <div className={gpu ? 'events-split' : 'events-single'}>
        <div>
          {incident ? incidents.length > 1 && <div className="events-filter">
              <button className="btn sm" disabled={!view.incident} onClick={() => showIncident(view.incident - 1)}>上一次</button>
              <span>{view.incident + 1} / {incidents.length}</span>
              <button className="btn sm" disabled={view.incident + 1 >= incidents.length} onClick={() => showIncident(view.incident + 1)}>下一次</button>
          </div> : <div className="events-filter">
            <input type="search" className="input" aria-label="搜索事件" placeholder="搜索 Xid、地址或原文"
              value={query} onChange={e => reset(e.target.value)} />
            <ChoiceMenu className="field-picker events-device-choice" label="筛选设备" value={gpuFilter} options={deviceOptions}
              onChange={value => { onGpuFilterChange(value); reset(query); }} />
            {gpuFilter !== 'all' && query.trim() && <button className="link-btn" onClick={() => { onGpuFilterChange('all'); reset(''); }}>清除筛选</button>}
            <button className="link-btn muted-link" onClick={() => switchMode(grouped ? 'timeline' : 'grouped')}>
              {grouped ? '按时间顺序' : '按类型聚合'}
            </button>
          </div>}
          {!filtered.length ? (
            <div className="events-empty">
              <h2>没有匹配的事件</h2>
              <p>{query.trim() ? '请尝试其他 Xid 编号、PCI 地址或原文关键词。' : '当前设备没有关联事件，可切换到其他设备。'}</p>
            </div>
          ) : <>
            {where && <LocationEvidence key={view.incident ?? activeEvent.id} location={where}
              active={activeEvent} onLine={openEvidence} onTopology={onOpenTopology} />}
            <div className={multiple ? 'events-table peer-table' : incident ? 'events-table steps-table' : grouped ? 'events-table' : 'events-table timeline'} ref={table}>
              <div className="events-row events-labels">
                <span>事件</span>{(!incident || multiple) && <span>设备</span>}<span>{incident ? '相对时间' : grouped ? (totalCount === filtered.length ? (report.rawReport ? '事件数' : '记录数') : '次数') : '时间'}</span>
              </div>
              {visible.map((row, i) => {
                const e = grouped ? row.first : row;
                const label = eventCodeLabel(e);
                const detail = incident ? incident.descriptions[tableIndex(start + i)] : description(e);
                return <button key={grouped ? row.key : start + i}
                  className={'events-row' + (current === start + i ? ' is-selected' : '')}
                  aria-pressed={current === start + i} onClick={() => select(start + i)}>
                  <span className="event-name" title={e.title}>
                    <b>{label}{compact && node.repetitions[start + i] > 1 && ' × ' + node.repetitions[start + i]}</b>
                    {detail !== label && detail !== '—' && <span>{detail}</span>}
                  </span>
                  {(!incident || multiple) && <span title={e.address}>{eventDeviceLabel(e, gpus)}</span>}
                  <strong title={e.time}>{incident ? incident.offsets[tableIndex(start + i)] : grouped ? row.count : e.time || '—'}</strong>
                </button>;
              })}
            </div>
            {rows.length > pageSize && <div className="events-buttons">
              <button className="btn sm" disabled={!start} onClick={() => select(0)}>首页</button>
              <button className="btn sm" disabled={!start} onClick={() => select(start - pageSize)}>上一页</button>
              <span>{start / pageSize + 1} / {Math.ceil(rows.length / pageSize)}</span>
              <button className="btn sm" disabled={start + pageSize >= rows.length} onClick={() => select(start + pageSize)}>下一页</button>
              <button className="btn sm" disabled={start + pageSize >= rows.length} onClick={() => select(Math.floor((rows.length - 1) / pageSize) * pageSize)}>末页</button>
            </div>}
            {incident && <details className="incident-basis" key={view.incident}>
              <summary>{incident.basis} · 关联依据</summary>
              {node ? <>
                <div>{node.explanation}</div>
                <div>同一日志段，按原文排列。清理和恢复通知不延长关联时间。</div>
                {node.switchEvent && <div>同期发现 {node.switches.length} 条 NVSwitch 致命错误　
                  <button className="link-btn" onClick={() => openEvidence(node.switchEvent.line)}>SXid {node.switchEvent.code} · 第 {node.switchEvent.line} 行</button>
                </div>}
                {node.switchRecord && <div>交换机地址、端口、错误码及显示时间吻合　
                  <button className="link-btn" onClick={() => openEvidence(node.switchRecord.line)}>Fabric Manager · 第 {node.switchRecord.line} 行</button>
                </div>}
                {node.portRecord && !node.switchRecord && node.portRecord !== port && <button className="link-btn" onClick={() => openEvidence(node.portRecord.line)}>
                  GPU 端口告警 · 第 {node.portRecord.line} 行
                </button>}
                {node.copies?.map(other => <div key={other.steps[0].line}>另一日志段有相同的报错序列，可能重复　
                  <button className="link-btn" onClick={() => openEvidence(other.steps[0].line)}>{other.timingSource} · 第 {other.steps[0].line} 行</button>
                </div>)}
              </> : peers ? <>
                <div>{peers.explanation}</div>
                <div>同一日志段，首尾间隔未超过 3 分钟。表格按原文顺序排列。</div>
              </> : <>
                <div>NVIDIA XID Parsing Policy 第 {incident.priority} 条 · Xid {incident.steps.map(e => e.code).join(' → ')}</div>
                <div>同一张 GPU，相邻消息间隔未超过 3 分钟。XidLens 按日志推测关联，根因仍需核实。</div>
              </>}
              {incident.timingSource && incident.timingSource !== '输入正文' && <div>计时来源　{incident.timingSource}</div>}
            </details>}
            {port && <div className="incident-basis fabric-match">
              <strong>NVLink 端口故障</strong>
              <button className="link-btn" onClick={() => openEvidence(port.line)}>Fabric Manager · 第 {port.line} 行</button>
              <div>同一 PCI 地址，日志显示的月日和时间一致，精确到秒。{activeEvent.code === '79' ? '掉卡与端口告警的因果关系待核实。' : '无法据此判定故障源。'}</div>
            </div>}
            {notifications && <details className="incident-basis channel-evidence" key={anchor.id}>
              <summary>{notifications[0].code === '45' ? 'Xid 45 · ' + notifications.length + ' 条通道清理' :
                'Xid ' + anchor.code + ' · ' + notifications.length + ' 条通道通知'}</summary>
              {[anchor, ...notifications].map(e => <button className="link-btn" key={e.line} onClick={() => onOpenLine(e.line)}>
                {e === anchor ? (notifications[0].code === '45' ? 'Xid ' + anchor.code : '影响范围')
                  : e.raw.match(/\b(?:Ch|channel|chid)\s*[:=]?\s*(?:0x)?[\da-f]+\b/i)?.[0]} · 第 {e.line} 行
              </button>)}
            </details>}
            {fabric && !port && <details className="incident-basis fabric-hint" key={activeEvent.id}>
              <summary>同时段的{activeEvent.kind === 'sxid' ? ' GPU 链路异常' : ' NVSwitch 致命错误'}</summary>
              <div>仅时间接近。请核对 Fabric Manager 的端口映射。</div>
              {fabric.map(e => <button key={e.id} className="link-btn" onClick={() => jumpToEvent(e)}>
                {eventDeviceLabel(e, gpus)} · {eventCodeLabel(e)}{e.kind === 'sxid' && ' · Link ' + e.structured.link} · 第 {e.line} 行
              </button>)}
            </details>}
            {related >= 0 && <button className="link-btn incident-related"
              onClick={() => showIncident(related, incidents[related].steps.indexOf(anchor))}>
              {incidents[related].kind ? '查看' + incidents[related].basis : '查看第 ' + (related + 1) + ' 次故障经过'} <Icon name="chevron" size={14} />
            </button>}
            <EventLines key={report.id + ':' + mode + ':' + current + ':' + view.incident} report={report} group={activeGroup}
              event={activeEvent} retryIndex={retryIndex} item={item} onItem={n => select(current, n)}
              onOpen={openEvidence} context={context} onContext={setContext} />
            {(showGuide || relatedTopic) && <section className="events-guide">
              <div className="events-links">
                {xidEntry && <button className="link-btn" onClick={() => onOpenXid(xidCode)}><Icon name="book" />查看 Xid {xidCode}</button>}
                {relatedTopic && <button className="link-btn" onClick={() => onOpenManual(relatedTopic.id)}>排查手册</button>}
              </div>
              {showGuide && <details key={activeEvent.id} onToggle={e => {
                if (e.currentTarget.open) e.currentTarget.scrollIntoView({ block: 'nearest' });
              }}>
                <summary>{xidEntry ? '说明与处理建议' : '事件详情'}</summary>
                <div className="muted">{[xidEntry?.title || activeEvent.title, xidEntry?.symbol,
                  activeEvent.time !== '—' && activeEvent.time].filter(Boolean).join(' · ')}</div>
                {(!incident || multiple) && policy && <div className="incident-basis">
                  {policy.basis} · NVIDIA XID Parsing Policy 第 {policy.priority} 条
                  {!incident && policy.steps.length > 1 && <div>{policy.steps.map(e =>
                    <button key={e.id} className="link-btn" disabled={e === activeEvent}
                      onClick={() => jumpToEvent(e)}>
                      Xid {e.code} · 第 {e.line} 行
                    </button>)}</div>}
                </div>}
                {xidCode && knowledge && !xidEntry && <p className="muted">本地目录未收录 Xid {xidCode}，请核对驱动版本并保留原文。</p>}
                {activeEvent.structured?.representations?.length > 1 && (
                  <details className="event-sources">
                    <summary>同一事件的原文（{activeEvent.structured.representations.length} 处）</summary>
                    {activeEvent.structured.representations.map((source, i) => (
                      <div key={i}>
                        {source.line > 0 && <button className="link-btn" onClick={() => onOpenLine(source.line)}>第 {source.line} 行</button>}
                        {source.jsonPointer && <p className="mono muted">{source.jsonPointer}</p>}
                        <pre className="code-box">{source.text}</pre>
                      </div>
                    ))}
                  </details>
                )}
                {xidEntry ? (
                  <>
                    <div className="section-block">
                      <div className="segmented" role="group" aria-label="目录语言">
                        <button className={lang === 'cn' ? 'is-active' : ''} aria-pressed={lang === 'cn'} onClick={() => setLang('cn')}>中文</button>
                        <button className={lang === 'en' ? 'is-active' : ''} aria-pressed={lang === 'en'} onClick={() => setLang('en')}>English</button>
                      </div>
                      <p className="prose">{xidEntry.description || '—'}</p>
                    </div>

                    {actions.length > 0 && (
                      <div className="section-block">
                        {actions.map((a, i) => (
                          <div key={i} style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                            <span className="muted">{a.stage}</span>
                            {a.label && <div style={{ fontWeight: 500 }}>{a.label}</div>}
                            {a.text && <p className="prose muted">{a.text}</p>}
                          </div>
                        ))}
                      </div>
                    )}

                  </>
                ) : activeEvent.kind === 'aer' ? (
                  <div className="section-block">
                    <div className="kv-list">
                      <div className="kv-row"><span>类型</span><span>PCIe AER{aerSeverity ? ` · ${aerSeverity}` : ''}</span></div>
                      {aerPort && <div className="kv-row"><span>上报端口</span><span className="mono">{aerPort}</span></div>}
                      {activeEvent.address && <div className="kv-row"><span>目标设备</span><span className="mono">{activeEvent.address}</span></div>}
                    </div>
                    {activeEvent.address && (
                      <div>
                        <button className="link-btn" onClick={() => onOpenTopology(activeEvent.address)}>
                          在拓扑中定位
                        </button>
                      </div>
                    )}
                  </div>
                ) : (activeEvent.description || activeEvent.actions?.length > 0) ? (
                  <div className="section-block">
                    {activeEvent.description && <p className="prose">{activeEvent.description}</p>}
                  </div>
                ) : null}
              </details>}
            </section>}
          </>}
        </div>
        {gpu && <EventDevice gpu={gpu} event={activeEvent} peers={training} checks={report.diagnostics?.checks} onOpenDevice={onOpenDevice} onOpenLine={onOpenLine} onOpenTopology={onOpenTopology} onNotify={onNotify} />}
      </div>
    </div>
  );
}
