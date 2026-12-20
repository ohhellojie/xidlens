import React, { useState } from 'react';
import { CopyValue } from './Identity';
import { eventIdentity } from '../lib/deviceHistory';

function Evidence({ line, label, open }) {
  return <button className="link-btn" onClick={() => open(line)} title={'查看第 ' + line + ' 行'}>{label || '第 ' + line + ' 行'}</button>;
}

export function EventIdentity({ gpu, event, onOpenLine, onNotify }) {
  const entry = eventIdentity(gpu, event);
  if (!entry) return <p className="muted">该地址曾关联不同设备，本条事件的板卡身份待核实。</p>;
  return <div className="gpu-past">
    <div className="hw-line"><b>事件发生时</b><Evidence line={entry.line} open={onOpenLine}/></div>
    {entry.sn && <CopyValue label="GPU SN" value={entry.sn} onNotify={onNotify}/>}
    <CopyValue label="UUID" value={entry.uuid} onNotify={onNotify}/>
  </div>;
}

export default function IdentityTimeline({ gpu, onOpenLine, onNotify, title = '身份时间线' }) {
  const [showAll, setShowAll] = useState(false);
  const history = gpu.identityHistory;
  if (!history) return null;
  const { current, inventory, alarms } = history;
  const identities = new Set([...inventory, ...alarms].map(row => row.uuid));
  if (current) identities.add(current.uuid);
  const serials = new Map();
  for (const item of [...alarms, current]) {
    if (!item?.sn) continue;
    const prior = serials.get(item.uuid);
    serials.set(item.uuid, prior === undefined || prior === item.sn ? item.sn : null);
  }
  const rows = inventory.slice().reverse();
  const limit = showAll ? Infinity : 5;
  const compact = [];
  const seen = new Set();
  for (const item of alarms) {
    const key = [item.section, item.boot, item.uuid, item.sn].join('|');
    if (!seen.has(key)) compact.push(item);
    seen.add(key);
  }
  return <details className="gpu-history">
    <summary>{title} <small>{identities.size} 个 UUID</small></summary>
    {current && <div className="hw-line">
      <b>采集时</b><Evidence line={current.procLine} label="驱动记录" open={onOpenLine}/>
      <Evidence line={current.smiLine} label="设备查询" open={onOpenLine}/>
    </div>}
    {rows.length > 0 && <h3>初始化清单</h3>}
    {rows.slice(0, limit).map(item => <div className="history-entry" key={item.line}>
      <div className="hw-line"><b>{item.time.replace('T', ' ')}</b>
        <Evidence line={item.line} open={onOpenLine}/></div>
      {item.previous && <div>
        <Evidence line={item.previousLine} open={onOpenLine}
          label={(item.swap ? '两卡地址对调 · 原地址 ' : '原地址 ') + item.previous.slice(5)}/>
      </div>}
      {serials.get(item.uuid) && <div>SN　<code>{serials.get(item.uuid)}</code></div>}
      <CopyValue label="UUID" value={item.uuid} onNotify={onNotify}/>
      {item.lastTime && <div className="hw-line"><small>再次确认</small>
        <Evidence line={item.lastLine} label={item.lastTime.replace('T', ' ')} open={onOpenLine}/></div>}
    </div>)}
    {compact.length > 0 && <h3>各日志段的首次关联</h3>}
    {compact.slice(0, limit).map(item => <div className="history-entry" key={item.line}>
      <div className="hw-line"><b>{item.time || item.section}</b>
        <Evidence line={item.eventLine} label={'Xid ' + item.code} open={onOpenLine}/></div>
      <small>{item.section}</small>
      {item.sn && <div><Evidence line={item.serialLine} label={'SN　' + item.sn} open={onOpenLine}/></div>}
      <CopyValue label="UUID" value={item.uuid} onNotify={onNotify}/>
      <Evidence line={item.line} open={onOpenLine}/>
    </div>)}
    {Math.max(rows.length, compact.length) > 5 &&
      <button className="link-btn" onClick={() => setShowAll(!showAll)}>{showAll ? '收起记录' : '展开全部记录'}</button>}
    <p>地址变化可能来自调卡或系统迁移，请结合维修记录确认。</p>
  </details>;
}
