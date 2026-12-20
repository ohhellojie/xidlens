"""Exercise the desktop web UI against an isolated local service using only synthetic logs."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def service(preview, bilingual=False, executable=None):
    command = [ROOT / 'dist/preview/XidLens.exe'] if preview else [sys.executable, ROOT / 'app/main.py']
    if bilingual:
        command = [ROOT / 'dist/bilingual/XidLens.exe']
    if executable:
        command = [executable.resolve(strict=True)]
    with tempfile.TemporaryDirectory() as directory:
        runtime = Path(directory)
        (runtime / 'updates').mkdir()
        (runtime / 'updates/settings.json').write_text('{"automatic":false}', encoding='utf-8')
        session = runtime / 'session.json'
        process = subprocess.Popen([*command, '--no-browser'], cwd=ROOT,
                                   env=dict(os.environ, GPU_LOG_DATA_DIR=directory))
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    url = json.loads(session.read_text(encoding='utf-8'))['url']
                except (OSError, json.JSONDecodeError):
                    time.sleep(.1)
                    continue
                if not re.fullmatch(r'http://127\.0\.0\.1:\d+/', url):
                    raise ValueError('Unexpected local service address')
                break
            else:
                raise RuntimeError('Local service did not start')
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(url, timeout=5) as response:
                token = re.search(r'name="local-token" content="([^"]+)"', response.read().decode())[1]
            try:
                yield url
            finally:
                request = urllib.request.Request(url + 'api/stop', data=b'', headers={'X-Local-Token': token})
                with opener.open(request, timeout=5):
                    pass
                process.wait(timeout=15)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


def exercise(page, url):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.set_default_timeout(10000)

    def button(name):
        return page.get_by_role('button', name=name, exact=True)

    def navigate(name):
        page.locator('.nav-item').filter(has_text=name).click()

    # Keep copy checks isolated from the user's clipboard.
    page.add_init_script("""
        window.showSaveFilePicker = undefined;
        Object.defineProperty(navigator, 'clipboard', {
            value: {writeText: async text => { window.copied = text; }}
        });
    """)

    def check_copy(label, value):
        button('复制 ' + label).click()
        assert page.evaluate('window.copied') == value

    page.goto(url)
    expect(button('导入日志')).to_have_count(1)
    button('导入日志').click()
    dialog = page.get_by_role('dialog')
    expect(dialog.get_by_role('button', name='关闭')).to_have_count(1)
    expect(button('取消导入')).to_have_count(0)
    # Keep the upload pending to exercise cancellation before the parser finishes.
    blocked = []
    page.route('**/api/import?*', lambda route: blocked.append(route))
    button('八卡示例').click()
    expect(button('取消导入')).to_have_count(1)
    expect(dialog.get_by_role('button')).to_have_count(1)
    button('取消导入').click()
    expect(dialog).to_have_count(0)
    for route in blocked:
        route.abort()
    page.unroute('**/api/import?*')
    button('导入八卡示例').click()
    expect(page.locator('.overview h1')).to_contain_text('3 次疑似故障')
    expect(page.locator('.incident-row').first).to_contain_text('+3.825 秒')
    button('按类型').click()
    expect(page.locator('.overview h1')).to_contain_text('19 条 Xid 记录，涉及 3 张 GPU')
    expect(page.locator('.focus-device')).to_contain_text('GPU 5')
    expect(page.locator('.focus-device')).to_contain_text('7 条')
    expect(page.locator('.focus-device')).to_contain_text('DEMO-GPU-08005')
    check_copy('服务器 SN', 'DEMO-SERVER-008')
    check_copy('GPU SN', 'DEMO-GPU-08005')
    check_copy('UUID', 'GPU-SAMPLE-08-005')
    expect(page.locator('button.ivrow')).to_have_count(8)
    page.locator('button.ivrow').nth(2).click()
    expect(page.locator('.focus-device')).to_contain_text('GPU 2')
    check_copy('UUID', 'GPU-SAMPLE-08-002')
    page.locator('button.ivrow').nth(5).click()
    page.locator('.fact').filter(has_text='易失未纠正 ECC').click()
    expect(page.locator('.drawer-line.is-hl')).to_contain_text('DRAM Uncorrectable : 3')
    page.keyboard.press('Escape')
    button('查看原文').click()
    expect(page.locator('.excerpt')).to_have_count(7)
    page.keyboard.press('Escape')
    page.locator('.bycard button').first.click()
    expect(page.locator('.events-log button.matched')).to_have_count(4)
    check_copy('GPU SN', 'DEMO-GPU-08005')
    button('筛选设备').click()
    expect(page.get_by_role('menuitemradio', checked=True)).to_contain_text('GPU 5')
    page.keyboard.press('Escape')
    expect(button('筛选设备')).to_be_focused()
    guide = page.locator('.events-guide > details')
    expect(guide.locator('.section-block').first).not_to_be_visible()
    guide.locator('summary').click()
    expect(guide.locator('.section-block').first).to_be_visible()
    index = json.loads((ROOT/'app/knowledge/xid.json').read_bytes())['content']
    for label, lang in [('中文', 'cn'), ('English', 'en'), ('中文', 'cn')]:
        guide.get_by_role('button', name=label, exact=True).click()
        expect(guide).to_contain_text(index[lang]['codes']['48']['description'][:42])
    guide.locator('summary').click()
    button('查看前后文').click()
    expect(page.locator('.events-log button:not(.matched)').first).to_be_visible()
    page.locator('.events-log button.matched').first.click()
    expect(page.locator('.log-row.current')).to_contain_text('Double Bit ECC')
    page.keyboard.press('Control+g')
    expect(page.locator('#jump-input')).to_be_focused()
    page.keyboard.type('142')
    page.keyboard.press('Enter')
    expect(page.locator('.log-row.current')).to_have_attribute('data-line', '142')
    page.keyboard.press('Control+f')
    page.keyboard.type('Double Bit')
    expect(page.locator('.match-count')).to_contain_text('4')
    button('专注阅读').click()
    page.keyboard.press('Escape')
    expect(page.locator('.reader-title')).to_be_visible()
    button('返回').click()
    expect(page.locator('.events-log button:not(.matched)').first).to_be_visible()
    button('查看 Xid 48').click()
    expect(page.locator('.doc-article h1')).to_contain_text('48')
    page.get_by_label('搜索 Xid', exact=True).fill('79')
    button('未使用').click()
    expect(page.locator('.doc-reader')).to_contain_text('未找到匹配')
    button('已定义').click()
    button('查看 Xid 154').click()
    expect(page.locator('.doc-article h1')).to_contain_text('154')
    navigate('排查手册')
    expect(page.locator('.doc-article')).to_be_visible()
    page.locator('.doc-row').filter(has_text='GPU 节点分流流程').click()
    expect(page.locator('.manual-figure')).to_have_count(3)
    page.get_by_label(re.compile('^放大查看流程图：图 1')).click()
    expect(page.locator('.diagram-modal svg').first).to_be_visible()
    page.keyboard.press('Escape')
    button('English').click()
    expect(page.locator('.doc-article h1')).to_contain_text('GPU Node Triage Flowcharts')
    button('中文').click()
    expect(page.locator('.doc-article h1')).to_contain_text('GPU 节点分流流程')
    navigate('设备清单')
    expect(page.locator('.device-server')).to_contain_text('DEMO-SERVER-008')
    expect(page.locator('.device-server')).to_contain_text('2026-09-24 15:13:51 CST')
    for query in ['DEMO-GPU-08002', 'SAMPLE-08-002', '0000:4b:00.0']:
        page.get_by_label('搜索 GPU').fill(query)
        expect(page.locator('button.device-row')).to_have_count(1)
        expect(page.locator('button.device-row')).to_contain_text('DEMO-GPU-08002')
        check_copy('UUID', 'GPU-SAMPLE-08-002')
    page.get_by_label('搜索 GPU').fill('')
    button('仅有事件').click()
    expect(page.locator('button.device-row')).to_have_count(3)
    page.locator('.hw-split aside').get_by_text('连接拓扑').click()
    expect(page.locator('button.topo-leaf')).to_have_count(8)
    expect(page.locator('.topo-notice')).to_have_count(0)
    expect(page.locator('.topo-leaf[aria-pressed=true]')).to_contain_text('GPU 5')
    check_copy('UUID', 'GPU-SAMPLE-08-005')
    button('PCIe 连接树').click()
    expect(page.locator('.tree-row.is-selected .fault-text')).to_have_count(0)
    button('互联矩阵').click()
    expect(page.locator('.matrix-cell button')).to_have_count(64)
    for index, extension in enumerate(['csv', 'json', 'txt']):
        button('导出').click()
        expect(page.locator('.export-option')).to_have_count(3)
        expect(page.locator('.modal-body')).not_to_contain_text('摘要')
        with page.expect_download() as download:
            page.locator('.export-option').nth(index).click()
        assert download.value.suggested_filename.endswith(extension)
        content = download.value.path().read_text(encoding='utf-8-sig')
        if extension == 'txt':
            assert content == (ROOT / 'frontend/src/demo-eight.txt').read_text(encoding='utf-8')
        elif extension == 'json':
            assert len(json.loads(content)['events']) == 19
        else:
            assert 'GPU-SAMPLE-08-005' in content
    button('导入日志').click()
    button('八卡基准').click()
    expect(page.locator('.overview h1')).to_contain_text('1 条 Xid')
    navigate('报告对比')
    button('选择基准报告').click()
    expect(page.get_by_role('menuitemradio', checked=True)).to_contain_text('8GPU-demo')
    page.keyboard.press('Escape')
    expect(page.locator('.comparison-page')).to_be_visible()
    button('交换报告').click()
    expect(page.locator('.comparison-filter b')).to_contain_text('8GPU-demo')
    page.locator('button.comparison-row').filter(has_text='累计未纠正 ECC').first.click()
    expect(page.locator('.compare-highlight')).to_have_count(2)
    button('选择原文对照字段').click()
    expect(page.get_by_role('menuitemradio', checked=True)).to_contain_text('累计未纠正 ECC')
    page.keyboard.press('Escape')
    expect(button('选择原文对照字段')).to_be_focused()
    button('选择原文对照字段').click()
    page.get_by_role('menuitemradio', name='易失未纠正 ECC').click()
    expect(page.locator('.compare-highlight').last).to_contain_text('Uncorrectable : 3')
    page.keyboard.press('Escape')
    button('导入日志').click()
    button('三卡示例').click()
    expect(page.locator('.focus-device')).to_contain_text('型号待核实')
    page.locator('.mismatch').first.click()
    button('第 42 行').click()
    expect(page.locator('.drawer-line.is-hl')).to_contain_text('NVIDIA H100')
    search = page.get_by_label('搜索日志', exact=True)
    search.fill('GPU-DEMO-003')
    for key, line in [('Enter', '43'), ('Shift+Enter', '33')]:
        search.press(key)
        expect(page.locator('.drawer-line.is-hl')).to_have_attribute('data-ln', line)
    page.locator('.log-drawer').get_by_text('原始日志').click()
    expect(page.locator('.log-row.current')).to_have_attribute('data-line', '33')
    page.set_viewport_size({'width': 860, 'height': 600})
    button('偏好设置').click()
    button('软件与资料版本').click()
    expect(button('单独检查')).to_have_count(0)
    expect(page.get_by_text('已内置，随软件更新', exact=True)).to_be_visible()
    checks = []
    def capture_check(route):
        checks.append(route.request.url.removeprefix(url))
        route.fulfill(json={'app': {'state': 'current'}, 'settings': {'automatic': False}})
    page.route('**/api/online/check-*', capture_check)
    page.route('**/api/knowledge/**', capture_check)
    with page.expect_request('**/api/online/check-app'):
        button('检查软件更新').click()
    expect(button('检查软件更新')).to_be_enabled()
    assert checks == ['api/online/check-app'], checks
    page.unroute('**/api/online/check-*')
    page.unroute('**/api/knowledge/**')
    page.locator('.license-info > summary').click()
    expect(page.get_by_label('AGPL 许可全文')).to_contain_text('GNU AFFERO GENERAL PUBLIC LICENSE')
    page.locator('.license-info details summary').click()
    expect(page.get_by_label('第三方声明')).to_contain_text('AGPL-3.0-only')
    page.keyboard.press('Escape')
    if not button('深色').is_visible():
        button('偏好设置').click()
    button('深色').click()
    button('紧凑').click()
    page.get_by_label('原始日志自动换行').uncheck()
    page.keyboard.press('Escape')
    expect(button('换行')).to_have_attribute('aria-pressed', 'false')
    page.reload()
    expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
    expect(page.locator('.shell')).to_have_class(re.compile('dense'))
    button('偏好设置').click()
    button('恢复默认').click()
    page.keyboard.press('Escape')
    page.keyboard.press('Control+o')
    upload = page.locator('input[type=file]')
    upload.set_input_files({'name': 'notes.txt', 'mimeType': 'text/plain', 'buffer': b'ordinary notes'})
    expect(page.locator('.modal-box [role=alert]')).to_contain_text('未识别到')
    demo = (ROOT / 'app/demo.txt').read_text(encoding='utf-8').splitlines()
    lines = demo[:44] + [f'[ {i}.123] NVRM: Xid (PCI:0000:c1:00): 79, event-{i}.' for i in range(1, 604)]
    upload.set_input_files({'name': 'stress.log', 'mimeType': 'text/plain', 'buffer': '\n'.join(lines).encode()})
    expect(page.locator('.overview h1')).to_contain_text('603')
    navigate('事件分析')
    button('按时间顺序').click()
    button('末页').click()
    expect(page.locator('.events-log')).to_contain_text('event-601.')
    page.locator('button.events-row').last.click()
    expect(page.locator('.events-log')).to_contain_text('event-603.')
    button('切换报告').click()
    expect(page.get_by_role('menuitemradio', checked=True)).to_contain_text('stress.log')
    page.keyboard.press('Home')
    page.keyboard.press('ArrowDown')
    page.keyboard.press('Enter')
    expect(page.locator('.events-log')).to_contain_text('fallen off the bus')
    button('切换报告').click()
    page.get_by_role('menuitem', name='报告管理', exact=True).click()
    page.get_by_label('选择 stress.log').check()
    button('删除所选 (1)').click()
    button('确认删除 (1)').click()
    expect(page.locator('.modal-box tbody tr')).to_have_count(3)
    page.keyboard.press('Escape')
    expect(page.locator('.workspace-foot')).to_contain_text('3 份')
    # Verify complete values, missing identifiers and conflicting samples in a narrow window.
    uid = 'GPU-12345678-abcd-4000-8000-000000000005'
    system_id = '12345678-abcd-45df-aabb-dede11223344'
    sample = (ROOT / 'frontend/src/demo-eight.txt').read_text(encoding='utf-8')
    sample = sample.replace('*** lspci', f'    UUID: {system_id}\n*** lspci')
    sample = sample.replace('GPU-SAMPLE-08-005', uid)
    sample = sample.replace('    Serial Number : DEMO-GPU-08000\n', '')
    sample = sample.replace('    Serial Number : DEMO-GPU-08002',
                            '    Serial Number : DEMO-GPU-08002\n    Serial Number : DEMO-GPU-09002')
    button('导入日志').click()
    pending = []
    page.route('**/api/case/*', lambda route: pending.append(route))
    upload.set_input_files({'name': 'identity.log', 'mimeType': 'text/plain', 'buffer': sample.encode()})
    expect(page.get_by_text('正在打开报告', exact=True)).to_be_visible()
    expect(page.locator('.overview')).to_have_count(0)
    page.keyboard.press('Escape')
    expect(page.locator('.modal-box')).to_be_visible()
    assert pending
    pending.pop().continue_()
    page.unroute('**/api/case/*')
    expect(button('切换报告')).to_contain_text('identity.log')
    expect(page.locator('.overview')).to_be_visible()
    navigate('设备清单')
    check_copy('服务器 UUID', system_id)
    page.get_by_label('搜索 GPU').fill('abcd-4000')
    check_copy('UUID', uid)
    expect(page.locator('.device-identity')).to_contain_text(uid)
    page.get_by_label('搜索 GPU').fill('DEMO-GPU-09002')
    expect(page.locator('.device-conflict')).to_contain_text('DEMO-GPU-08002')
    expect(button('复制 GPU SN')).to_have_count(0)
    page.get_by_label('搜索 GPU').fill('GPU-SAMPLE-08-000')
    expect(page.locator('.device-identity')).to_contain_text('GPU-SAMPLE-08-000')
    expect(page.locator('.device-identity')).not_to_contain_text('GPU SN')
    expect(button('复制 GPU SN')).to_have_count(0)
    # Reproduce mixed five- and six-digit line numbers without using a customer log.
    records = [''] * 100002
    records[0] = 'NVIDIA bug report log file'
    records[1] = 'NVIDIA-SMI has failed'
    for index in (50747, 100001):
        records[index] = f'[ {index}.001] NVRM: Xid (PCI:0000:21:00): 120, ' + 'synthetic' * 25
    button('导入日志').click()
    upload.set_input_files({'name': 'line-numbers.log', 'mimeType': 'text/plain',
                            'buffer': '\n'.join(records).encode()})
    expect(page.locator('.overview')).to_be_visible()
    expect(page.locator('.overview')).not_to_contain_text('未采集')
    navigate('设备清单')
    expect(page.locator('.device-labels')).not_to_contain_text('ECC')
    expect(page.locator('.device-identity, .memory-readings')).to_have_count(0)
    expect(page.locator('.device-server')).to_be_hidden()
    navigate('事件分析')
    smi = page.locator('button.events-row').filter(has_text='nvidia-smi')
    assert smi.inner_text().count('nvidia-smi') == 1
    page.locator('button.events-row').filter(has_text='Xid 120').click()
    expect(page.locator('.events-log .matched > span')).to_have_text(['50748', '100002'])
    for width, height in [(860, 600), (1280, 800)]:
        page.set_viewport_size({'width': width, 'height': height})
        offsets = page.locator('.events-log button.matched').evaluate_all('''rows => rows.map(row => {
            const range = document.createRange();
            range.selectNodeContents(row.querySelector('span'));
            const start = row.getBoundingClientRect().left;
            return [range.getBoundingClientRect().left - start,
                    row.querySelector('code').getBoundingClientRect().left - start,
                    row.scrollWidth - row.clientWidth];
        })''')
        assert all(left >= 14 and overflow <= 1 for left, _, overflow in offsets), offsets
        assert abs(offsets[0][1] - offsets[1][1]) < 1, offsets
    page.locator('.events-log button.matched').last.click()
    expect(page.locator('.log-row.current')).to_have_attribute('data-line', '100002')
    # One crash sequence copied into two kernel log sections.
    messages = [
        'Xid (PCI:0000:41:00): 120, pid=987, GSP exception',
        'Reported by demo @ ts:12345678',
        'register dump',
        'RPC response sequence 123456',
        'Xid (PCI:0000:41:00): 154, GPU recovery action changed',
    ]
    raw = ['/var/log/dmesg:'] + [f'[10.1234{i}] kernel: NVRM: {m}' for i, m in enumerate(messages)]
    raw += ['journalctl -b -0:'] + ['May 15 11:00:00 demo kernel: NVRM: ' + m for m in messages]
    button('导入日志').click()
    upload.set_input_files({'name': 'mirrors.log', 'mimeType': 'text/plain', 'buffer': '\n'.join(raw).encode()})
    expect(page.locator('.overview h1')).to_contain_text('1 次疑似故障')
    expect(page.locator('.incident-row')).to_contain_text('+0.04 ms')
    button('按类型').click()
    expect(page.locator('.overview h1')).to_contain_text('2 条 Xid 事件')
    button('按过程').click()
    page.locator('.incident-row').click()
    expect(page.locator('button.events-row')).to_have_count(2)
    expect(page.locator('.events-log .matched > span')).to_have_text(['8'])
    button('展开重复原文（1）').click()
    expect(page.locator('.events-log .matched > span')).to_have_text(['8', '2'])
    page.locator('.mirror-evidence button').last.click()
    expect(page.locator('.log-row.current')).to_have_attribute('data-line', '2')
    button('返回').click()
    button('导入日志').click()
    records = []
    for i in range(7):
        records.extend([f'[{i+1}.100] NVRM: Xid (PCI:0000:41:00): 120, pid={i+1}, GSP exception',
                        f'[{i+1}.103] NVRM: Xid (PCI:0000:41:00): 154, GPU recovery action changed'])
    upload.set_input_files({'name': 'incidents.log', 'mimeType': 'text/plain', 'buffer': '\n'.join(records).encode()})
    expect(page.locator('.overview h1')).to_contain_text('7 次疑似故障')
    button('再看 2 次').click()
    page.locator('.incident-row').last.click()
    expect(page.locator('.events-log')).to_contain_text('pid=7')
    expect(button('下一次')).to_be_disabled()
    button('上一次').click()
    expect(page.locator('.events-log')).to_contain_text('pid=6')
    page.locator('button.events-row').last.click()
    expect(page.locator('.events-log .matched > span')).to_have_text(['12'])
    button('全部事件').click()
    expect(page.locator('.events-log .matched > span')).to_have_text(['12'])
    button('查看第 6 次故障经过').click()
    expect(page.locator('.events-log .matched > span')).to_have_text(['12'])
    button('下一次').click()
    expect(page.locator('.events-log')).to_contain_text('pid=7')

    # Multi-step processes without a recovery action. Keep the unpaired Xid 79.
    button('导入日志').click()
    raw = [
        '[10.100] NVRM: Xid (PCI:0000:41:00): 48, Double Bit ECC',
        '[10.102] NVRM: Xid (PCI:0000:41:00): 171, DRAM',
        '[10.103] NVRM: Xid (PCI:0000:42:00): 119, GSP RPC timeout',
        '[10.108] NVRM: Xid (PCI:0000:41:00): 94, Contained',
        '[10.120] NVRM: Xid (PCI:0000:41:00): 63, Row remapping recorded',
        '[10.134] NVRM: Xid (PCI:0000:42:00): 120, GSP exception',
        '[15.200] NVRM: Xid (PCI:0000:41:00): 79, GPU has fallen off the bus',
    ]
    upload.set_input_files({'name': 'parallel.log', 'mimeType': 'text/plain', 'buffer': '\n'.join(raw).encode()})
    expect(page.locator('.overview h1')).to_contain_text('2 次疑似故障，涉及 2 张 GPU')
    expect(page.locator('.incident-more')).to_contain_text('另有 1 条 Xid')
    expect(page.locator('.incident-row').first).to_contain_text('48 → 171 → 94 → 63')
    page.locator('.incident-row').first.click()
    expect(page.locator('button.events-row strong')).to_have_text(['起点', '+2 ms', '+8 ms', '+20 ms'])
    page.locator('button.events-row').last.click()
    expect(page.locator('.events-log .matched > span')).to_have_text(['5'])
    button('下一次').click()
    expect(page.locator('button.events-row strong')).to_have_text(['起点', '+31 ms'])
    expect(page.locator('.events-log .matched > span')).to_have_text(['3'])
    # Validate register-qualified NVLink matches, a long silence, and a
    # non-fatal power sequence that must not inflate the incident count.
    button('导入日志').click()
    raw = [
        '[1.000] NVRM: Xid (PCI:0000:41:00): 149, NETIR_LINK_DOWN Link 05 (0x00400011 0x00000000)',
        '[61.000] NVRM: Xid (PCI:0000:41:00): 45, Channel cleanup',
        '[70.000] NVRM: Xid (PCI:0000:42:00): 163, timeout event',
        '[80.000] NVRM: Xid (PCI:0000:42:00): 162, Re-engaged',
        '[100.000] NVRM: Xid (PCI:0000:41:00): 119, GSP RPC timeout',
        '[280.001] NVRM: Xid (PCI:0000:41:00): 120, GSP exception',
    ]
    upload.set_input_files({'name': 'policy.log', 'mimeType': 'text/plain', 'buffer': '\n'.join(raw).encode()})
    expect(page.locator('.overview h1')).to_contain_text('1 次疑似故障')
    expect(page.locator('.incident-row')).to_contain_text('+60 秒')
    page.locator('.incident-row').click()
    page.locator('details.incident-basis summary').click()
    expect(page.locator('details.incident-basis')).to_contain_text('第 30 条')
    button('全部事件').click()
    page.locator('button.events-row').filter(has_text='Xid 163').click()
    page.locator('.events-guide > details > summary').click()
    expect(page.locator('.events-guide .incident-basis')).to_contain_text('第 55 条')
    button('Xid 162 · 第 4 行').click()
    expect(page.locator('.events-log .matched > span')).to_have_text(['4'])

    # Cross-GPU evidence and per-GPU policies remain independently accessible.
    button('导入日志').click()
    raw = [
        '[10.000] NVRM: Xid (PCI:0000:41:00): 48, Double Bit ECC',
        '[10.002] NVRM: Xid (PCI:0000:41:00): 171, DRAM',
        '[10.003] NVRM: Xid (PCI:0000:42:00): 94, Contained',
        '[10.004] NVRM: Xid (PCI:0000:43:00): 95, Uncontained',
        '[10.008] NVRM: Xid (PCI:0000:41:00): 63, Row remapping recorded',
        '[300.000] NVRM: Xid (PCI:0000:42:00): 137, NVLink peer access',
        '[300.002] NVRM: Xid (PCI:0000:43:00): 178, Remote translation poison',
        '[701.101] nvidia-nvswitch3: SXid (PCI:0000:c1:00.0): 22003, Fatal, Link 12 test',
        '[701.110] NVRM: Xid (PCI:0000:41:00): 74, NVLink error',
    ]
    upload.set_input_files({'name': 'peers.log', 'mimeType': 'text/plain', 'buffer': '\n'.join(raw).encode()})
    expect(page.locator('.overview h1')).to_contain_text('2 次疑似故障，涉及 3 张 GPU')
    expect(page.locator('.incident-more')).to_contain_text('另有 1 条 Xid')
    page.locator('.incident-row').first.click()
    expect(page.locator('.peer-table button.events-row')).to_have_count(5)
    page.locator('button.events-row').nth(2).click()
    expect(page.locator('.events-log .matched > span')).to_have_text(['3'])
    expect(page.locator('.events-address')).to_contain_text('0000:42:00.0')
    page.locator('details.incident-basis summary').click()
    expect(page.locator('details.incident-basis')).to_contain_text('系统内存')
    button('下一次').click()
    expect(page.locator('.peer-table button.events-row')).to_have_count(2)
    button('全部事件').click()
    page.locator('button.events-row').filter(has_text='Xid 74').click()
    page.locator('.fabric-hint summary').click()
    page.locator('.fabric-hint button').click()
    expect(page.locator('button.events-row.is-selected')).to_contain_text('SXid 22003')
    page.locator('.fabric-hint summary').click()
    page.locator('.fabric-hint button').click()
    expect(page.locator('button.events-row.is-selected')).to_contain_text('Xid 74')

    button('导入日志').click()
    evidence = [
        'Apr 10 10:39:35 demo kernel: NVRM: Xid (PCI:0000:41:00): 79, GPU has fallen off the bus',
        'Apr 10 10:39:35 demo kernel: nvidia-nvswitch3: SXid (PCI:0000:05:00.0): 24007, Fatal, Link 12 test',
        'Apr 10 10:39:36 demo kernel: NVRM: Xid (PCI:0000:42:00): 74, NVLink error',
        'Apr 10 10:39:36 demo kernel: NVRM: Xid (PCI:0000:42:00): 74, NVLink error',
        'Apr 10 10:39:36 demo kernel: NVRM: Xid (PCI:0000:43:00): 45, Channel cleanup',
        '[Apr 10 2026 10:39:35] [ERROR] [tid 7] detected NVSwitch fatal error 24007 on NodeId 0 on NVSwitch pci bus id 00000000:05:00.0 physical id 0 port 12',
    ]
    upload.set_input_files({'name': 'node.log', 'mimeType': 'text/plain', 'buffer': '\n'.join(evidence).encode()})
    expect(page.locator('.overview h1')).to_contain_text('1 段跨卡线索')
    expect(page.locator('.incident-row')).to_contain_text('Fabric Manager 记录吻合')
    page.locator('.incident-row').click()
    expect(page.locator('.peer-table button.events-row')).to_have_count(2)
    page.locator('.peer-table button.events-row').last.click()
    expect(page.locator('.events-log .matched > span')).to_have_text(['3'])
    button('展开全部 4 条').click()
    expect(page.locator('.peer-table button.events-row')).to_have_count(4)
    expect(page.locator('.events-log .matched > span')).to_have_text(['3'])
    button('仅看关键事件').click()
    page.locator('details.incident-basis summary').first.click()
    button('Fabric Manager · 第 6 行').click()
    expect(page.locator('.log-row.current')).to_have_attribute('data-line', '6')
    button('返回').click()
    button('全部事件').click()
    expect(page.locator('.events-log .matched > span')).to_have_text(['3'])

    button('导入日志').click()
    device_id = 'GPU-12345678-1234-1234-1234-123456789000'
    mapped = [
        'Apr 10 10:39:35 demo kernel: NVRM: GPU at PCI:0000:42:00: ' + device_id,
        *evidence[:2],
        'Apr 10 10:39:36 demo kernel: NVRM: Xid (PCI:0000:42:00): 74, NVLink: fatal error detected on link 0(0x0, 0x0)',
        '/usr/bin/nvidia-smi nvlink --remotelinkinfo',
        'GPU 7: NVIDIA Example (UUID: ' + device_id + ')',
        '  Link 0: Remote Device 00000000:05:00.0: Link 12',
    ]
    upload.set_input_files({'name': 'ports.log', 'mimeType': 'text/plain', 'buffer': '\n'.join(mapped).encode()})
    expect(page.locator('.incident-row')).to_contain_text('两端告警')
    page.locator('.incident-row').click()
    page.locator('.where > summary').click()
    expect(page.locator('.where')).to_contain_text('05:00.0 · Link 12')
    button('映射 · 7').click()
    expect(page.locator('.log-row.current')).to_have_attribute('data-line', '7')
    # Match seven-card references with different holes. Cover the actual
    # import -> cache -> reopen -> UI path, not just the resolver.
    button('返回').click()
    for machine in (1, 2, 3):
        raw = [f'Date: Mon Jan {machine} 11:00:00 UTC 2026',
               '[    0.000000] DMI: Example Compute HX8/Compute HX8, BIOS 1.3 01/02/2026']
        cards = []
        for i, slot in enumerate([4, 1, 7, 5, 6, 8, 3, 2]):
            if (machine == 1 and i == 1) or (machine == 2 and i == 2):
                continue
            u, d, g = [f'{16*i+x:02x}' for x in (1, 2, 3)]
            raw += [
                f'[  1.0] pci 0000:{u}:00.0: [1000:c030] type 01 class 0x060400 PCIe Switch Upstream Port',
                f'[  1.1] pci 0000:{u}:00.0: PCI bridge to [bus {d}-{g}]',
                f'[  1.2] pci 0000:{d}:00.0: [1000:c030] type 01 class 0x060400 PCIe Switch Downstream Port',
                f'[  1.3] pci 0000:{d}:00.0: PCI bridge to [bus {g}]',
                f'[  1.4] pci 0000:{g}:00.0: [10de:2901] type 00 class 0x030200 PCIe Endpoint',
                f'[  1.5] pcieport 0000:{d}:00.0: pciehp: Slot #{10+i} AttnBtn-']
            cards += [f'GPU 00000000:{g}:00.0', '    Product Name : NVIDIA B200',
                      f'    GPU UUID : GPU-12345678-aaaa-bbbb-cccc-{machine:010x}{i:02x}']
            if machine != 3:
                cards += ['    Platform Info', f'        Module Id : {slot}']
        button('导入日志').click()
        upload.set_input_files({'name': f'layout-{machine}.log', 'mimeType': 'text/plain',
                                'buffer': '\n'.join([*raw, 'Attached GPUs : ' + str(8 if machine == 3 else 7), *cards]).encode()})
        expect(page.locator('.overview')).to_be_visible()
        navigate('设备清单')
        expect(page.locator('.host-location summary')).to_contain_text('槽 10')
    expect(page.locator('.module-position summary').filter(has_text='机型模板')).to_contain_text('可能是模块 4')
    search = page.get_by_role('searchbox', name='搜索 GPU')
    search.fill('0000:13:00.0')
    inferred = page.locator('.module-position summary').filter(has_text='约束推算')
    expect(inferred).to_contain_text('可能是模块 1')
    inferred.click()
    expect(page.get_by_text('已核对 6 个位置', exact=False)).to_be_visible()
    search.clear()
    page.locator('.host-location summary').click()
    page.locator('.host-location button').filter(has_text='0000:02:00.0').click()
    expect(page.locator('.drawer-line.is-hl')).to_have_attribute('data-ln', '6')
    expect(page.locator('.drawer-line.is-hl')).to_contain_text('PCI bridge to [bus 03]')
    page.keyboard.press('Escape')
    for hidden in (1, 2):
        isolated = ['Attached GPUs : 8']
        for i, slot in enumerate([4, 1, 7, 5, 6, 8, 3, 2]):
            isolated += [f'GPU 00000000:{i+32:02x}:00.0', '    Product Name : NVIDIA B300',
                         f'    GPU UUID : GPU-456789ab-aaaa-bbbb-cccc-0000000000{i:02x}']
            if i >= hidden:
                isolated += ['    Platform Info', f'        Module Id : {slot}']
        isolated += ['0000:1e:00.0 PCI bridge [0604]: Example',
                     '    Bus: primary=1e, secondary=1f, subordinate=20',
                     '    Capabilities: [68] Express (v2) Upstream Port',
                     '0000:1f:01.0 PCI bridge [0604]: Example',
                     '    Bus: primary=1f, secondary=20, subordinate=20',
                     '    Capabilities: [68] Express (v2) Downstream Port',
                     '    LnkCap: Port #7, Speed 32GT/s, Width x16',
                     '0000:20:00.0 3D controller [0302]: NVIDIA Corporation Device [10de:3182]']
        button('导入日志').click()
        upload.set_input_files({'name': f'isolated-{hidden}.log', 'mimeType': 'text/plain',
                                'buffer': '\n'.join(isolated).encode()})
        expect(page.locator('.overview')).to_be_visible()
        navigate('设备清单')
        if hidden == 1:
            expect(page.locator('.module-position summary').filter(has_text='单机排除')).to_contain_text('可能是模块 4')
            page.locator('.host-location summary').click()
            page.get_by_role('button', name='端口 7', exact=True).click()
            expect(page.locator('.drawer-line.is-hl')).to_contain_text('LnkCap: Port #7')
            page.keyboard.press('Escape')
        else:
            expect(page.locator('.module-position summary').filter(has_text='待核对')).to_contain_text('模块 1 或 4')
            expect(page.locator('.module-position summary').filter(has_text='可能是模块')).to_have_count(0)
    assert not errors, errors


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    target = parser.add_mutually_exclusive_group()
    target.add_argument('--exe', type=Path, help='Exercise an extracted portable executable')
    target.add_argument('--preview', action='store_true', help='Exercise the local preview executable')
    target.add_argument('--local-bilingual', action='store_true', help='Exercise the local bilingual executable')
    args = parser.parse_args()
    with service(args.preview, args.local_bilingual, args.exe) as url, sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='msedge')
        try:
            exercise(browser.new_page(viewport={'width': 1280, 'height': 800}), url)
        finally:
            browser.close()
    print('UI smoke test passed')
