import React from 'react';
import './memoryReadings.css';

export function ReadFailure({ checks, onOpenLine }) {
  const failure = checks.find(c => c.rule === 'smi-read' && c.status === 'error');
  if (!failure) return null;
  const line = failure.evidence?.find(e => e.line > 0)?.line;
  const reset = /GPU requires reset/i.test(failure.observation);
  return <div className="read-failure">
    <span>{reset ? '驱动报告 GPU 需复位' : failure.title}</span>
    {line && <button className="link-btn" onClick={() => onOpenLine(line)}>第 {line} 行</button>}
  </div>;
}

export default function MemoryReadings({ health, onSource, onOpenLine, className = '' }) {
  const { samples, volEcc, aggEcc, remapPending, remapFailure } = health;
  const pending = /^yes$/i.test(remapPending) ? '待生效' :
    /^no$/i.test(remapPending) ? '无待处理项' : remapPending;
  const rows = [
    ['易失未纠正 ECC', volEcc, samples.ecc, health.volPositive],
    ['累计未纠正 ECC', aggEcc, samples.aggEcc, health.aggPositive],
    ['行重映射', pending, samples.remapPending, health.pendingYes],
  ];
  if (health.failureYes || (remapFailure && !pending)) {
    rows.push(['重映射失败', /^yes$/i.test(remapFailure) ? '是' : /^no$/i.test(remapFailure) ? '否' : remapFailure,
      samples.remapFailure, health.failureYes]);
  }
  const visible = rows.filter(([, value]) => value !== '' && value != null);
  if (!visible.length) return null;
  const line = visible.flatMap(([, , fields]) => fields).find(field => field.evidence?.line)?.evidence.line;
  return <div className={'memory-readings ' + className}>
    {!onSource && <div className="memory-head">
      <h3>显存与 ECC</h3>
      {line && <button className="link-btn" onClick={() => onOpenLine(line)}>查看来源</button>}
    </div>}
    {visible.map(([label, value, fields, warning]) => {
      const content = <><span>{label}</span><strong className={warning ? 'fault-text' : ''}>{value}</strong></>;
      return onSource ? <button className="fact" key={label} disabled={!fields.length}
        title={fields.length ? '查看采集来源' : undefined} onClick={() => onSource(label, fields)}>{content}</button>
        : <div className="memory-row" key={label}>{content}</div>;
    })}
  </div>;
}
