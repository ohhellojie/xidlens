import { recurringFaults } from '../lib/recurringFaults';
import { initializationRetries } from '../lib/initializationRetries';
import { inventoryDevice } from '../lib/deviceHistory';
import { xidNames } from '../lib/incidents';
import MemoryReadings, { ReadFailure } from '../components/MemoryReadings';
import { CopyValue, DeviceIdentity } from '../components/Identity';
import React, { useMemo, useState } from 'react';
import { collectionTime } from '../lib/collectionTime';
import { sampleFile } from '../lib/samples';
import { ModalFrame } from '../components/Modals';
import { eventCodeLabel, eventDeviceLabel, formatNumber, gpuHealthSummary, mirrorCounts } from '../lib/analysis';
import { summarize } from '../lib/overview';
import { Icon } from '../lib/icons';
import '../styles/overview.css';

export function Welcome({ onImport, onCatalog }) {
  const eightCards = () => onImport([sampleFile('eight')]);
  const example = () => onImport([sampleFile('three')]);
  return (
    <div className="welcome">
      <div className="start-body">
        <div className="start-copy">
          <div className="eyebrow"><Icon name="devices" /> NVIDIA GPU 日志分析</div>
          <h1>从一份日志开始排查</h1>
          <p>拖入日志或压缩包，查看事件涉及的 GPU、设备状态和原文证据。</p>
          <button className="btn primary" onClick={() => onImport()}><Icon name="upload" />导入日志</button>
          <button className="btn" onClick={eightCards}>导入八卡示例</button>
          <p className="start-note">日志在本机解析，报告和日志副本保存在本地。</p>
        </div>
        <button className="start-sample" onClick={example} aria-label="导入三卡示例">
          <span className="sample-head"><Icon name="file" /> 三卡示例 <span className="mono">47 行</span></span>
          <strong>核对型号冲突与 Xid 79</strong>
          {['41', '81', 'c1'].map((bus, i) => <span key={bus} className={'sample-row mono' + (i === 2 ? ' flagged' : '')}>
            <Icon name="devices" />GPU {i}<span>0000:{bus}:00.0</span>{i === 2 && <b>3 条</b>}
          </span>)}
          <span className="sample-go">导入三卡示例 <Icon name="chevron" /></span>
        </button>
        <div className="start-formats">
          <span>nvidia-bug-report · dmesg · journalctl · nvidia-smi · lspci · DCGM JSON</span>
          <button className="link-btn" onClick={onCatalog}>查 Xid 目录 <kbd>Ctrl K</kbd></button>
        </div>
      </div>
    </div>
  );
}

export function Checks({ report, onDevice, onLine }) {
  const summary = useMemo(() => summarize(report), [report]);
  const tabs = [['review', '待核对'], ['passed', '未见异常'], ['missing', '采集范围']].filter(([key]) => summary[key].length);
  const [tab, setTab] = useState(() => tabs[0]?.[0] || 'review');
  const [limit, setLimit] = useState(12);
  const items = summary[tab];
  return <section className="overview-panel check-panel">
    <div className="check-tabs" role="group" aria-label="检查状态">
      {tabs.map(([key, label]) => <button key={key} aria-pressed={tab === key}
        onClick={() => { setTab(key); setLimit(12); }}>{label} <span>{summary[key].length}</span></button>)}
    </div>
    {!items.length && <p className="panel-note">这份报告没有可用的检查结果。</p>}
    {items.slice(0, limit).map((c, i) => {
      const lines = [...new Set((c.evidence || []).map(e => e.line).filter(n => n > 0))];
      const observation = typeof c.observation === 'string' ? c.observation : '';
      const ecc = /^ECC Errors\/(Volatile|Aggregate)\/(?:DRAM Uncorrectable|Double Bit\/Device Memory): (\d+)$/.exec(observation);
      const pending = observation === 'Remapped Rows/Pending: Yes';
      const title = ecc ? (ecc[1] === 'Volatile' ? '易失' : '累计') + '未纠正 DRAM ECC' : c.title;
      const detail = ecc ? `${ecc[2]} 次 · ${ecc[1]}` : pending ? '有行重映射等待生效' : observation;
      return <div className="check-item" key={tab + i}>
        <div className="check-heading">
          <span className={'check-mark mark-' + tab} />
          <strong>{title}</strong>
          {c.gpu ? <button className="link-btn" onClick={() => onDevice(c.gpu.id)}>{c.gpu.label}<Icon name="chevron" size={13} /></button> : <span className="mono">{c.address}</span>}
        </div>
        {detail && <p title={observation}>{detail}</p>}
        <div className="check-links">
          {lines.slice(0, 4).map(n => <button className="link-btn" key={n} onClick={() => onLine(n)}>第 {n} 行</button>)}
          {lines.length > 4 && <span>共 {lines.length} 处</span>}
        </div>
        {typeof c.basis === 'string' && c.basis && <details open={tab === 'missing'}><summary>{tab === 'missing' && c.rule !== 'dcgm' ? '如何补充' : '判定依据'}</summary>{c.basis}</details>}
      </div>;
    })}
    {items.length > limit && <button className="btn more-checks" onClick={() => setLimit(n => n + 24)}>继续查看，剩余 {items.length - limit} 项</button>}
  </section>;
}

function deviceModel(gpu) {
  if (gpu.model === '冲突') return '型号待核实';
  return gpu.model?.replace(/^NVIDIA\s+/i, '') || '—';
}

function eventName(event) {
  if (event.kind === 'xid' && Object.hasOwn(xidNames, event.code)) return xidNames[event.code];
  return event.title || event.description || '未收录';
}

function stepDevice(event) {
  if (!['ArrowUp', 'ArrowDown'].includes(event.key)) return;
  event.preventDefault();
  const row = event.key === 'ArrowUp' ? event.currentTarget.previousElementSibling : event.currentTarget.nextElementSibling;
  if (row?.matches('button.ivrow')) {
    row.focus();
    row.click();
  }
}

function DeviceInspector({ gpu, summary, onGroup, onDevice, onLine, onTopology, onNotify }) {
  const [evidence, setEvidence] = useState(null);
  if (!gpu) return null;
  const snapshot = inventoryDevice(gpu);
  const health = gpuHealthSummary(snapshot, summary.review.filter(c => c.gpu === gpu));
  const groups = summary.groups.filter(({ first }) => first.deviceNamespace !== 'nvswitch' && first.gpu === gpu.id);
  const count = summary.counts.get(gpu.id) || 0;
  const pciLine = gpu.pciEvidence?.line || gpu.fields?.pci?.[0]?.evidence?.line || gpu.fields?.index?.[0]?.evidence?.line;
  const fallback = pciLine || gpu.fields?.model?.[0]?.evidence?.line || gpu.fields?.uuid?.[0]?.evidence?.line;
  function showSource(title, samples) {
    const rows = samples.map(s => s.evidence).filter(e => e?.line > 0);
    if (rows.length === 1) onLine(rows[0].line);
    else if (rows.length) setEvidence({ title, rows });
    else onDevice(gpu.id);
  }
  function showEvents() {
    const items = groups.flatMap(group => group.items).flatMap(e => [e, ...(e.mirrors || [])]).filter(e => e.line > 0).sort((a, b) => a.line - b.line);
    if (items.length) setEvidence({ title: '事件原文', rows: items });
    else if (fallback) onLine(fallback);
    else onDevice(gpu.id);
  }
  return <aside className="focus-device" aria-label="选中设备">
    <h2>{gpu.label}</h2>
    {gpu.model && <p className="inspector-model">{deviceModel(gpu)}</p>}
    {health.conflicts.map(({ key, label, rows }) =>
      <button key={key} className="mismatch" onClick={() => showSource(label + '来源', rows)}>
        {label}记录不一致　核对来源 <Icon name="chevron" />
      </button>)}
    <button className="fact" disabled={!pciLine} onClick={() => onLine(pciLine)}><span>PCI 地址</span><code>{gpu.pci || '—'}</code></button>
    {gpu.identityHistory && <button className="link-btn" onClick={() => onDevice(gpu.id)}>
      {gpu.identityHistory.current ? '采集时的设备 · 查看身份时间线' : '查看身份时间线'}
    </button>}
    <DeviceIdentity gpu={snapshot} onNotify={onNotify} />
    <ReadFailure checks={health.gpuChecks} onOpenLine={onLine} />
    <MemoryReadings health={health} onSource={showSource} />
    <div className="source-link">
      {count > 0 ? <button className="event-total" title="查看这张卡的全部事件" onClick={() => onGroup('', gpu.id)}>
        关联事件 <span>{formatNumber(count)} 条</span><Icon name="chevron" size={15} />
      </button> : <span className="muted">无关联事件</span>}
      {(count > 0 || fallback) && <button className="link-btn" onClick={showEvents}><Icon name="file" />查看原文</button>}
    </div>
    {groups.length > 0 && <div className="bycard">
      {groups.slice(0, 8).map(({ key, first, count }) =>
        <button key={key} title={first.title} onClick={() => onGroup(key, gpu.id)}>
          <span>{eventCodeLabel(first)}</span>
          {eventName(first) !== eventCodeLabel(first) && <span className="trunc">{eventName(first)}</span>}<b>{formatNumber(count)}</b><Icon name="chevron" />
        </button>)}
      {groups.length > 8 && <p className="muted">仅显示前 8 组，共 {groups.length} 组</p>}
    </div>}
    <div className="inspect-links">
      <button className="link-btn" onClick={() => onDevice(gpu.id)}><Icon name="devices" />设备详情</button>
      <button className="link-btn" onClick={() => onTopology(gpu.pci)}><Icon name="topology" />连接拓扑</button>
    </div>
    {evidence && <ModalFrame title={gpu.label + ' · ' + evidence.title} wide onClose={() => setEvidence(null)}>
      <p className="muted">以下为原文摘录，选择行号查看上下文。</p>
      {evidence.rows.slice(0, 100).map((e, i) => <div className="excerpt" key={i}>
        <button className="link-btn" onClick={() => { setEvidence(null); onLine(e.line); }}>第 {e.line} 行</button>
        <code>{e.raw || e.text}</code>
      </div>)}
      {evidence.rows.length > 100 && <button className="link-btn" onClick={() => onGroup('', gpu.id)}>仅列出前 100 条，查看全部事件</button>}
    </ModalFrame>}
  </aside>;
}

function Recurrences({ report, incidents, onLine, onGroup }) {
  const groups = recurringFaults(report, incidents);
  return groups.map(({ code, changed, scope, switches, items }) =>
    <details className="repeat-fault" key={items[0].index}>
      <summary>同一组 GPU {code === '79' ? '共同掉线' : '报告 NVLink 异常'} {items.length} 次
        {changed && <span>首报设备有变化</span>}</summary>
      {items.map(item => <div className="hw-line" key={item.index}>
        <button className="link-btn" title={'查看第 ' + item.line + ' 行'} onClick={() => onLine(item.line)}>
          {item.time.replace('T',' ')}</button>
        <code>{item.order}</code>
        <button className="link-btn" onClick={() => onGroup('', 'all', item.index)}>查看过程</button>
      </div>)}
      {scope && <p>{scope}。</p>}
      {!!switches.length && <p title={switches.join('、')}>连接表或历史缓存中，这组 GPU 共同连接到 {switches.length} 台 NVSwitch。故障时的布线需另行核实。</p>}
      <p>按 UUID 核对设备，按日志时间排列。首报顺序和共同连接都不能单独确定故障源。</p>
    </details>);
}

function IncidentList({ incidents, onGroup, extraXids, other, otherGroups, onTypes }) {
  const [limit, setLimit] = useState(5);
  return <>
    <div className="incident-list">
      {incidents.slice(0, limit).map(({ gpu, peers, steps, descriptions, time, elapsed, basis, kind, summary, extras, copies, location }, i) =>
        <button className="incident-row" key={i} onClick={() => onGroup('', 'all', i)}>
          <span className="incident-meta">
            <b>{kind ? basis : peers ? basis : gpu.label}</b><span>{time}</span>
            {kind && <span className={'node-level ' + kind}>{kind === 'concurrent' ? '仅时间接近' : kind === 'impact' ? '影响范围' : '跨卡线索'}</span>}
            {copies?.length > 0 && <span>疑似重复来源</span>}
          </span>
          {kind ? <span className="incident-flow node-flow">
            <b>{summary.slice(0, 3).join(' · ')}{summary.length > 3 && ' 等'}</b>
            {location && <span>{location.title}</span>}
            {extras.filter(item => !(location?.paired || location?.inferred) || !['NVSwitch 致命错误', 'Fabric Manager 记录吻合'].includes(item))
              .map(item => <span key={item}>{item}</span>)}
          </span> : peers ? <span className="incident-flow peer-flow">
            {peers.anchors.slice(0, 4).map((e, n) => <span key={e.gpu}>
              <b>{peers.cards[n].label}</b> Xid {e.code}
              {e.code === '48' ? ' · ECC 错误' : ''}
            </span>)}
            {peers.cards.length > 4 && <span>等 {peers.cards.length} 张 GPU</span>}
            <span className="incident-gap">{elapsed}</span>
          </span> : steps.length > 2 ? <span className="incident-flow incident-chain">
            <b>Xid {steps.map(e => e.code).join(' → ')}</b>
            <span>{basis}{steps.at(-1).code === '154' && '，' + descriptions.at(-1)}</span>
            <span className="incident-gap">{elapsed}</span>
          </span> : <span className="incident-flow">
            <span><b>Xid {steps[0].code}</b> {descriptions[0]}</span>
            <span className="incident-gap">{elapsed} <span aria-hidden="true">→</span></span>
            <span><b>Xid {steps[1].code}</b> {descriptions[1]}</span>
          </span>}
          <Icon name="chevron" size={17} />
        </button>)}
    </div>
    <div className="incident-more">
      {limit < incidents.length && <button className="link-btn" onClick={() => setLimit(limit + 10)}>
        再看 {Math.min(10, incidents.length - limit)} {incidents.some(i => i.kind) ? '段' : '次'}</button>}
      {extraXids > 0 && <button className="link-btn" onClick={onTypes}>
        另有 {formatNumber(extraXids)} 条 Xid <Icon name="chevron" size={14} />
      </button>}
      {other > 0 && <button className="link-btn"
        onClick={otherGroups.length === 1 ? () => onGroup(otherGroups[0].key) : onTypes}>
        {otherGroups.length === 1 ? eventCodeLabel(otherGroups[0].first) + ' · ' + formatNumber(other) + ' 条'
          : formatNumber(other) + ' 条其他事件'}
        <Icon name="chevron" size={14} />
      </button>}
    </div>
  </>;
}

function FabricSummary({ groups, gpus, onLine }) {
  const [limit, setLimit] = useState(5);
  if (!groups?.length) return null;
  const addresses = new Set(groups.flatMap(g => [...g.ports.keys()]));
  const withXid = new Set(gpus.filter(g => g.errors && addresses.has(g.pci)).map(g => g.pci));
  const extra = addresses.size - withXid.size;
  return <details className="fabric-summary">
    <summary>Fabric Manager 记录了 {addresses.size} 张 GPU 的 NVLink 端口故障</summary>
    <p>{extra > 0 && `其中 ${extra} 张仅见于端口告警。`}点击 PCI 地址查看原文。带圆点的设备在同一秒有 Xid 74、45 或 79。</p>
    {groups.slice(0, limit).map(({ ports, time, matched }, i) =>
      <div className="fabric-batch" key={i}>
        <time>{time.replace('T', ' ')}</time>
        <div>{[...ports.values()].map(p => {
          const card = gpus.find(g => g.pci === p.address);
          return <button className="link-btn" data-match={matched.has(p.address) || undefined} key={p.address} onClick={() => onLine(p.line)}
            title={'第 ' + p.line + ' 行' + (matched.has(p.address) ? ' · 同秒有 Xid 74、45 或 79' : '')}>
            {card?.label && !card.label.includes(':') ? card.label + ' · ' : ''}{p.address}{p.lines.length > 1 && ' × ' + p.lines.length}
          </button>;
        })}</div>
      </div>)}
    {groups.length > limit && <button className="link-btn" onClick={() => setLimit(limit + 10)}>更多端口记录</button>}
  </details>;
}

function AttemptList({ attempts, onLine }) {
  const [limit, setLimit] = useState(10);
  return <>
    {attempts.slice(0, limit).map(({ xids, init }) => <div className="fabric-batch" key={init.line}>
      <code>{init.address}</code>
      <div>
        <button className="link-btn" onClick={() => onLine(xids[0].line)}>Xid 140 × {xids.length} · 第 {xids[0].line} 行起</button>
        <button className="link-btn" onClick={() => onLine(init.line)}>初始化失败 · 第 {init.line} 行</button>
      </div>
    </div>)}
    {limit < attempts.length && <button className="link-btn" onClick={() => setLimit(limit + 20)}>继续查看，剩余 {attempts.length - limit} 次</button>}
  </>;
}

function InitializationHistory({ retries, onLine }) {
  const { attempts, sections, xidCount } = retries;
  if (!attempts.length) return null;
  const unscoped = attempts.filter(a => !a.load);
  return <details className="fabric-summary">
    <summary>初始化失败记录{sections.length > 0 && ' · ' + formatNumber(sections.length) + ' 段驱动加载日志'}</summary>
    <p>{formatNumber(xidCount)} 条 Xid 140 对应 {formatNumber(attempts.length)} 次初始化失败。重复尝试可能源于同一故障。</p>
    {sections.map(({ load, attempts: batch }) => <details className="retry-section" key={load.line}>
      <summary>第 {load.line} 行加载驱动 · 初始化失败 {formatNumber(batch.length)} 次</summary>
      <button className="link-btn" onClick={() => onLine(load.line)}>查看驱动加载原文</button>
      <AttemptList attempts={batch} onLine={onLine} />
    </details>)}
    {unscoped.length > 0 && <AttemptList attempts={unscoped} onLine={onLine} />}
  </details>;
}

export default function Overview({ report, fabricGroups, incidents, gpuId, onSelect, onDevice, onGroup, onLine, onTopology, onNotify }) {
  const [byType, setByType] = useState(false);
  const summary = useMemo(() => summarize(report), [report]);
  const retries = useMemo(() => initializationRetries(report), [report]);
  const { groups, counts, total, other } = summary;
  const { gpus = [], warnings = [] } = report;
  const hasModels = gpus.some(g => g.model);
  const selected = gpus.find(g => g.id === gpuId) || gpus[0];
  const xidGroups = groups.filter(({ first }) => first.kind === 'xid');
  const xidCount = xidGroups.reduce((sum, group) => sum + group.count, 0);
  const focusXid = xidCount > 0 && other > 0 && groups.every(({ first }) =>
    first.kind === 'xid' ? counts.has(first.gpu) : first.kind === 'smi_error' && first.gpu == null);
  const initCount = groups.reduce((n, g) => g.first.kind === 'init' ? n + g.count : n, 0);
  const mixedInit = initCount > 0 && xidCount > 0 && total === initCount + xidCount;
  // Keep primary Xids visible even when retries and channel cleanup fill the list.
  const rank = ({ first }) => first.kind === 'init' ? 1 : ['45', '154'].includes(first.code) ? 2 : 0;
  const distribution = mixedInit ? [...groups].sort((a, b) => rank(a) - rank(b)) : focusXid ? [...xidGroups, ...groups.filter(({ first }) => first.kind !== 'xid')] : groups;
  const { total: merged, init: mergedInit, fallen } = useMemo(() => mirrorCounts(report.events), [report]);
  const xidLabel = merged ? ' Xid 事件' : ' Xid 记录';
  const type = xidCount === total ? xidLabel : '事件记录';
  const showIncidents = incidents.length > 0 && !byType;
  const incidentGpus = new Set(incidents.flatMap(row => row.steps.map(e => e.gpu))).size;
  const nodeCount = incidents.filter(i => i.peers || i.kind === 'fabric' || i.kind === 'outage').length;
  const concurrentCount = incidents.filter(i => i.kind === 'concurrent').length;
  const focusRetries = retries.xidCount && retries.xidCount === xidCount &&
    initCount === retries.attempts.length &&
    groups.every(g => ['xid', 'init', 'smi_error'].includes(g.first.kind));
  const title = showIncidents && incidents.some(i => i.kind)
    ? [nodeCount && (nodeCount + ' 段跨卡线索'), concurrentCount && (concurrentCount + ' 段同期报错'),
       incidents.length > nodeCount + concurrentCount && ((incidents.length - nodeCount - concurrentCount) + ' 段单卡异常')].filter(Boolean).join(' · ')
    : showIncidents
    ? `识别到 ${formatNumber(incidents.length)} 次疑似故障，涉及 ${incidentGpus} 张 GPU`
    : focusRetries
    ? `${formatNumber(retries.attempts.length)} 次初始化失败，关联 ${formatNumber(xidCount)} 条 Xid 140`
    : mixedInit
    ? `${formatNumber(xidCount)} 条 Xid，${formatNumber(initCount)} 次初始化失败`
    : fabricGroups?.length && xidCount
    ? `${formatNumber(xidCount)} 条${xidLabel}，来自 ${new Set(xidGroups.map(g => g.first.address).filter(Boolean)).size} 张 GPU`
    : focusXid
    ? `${formatNumber(xidCount)} 条${xidLabel}，涉及 ${counts.size} 张 GPU`
    : total ? `${formatNumber(total)} 条${type}${counts.size ? '，涉及 ' + counts.size + ' 张 GPU' : ''}`
    : fabricGroups?.length ? '发现 NVLink 端口故障' : summary.review.length ? `有 ${summary.review.length} 项检查需要核对` : '本次日志未识别到错误事件';
  const meta = [collectionTime(report.collected || report.server?.time), report.lines != null && formatNumber(report.lines) + ' 行日志', gpus.length > 0 && gpus.length !== counts.size && gpus.length + ' 张 GPU'];
  return <div className="overview-scroll"><div className="overview">
    <div className="intro">
      <h1>{title}</h1>
      <div>
        {report.server?.sn && <span className="server-serial">服务器 SN
          <CopyValue label="服务器 SN" value={report.server.sn} conflict={report.server.fields?.sn?.length > 1} onNotify={onNotify} />
        </span>}
        {meta.filter(Boolean).join('　·　')}
      </div>
    </div>
    {report.complete === false && <div role="alert" className="overview-alert">日志读取不完整，以下统计只覆盖已读取的部分。</div>}
    {warnings.length > 0 && <details className="parse-notes" open={report.complete === false}>
      <summary>解析提示（{warnings.length}）<span>{warnings[0]}</span></summary>
      {warnings.map((w, i) => <p key={i}>{w}</p>)}
    </details>}
    <div className={gpus.length ? "board" : "board no-inventory"}>
      <div className="board-main">
        <section>
          <div className="incident-heading">
            <h2>{showIncidents ? (incidents.some(i => i.kind) ? '异常过程' : '故障经过') : '事件分布'}
              {!showIncidents && merged > 0 && <small className="mirror-summary">{mergedInit || fallen
                ? '已合并重复记录 · ' + [merged > mergedInit + fallen && 'Xid ' + formatNumber(merged - mergedInit - fallen) + ' 条',
                  fallen > 0 && '总线掉线 ' + formatNumber(fallen) + ' 条',
                  mergedInit > 0 && '初始化失败 ' + formatNumber(mergedInit) + ' 条'].filter(Boolean).join('、')
                : '已合并 ' + formatNumber(merged) + ' 条跨来源重复记录'}</small>}
            </h2>
            {incidents.length > 0 && <div className="segmented" role="group" aria-label="概览视图">
              <button className={!byType ? 'is-active' : ''} aria-pressed={!byType} onClick={() => setByType(false)}>按过程</button>
              <button className={byType ? 'is-active' : ''} aria-pressed={byType} onClick={() => setByType(true)}>按类型</button>
            </div>}
          </div>
          {showIncidents && <Recurrences {...{ report, incidents, onLine, onGroup }}/>}
          {showIncidents ? <IncidentList incidents={incidents} onGroup={onGroup} onTypes={() => setByType(true)}
            extraXids={xidCount - incidents.reduce((n, row) => n + row.steps.length + (row.channelCount || 0) + (row.copyCount || 0), 0)} other={total - xidCount} otherGroups={groups.filter(g => g.first.kind !== 'xid')} /> : <>
          <div className="frequency">
            {distribution.slice(0, 8).map(({ key, first, count }) =>
              <button className={focusXid && first.kind === 'smi_error' ? 'freq secondary' : 'freq'} key={key} onClick={() => onGroup(key)} title={[...new Set([eventCodeLabel(first), first.title, eventDeviceLabel(first, gpus)])].filter(Boolean).join(' · ')}>
                <span className="frequency-name">
                  <b>{eventCodeLabel(first)}</b>
                  {eventName(first) !== eventCodeLabel(first) && <span>{eventName(first)}</span>}
                </span>
                <span className="track"><span style={{ width: (100 * count / groups[0].count) + '%' }} /></span>
                <span className="trunc">{eventDeviceLabel(first, gpus)}</span><b>{formatNumber(count)}</b>
              </button>)}
          </div>
          {!total && !fabricGroups?.length && <p className="panel-note">没有识别到错误事件。请结合检查结果和采集范围判断设备状态。</p>}
          {groups.length > 8 && <button className="link-btn" onClick={() => onGroup('')}>查看全部 {groups.length} 组事件</button>}
          </>}
        </section>
        <InitializationHistory retries={retries} onLine={onLine} />
        <FabricSummary groups={fabricGroups} gpus={gpus} onLine={onLine} />
        {gpus.length > 0 && <section className={hasModels ? "inventory" : "inventory no-models"}>
          <h2>设备清单</h2>
          <div className="listhead ivrow"><span>设备</span>{hasModels && <span>型号</span>}<span>PCI 地址</span><span>关联事件</span></div>
          {gpus.map(g => <button key={g.id} className="ivrow" aria-pressed={selected.id === g.id}
            onClick={() => onSelect(g.id)} onDoubleClick={() => onDevice(g.id)} onKeyDown={stepDevice}>
            <b className="trunc" title={g.label}>{g.label}</b>
            {hasModels && <span className={'trunc ' + (g.model === '冲突' ? 'fault-text' : '')} title={g.model}>{deviceModel(g)}</span>}
            <code>{g.pci || '—'}</code><b className={counts.has(g.id) ? 'has-records' : ''}>{formatNumber(counts.get(g.id) || 0)}</b>
          </button>)}
        </section>}
      </div>
      <DeviceInspector key={selected?.id} gpu={selected} {...{ summary, onGroup, onDevice, onLine, onTopology, onNotify }} />
    </div>
  </div></div>;
}
