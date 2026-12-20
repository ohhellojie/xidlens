import React, { useState } from 'react';

const address = value => value.replace(/^0000:/, '');

function OutageTimeline({ rows, onLine }) {
  const label = { down: '交换机端口断开', response: '仍有 FM 端口响应', drop: 'Xid 79 · 掉线' };
  const [expanded, setExpanded] = useState(false);
  const [selected, setSelected] = useState(null);
  return <section className="outage-time" aria-label="跨卡故障时间线">
    <b>故障时间线</b>
    {rows.slice(0, expanded ? rows.length : 8).map((row, i) =>
      <div className="outage-tick" key={i}>
        <button className="link-btn" onClick={() => onLine(row.line)} title={'查看第 ' + row.line + ' 行'}>
          {row.time.match(/\d\d:\d\d:\d\d(?:\.\d+)?/)?.[0] || row.time}</button>
        <span>{row.kind === 'link' ? 'Xid ' + row.value + ' · ' + row.count + ' 条链路' : label[row.kind]}</span>
        {row.devices.length > 2 ? <button className="link-btn" aria-expanded={selected === i}
          onClick={() => setSelected(selected === i ? null : i)}>{row.devices.length} 张 GPU</button>
          : <span>{row.devices.map(address).join('、')}</span>}
        {selected === i && <small className="outage-members">{row.devices.map(address).join('、')}</small>}
      </div>)}
    {rows.length > 8 && <button className="link-btn" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
      {expanded ? '收起' : '展开全部 ' + rows.length + ' 项'}</button>}
    <small>时间按日志记录显示。同秒内不判先后，首报设备不一定是故障源。</small>
  </section>;
}

export default function LocationEvidence({ location, active, onLine, onTopology }) {
  const [all, setAll] = useState(false);
  const { title, note, pci, traces, down, matrix, historical, memory, paired, collection } = location;
  const hints = [...new Set(traces.map(t => t.hint).filter(Boolean))];
  const line = (n, label) => n > 0 && <button className="link-btn" onClick={() => onLine(n)}
    title={'查看第 ' + n + ' 行'}>{label} · {n}</button>;
  const routes = [...traces].sort((a, b) => Number(b.event === active) - Number(a.event === active)
    || Number(Boolean(b.sw || b.candidate)) - Number(Boolean(a.sw || a.candidate)));
  return <details className="where">
    <summary>{title}</summary>
    <p>{note}</p>
    {!!location.timeline?.length && <OutageTimeline rows={location.timeline} onLine={onLine}/>}
    {collection && <p>{collection.kind === 'safeMode'
      ? '采集时启用了安全模式，跳过了 nvidia-smi。'
      : '查询远端端口时无法访问 GPU。'} {line(collection.line, '采集记录')}</p>}
    {historical && <p>事件来自较早的启动记录。端口与路径按采集时的拓扑核对，请确认期间是否有换卡或布线调整。</p>}
    {memory && <div>{line(memory.line, 'ECC 上报')}</div>}
    {pci?.alarms.map(e => <div key={e.id}>{line(e.line, 'PCIe AER · ' + address(e.address))}</div>)}
    {pci?.status.length > 0 && <details>
      <summary>PCIe 状态记录 · {pci.status.length} 条</summary>
      <p>记录来自掉线设备或其上游端口。仅凭状态值无法判定错误级别和故障源。</p>
      {pci.status.map(({ event, drop, timing }) => <div key={event.id} className="where-trace">
        <div>{address(event.address)} · {timing}</div>
        <div>{line(event.line, 'AER')}{line(drop.line, 'Xid 79')}</div>
      </div>)}
    </details>}
    {pci?.range && line(pci.range.line, '桥下总线范围')}
    {pci?.paths.map(({ address: id, path, proof }) => <div className="where-path" key={id}>
      <button className="link-btn" onClick={() => onTopology(id)}>GPU {address(id)}</button>
      {path.slice(1).map((a, i) => <React.Fragment key={a}>
        <span aria-hidden="true">→</span>
        <button className={'where-hop' + (a === pci.shared ? ' common' : '')}
          title={'查看 PCIe 上游依据 · 第 ' + proof[i] + ' 行'} onClick={() => onLine(proof[i])}>{address(a)}</button>
      </React.Fragment>)}
    </div>)}
    {matrix.slice(0, 3).map(m => <div key={m.a + m.b}>{line(m.line, address(m.a) + ' ↔ ' + address(m.b) + ' · ' + m.cell + ' 聚合连接')}</div>)}
    {down.length > 0 && <details>
      <summary>掉线设备对应的交换机端口 · {down.length} 条</summary>
      {down.map(({ route, sw, fm, timing }) => <div key={sw.line} className="where-trace">
        <div>{address(route.local)} · Link {route.link} → {address(sw.address)} · Link {sw.structured.link} <small>{timing}</small></div>
        <div>{line(route.line, '映射')}{line(sw.line, 'SXid 20034')}{fm && line(fm.line, 'FM')}</div>
      </div>)}
    </details>}
    {traces.length > 0 && <>
      <div className="where-legend">报错端 → 远端　·　{traces.length} 条链路{paired > 0 && '，' + paired + ' 条有交换机佐证'}</div>
      {routes.slice(0, all ? routes.length : 4).map(t => <div key={t.event.id} className="where-trace">
        <div><b>{address(t.address)} · Link {t.link}</b>
          {t.route && <> → {address(t.route.remote)} · Link {t.route.remoteLink}</>}
          {t.candidate && <> → {address(t.candidate.fm.address)} · Link {t.candidate.fm.link}
            <small> {t.candidate.sw ? '拓扑推算' : '候选'}</small></>}
          {t.history && <> → NVSwitch …{t.history.switch.slice(-4)} · 端口 {t.history.port}
            <small title={t.history.switch}> {t.history.card.source === 'module' ? '模块 ' : 'SXM'}{t.history.card.slot} · 历史推算</small></>}
          {t.timing && <small> {t.timing}</small>}
        </div>
        <div>{line(t.event.line, 'Xid ' + t.event.code)}
          {t.route && line(t.route.line, '映射')}
          {t.history && <>{line(t.history.cacheLine, '邻居')}{line(t.history.proof.downLine, '断开')}</>}
          {t.sw && line(t.sw.line, 'SXid ' + t.sw.code)}
          {t.fm && line(t.fm.line, 'FM')}
          {t.candidate?.sw && line(t.candidate.sw.line, 'SXid ' + t.candidate.sw.code)}
          {t.candidate && line(t.candidate.fm.line, 'FM')}
        </div>
        {t.candidate && <div className="where-source">
          {t.candidate.sw ? <>
            {line(t.candidate.fm.wiring.topologyLine, '布线依据')}
            {t.candidate.fm.wiring.moduleLine && t.candidate.fm.wiring.moduleLine !== t.candidate.fm.wiring.gpuLine &&
              line(t.candidate.fm.wiring.gpuLine, '设备地址')}
            {line(t.candidate.fm.wiring.moduleLine || t.candidate.fm.wiring.gpuLine, 'GPU 模块 ' + t.candidate.fm.wiring.module)}
            {line(t.candidate.fm.wiring.switchLine, '交换机编号')}
          </> : <>
            {line(t.candidate.fm.delta.priorLine, '上一组端口')}
            {line(t.candidate.fm.delta.listLine, '端口列表')}
            {line(t.candidate.fm.delta.gpuLine, '对应设备')}
          </>}
        </div>}
      </div>)}
      {routes.length > 4 && <button className="link-btn" aria-expanded={all} onClick={() => setAll(v => !v)}>
        {all ? '收起端口' : '查看全部 ' + routes.length + ' 条链路'}
      </button>}
      {hints.length > 0 && <p>Xid 74 首个状态字提示　{hints.join('、')}</p>}
    </>}
  </details>;
}
