import ModulePosition, { positionText } from '../components/ModulePosition';
import IdentityTimeline from '../components/IdentityTimeline';
import { inventoryDevice } from '../lib/deviceHistory';
import MemoryReadings, { ReadFailure } from '../components/MemoryReadings';
import { collectionTime } from '../lib/collectionTime';
import React, { useMemo, useState } from 'react';
import {
  buildTsv,
  formatLink,
  formatTemp,
  gpuHealthSummary,
  shortUuid,
} from '../lib/analysis';
import { DeviceIdentity, CopyValue } from '../components/Identity';
import { copyToClipboard } from '../lib/api';
import { Icon } from '../lib/icons';
import './devices.css';

const SOURCES = {
  nvidia_smi_snapshot: 'nvidia-smi -q',
  'nvidia-smi snapshot': 'nvidia-smi -q',
  proc_information: '/proc/driver/nvidia',
  report_header: '报告头',
  kernel_history: '内核日志',
  kernel_history_adjacent: '内核日志 · 相邻行',
  'dmidecode Type 9 · Bus Address exact match': 'dmidecode · Type 9',
};

function SourceLine({ evidence, onOpenLine }) {
  if (!evidence?.line || evidence.line < 1) return null;
  return (
    <button className="link-btn device-source" title={evidence.text} onClick={() => onOpenLine(evidence.line)}>
      第 {evidence.line} 行
    </button>
  );
}

function SampleRows({ rows, onOpenLine }) {
  return rows.map(({ value, origin, evidence }, index) => (
    <div className="device-sample" key={index}>
      <div>
        <div className="mono">{value}</div>
        <span className="muted">{Object.hasOwn(SOURCES, origin) ? SOURCES[origin] : origin || evidence?.section}</span>
      </div>
      <SourceLine evidence={evidence} onOpenLine={onOpenLine} />
    </div>
  ));
}

function IdentityReview({ conflicts, onOpenLine }) {
  return conflicts.map(({ key, label, rows }) => (
    <section className="device-conflict" key={key}>
      <strong>{label} 记录不一致</strong>
      {rows.length ? <SampleRows rows={rows} onOpenLine={onOpenLine} /> : <p>缺少来源，请重新解析日志。</p>}
    </section>
  ));
}

function deviceSources(gpu) {
  const { fields = {}, pciFields: pci = {}, metrics = {} } = gpu;
  return [
    ['GPU 编号', fields.index],
    ['PCI 地址', fields.pci],
    ['型号', fields.model],
    ['PCI 设备描述', pci.pci_model],
    ['GPU SN', fields.serial],
    ['UUID', fields.uuid],
    ['PCI 槽位', pci.slot],
    ['槽位名称', pci.slotDesignation],
    ['NUMA', pci.numa],
    ['当前链路', pci.link],
    ['链路上限', pci.link_max],
    ['温度', metrics.temp],
    ['功耗', metrics.power],
    ['平均功耗', metrics.power_average],
    ['已用显存', metrics.memory_used],
    ['总显存', metrics.memory_total],
  ].filter(([, rows]) => rows?.length);
}

function DeviceSources({ gpu, onOpenLine }) {
  const groups = deviceSources(gpu);
  return groups.map(([label, rows]) => (
    <section className="device-field" key={label}>
      <strong>{label}</strong>
      <SampleRows rows={rows} onOpenLine={onOpenLine} />
      {rows.map((row, i) => row.bus_evidence?.line > 0 && (
        <div className="device-sample muted" key={i}>
          槽位对应的 PCI 地址
          <SourceLine evidence={row.bus_evidence} onOpenLine={onOpenLine} />
        </div>
      ))}
    </section>
  ));
}

function HealthChecks({ gpu, health, onOpenLine }) {
  const [limit, setLimit] = useState(12);
  const { samples } = health;
  const yesNo = (v) => (/^yes$/i.test(v) ? '是' : /^no$/i.test(v) ? '否' : v);
  const fields = [
    ['PCIe 当前链路', gpu.link && formatLink(gpu.link), health.linkBad, gpu.pciFields?.link],
    ['PCIe 链路上限', gpu.linkMax && formatLink(gpu.linkMax), false, gpu.pciFields?.link_max],
    ['易失未纠正 DRAM ECC', health.volEcc, health.volPositive, samples.ecc],
    ['累计未纠正 DRAM ECC', health.aggEcc, health.aggPositive, samples.aggEcc],
    ['行重映射待生效', yesNo(health.remapPending), health.pendingYes, samples.remapPending],
    ['行重映射失败', yesNo(health.remapFailure), health.failureYes, samples.remapFailure],
  ].filter(([, value]) => value != null && value !== '');
  const rank = { error: 0, review: 1, ok: 2 };
  const checks = useMemo(() => health.gpuChecks.filter(c => c.status !== 'missing').sort((a, b) => rank[a.status] - rank[b.status]), [health]);
  return (
    <>
      <div className="device-readings">
        {fields.map(([name, value, bad, rows = []]) => (
          <div key={name}>
            <div className="device-sample">
              <div>
                <div>{name}</div>
                <div className={bad ? 'fault-text' : 'muted'}>{value}</div>
              </div>
              {rows.length === 1 && <SourceLine evidence={rows[0].evidence} onOpenLine={onOpenLine} />}
            </div>
            {rows.length > 1 && <SampleRows rows={rows} onOpenLine={onOpenLine} />}
          </div>
        ))}
      </div>
      {checks.length > 0 && (
        <div className="section-block">
          <div className="section-title">检查依据</div>
          {checks.slice(0, limit).map((c) => (
            <details key={c.id} className="device-check">
              <summary>
                <span className={`device-check-${c.status}`}>{typeof c.label === 'string' ? c.label : '检查'}</span>
                {c.title}
              </summary>
              {typeof c.observation === 'string' && <p>{c.observation}</p>}
              {typeof c.basis === 'string' && <p className="muted">{c.basis}</p>}
              {c.evidence?.map((ev, i) => <SourceLine key={i} evidence={ev} onOpenLine={onOpenLine} />)}
            </details>
          ))}
          {checks.length > limit && (
            <button className="btn" onClick={() => setLimit(limit + 24)}>继续查看，剩余 {checks.length - limit} 项</button>
          )}
        </div>
      )}
    </>
  );
}

function DeviceDetail({ gpu, health, count, events, onOpenLine, onJumpGpuErrors, onOpenTopology, onNotify }) {
  const addressRef = gpu.fields?.index?.[0]?.evidence || gpu.pciEvidence || gpu.fields?.pci?.[0]?.evidence ||
    gpu.fields?.uuid?.[0]?.evidence || gpu.fields?.model?.[0]?.evidence;
  const [extra, setExtra] = useState('');
  const toggle = (id) => setExtra(old => old === id ? '' : id);
  const data = [
    ['温度', formatTemp(gpu.temp)], ['功耗', gpu.power],
    ['显存占用', gpu.memory], ['当前链路', formatLink(gpu.link)], ['链路上限', formatLink(gpu.linkMax)],
  ].filter(([, value]) => value != null && value !== '' && value !== '—');
  const hasChecks = health.gpuChecks.some(c => c.status !== 'missing') || gpu.link || gpu.linkMax || health.volEcc ||
    health.aggEcc || health.remapFailure || health.remapPending;
  const tabs = [
    ['data', '采集值', data.length || events.length],
    ['checks', '状态检查', hasChecks],
    ['refs', '字段来源', deviceSources(gpu).length],
  ].filter(([, , available]) => available);
  return <>
    <section className="hw-unit">
      <div className="hw-line"><h2>{gpu.label}</h2>
        {addressRef?.line > 0 && <SourceLine evidence={addressRef} onOpenLine={onOpenLine} />}
      </div>
      <IdentityReview conflicts={health.conflicts} onOpenLine={onOpenLine} />
      {gpu.model && gpu.model !== '冲突' && <div className="hw-line">型号<b>{gpu.model || '—'}</b></div>}
      <div className="hw-line">PCI 地址
        <CopyValue value={gpu.pci} label="PCI 地址" onNotify={onNotify} />
      </div>
      {health.past.size > 0 && <details className="gpu-past">
        <summary>历史 PCI 地址 · {health.past.size}</summary>
        {[...health.past].map(([address, source]) => <div key={address} className="hw-line">
          <code>{address}</code>
          <button className="link-btn" onClick={() => onOpenLine(source)}>UUID 依据 · 第 {source} 行</button>
        </div>)}
      </details>}
      {!gpu.hostPosition && (gpu.slot || String(gpu.numa ?? '')) && <div className="hw-line">PCI 槽位 / NUMA
        <span>{[gpu.slot, String(gpu.numa ?? '') && 'NUMA ' + gpu.numa].filter(Boolean).join(' · ')}</span>
      </div>}
      <ModulePosition gpu={gpu} onOpenLine={onOpenLine} />
      {gpu.identityHistory?.current && <p>采集时的设备</p>}
      <DeviceIdentity gpu={gpu} onNotify={onNotify} showConflicts={false} />
      <IdentityTimeline gpu={gpu} onOpenLine={onOpenLine} onNotify={onNotify} />
      {extra !== 'checks' && <ReadFailure checks={health.gpuChecks} onOpenLine={onOpenLine} />}
    </section>
    <MemoryReadings className="hw-unit" health={health} onOpenLine={onOpenLine} />
    <section className="hw-unit hw-actions">
      {onOpenTopology && <button className="btn" onClick={() => onOpenTopology(gpu.pci)}>
        <Icon name="topology"/>连接拓扑
      </button>}
      <button className="btn" disabled={!count} onClick={() => onJumpGpuErrors(gpu.id)}>
        <Icon name="errors"/>关联事件 {count}
      </button>
    </section>
    {tabs.length > 0 && <div className="hw-actions device-expand">
      {tabs.map(([id, title]) =>
        <button key={id} className="link-btn" aria-expanded={extra === id} onClick={() => toggle(id)}>
          {title}{id === 'checks' && health.gpuChecks.some(c => ['review','error'].includes(c.status)) && <i className="fault-dot"/>}
        </button>)}
    </div>}
    {extra === 'data' && <section className="hw-unit">
      {data
        .map(([name, value]) => <div key={name} className="hw-line">{name}<code>{value}</code></div>)}
      {events.map(e => <div className="hw-line" key={e.id}>
        {e.kind === 'xid' ? 'Xid ' + e.code : e.title}
        <SourceLine evidence={{line:e.line,text:e.raw}} onOpenLine={onOpenLine}/>
      </div>)}
    </section>}
    {extra === 'refs' && <DeviceSources gpu={gpu} onOpenLine={onOpenLine}/>}
    {extra === 'checks' && <HealthChecks gpu={gpu} health={health} onOpenLine={onOpenLine}/>}
  </>;
}

export default function DevicesView({
  report, selectedGpuId, onSelectGpu, onOpenLine, onJumpGpuErrors, onOpenTopology, onNotify,
}) {
  const [filter, setFilter] = useState('all');
  const [search, setSearch] = useState('');
  const gpus = useMemo(() => (report?.gpus || []).map(inventoryDevice), [report]);
  const checks = report?.diagnostics?.checks || [];
  const events = report?.events || [];
  const summaries = useMemo(() => {
    const byAddress = new Map();
    const map = new Map();
    for (const c of checks) {
      if (!byAddress.has(c.address)) byAddress.set(c.address, []);
      byAddress.get(c.address).push(c);
    }
    for (const g of gpus) map.set(g.id, {
      ...gpuHealthSummary(g, byAddress.get(g.pci)), events: [], count: 0, past: new Map(),
    });
    for (const e of events) {
      const h = map.get(e.gpu);
      if (!h || e.deviceNamespace === 'nvswitch') continue;
      if (e.historicalIdentity && !h.past.has(e.address)) h.past.set(e.address, e.historicalIdentity.line);
      h.count += Number(e.occurrenceCount) > 0 ? Number(e.occurrenceCount) : 1;
      if (h.events.length < 6) h.events.push(e);
    }
    return map;
  }, [gpus, checks, events]);
  if (!report) return <div className="empty-state">导入日志后查看设备清单</div>;

  const showMemory = Array.from(summaries.values()).some(h => h.volEcc || h.aggEcc || h.pendingYes || h.failureYes);
  const showIds = gpus.some(g => g.sn || g.uuid);
  const showLink = gpus.some(g => g.link);
  const columns = ['1.2fr', '1.15fr', showIds && '1.65fr', showLink && '1fr', showMemory && '1fr', 'var(--count)']
    .filter(Boolean).join(' ');
  const hit = gpus.filter(g => summaries.get(g.id).count).length;
  const abnormal = gpus.filter(g => summaries.get(g.id).abnormal).length;
  const q = search.trim().toLowerCase();
  const visible = gpus.filter(g => {
    const h = summaries.get(g.id);
    if ((filter === 'hit' && !h.count) || (filter === 'abnormal' && !h.abnormal)) return false;
    if (!q) return true;
    return [g.label, g.model, g.pci, ...h.past.keys(), g.sn, g.uuid, g.slot, positionText(g), g.modulePosition?.nodeGuid,
      ...Object.values(g.hostPosition || {}).filter(value => typeof value === 'string'),
      ...(g.identityHistory?.inventory || []).map(r => r.uuid),
      ...(g.identityHistory?.alarms || []).flatMap(r => [r.uuid, r.sn]), ...h.conflicts.flatMap(c => c.rows.map(r => r.value))]
      .some(v => String(v ?? '').toLowerCase().includes(q));
  });
  const selected = visible.find(g => g.id === selectedGpuId) || visible[0];
  const health = selected && summaries.get(selected.id);
  const server = report.server || {};
  async function copyExcel() {
    onNotify(await copyToClipboard(buildTsv({ ...report, gpus })) ? '已复制完整 GPU 清单，可直接粘贴到 Excel' : '复制失败');
  }
  function navigate(e) {
    if (!['ArrowUp', 'ArrowDown'].includes(e.key)) return;
    e.preventDefault();
    const entry = e.currentTarget.parentElement;
    const sibling = e.key === 'ArrowUp' ? entry.previousElementSibling : entry.nextElementSibling;
    const next = sibling?.querySelector('button.device-row');
    if (next) { next.focus(); next.click(); }
  }
  return <div className="hw-page devices-view">
    <header className="hw-head">
      <div className="inventory-title"><h1>设备清单</h1><p>{gpus.length} 张 GPU{hit !== gpus.length && ' · ' + hit + ' 张有关联事件'}</p></div>
      <div className="segmented" role="group" aria-label="设备筛选">
        {[['all', '全部设备'], ['hit', '仅有事件'], ['abnormal', '待核对 (' + abnormal + ')']].map(([id, title]) =>
          <button key={id} className={filter === id ? 'is-active' : ''} aria-pressed={filter === id}
            onClick={() => setFilter(id)}>{title}</button>)}
      </div>
    </header>
    <div className="device-server" aria-label="服务器信息">
      {(server.sn || server.fields?.sn?.length > 1) && <div>
        <span className="device-caption">服务器 SN</span>
        <CopyValue label="服务器 SN" value={server.sn} onNotify={onNotify}
          conflict={server.sn === '冲突' || server.fields?.sn?.length > 1}/>
      </div>}
      {[['服务器型号', report.hostPlatform?.model || server.model], ['驱动版本',server.driver], ['采集时间',collectionTime(server.time || report.collected)]].filter(([,value]) => value).map(([label,value]) =>
        <div key={label}>
          <span className="device-caption">{label}</span>
          <span title={value || ''}>{value || '—'}</span>
        </div>)}
      {server.uuid && <div className="device-system-id">
        <span className="device-caption">服务器 UUID</span>
        <CopyValue label="服务器 UUID" value={server.uuid} conflict={server.fields?.uuid?.length > 1} onNotify={onNotify} />
      </div>}
    </div>
    <IdentityReview conflicts={['sn', 'uuid'].filter(key => server.fields?.[key]?.length > 1)
      .map(key => ({ key, label: '服务器 ' + key.toUpperCase(), rows: server.fields[key] }))} onOpenLine={onOpenLine} />
    {report.identityArchive && <details className="hw-unit address-archive">
      <summary>历史 PCI 地址 · {Object.keys(report.identityArchive).length}</summary>
      <p>这些地址仅出现在历史初始化记录中，不计入当前 GPU 数量。</p>
      {Object.entries(report.identityArchive).map(([address, history]) =>
        <div key={address}>
          <IdentityTimeline gpu={{pci: address, identityHistory: history}} title={address}
            onOpenLine={onOpenLine} onNotify={onNotify}/>
        </div>)}
    </details>}
    <div className="hw-split">
      <div className="device-inventory">
        <div className="hw-actions device-tools">
          <input className="input" type="search" aria-label="搜索 GPU" placeholder="搜索 SN、UUID、PCI 地址、槽位或型号"
            value={search} onChange={e => setSearch(e.target.value)}/>
          {visible.length !== gpus.length && <span className="muted" role="status">{visible.length} / {gpus.length}</span>}
          <button className="btn" disabled={!gpus.length} title="复制全部 GPU，包含已筛除的设备" onClick={copyExcel}>
            <Icon name="copy"/> {visible.length === gpus.length ? '复制到 Excel' : '复制全部到 Excel'}
          </button>
        </div>
        <div className="device-table" style={{ '--columns': columns }}>
          <div className="device-row device-labels">
            <span>GPU / 型号</span><span>PCI 地址 / 槽位</span>{showIds && <span>GPU SN / UUID</span>}
            {showLink && <span>PCIe 链路</span>}{showMemory && <span title="未纠正的 DRAM ECC 错误次数与行重映射状态">ECC / 重映射</span>}<span>记录</span>
          </div>
          {visible.map(g => {
            const h = summaries.get(g.id);
            return <div className="device-entry" key={g.id}>
              <button className="device-row" onClick={() => onSelectGpu(g.id)} onKeyDown={navigate} aria-pressed={selected === g}>
                <span>
                  <b className="trunc" title={g.label}>{g.label}</b>
                  <small className={'trunc ' + (g.model === '冲突' ? 'fault-text' : '')} title={g.model}>
                    {g.model === '冲突' ? '型号待核实' : g.model?.replace(/^NVIDIA /, '')}
                  </small>
                </span>
                <span><code>{g.pci || '—'}</code><small className="trunc" title={positionText(g)}>{positionText(g)}</small></span>
                {showIds && <span className="mono">
                  {g.sn && <span className="trunc" title={g.sn}>{g.sn}</span>}
                  {g.uuid && <small className="trunc" title={g.uuid}>{shortUuid(g.uuid)}</small>}
                </span>}
                {showLink && <code title={h.linkBad ? '与链路上限不同，查看状态检查' : undefined}>{g.link && formatLink(g.link)}</code>}
                {showMemory && <span>
                  {h.volEcc && <span className={h.volPositive ? 'fault-text' : ''}>易失 {h.volEcc}</span>}
                  {h.aggEcc && <small className={h.aggPositive ? 'fault-text' : ''}>累计 {h.aggEcc}</small>}
                  {h.pendingYes && <small className="fault-text" title="行重映射待生效">待重映射</small>}
                  {h.failureYes && <small className="fault-text">重映射失败</small>}
                </span>}
                {!h.count && <span className="mono muted">0</span>}
              </button>
              {h.count > 0 && <button className="device-hit mono" onClick={() => onJumpGpuErrors(g.id)}
                title={'查看 ' + g.label + ' 的关联事件'} aria-label={g.label + ' 关联事件 ' + h.count}>{h.count}</button>}
            </div>;
          })}
        </div>
        {!visible.length && <div className="empty-state">
          {!gpus.length ? '未识别到 GPU，可补充同一台服务器的 nvidia-smi -q 输出。'
            : q ? '没有匹配的 GPU，请核对编号或筛选范围。'
              : filter === 'hit' ? '没有关联到 GPU 的事件。' : '没有待核对的设备。'}
        </div>}
      </div>
      {selected && <aside aria-label="设备详情" key={selected.id}>
        <DeviceDetail gpu={selected} health={health} count={health.count} events={health.events} onOpenLine={onOpenLine}
          onJumpGpuErrors={onJumpGpuErrors} onOpenTopology={onOpenTopology} onNotify={onNotify}/>
      </aside>}
    </div>
  </div>;
}
