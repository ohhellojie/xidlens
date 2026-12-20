import React from 'react';
import { identityConflicts } from '../lib/analysis';
import { copyToClipboard } from '../lib/api';
import { Icon } from '../lib/icons';
import './identity.css';

export function CopyValue({ label, value, conflict, onNotify }) {
  if (conflict || value === '冲突') return <span className="fault-text">记录不一致</span>;
  if (!value) return null;
  async function copy() {
    const ok = await copyToClipboard(value);
    onNotify(ok ? '已复制 ' + label : '复制失败，请选中编号后手动复制');
  }
  return <span className="identity-value">
    <code>{value}</code>
    <button type="button" aria-label={'复制 ' + label} title={'复制 ' + label} onClick={copy}>
      <Icon name="copy" size={16} />
    </button>
  </span>;
}

export function DeviceIdentity({ gpu, onNotify, showConflicts = true }) {
  const conflicts = identityConflicts(gpu);
  const fields = [['serial', 'GPU SN', gpu.sn], ['uuid', 'UUID', gpu.uuid]]
    .filter(([key, , value]) => conflicts.some(item => item.key === key) ? showConflicts : Boolean(value));
  if (!fields.length) return null;
  return <div className="device-identity">
    {fields.map(([key, label, value]) =>
      <div key={key}><span>{label}</span>
        <CopyValue label={label} value={value} conflict={conflicts.some(item => item.key === key)} onNotify={onNotify} />
      </div>)}
  </div>;
}
