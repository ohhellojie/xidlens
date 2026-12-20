import React, { useState } from 'react';
import { ModalFrame } from './Modals';

// Each path links an observable symptom to a check the reader can perform.
export const MANUAL_FIGURES = {
  'triage-fig1': [
    ['13', '应用异常退出', 'CUDA 错误排查', 'Application failure', 'CUDA diagnostics'],
    ['pci', 'GPU 失联', 'PCIe 链路检查', 'GPU unavailable', 'PCIe diagnostics'],
    ['network', '多卡通信超时', 'NCCL 通信检查', 'Communication timeout', 'NCCL diagnostics'],
  ],
  'triage-fig2': [
    ['48', 'Xid 48 / 63 / 64', 'ECC 错误与显存修复', 'Xid 48 / 63 / 64', 'ECC and memory repair'],
    ['fabric', 'Xid 74 / 144–150', 'NVLink 与 NVSwitch', 'Xid 74 / 144–150', 'NVLink and NVSwitch'],
    ['gsp', 'Xid 119 / 120', 'GSP 超时与执行异常', 'Xid 119 / 120', 'GSP timeouts and exceptions'],
  ],
  'triage-fig3': [
    ['reset', '维护前', '确认 GPU 恢复操作', 'Before maintenance', 'GPU recovery actions'],
    ['diag', '维护后', '运行诊断测试', 'After maintenance', 'Diagnostic tests'],
    ['health', '恢复调度前', '检查设备与作业状态', 'Before resuming work', 'Device and job status'],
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
