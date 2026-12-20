const metaContent = (name, fallback = '') =>
  document.querySelector(`meta[name="${name}"]`)?.getAttribute('content') || fallback;

export const LOCAL_TOKEN = metaContent('local-token', '');
export const APP_VERSION = metaContent('app-version', '2.0.3');

export async function apiRequest(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (LOCAL_TOKEN) headers.set('X-Local-Token', LOCAL_TOKEN);
  const res = await fetch(path, { ...options, headers });
  const ctype = res.headers.get('content-type') || '';
  const data = ctype.includes('application/json') ? await res.json() : await res.text();
  if (!res.ok) {
    const msg = typeof data === 'object' && data?.error ? data.error : `请求失败 (${res.status})`;
    const err = new Error(msg);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

export async function postJson(path, body) {
  return apiRequest(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export async function waitForLog(caseId, { signal, retry = false } = {}) {
  const path = `/api/log/meta?id=${encodeURIComponent(caseId)}`;
  let meta = await apiRequest(path + (retry ? '&retry=1' : ''), { signal });
  while (meta.state === 'indexing') {
    await new Promise((resolve) => setTimeout(resolve, 250));
    meta = await apiRequest(path, { signal });
  }
  if (meta.state !== 'ready') throw new Error(meta.message || '原日志读取失败');
  return meta;
}

export function uploadWithProgress(url, blobOrFile, onProgress, signal) {
  return new Promise((resolve, reject) => {
    signal?.throwIfAborted();
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url, true);
    if (LOCAL_TOKEN) xhr.setRequestHeader('X-Local-Token', LOCAL_TOKEN);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) {
        onProgress(e.loaded, e.total);
      }
    };
    xhr.onload = () => {
      let parsed = {};
      try { parsed = JSON.parse(xhr.responseText || '{}'); } catch {}
      if (xhr.status >= 200 && xhr.status < 300) resolve(parsed);
      else reject(new Error(parsed.error || `上传失败 (${xhr.status})`));
    };
    xhr.onerror = () => reject(new Error('网络连接中断'));
    xhr.onabort = () => reject(new Error('已取消'));
    const abort = () => xhr.abort();
    signal?.addEventListener('abort', abort, { once: true });
    xhr.onloadend = () => signal?.removeEventListener('abort', abort);
    xhr.send(blobOrFile);
  });
}

function downloadBlob(filename, blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return true;
}

export async function saveTextFile(filename, content, mime = 'text/plain;charset=utf-8') {
  if (window.pywebview) {
    if (!window.pywebview.api?.save_text) throw new Error('保存窗口尚未就绪，请重试');
    return window.pywebview.api.save_text(filename, content);
  }
  // The desktop writer adds the BOM itself. Excel needs it for UTF-8 CSV.
  const parts = filename.endsWith('.csv') ? ['\uFEFF', content] : [content];
  return downloadBlob(filename, new Blob(parts, { type: mime }));
}

export async function saveOriginalLog(report) {
  if (!report?.id) throw new Error('请选择报告后再导出');
  const filename = 'GPU原始日志.txt';
  const expected = report.contentSha256 || '';
  if (window.pywebview) {
    if (!window.pywebview.api?.save_original) throw new Error('保存窗口尚未就绪，请重试');
    return window.pywebview.api.save_original(report.id, expected);
  }
  let handle;
  if (window.showSaveFilePicker) {
    try {
      handle = await window.showSaveFilePicker({
        suggestedName: filename,
        types: [{ description: '原始日志', accept: { 'text/plain': ['.txt'] } }],
      });
    } catch (err) {
      if (err.name === 'AbortError') return false;
      throw err;
    }
  }
  const params = new URLSearchParams({ id: report.id, sha256: expected });
  const response = await fetch('/api/log/export?' + params, {
    headers: { 'X-Local-Token': LOCAL_TOKEN },
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(error?.error || '读取原始日志失败');
  }
  if (handle) {
    const writer = await handle.createWritable();
    // pipeTo closes on success and aborts rather than committing partial output.
    await response.body.pipeTo(writer);
    return true;
  }
  // Browsers without writable streams can still download small logs, but never
  // buffer the entire source of an unbounded or large report in the web view.
  const size = response.headers.get('Content-Length');
  if (!size || !/^\d+$/.test(size) || Number(size) > 16 * 1024 * 1024) {
    await response.body.cancel();
    throw new Error('当前浏览器不支持大文件流式保存，请用桌面版、Edge 或 Chrome 导出原始日志');
  }
  return downloadBlob(filename, await response.blob());
}

export async function copyToClipboard(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}
