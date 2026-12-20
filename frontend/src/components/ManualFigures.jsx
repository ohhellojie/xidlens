import React, { useState } from 'react';
import { ModalFrame } from './Modals';

// Each path links an observable symptom to a check the reader can perform.
export const MANUAL_FIGURES = {
  'triage-fig1': [
    ['13', '单个任务退出', '核对最早失败的调用', 'One task exited', 'Find the first failing call'],
    ['pci', '设备从清单消失', '回看 PCIe 上游', 'Device disappeared', 'Trace the PCIe path'],
    ['network', '多卡通信卡住', '找最先退出的进程', 'Communication stalled', 'Find the earliest exit'],
  ],
  'triage-fig2': [
    ['48', 'ECC · 48 / 63 / 64', '区分影响与修复', 'ECC · 48 / 63 / 64', 'Check impact and repair'],
    ['fabric', 'NVLink · 74 / 144–150', '沿端口核实对端', 'NVLink · 74 / 144–150', 'Trace the peer endpoint'],
    ['gsp', 'GSP · 119 / 120', '区分超时与执行异常', 'GSP · 119 / 120', 'Separate timeout and trap'],
  ],
  'triage-fig3': [
    ['reset', '有恢复要求', '确认影响范围', 'Recovery requested', 'Scope maintenance'],
    ['diag', '维护已完成', '安排对照测试', 'Maintenance finished', 'Design a retest'],
    ['health', '业务已恢复', '与基准持续对比', 'Work resumed', 'Compare to baseline'],
  ],
};

export const FALLBACK_TOPIC_FIGURES = {
  triage: Object.keys(MANUAL_FIGURES).map((id, step) => ({ id, step })),
};

export default function ManualFigure({ figure, lang = 'cn', onTopic }) {
  const [open, setOpen] = useState(false);
  const routes = MANUAL_FIGURES[figure.id];
  if (!routes) return null;
  const en = lang === 'en';
  const caption = figure.caption || figure.id;
  const diagram = (
    <div className="manual-route-grid">
      {routes.map(([id, symptom, check, symptomEn, checkEn]) => (
        <button type="button" className="manual-route" key={id}
          onClick={() => { setOpen(false); onTopic(id); }}>
          <strong>{en ? symptomEn : symptom}</strong>
          <span>{en ? checkEn : check}<span aria-hidden="true"> →</span></span>
        </button>
      ))}
    </div>
  );
  return (
    <>
      <figure className="manual-figure" id={`manual-fig-${figure.id}`}>
        <div className="manual-figure-head">
          <figcaption>{caption}</figcaption>
          <button type="button" className="link-btn" onClick={() => setOpen(true)}
            aria-label={(en ? 'Zoom diagram: ' : '放大查看流程图：') + caption}>
            {en ? 'Zoom' : '放大查看'}
          </button>
        </div>
        <div className="manual-figure-canvas">{diagram}</div>
      </figure>
      {open && (
        <ModalFrame title={caption} wide className="diagram-modal" onClose={() => setOpen(false)}>
          {diagram}
        </ModalFrame>
      )}
    </>
  );
}
