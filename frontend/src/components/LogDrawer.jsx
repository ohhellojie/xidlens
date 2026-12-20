import { keepFocus } from './dialogFocus';
import React, { useEffect, useRef, useState } from 'react';
import { apiRequest, copyToClipboard, waitForLog } from '../lib/api';
import { Icon } from '../lib/icons';

// Large rows can exhaust the server's response budget before the requested line.
async function readWindow(id, revision, target, signal) {
  const read = start => apiRequest('/api/log/lines?' + new URLSearchParams({
    id, revision, start, count: 160,
  }), { signal });
  const chunk = await read(Math.max(1, target - 40));
  return target < chunk.start + chunk.lines.length ? chunk : read(target);
}

export default function LogDrawer({
  open,
  report,
  targetLine,
  onClose,
  onOpenFullReader,
  onNotify,
}) {
  const [meta, setMeta] = useState(null);
  const [startLine, setStartLine] = useState(1);
  const [lines, setLines] = useState([]);
  const [highlight, setHighlight] = useState(1);
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const listRef = useRef(null);

  const pending = useRef(null);
  const [searching, setSearching] = useState(false);
  const [result, setResult] = useState('');
  const searchInput = useRef(null);

  useEffect(() => {
    if (!open || !report?.id) return;
    const controller = new AbortController();
    const { signal } = controller;
    const previous = document.activeElement;
    searchInput.current?.focus();
    setLoading(true);
    setError('');
    setMeta(null);
    setLines([]);
    setHighlight(Math.max(1, Number(targetLine) || 1));
    waitForLog(report.id, { signal })
      .then(async (m) => {
        const ln = Math.max(1, Math.min(Number(targetLine) || 1, m.lines || 1));
        const chunk = await readWindow(report.id, m.revision, ln, signal);
        if (signal.aborted) return;
        setMeta(m);
        setHighlight(ln);
        setStartLine(chunk.start);
        setLines(chunk.lines);
      })
      .catch((err) => {
        if (!signal.aborted) setError(err.message || '原日志读取失败');
      })
      .finally(() => {
        if (!signal.aborted) setLoading(false);
      });
    return () => {
      controller.abort();
      pending.current?.abort();
      previous?.focus?.({ preventScroll: true });
    };
  }, [open, report?.id, targetLine]);

  useEffect(() => {
    if (!open || !lines.length) return;
    const row = listRef.current?.querySelector(`[data-ln="${highlight}"]`);
    if (row) row.scrollIntoView({ block: 'center' });
  }, [open, lines, highlight]);

  function cancelPending() {
    pending.current?.abort();
    pending.current = null;
    setSearching(false);
    setResult('');
  }

  async function jumpToLine(ln, operation) {
    if (!meta || !report?.id) return;
    if (!operation) {
      cancelPending();
      operation = new AbortController();
      pending.current = operation;
    }
    const { signal } = operation;
    const clamped = Math.max(1, Math.min(ln, meta.lines || 1));
    if (clamped >= startLine && clamped < startLine + lines.length) {
      setHighlight(clamped);
      return;
    }
    try {
      const chunk = await readWindow(report.id, meta.revision, clamped, signal);
      if (!signal.aborted) {
        setStartLine(chunk.start);
        setLines(chunk.lines);
        setHighlight(clamped);
      }
    } catch (err) {
      if (!signal.aborted) onNotify(err.message || '读取失败');
    }
  }

  async function searchNext(direction = 'next') {
    if (!query.trim() || !meta || !report?.id || searching) return;
    cancelPending();
    const operation = new AbortController();
    pending.current = operation;
    const { signal } = operation;
    const params = new URLSearchParams({ id: report.id, revision: meta.revision, q: query.trim(), selected: highlight });
    setSearching(true);
    try {
      let state;
      do {
        if (state) await new Promise(resolve => setTimeout(resolve, 180));
        if (signal.aborted) return;
        state = await apiRequest('/api/log/search?' + params, { signal });
      } while (state.state === 'searching');
      if (state.state !== 'ready') throw new Error('搜索失败，请重试。');
      if (!state.count) { setResult('无匹配'); return; }
      params.set('direction', direction);
      const hit = await apiRequest('/api/log/match?' + params, { signal });
      if (signal.aborted) return;
      await jumpToLine(hit.line, operation);
      if (!signal.aborted) setResult(`${hit.index} / ${state.count}`);
    } catch (err) {
      if (!signal.aborted) onNotify(err.message || '搜索失败');
    } finally {
      if (!signal.aborted) setSearching(false);
    }
  }

  function jumpNextAnomaly() {
    const errLines = (report?.rawReport?.events || report?.events || []).map(e => e.line).filter(n => n > 0 && n <= meta?.lines).sort((a, b) => a - b);
    if (!errLines.length) { onNotify('未见异常行'); return; }
    const next = errLines.find((l) => l > highlight) || errLines[0];
    jumpToLine(next);
  }

  async function copyLine() {
    const idx = highlight - startLine;
    const text = lines[idx];
    if (text === undefined) return;
    const ok = await copyToClipboard(text);
    onNotify(ok ? '已复制原文' : '复制失败');
  }

  if (!open) return null;

  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <aside className="log-drawer" role="dialog" aria-modal="true" onKeyDown={keepFocus} aria-label="原始日志">
        <div className="drawer-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
            <span className="trunc" style={{ fontWeight: 500, fontSize: 13 }}>{report?.source || '原始日志'}</span>
            <span className="mono muted" style={{ fontSize: 12, flexShrink: 0 }}>第 {highlight} 行</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
            <button className="btn sm" onClick={() => onOpenFullReader(highlight)}>原始日志</button>
            <button className="icon-btn" aria-label="关闭" title="关闭 (Esc)" onClick={onClose}>
              <Icon name="close" />
            </button>
          </div>
        </div>

        <div className="drawer-tools">
          <input
            className="input"
            style={{ flex: 1 }}
            type="search"
            ref={searchInput}
            maxLength={512}
            value={query}
            onChange={(e) => { cancelPending(); setQuery(e.target.value); }}
            onKeyDown={(e) => { if (e.key === 'Enter') searchNext(e.shiftKey ? 'previous' : 'next'); }}
            placeholder="搜索日志全文" title="Enter 查找下一处，Shift + Enter 查找上一处"
            aria-label="搜索日志"
          />
          <span className="muted" role="status">{searching ? '查找中…' : result}</span>
          <button className="btn sm" onClick={() => searchNext()} disabled={searching || !meta || !query.trim()}>查找</button>
          <button className="btn sm fault-text" disabled={!meta} onClick={jumpNextAnomaly}>下一处异常</button>
          <button className="btn sm" disabled={!lines.length} onClick={copyLine}>复制当前行</button>
        </div>

        <div className="drawer-lines" ref={listRef}>
          {error ? (
            <div className="empty-state">{error}</div>
          ) : loading && !lines.length ? (
            <div className="empty-state">加载原文…</div>
          ) : (
            <>
              {startLine > 1 && (
                <div style={{ padding: '4px 16px 8px' }}>
                  <button className="link-btn" onClick={() => jumpToLine(Math.max(1, startLine - 80))}>
                    查看更早的记录
                  </button>
                </div>
              )}
              {lines.map((text, idx) => {
                const ln = startLine + idx;
                const isHl = ln === highlight;
                return (
                  <div
                    key={ln}
                    data-ln={ln}
                    className={`drawer-line ${isHl ? 'is-hl' : ''}`}
                    onClick={() => { cancelPending(); setHighlight(ln); }}
                  >
                    <span className="drawer-ln">{ln}</span>
                    <span className="drawer-text">{text || ' '}</span>
                  </div>
                );
              })}
              {meta && startLine + lines.length <= meta.lines && (
                <div style={{ padding: '8px 16px 4px' }}>
                  <button className="link-btn" onClick={() => jumpToLine(startLine + lines.length)}>
                    继续向下查看
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      </aside>
    </>
  );
}
