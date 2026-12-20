import { keepFocus } from './dialogFocus';
import ChoiceMenu from './ChoiceMenu';
import React, { useEffect, useRef, useState } from 'react';
import { collectionTime } from '../lib/collectionTime';
import { samples, sampleFile } from '../lib/samples';
import { Icon } from '../lib/icons';
import { comparisonSourceLine, formatBytes } from '../lib/analysis';
import { apiRequest, postJson, uploadWithProgress, waitForLog } from '../lib/api';

export function ModalFrame({ title, wide = false, className = '', onClose, closeLabel = '关闭', showClose = true, closeOnBackdrop = true, children }) {
  const dialog = useRef(null);
  useEffect(() => {
    const previous = document.activeElement;
    const box = dialog.current;
    (box.querySelector('input[type=search]') || box).focus();
    return () => previous?.focus?.({ preventScroll: true });
  }, []);

  useEffect(() => {
    const onKey = (event) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div className="modal-overlay" onClick={(event) => { if (closeOnBackdrop && event.target === event.currentTarget) onClose(); }}>
      <div className={`modal-box ${wide ? 'wide' : ''} ${className}`.trim()} ref={dialog} tabIndex={-1} onKeyDown={keepFocus} role="dialog" aria-modal="true" aria-label={title}>
        <div className="modal-head">
          <span>{title}</span>
          {showClose && <button className="icon-btn" aria-label={closeLabel} title={closeLabel} onClick={onClose}>
            <Icon name="close" />
          </button>}
        </div>
        <div className="modal-body">{children}</div>
      </div>
    </div>
  );
}

export function ImportModal({ initialFiles, onClose, onImported, onInterrupted, onNotify }) {
  const inputRef = useRef(null);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(Boolean(initialFiles?.length));
  const [opening, setOpening] = useState(false);
  const [fileLabel, setFileLabel] = useState('');
  const [statusText, setStatusText] = useState('');
  const [percent, setPercent] = useState(null);
  const [error, setError] = useState('');
  const activeJob = useRef(null);
  const progress = useRef(null);

  useEffect(() => {
    if (busy) progress.current?.focus();
  }, [busy]);

  useEffect(() => {
    if (initialFiles?.length) importFiles(initialFiles);
  }, [initialFiles]);

  async function importFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length || activeJob.current) return;
    const operation = new AbortController();
    const { signal } = operation;
    activeJob.current = operation;
    setBusy(true);
    setError('');
    let lastId = '';
    let jobId = '';
    try {
      for (let i = 0; i < files.length; i++) {
        const file = files[i];
        const name = files.length > 1 ? `${file.name}（${i + 1}/${files.length}）` : file.name;
        setFileLabel(name);
        setStatusText('正在读取文件');
        setPercent(0);
        ({ job: jobId } = await postJson('/api/import/start'));
        signal.throwIfAborted();
        await uploadWithProgress(
          `/api/import?${new URLSearchParams({ name: file.name, job: jobId })}`,
          file,
          (loaded, total) => setPercent(Math.floor(loaded / total * 100)),
          signal,
        );
        setPercent(null);
        setStatusText('正在解析');
        while (true) {
          await new Promise((r) => setTimeout(r, 250));
          const job = await apiRequest(`/api/job/${jobId}`, { signal });
          if (job.state === 'done') {
            lastId = job.ids?.at(-1) || lastId;
            jobId = '';
            break;
          }
          if (job.state === 'error' || job.state === 'cancelled') {
            jobId = '';
            throw new Error(job.message || (job.state === 'cancelled' ? '已取消' : '解析失败'));
          }
          const stage = ({
            queued: '等待解析', organizing: '正在整理报告', saving: '正在保存报告', cleaning: '正在清理临时文件',
          })[job.phase] || '正在解析';
          setStatusText(`${stage}${job.lines > 0 ? `（${job.lines.toLocaleString()} 行）` : ''}`);
        }
      }
      signal.throwIfAborted();
      setOpening(true);
      setPercent(null);
      setStatusText('正在打开报告');
      await onImported(lastId);
      onClose();
    } catch (err) {
      if (jobId) {
        try {
          const job = await postJson(`/api/job/${jobId}/cancel`);
          lastId = job.ids?.at(-1) || lastId;
        } catch (cancelError) {
          if (signal.aborted) onNotify(cancelError.message || '取消导入失败');
        }
      }
      if (lastId || signal.aborted) onInterrupted(lastId);
      if (!signal.aborted) setError((lastId ? '已完成的报告已保留。' : '') + (err.message || '导入失败，请重新选择文件。'));
    } finally {
      if (!signal.aborted) {
        setOpening(false);
        setBusy(false);
      }
      activeJob.current = null;
    }
  }

  function close() {
    if (opening) return;
    activeJob.current?.abort();
    onClose();
  }

  return (
    <ModalFrame title="导入日志" onClose={close} showClose={!busy} className="import-dialog" closeOnBackdrop={!busy}>
      <input
        ref={inputRef}
        type="file"
        multiple
        style={{ display: 'none' }}
        onChange={(event) => {
          importFiles(event.target.files);
          event.target.value = '';
        }}
      />
      {busy ? (
        <div className="import-task" ref={progress} tabIndex={-1}>
          <div className="import-name" title={fileLabel}><Icon name="file" size={21} /><span className="trunc">{fileLabel}</span></div>
          <div className="import-stage" role="status">
            <span>{statusText}</span>
            {percent !== null && <span>{percent}%</span>}
          </div>
          <progress className="import-progress" aria-label="导入进度" value={percent ?? undefined} max={100} />
          {!opening && <button className="btn" onClick={close}>取消导入</button>}
        </div>
      ) : (
        <>
          <button
            type="button"
            className={`dropzone ${dragging ? 'is-drag' : ''}`}
            onClick={() => inputRef.current?.click()}
            onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => { e.preventDefault(); setDragging(false); importFiles(e.dataTransfer.files); }}
          >
            <Icon name="upload" size={27} />
            <strong>选择文件，或拖放到这里</strong>
            <span className="muted">
              支持多选，可直接导入 .gz、.zip、.tar、.tar.gz 和 .tgz
            </span>
          </button>
          <p className="muted">日志仅在本机解析。程序会保存一份副本，供查看原文和重新解析。</p>
          <div className="sample-options">
            <span className="muted">示例日志</span>
            {Object.entries(samples).map(([key, [label]]) =>
              <button key={key} className="link-btn" onClick={() => importFiles([sampleFile(key)])}>{label}</button>)}
          </div>
          {error && <div className="fault-text" role="alert" style={{ fontSize: 12 }}>{error}</div>}
        </>
      )}
    </ModalFrame>
  );
}

export function ReportsModal({ cases, currentId, onSelect, onCompare, onDelete, onReparse, onClose }) {
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState(new Set());
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState('');
  const [workingId, setWorkingId] = useState('');
  const [busy, setBusy] = useState(false);

  const filtered = (cases || []).filter((c) => {
    const q = search.trim().toLowerCase();
    if (!q) return true;
    const ids = (c.identities || []).map((x) => `${x.sn} ${x.uuid}`).join(' ');
    return `${c.source} ${c.server?.sn || ''} ${c.server?.model || ''} ${ids}`.toLowerCase().includes(q);
  }).slice().reverse();

  function toggle(id) {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelected(next);
  }

  async function handleDelete() {
    if (!selected.size) return;
    setError('');
    if (!confirming) { setConfirming(true); return; }
    setConfirming(false);
    setBusy(true);
    try {
      await onDelete([...selected]);
      setSelected(new Set());
    } catch (err) {
      setSelected(new Set());
      setError(err.message || '删除失败，请重试。');
    } finally {
      setBusy(false);
    }
  }

  async function handleReparse(id) {
    setBusy(true);
    try {
      setError('');
      setWorkingId(id);
      await onReparse(id);
    } catch (err) {
      setError(err.message || '重新解析失败，请重试。');
    } finally {
      setWorkingId('');
      setBusy(false);
    }
  }

  return (
    <ModalFrame title="报告管理" wide onClose={onClose}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, alignItems: 'center' }}>
        <input
          className="input"
          style={{ width: 280 }}
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          disabled={confirming || busy}
          aria-label="搜索报告"
          placeholder="搜索文件名、型号、SN 或 UUID"
        />
        <div className="toolbar-group">
          {confirming && <button className="btn sm" onClick={() => setConfirming(false)}>放弃删除</button>}
          {selected.size > 0 && (
            <button className="btn danger sm" disabled={busy} onClick={handleDelete}>
              {confirming ? '确认删除' : '删除所选'} ({selected.size})
            </button>
          )}
        </div>
      </div>

      {error && <div className="overview-alert" role="alert">{error}</div>}
      {confirming && <div className="overview-alert" role="alert">
        将删除 {selected.size} 份报告和不再使用的日志副本，保留原始文件。此操作无法撤销。
        <div className="delete-list">{cases.filter(c => selected.has(c.id)).map(c => c.source).join('、')}</div>
      </div>}
      <div className="table-box" style={{ maxHeight: 420 }}>
        <table className="data-table">
          <thead>
            <tr>
              <th style={{ width: 36 }}></th>
              <th>文件名</th>
              <th>服务器 SN</th>
              <th className="num-col">GPU</th>
              <th className="num-col">原始记录</th>
              <th className="num-col">操作</th>
            </tr>
          </thead>
          <tbody>
            {filtered.length ? filtered.map((c) => (
              <tr key={c.id} className={c.id === currentId ? 'is-selected' : ''}>
                <td>
                  <input
                    type="checkbox"
                    disabled={confirming || busy}
                    aria-label={`选择 ${c.source}`}
                    checked={selected.has(c.id)}
                    onChange={() => toggle(c.id)}
                  />
                </td>
                <td>
                  <div style={{ fontWeight: 500 }}>{c.source}{!c.complete && <span className="fault-text"> · 读取不完整</span>}</div>
                  <span className="cell-sub mono">
                    {[collectionTime(c.collected), formatBytes(c.bytes)].filter((x) => x && x !== '—').join(' · ')}
                  </span>
                </td>
                <td className="mono muted">{c.server?.sn || '—'}</td>
                <td className="num-col mono">{c.gpus}</td>
                <td className={`num-col mono ${c.events > 0 ? 'fault-text' : 'muted'}`}>{c.events}</td>
                <td className="num-col">
                  <div style={{ display: 'inline-flex', gap: 8 }}>
                    {c.id === currentId ? <span className="muted current-report">当前</span> : (
                      <button className="btn sm" disabled={busy || confirming} onClick={() => { onSelect(c.id); onClose(); }}>打开</button>
                    )}
                    {currentId && c.id !== currentId && <button className="btn sm" disabled={busy || confirming} onClick={() => onCompare(c.id)}>对比</button>}
                    <button className="btn sm" disabled={busy || confirming} onClick={() => handleReparse(c.id)}>
                      {workingId === c.id ? '正在解析…' : '重新解析'}
                    </button>
                  </div>
                </td>
              </tr>
            )) : (
              <tr><td colSpan={6} style={{ textAlign: 'center', padding: 30 }} className="muted">{search ? '未找到匹配的报告，请尝试其他文件名或设备标识。' : '导入日志后，可在这里打开、重新解析或删除报告。'}</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </ModalFrame>
  );
}

function UpdateRow({ name, version, status, children }) {
  const details = [version, status].filter(Boolean).join(' · ');
  return (
    <div className="update-row">
      <div>
        <div>{name}</div>
        {details && <div className="muted">{details}</div>}
      </div>
      {children}
    </div>
  );
}

function LicenseInfo() {
  const [texts, setTexts] = useState(null);
  const [error, setError] = useState('');
  async function load(event) {
    if (!event.currentTarget.open || texts) return;
    setError('');
    try {
      setTexts(await apiRequest('/api/licenses'));
    } catch {
      setError('无法读取许可文件，请重新展开或查看下载包中的 LICENSE 和 NOTICE.md。');
    }
  }
  return (
    <details className="license-info" onToggle={load}>
      <summary>许可与源码 · AGPL-3.0-only</summary>
      <p>© 2026 ohhellojie · 本程序不提供保证。你可以依照下列许可修改和再分发程序。</p>
      <p>源码与构建说明 · <a href="https://github.com/ohhellojie/xidlens" target="_blank" rel="noopener noreferrer">github.com/ohhellojie/xidlens</a></p>
      {texts ? (
        <>
          <pre className="code-box" tabIndex={0} aria-label="AGPL 许可全文">{texts.license}</pre>
          <details>
            <summary>第三方声明与许可范围</summary>
            <pre className="code-box" tabIndex={0} aria-label="第三方声明">{texts.notices}</pre>
          </details>
        </>
      ) : <p role="status">{error || '正在读取许可文件…'}</p>}
    </details>
  );
}

export function UpdateModal({ appVersion, online, knowledgeStatus, checking, onCheck, onOnlineAction, onKnowledgeAction, onClose }) {
  const app = online?.app;
  const rules = online?.rules;
  const automatic = online?.settings?.automatic;
  const busy = [app, rules, knowledgeStatus?.xid?.state, knowledgeStatus?.manual?.state]
    .some((item) => item?.state === 'working');
  const appStatus = app?.state === 'available' ? `可更新至 v${app.release.version}` : app?.message;
  const downloading = app?.state === 'working' && app.action === 'download-app';

  return (
    <ModalFrame title="软件与资料版本" onClose={onClose}>
      <div className="update-actions">
        <button className="btn primary" disabled={checking || busy || !online || !knowledgeStatus} onClick={onCheck}>
          {checking ? '正在检查…' : '检查更新'}
        </button>
        <label className="update-automatic">
          <input
            type="checkbox" role="switch"
            checked={automatic === true}
            disabled={automatic === undefined}
            onChange={(event) => onOnlineAction(event.target.checked ? 'enable' : 'disable')}
          />
          自动检查软件更新
        </label>
      </div>
      <div className="update-list">
        <UpdateRow name="XidLens" version={`v${appVersion}`} status={appStatus}>
          {app?.state === 'available' && (
            <button className="btn sm" onClick={() => onOnlineAction('download-app')}>下载更新</button>
          )}
          {downloading && <button className="btn sm" onClick={() => onOnlineAction('cancel')}>取消下载</button>}
          {app?.state === 'ready' && (
            <button className="btn primary sm" onClick={() => onOnlineAction('install-app')}>重启并安装</button>
          )}
        </UpdateRow>
        {app?.state === 'available' && app.release.notes && (
          <pre className="code-box update-notes">{app.release.notes}</pre>
        )}
        <UpdateRow name="NVIDIA 外部规则" status={rules?.message || '按需从 NVIDIA 下载，仅在本机使用'}>
          {rules?.state !== 'available' && (
            <button className="btn sm" disabled={checking || busy || !online}
              onClick={() => onOnlineAction('check-rules')}>单独检查</button>
          )}
          {rules?.state === 'available' && (
            <button className="btn sm" onClick={() => onOnlineAction('apply-rules')}>应用规则</button>
          )}
        </UpdateRow>
        {[['xid', 'Xid 双语目录'], ['manual', 'GPU 排查手册']].map(([kind, name]) => {
          const item = knowledgeStatus?.[kind];
          return (
            <UpdateRow
              key={kind}
              name={name}
              version={item?.version && `v${item.version}`}
              status={item?.state?.message}
            >
              {item?.candidate && item.state.state !== 'working' && (
                <button className="btn sm" onClick={() => onKnowledgeAction(kind, 'apply')}>
                  更新至 v{item.candidate.version}
                </button>
              )}
            </UpdateRow>
          );
        })}
      </div>
      <LicenseInfo />
    </ModalFrame>
  );
}

export function CompareSourceModal({ data, onClose }) {
  const { baseReport, currentReport, row, fields = row.diffs } = data;
  const [context, setContext] = useState(false);
  const identity = row.matchBy === 'UUID' ? row.after.uuid : row.identity;
  const [fieldKey, setFieldKey] = useState(data.fieldKey || fields[0].key);
  const [snippets, setSnippets] = useState(null);
  const field = fields.find((item) => item.key === fieldKey);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    async function loadSide(report, gpu, value) {
      if (!report?.id || !gpu) return '该侧没有可配对的设备';
      if (value === '—') return '该侧没有可用读数';
      if (value === '0' && (fieldKey === 'errors' || fieldKey.startsWith('xid:'))) return '本报告中没有相应错误记录';
      const line = comparisonSourceLine(report, gpu, fieldKey);
      if (!Number.isInteger(line) || line < 1) return '该字段未记录原文行号';
      try {
        const meta = await waitForLog(report.id, { signal });
        if (line > meta.lines) return '该字段行号超出可读范围';
        const start = Math.max(1, line - 3);
        const query = new URLSearchParams({ id: report.id, revision: meta.revision, start, count: 7 });
        const chunk = await apiRequest(`/api/log/lines?${query}`, { signal });
        if (chunk.start + chunk.lines.length <= line) return '该行超出本次可读范围';
        return chunk.lines.map((text, index) => {
          const n = chunk.start + index;
          return <span key={n} className={n === line ? 'compare-highlight' : ''}>{n}: {text}{'\n'}</span>;
        });
      } catch (error) {
        return error.message || '原文读取失败';
      }
    }
    Promise.all([
      loadSide(baseReport, row.before, field.before),
      loadSide(currentReport, row.after, field.after),
    ]).then(([base, cur]) => {
      if (!signal.aborted) setSnippets({ fieldKey, base, cur });
    });
    return () => controller.abort();
  }, [baseReport, currentReport, row, fieldKey, field]);

  return (
    <ModalFrame title={`${row.label} · ${fields.length > 1 ? '原文对照' : field.label}`} className={context ? 'comparison-modal with-context' : 'comparison-modal'} onClose={onClose}>
      <div className="comparison-tools">
        <span className="muted">{row.before && row.after ? '按 ' + row.matchBy + ' 配对' : row.matchBy}　{identity}</span>
        <button className="link-btn" onClick={() => setContext(!context)}>{context ? '仅看匹配' : '查看前后文'}</button>
        {fields.length > 1 && (
          <ChoiceMenu label="选择原文对照字段" value={fieldKey} onChange={setFieldKey}
            options={fields.map(item => ({ value: item.key, label: item.label }))} />
        )}
      </div>
      {(field.review || fieldKey === 'errors' || fieldKey.startsWith('xid:') || fieldKey === 'slot') &&
        <p className="muted">有多条来源时，每侧仅定位首条可用记录。</p>}
      {snippets?.fieldKey !== fieldKey ? (
        <div className="empty-state" role="status">读取原文…</div>
      ) : (
        <div className="compare-source-grid">
          <section className="compare-source-side" aria-label="基准报告原文">
            <div className="compare-source-label">基准　{baseReport.source}　·　<strong>{field.before}</strong></div>
            <pre className="code-box" tabIndex={0}>{snippets.base}</pre>
          </section>
          <section className="compare-source-side" aria-label="当前报告原文">
            <div className="compare-source-label">当前　{currentReport.source}　·　<strong>{field.after}</strong></div>
            <pre className="code-box" tabIndex={0}>{snippets.cur}</pre>
          </section>
        </div>
      )}
    </ModalFrame>
  );
}
