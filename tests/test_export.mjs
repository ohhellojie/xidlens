import assert from 'node:assert/strict';

// The desktop bridge and browser download fallback must not proxy large log
// bytes through JS strings or include the session token in a download URL.
const fetchOriginal = globalThis.fetch;
const report = { id: 'a'.repeat(32), contentSha256: 'b'.repeat(64) };
globalThis.document = { querySelector: () => ({ getAttribute: () => 'test-local-token' }) };
globalThis.window = {};
try {
  const { saveOriginalLog, saveTextFile } = await import('../frontend/src/lib/api.js');
  const calls = [];
  window.pywebview = { api: { save_original: (...args) => { calls.push(args); return false; } } };
  assert.equal(await saveOriginalLog(report), false);
  assert.deepEqual(calls, [[report.id, report.contentSha256]]);
  delete window.pywebview;

  let requested = false;
  globalThis.fetch = async (path, options) => {
    requested = true;
    assert.equal(path, '/api/log/export?id=' + report.id + '&sha256=' + report.contentSha256);
    assert.equal(options.headers['X-Local-Token'], 'test-local-token');
    return new Response(new Uint8Array([0, 255, 13, 10]));
  };
  window.showSaveFilePicker = async () => { throw new DOMException('cancelled', 'AbortError'); };
  assert.equal(await saveOriginalLog(report), false);
  assert.equal(requested, false);

  const saved = [];
  let committed = false;
  window.showSaveFilePicker = async ({ suggestedName }) => {
    assert.equal(suggestedName, 'GPU原始日志.txt');
    return { createWritable: () => new WritableStream({
      write: chunk => saved.push(...chunk), close: () => { committed = true; },
    }) };
  };
  assert.equal(await saveOriginalLog(report), true);
  assert.deepEqual(saved, [0, 255, 13, 10]);
  assert.equal(committed, true);
  committed = false;
  globalThis.fetch = async () => Response.json({ error: '原日志已变更' }, { status: 400 });
  await assert.rejects(saveOriginalLog(report), /原日志已变更/);
  assert.equal(committed, false);

  delete window.showSaveFilePicker;
  let cancelled = false;
  globalThis.fetch = async () => ({
    ok: true, headers: new Headers({ 'Content-Length': String(512 * 1024 * 1024) }),
    body: { cancel: () => { cancelled = true; } },
    blob: () => assert.fail('unexpected full-file buffering'),
  });
  await assert.rejects(saveOriginalLog(report), /大文件/);
  assert.equal(cancelled, true);

  let download;
  document.body = { appendChild: a => { download = a; } };
  document.createElement = () => ({ click() {}, remove() {} });
  assert.equal(await saveTextFile('GPU设备清单.csv', '设备,SN', 'text/csv'), true);
  const bytes = await (await fetchOriginal(download.href)).arrayBuffer();
  assert.deepEqual(Buffer.from(bytes), Buffer.from('\uFEFF设备,SN'));
} finally {
  delete globalThis.window;
  delete globalThis.document;
  globalThis.fetch = fetchOriginal;
}
