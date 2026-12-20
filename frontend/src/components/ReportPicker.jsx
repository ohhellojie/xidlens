import React, { useMemo } from 'react';
import { Icon } from '../lib/icons';
import { collectionTime } from '../lib/collectionTime';
import ChoiceMenu from './ChoiceMenu';

export default function ReportPicker({ cases, value, onSelect, onManage, disabled, label = '切换报告' }) {
  const options = useMemo(() => cases.slice().reverse().map(c => ({
    value: c.id,
    label: c.source,
    title: [c.source, c.collected].filter(Boolean).join('\n'),
    counts: c.gpus + ' 张 GPU · ' + c.events + ' 条原始记录',
    detail: [c.server?.sn && 'SN ' + c.server.sn, collectionTime(c.collected),
      c.complete === false && '读取不完整'].filter(Boolean).join(' · '),
  })), [cases]);
  return <ChoiceMenu className="report-switch" label={label} value={value} options={options}
    onChange={onSelect} disabled={disabled} icon="folder" placeholder="选择报告"
    footer={onManage && (close =>
      <button role="menuitem" tabIndex={-1} onClick={() => { close(); onManage(); }}>
        <Icon name="layers" size={18} />报告管理<Icon name="chevron" size={15} />
      </button>)} />;
}
