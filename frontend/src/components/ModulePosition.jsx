import React from 'react';
import './identity.css';

const labels = {
  smi: '模块编号', probe: 'FM 探测', uuid: '探测 UUID', identity: '设备 UUID',
  module: '模块与 GUID', fabric: '设备 GUID', board: '主板槽位', pci: 'PCI 地址',
};
const sources = {
  direct: '采集记录', verified: '交叉核对', history: '历史位置',
  inferred: '排除推算', board: '主板推算',
};

export function positionText(gpu) {
  const p = gpu?.modulePosition;
  if (!gpu || gpu.identityHistory) return gpu?.slot || '';
  if (!p && gpu.moduleHint) return '可能是模块 ' + gpu.moduleHint.slot;
  if (!p) return gpu.hostPosition?.label || gpu.slot || (gpu.hostPosition?.slot ? 'PCI 槽 ' + gpu.hostPosition.slot : '');
  if (p.kind === 'board') return gpu.slot || 'SXM ' + p.slot;
  const caution = ['history', 'inferred'].includes(p.kind);
  return '模块 ' + p.slot + (caution ? ' · ' + sources[p.kind] : '');
}

const hostFields = {
  label: '固件标记', slot: 'PCI 槽号', numa: 'NUMA', branch: 'CPU 分支',
  root: '根端口', outerUp: '外层上行口', outerDown: '外层下行口',
  upstream: '交换芯片上行口', downstream: 'GPU 下行口',
  topBridge: '第三级上游桥', upperBridge: '第二级上游桥', parentBridge: '直接上游桥',
  nic: '同分支网卡', nicLabel: '网卡标记', outerNic: '外层同支网卡', outerLabel: '外层网卡槽位',
};

function HostLocation({ gpu, onOpenLine }) {
  const h = gpu.hostPosition;
  const hint = gpu.moduleHint;
  const candidates = gpu.moduleCandidates;
  const reasons = {
    snapshot: ['单机排除', '本次采集识别到 8 张 GPU，另外 7 张已有不同的模块号。'],
    local: ['历史校准', '设备标识与 PCIe 路径匹配本机历史记录。'],
    template: ['机型模板', '两台同型号、同 BIOS 的机器在这条 PCIe 路径上记录了相同模块。'],
    constraint: ['约束推算', `已核对 ${hint?.anchors} 个位置。结合 PCIe 路径和参照机器识别到的模块，只有一种排法符合记录。`],
  };
  const reason = reasons[hint?.kind];
  if (gpu.identityHistory) return null;
  return <>
    {h && <details className="module-position host-location">
      <summary>主机位置<span>{[h.label || (h.slot && '槽 ' + h.slot), h.branch || h.downstream || h.parentBridge].filter(Boolean).join(' · ')}</span></summary>
      {Object.entries(hostFields).filter(([key]) => h[key]).map(([key, label]) =>
        <div key={key}><span>{label}</span>
          <button className="link-btn" title={'第 ' + h.refs[key] + ' 行'} onClick={() => onOpenLine(h.refs[key])}>
            {h[key]}
          </button>
          {h[key + 'Port'] && <button className="link-btn port-number"
            title={'查看端口原文 · 第 ' + h.refs[key + 'Port'] + ' 行'}
            onClick={() => onOpenLine(h.refs[key + 'Port'])}>端口 {h[key + 'Port']}</button>}
        </div>)}
    </details>}
    {!hint && !gpu.modulePosition && candidates?.length === 2 && <details className="module-position">
      <summary>模块 {candidates.join(' 或 ')}<span>待核对</span></summary>
      <p>两种排法都符合现有记录。请核对底板编号或补充当前设备的 Module Id。</p>
    </details>}
    {reason && !gpu.modulePosition && <details className="module-position">
      <summary>可能是模块 {hint.slot}<span>{reason[0]}</span></summary>
      <p>{reason[1]}更换硬件前请核对底板编号。</p>
      {hint.time && <p>参照时间　{[hint.time, hint.otherTime].filter(Boolean).join(' / ')}</p>}
    </details>}
  </>;
}

export default function ModulePosition({ gpu, onOpenLine }) {
  if (!gpu || gpu.identityHistory) return null;
  return <React.Fragment key={gpu.pci}>
    <HostLocation gpu={gpu} onOpenLine={onOpenLine} />
    <ModuleEvidence gpu={gpu} onOpenLine={onOpenLine} />
  </React.Fragment>;
}

function ModuleEvidence({ gpu, onOpenLine }) {
  const p = gpu?.modulePosition;
  if (!p || gpu.identityHistory || !sources[p.kind]) return null;
  const seen = new Set();
  const refs = Object.entries(p.refs).filter(([, line]) => !seen.has(line) && seen.add(line));
  return <details className="module-position" key={gpu.pci}>
    <summary>GPU 模块 {p.slot}<span>{sources[p.kind]}</span></summary>
    {p.kind === 'history' && <p>来自历史探测，请核对当前装机位置。</p>}
    {p.kind === 'inferred' && <p>八个模块中已有七个地址逐一对应，余下位置需现场确认。</p>}
    {p.kind === 'board' && <p>依据主板的 SXM 标记推算，缺少直接的设备对照。</p>}
    {p.nodeGuid && <code>Fabric GUID · {p.nodeGuid}</code>}
    <div>{refs.map(([key, line]) =>
      <button className="link-btn" key={key} onClick={() => onOpenLine(line)}>
        {labels[key]} · 第 {line} 行
      </button>)}</div>
  </details>;
}
