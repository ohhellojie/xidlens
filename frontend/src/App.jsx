import { fabricEvidence } from './lib/fabricEvidence.js';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { APP_VERSION, apiRequest, postJson, saveTextFile, saveOriginalLog } from './lib/api';
import { analyzeSequences } from './lib/incidents';
import { buildCsv, eventView } from './lib/analysis';
import { Icon } from './lib/icons';
import Overview, { Welcome, Checks } from './views/Overview';
import DevicesView from './views/DevicesView';
import ErrorsView from './views/ErrorsView';
import TopologyView from './views/TopologyView';
import CompareView from './views/CompareView';
import KnowledgeView from './views/KnowledgeView';
import FullReaderView from './views/FullReaderView';
import ReportPicker from './components/ReportPicker';
import LogDrawer from './components/LogDrawer';
import { ModalFrame, CompareSourceModal, ImportModal, ReportsModal, UpdateModal } from './components/Modals';

const NAV = [
  { id: 'overview', label: '排障概览', icon: 'overview' },
  { id: 'errors', label: '事件分析', icon: 'errors' },
  { id: 'devices', label: '设备清单', icon: 'devices' },
  { id: 'topology', label: '连接拓扑', icon: 'topology' },
  { id: 'compare', label: '报告对比', icon: 'compare' },
  { id: 'reader', label: '原始日志', icon: 'log' },
  { id: 'xid', label: 'Xid 目录', icon: 'search', title: 'Xid 目录 (Ctrl+K)' },
  { id: 'manual', label: '排查手册', icon: 'book' },
];

const EXPORTS = {
  csv: { name: 'GPU设备清单.csv', label: '设备清单', detail: 'CSV · 型号、地址、序列号和读数', mime: 'text/csv;charset=utf-8', content: buildCsv },
  json: { name: 'GPU完整报告.json', label: '完整报告', detail: 'JSON · 事件、设备、检查结果和原文片段', mime: 'application/json;charset=utf-8', content: (report) => JSON.stringify(report.rawReport || report, null, 2) },
  raw: { label: '原始日志', detail: 'TXT · 当前报告对应的原始文件内容' },
};

const defaults = { theme: 'light', dense: false, wrap: true };

export default function App() {
  const [prefs, setPrefs] = useState(defaults);
  const [preferencesReady, setPreferencesReady] = useState(false);
  const pendingSave = useRef(Promise.resolve());
  const [baseId, setBaseId] = useState('');
  const [exporting, setExporting] = useState(false);
  const [sidebarPinned, setSidebarPinned] = useState(() => document.getElementById('root')?.dataset.sidebarPinned !== 'false');
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [savingSidebar, setSavingSidebar] = useState(false);
  const sidebarRef = useRef(null);
  const sidebarToggleRef = useRef(null);
  const [history, setHistory] = useState(['overview']);
  const page = history.at(-1);
  const goBack = () => setHistory(stack => stack.length > 1 ? stack.slice(0, -1) : stack);
  const setPage = (next) => setHistory(stack =>
    stack.at(-1) === next ? stack : [...stack.slice(-30), next]);
  const [importFiles, setImportFiles] = useState(null);
  const [dragging, setDragging] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [retryId, setRetryId] = useState('');
  const [caseWarning, setCaseWarning] = useState('');
  const [knowledgeError, setKnowledgeError] = useState('');
  const [errorView, setErrorView] = useState({});
  const requestId = useRef(0);
  const currentRef = useRef('');
  const [cases, setCases] = useState([]);
  const [currentId, setCurrentId] = useState('');
  const [report, setReport] = useState(null);
  const fabric = useMemo(() => fabricEvidence(report), [report]);
  const { processes: incidents, byEvent, hints, channels, owner } = useMemo(() => analyzeSequences(report, fabric), [report, fabric]);
  const [selectedGpuId, setSelectedGpuId] = useState(0);
  const [errorGpuFilter, setErrorGpuFilter] = useState('all');
  const [selectedTopoAddr, setSelectedTopoAddr] = useState('');
  const [knowledge, setKnowledge] = useState(null);
  const [knowledgeStatus, setKnowledgeStatus] = useState(null);
  const [online, setOnline] = useState(null);
  const [checkingUpdates, setCheckingUpdates] = useState(false);
  const [xidCode, setXidCode] = useState('79');
  const [manualTopic, setManualTopic] = useState('start');
  const [xidFocusSignal, setXidFocusSignal] = useState(0);

  // Drawer, Reader & Modals
  const [drawer, setDrawer] = useState({ open: false, line: 1 });
  const [readerLine, setReaderLine] = useState(0);
  const [modal, setModal] = useState(null);
  const [compareSource, setCompareSource] = useState(null);

  const [toast, setToast] = useState('');
  const toastTimer = useRef(null);

  const notify = useCallback((msg) => {
    setToast(msg);
    clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(''), 2200);
  }, []);

  async function toggleSidebarPin() {
    if (savingSidebar) return;
    const pinned = !sidebarPinned;
    setSavingSidebar(true);
    try {
      await postJson(`/api/sidebar/${pinned ? 'pin' : 'unpin'}`);
      setSidebarPinned(pinned);
      setSidebarOpen(!pinned && Boolean(sidebarRef.current?.matches(':hover, :has(:focus-visible)')));
    } catch (err) {
      notify(err.message || '导航栏设置保存失败');
    } finally {
      setSavingSidebar(false);
    }
  }

  useEffect(() => {
    apiRequest('/api/preferences').then(setPrefs)
      .catch(() => notify('未能读取偏好设置，暂用默认外观'))
      .finally(() => setPreferencesReady(true));
  }, [notify]);

  useEffect(() => {
    document.documentElement.dataset.theme = prefs.theme;
  }, [prefs.theme]);

  function changePrefs(patch) {
    const next = { ...prefs, ...patch };
    setPrefs(next);
    pendingSave.current = pendingSave.current.then(() => postJson('/api/preferences', next))
      .catch(err => notify(err.message || '偏好设置未保存'));
  }

  const loadCase = useCallback(async (id) => {
    const token = ++requestId.current;
    setLoadError('');
    setLoading(true);
    if (!id) {
      currentRef.current = '';
      setReport(null);
      setCurrentId('');
      setLoading(false);
      return true;
    }
    try {
      const data = eventView(await apiRequest(`/api/case/${id}`));
      if (token !== requestId.current) return false;
      currentRef.current = id;
      setCurrentId(id);
      setBaseId('');
      setHistory(stack => [stack.at(-1)]);
      setErrorView({});
      setReaderLine(0);
      setDrawer({ open: false, line: 1 });
      setCompareSource(null);
      setReport(data);
      const devices = data.gpus || [];
      // Start with an affected card with diagnostic evidence when available.
      const firstErrGpu = devices.find(g => g.errors > 0 && (Number(g.ecc) > 0 || g.status === '有冲突'))
        || devices.find(g => g.errors > 0);
      setSelectedGpuId(firstErrGpu ? firstErrGpu.id : (data.gpus?.[0]?.id ?? 0));
      setErrorGpuFilter('all');
      setSelectedTopoAddr(firstErrGpu?.pci || '');
    } catch (err) {
      if (token === requestId.current) {
        setRetryId(id);
        setLoadError(err.message || '报告读取失败');
      }
      return false;
    } finally {
      if (token === requestId.current) setLoading(false);
    }
    return true;
  }, []);

  const refreshCases = useCallback(async (preferId = '') => {
    const token = requestId.current;
    try {
      const res = await apiRequest('/api/cases');
      const list = res.cases || [];
      setCases(list);
      setCaseWarning([
        res.unreadable && `${res.unreadable} 份报告无法读取，已保留本地文件，请重新导入原日志。`,
        res.recovery?.pending && '部分导入任务尚未恢复，请关闭程序后重试。',
      ].filter(Boolean).join(' '));
      if (token !== requestId.current) return false;
      const current = currentRef.current;
      if (preferId && !list.some(c => c.id === preferId)) {
        throw new Error('找不到刚才的报告，请刷新列表后重试。');
      }
      const target = preferId || (list.some(c => c.id === current) ? current : list.at(-1)?.id || '');
      if (!target || target !== current || preferId) return loadCase(target);
      setLoading(false);
      setLoadError('');
      return true;
    } catch (err) {
      if (token === requestId.current) {
        setRetryId('');
        setLoadError(err.message || '报告列表读取失败');
        setLoading(false);
      }
      return false;
    }
  }, [loadCase]);

  const refreshKnowledge = useCallback(async () => {
    try {
      const { packages, status } = await apiRequest('/api/knowledge/content');
      setKnowledgeError('');
      setKnowledge(packages);
      setKnowledgeStatus(status);
    } catch (err) { setKnowledgeError(err.message || '本地资料读取失败'); }
  }, []);

  const refreshKnowledgeStatus = useCallback(async () => {
    try {
      setKnowledgeStatus(await apiRequest('/api/knowledge/status'));
    } catch {}
  }, []);

  const refreshOnline = useCallback(async () => {
    try {
      const snap = await apiRequest('/api/online');
      setOnline(snap);
    } catch {}
  }, []);

  useEffect(() => {
    refreshCases();
    refreshKnowledge();
    refreshOnline();
    const ready = () => window.pywebview?.api?.app_ready?.().catch((err) => notify(err.message || '启动确认失败'));
    if (window.pywebview?.api?.app_ready) ready();
    else window.addEventListener('pywebviewready', ready, { once: true });
    return () => window.removeEventListener('pywebviewready', ready);
  }, []);

  // Poll online/knowledge status when modal is open and working
  useEffect(() => {
    if (modal !== 'update') return;
    refreshOnline();
    refreshKnowledgeStatus();
    const id = setInterval(() => {
      refreshOnline();
      refreshKnowledgeStatus();
    }, 1000);
    return () => clearInterval(id);
  }, [modal, refreshOnline, refreshKnowledgeStatus]);

  useEffect(() => {
    if (knowledgeStatus && ['xid', 'manual'].some((kind) => knowledge?.[kind]?.version !== knowledgeStatus[kind]?.version)) {
      refreshKnowledge();
    }
  }, [knowledge, knowledgeStatus, refreshKnowledge]);

  // Global keyboard shortcuts: Ctrl+K -> Xid catalog, Esc -> close overlays
  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        if (modal || compareSource || drawer.open || document.querySelector('[aria-modal=true]')) return;
        e.preventDefault();
        setPage('xid');
        setXidFocusSignal((n) => n + 1);
      } else if (e.ctrlKey && e.key.toLowerCase() === 'o') {
        e.preventDefault();
        if (!modal && !compareSource && !drawer.open && !document.querySelector('[aria-modal=true]')) startImport();
      } else if (e.key === 'Escape') {
        if (e.defaultPrevented || modal || compareSource) return;
        if (!drawer.open && page !== 'reader' && !document.querySelector('[aria-modal=true]')) goBack();
        if (!modal && !compareSource && drawer.open) setDrawer((d) => ({ ...d, open: false }));
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [modal, drawer.open, compareSource, page]);

  async function handleDeleteCases(ids) {
    const res = await postJson('/api/cases/delete', { ids });
    const recalibrate = report?.calibrationInput && !res.deleted?.includes(currentRef.current);
    await refreshCases(recalibrate ? currentRef.current : '');
    notify(`已删除 ${res.deleted?.length || 0} 份报告`);
    if (res.failed?.length) throw new Error(`${res.failed.length} 份报告删除失败，请检查文件是否被占用。`);
  }

  async function handleReparse(id) {
    const res = await postJson(`/api/reparse/start?id=${encodeURIComponent(id)}`);
    if (res.needsFile) {
      notify('原日志副本已缺失，请重新导入原文件');
      return;
    }
    while (true) {
      await new Promise((r) => setTimeout(r, 250));
      const job = await apiRequest(`/api/job/${res.job}`);
      if (job.state === 'done') {
        if (await refreshCases(id)) notify('重新解析完成');
        return;
      }
      if (job.state === 'error' || job.state === 'cancelled') {
        notify(job.message || '重新解析失败');
        return;
      }
    }
  }

  async function handleExport(kind) {
    if (!report || exporting) return;
    setExporting(true);
    const { name, label, mime, content } = EXPORTS[kind];
    try {
      const saved = kind === 'raw' ? await saveOriginalLog(report) : await saveTextFile(name, content(report), mime);
      if (saved) {
        const downloaded = !window.pywebview && !(kind === 'raw' && window.showSaveFilePicker);
        notify(downloaded ? '已发起下载' : `已导出${label}`);
        setModal(null);
      }
    } catch (err) {
      notify(err.message || '导出失败');
    } finally {
      setExporting(false);
    }
  }

  async function checkUpdates() {
    setCheckingUpdates(true);
    try {
      const paths = ['/api/online/check-rules', '/api/knowledge/xid/check', '/api/knowledge/manual/check'];
      if (online?.app?.state !== 'ready') paths.push('/api/online/check-app');
      const results = await Promise.allSettled(paths.map((path) => postJson(path)));
      await Promise.all([refreshOnline(), refreshKnowledgeStatus()]);
      const failed = results.find((result) => result.status === 'rejected');
      if (failed) notify(failed.reason.message || '更新检查未能全部启动');
    } finally {
      setCheckingUpdates(false);
    }
  }

  async function handleOnlineAction(action) {
    try {
      if (action === 'install-app') {
        const install = window.pywebview?.api?.install_update;
        if (!install) throw new Error('请在 Windows 桌面版中安装更新');
        await install();
      } else {
        setOnline(await postJson(`/api/online/${action}`));
      }
    } catch (err) {
      notify(err.message || '操作失败');
    }
  }

  async function handleKnowledgeAction(kind, action) {
    try {
      const status = await postJson(`/api/knowledge/${kind}/${action}`);
      setKnowledgeStatus(status);
    } catch (err) {
      notify(err.message || '资料更新操作失败');
    }
  }

  function openLineInDrawer(line) {
    if (!report) return;
    setDrawer({ open: true, line: Number(line) || 1 });
  }

  function openFullReaderAt(line) {
    setDrawer((d) => ({ ...d, open: false }));
    setReaderLine(Number(line) || 0);
    setPage('reader');
  }

  function navigateKnowledge(targetPage, code, topicId) {
    if (code) setXidCode(String(code));
    if (topicId) setManualTopic(topicId);
    setPage(targetPage);
  }

  function startImport(files = null) {
    clearTimeout(toastTimer.current);
    setToast('');
    setDragging(false);
    setImportFiles(files);
    setModal('import');
  }

  function openErrors(groupKey = '', gpuId = 'all', incident) {
    setErrorView(incident == null ? { selectedKey: groupKey } : { mode: 'timeline', incident });
    setErrorGpuFilter(String(gpuId));
    setPage('errors');
  }

  function selectDevice(id) {
    setSelectedGpuId(id);
    setSelectedTopoAddr(report.gpus.find(g => g.id === id)?.pci || '');
  }

  function openDevice(id) {
    selectDevice(id);
    setPage('devices');
  }

  function openTopology(address) {
    setSelectedTopoAddr(address || '');
    setPage('topology');
  }

  const needsReport = !['manual', 'xid'].includes(page);
  const showWelcome = needsReport && !report && !loading && !loadError;
  const canDrop = !modal && !compareSource && !drawer.open;
  const hasAppUpdate = Boolean(online?.app?.notify || online?.app?.state === 'ready');

  return (
    <div
      className={`shell${prefs.dense ? ' dense' : ''}${sidebarPinned ? '' : ' sidebar-unpinned'}`}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes('Files')) return;
        event.preventDefault();
        if (canDrop) setDragging(true);
      }}
      onDragLeave={event => { if (!event.currentTarget.contains(event.relatedTarget)) setDragging(false); }}
      onDrop={event => {
        event.preventDefault();
        setDragging(false);
        if (canDrop && event.dataTransfer.files.length) startImport(Array.from(event.dataTransfer.files));
      }}
      onPointerDown={(event) => {
        if (sidebarOpen && !sidebarRef.current?.contains(event.target)) setSidebarOpen(false);
      }}
    >
      <aside
        ref={sidebarRef}
        className={`sidebar${sidebarOpen ? ' is-expanded' : ''}`}
        aria-label="主导航"
        onPointerEnter={(event) => {
          if (!sidebarPinned && event.pointerType !== 'touch') setSidebarOpen(true);
        }}
        onPointerLeave={(event) => {
          if (!sidebarPinned && event.pointerType !== 'touch' && !event.currentTarget.querySelector(':focus-visible')) {
            setSidebarOpen(false);
          }
        }}
        onFocus={(event) => {
          if (!sidebarPinned && event.target !== sidebarToggleRef.current && event.target.matches(':focus-visible')) {
            setSidebarOpen(true);
          }
        }}
        onBlur={(event) => {
          if (!sidebarPinned && !event.currentTarget.contains(event.relatedTarget) && !event.currentTarget.matches(':hover')) {
            setSidebarOpen(false);
          }
        }}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && !sidebarPinned && sidebarOpen) {
            event.stopPropagation();
            setSidebarOpen(false);
            sidebarToggleRef.current?.focus({ preventScroll: true });
          }
        }}
      >
        <div className="brand">
          {sidebarPinned ? <img src="/logo.png" alt="XidLens" /> : (
            <button
              className="sidebar-toggle"
              ref={sidebarToggleRef}
              aria-expanded={sidebarOpen}
              aria-controls="sidebar-nav"
              aria-label={sidebarOpen ? '收起导航栏' : '展开导航栏'}
              onClick={() => setSidebarOpen((open) => !open)}
            >
              <img src="/logo.png" alt="" />
            </button>
          )}
          <span className="brand-name">XidLens</span>
        </div>
        <nav className="nav" id="sidebar-nav">
          {NAV.map(item => (
            <button key={item.id} className={`nav-item ${page === item.id ? 'is-active' : ''}`}
              aria-label={item.label} title={item.title || item.label}
              aria-current={page === item.id ? 'page' : undefined}
              onClick={() => {
                if (item.id === 'reader' && page !== 'reader') setReaderLine(0);
                if (item.id === 'errors' && errorView.incident != null) {
                  setErrorView({});
                  setErrorGpuFilter('all');
                }
                setPage(item.id);
              }}>
              <Icon name={item.icon} />
              <span className="nav-label">{item.label}</span>
            </button>
          ))}
        </nav>
        <div className="sidebar-foot">
          <button className="nav-item" aria-label="偏好设置" title="偏好设置" onClick={() => setModal('prefs')}>
            <span className="update-icon-wrap">
              <Icon name="settings" />
              {hasAppUpdate && <span className="update-dot" />}
            </span>
            <span className="nav-label">偏好设置</span>
          </button>
        </div>
      </aside>

      <div className="workspace">
        {(!showWelcome || history.length > 1) && <header className="topbar">
          <div className="topbar-left">
            {history.length > 1 && <button className="icon-btn back" aria-label="返回" title="返回上一步 (Esc)" onClick={goBack}><Icon name="chevron" size={21} /></button>}
            {cases.length > 0 && <ReportPicker cases={cases} value={currentId} onSelect={loadCase}
              disabled={loading} onManage={() => setModal('reports')} />}
          </div>
          <div className="topbar-right">
            {report && <button className="btn" disabled={loading} onClick={() => setModal('export')}><Icon name="download" />导出</button>}
            {!showWelcome && <button className="btn primary" title="导入日志 (Ctrl+O)" onClick={() => startImport()}><Icon name="upload" />导入日志</button>}
          </div>
        </header>}

        <main className="main">
          {report && page !== 'overview' && needsReport && report.complete === false &&
            <div className="overview-alert" role="status">报告读取不完整。请在排障概览查看解析提示。</div>}
          {caseWarning && <div className="overview-alert" role="status">{caseWarning}</div>}
          {loadError && <div role="alert" className="overview-alert">{loadError} <button className="link-btn" onClick={() => refreshCases(retryId)}>重试</button></div>}
          {needsReport && loading ? <div role="status" className="empty-state">正在读取报告…</div> : <>
          {showWelcome && <Welcome onImport={startImport} onCatalog={() => setPage('xid')} />}
          {page === 'overview' && report && (
            <Overview fabricGroups={fabric.groups} incidents={incidents} onNotify={notify} key={report.id} report={report} onDevice={openDevice} onGroup={openErrors}
              onLine={openLineInDrawer} onTopology={openTopology} gpuId={selectedGpuId}
              onSelect={selectDevice} />
          )}
          {page === 'devices' && report && (
            <DevicesView key={report.id}
              report={report}
              selectedGpuId={selectedGpuId}
              onSelectGpu={selectDevice}
              onOpenTopology={openTopology}
              onOpenLine={openLineInDrawer}
              onJumpGpuErrors={(id) => openErrors('', id)}
              onNotify={notify}
            />
          )}
          {page === 'errors' && report && (
            <ErrorsView channels={channels} owner={owner} portMatches={fabric.matches} fabricEvidence={fabric} incidents={incidents} byEvent={byEvent} hints={hints}
              onNotify={notify}
              report={report}
              knowledge={knowledge}
              view={errorView}
              onViewChange={setErrorView}
              gpuFilter={errorGpuFilter}
              onGpuFilterChange={setErrorGpuFilter}
              onOpenLine={openLineInDrawer}
              onOpenDevice={openDevice}
              onOpenXid={(code) => navigateKnowledge('xid', code)}
              onOpenManual={(topicId) => navigateKnowledge('manual', undefined, topicId)}
              onOpenTopology={openTopology}
              onOpenFullReader={openFullReaderAt}
            />
          )}
          {page === 'topology' && report && (
            <TopologyView onNotify={notify} key={report.id}
              report={report}
              selectedAddress={selectedTopoAddr}
              onSelectAddress={address => {
                setSelectedTopoAddr(address);
                const gpu = report.gpus.find(g => g.pci === address);
                if (gpu) setSelectedGpuId(gpu.id);
              }}
              onJumpGpuErrors={id => openErrors('', id)}
              onOpenLine={openLineInDrawer}
              onOpenDevice={openDevice}
            />
          )}
          {page === 'compare' && report && (
            <CompareView
              cases={cases}
              currentReport={report}
              onOpenCompareSource={setCompareSource}
              onSelectReport={loadCase}
              preferredBaseId={baseId}
              onBaseApplied={() => setBaseId('')}
            />
          )}
          {page === 'reader' && report && (
            <FullReaderView
              key={report?.id}
              report={report}
              initialLine={readerLine}
              wrap={prefs.wrap}
              onWrap={wrap => changePrefs({ wrap })}
              onBack={goBack}
            />
          )}
          {!needsReport && knowledgeError && <div className="empty-state">{knowledgeError}<button className="btn" onClick={refreshKnowledge}>重新加载资料</button></div>}
          {!needsReport && !knowledgeError && (
            <KnowledgeView key={page}
              mode={page}
              knowledge={knowledge}
              selectedCode={xidCode}
              onSelectCode={setXidCode}
              selectedTopic={manualTopic}
              onSelectTopic={setManualTopic}
              onNavigate={navigateKnowledge}
              onNotify={notify}
              focusSignal={xidFocusSignal}
            />
          )}
          </>}
        </main>
        {cases.length > 0 && <footer className="workspace-foot">
          <span><Icon name="layers" size={18} /> 本地报告 · {cases.length} 份</span>
          {report && needsReport && !loading && <button className="check-link" onClick={() => setModal('checks')}>
            检查结果 <Icon name="chevron" />
          </button>}
        </footer>}
      </div>

      {canDrop && dragging && <div className="drop-cover">松开鼠标，导入日志</div>}
      {modal === 'checks' && report && (
        <ModalFrame title="检查结果" onClose={() => setModal(null)}>
          <Checks report={report} onDevice={id => { setModal(null); openDevice(id); }}
            onLine={line => { setModal(null); openLineInDrawer(line); }} />
        </ModalFrame>
      )}
      {modal === 'export' && report && (
        <ModalFrame title="导出报告" onClose={() => { if (!exporting) setModal(null); }}>
          <p className="muted">文件可能包含设备标识和日志原文，分享前请核对。</p>
          {Object.entries(EXPORTS).map(([kind, { label, detail }]) =>
            <button className="export-option" key={kind} disabled={exporting} onClick={() => handleExport(kind)}>
              <Icon name="download" size={23} />
              <span>{label}<small>{detail}</small></span>
            </button>)}
          {exporting && <p role="status">正在准备导出…</p>}
        </ModalFrame>
      )}
      {modal === 'prefs' && (
        <ModalFrame title="偏好设置" onClose={() => setModal(null)}>
          <div className="preferences">
            {[['theme', '外观', ['浅色', '深色'], ['light', 'dark']], ['dense', '信息密度', ['标准', '紧凑'], [false, true]]].map(([key, label, names, values]) =>
              <div className="pref" key={key}>
                <span>{label}</span>
                <div className="segmented" role="group" aria-label={label}>
                  {names.map((name, i) => <button key={name} disabled={!preferencesReady} aria-pressed={prefs[key] === values[i]}
                    className={prefs[key] === values[i] ? 'is-active' : ''} onClick={() => changePrefs({ [key]: values[i] })}>{name}</button>)}
                </div>
              </div>)}
            <label className="pref"><span>固定展开侧栏<small className="compact-rail-note">窗口较窄时自动收起</small></span><input type="checkbox" role="switch" checked={sidebarPinned} disabled={savingSidebar} onChange={toggleSidebarPin} /></label>
            <label className="pref">原始日志自动换行<input type="checkbox" role="switch" checked={prefs.wrap} disabled={!preferencesReady} onChange={e => changePrefs({ wrap: e.target.checked })} /></label>
            <div className="pref"><span>快捷键</span><small className="muted">Ctrl + O 导入　 Ctrl + K 查 Xid　 Esc 返回</small></div>
            <div className="pref">
              <button className="link-btn" onClick={() => setModal('update')}><Icon name="refresh" />软件与资料版本{hasAppUpdate && ' · 有更新'}</button>
              <button className="link-btn" disabled={!preferencesReady || savingSidebar} onClick={() => {
                changePrefs(defaults);
                if (!sidebarPinned) toggleSidebarPin();
              }}>恢复默认</button>
            </div>
          </div>
        </ModalFrame>
      )}

      {drawer.open && <LogDrawer
        key={currentId}
        open={drawer.open}
        report={report}
        targetLine={drawer.line}
        onClose={() => setDrawer((d) => ({ ...d, open: false }))}
        onOpenFullReader={openFullReaderAt}
        onNotify={notify}
      />}

      {modal === 'import' && (
        <ImportModal
          initialFiles={importFiles}
          onClose={() => { setImportFiles(null); setModal(null); }}
          onImported={async (id) => {
            if (await refreshCases(id)) {
              setHistory(['overview']);
              notify('日志导入完成');
            }
          }}
          onInterrupted={refreshCases}
          onNotify={notify}
        />
      )}

      {modal === 'reports' && (
        <ReportsModal
          cases={cases}
          currentId={currentId}
          onSelect={async id => { if (await loadCase(id)) setHistory(['overview']); }}
          onCompare={id => { setBaseId(id); setPage('compare'); setModal(null); }}
          onDelete={handleDeleteCases}
          onReparse={handleReparse}
          onClose={() => setModal(null)}
        />
      )}

      {modal === 'update' && (
        <UpdateModal
          appVersion={APP_VERSION}
          online={online}
          knowledgeStatus={knowledgeStatus}
          checking={checkingUpdates}
          onCheck={checkUpdates}
          onOnlineAction={handleOnlineAction}
          onKnowledgeAction={handleKnowledgeAction}
          onClose={() => setModal('prefs')}
        />
      )}

      {compareSource && (
        <CompareSourceModal data={compareSource} onClose={() => setCompareSource(null)} />
      )}

      {toast && <div className="toast" role="status">{toast}</div>}
    </div>
  );
}
