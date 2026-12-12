# 运行、验证与构建 XidLens

[项目首页](../README.md) · [使用指南](usage.md) · [贡献指南](../CONTRIBUTING.md) · [持续集成配置](../.github/workflows/checks.yml)

## 从源码打开桌面窗口

Windows 需要 Python 3.12 或更高版本和 Microsoft Edge WebView2 Runtime。仓库已包含 [Web 界面构建产物](../app/web)，首次启动可直接使用。以下命令在 PowerShell 中运行，建议使用独立的 Python 虚拟环境。

```powershell
git clone https://github.com/ohhellojie/xidlens.git
cd xidlens
python -m pip install -r requirements-desktop.txt
python app/main.py
```

在窗口中导入 [app/demo.txt](../app/demo.txt)。如果能看到三张 GPU 和第 45、46 行的两条 Xid 79，可以继续[核对样例](usage.md#核对样例中的三张卡)。

源码运行默认写入 `app/runtime/`，便携版写入可执行文件旁的 `runtime/`。要隔离测试数据，可在启动前设置环境变量 `GPU_LOG_DATA_DIR`，指向仓库外可写的独立目录。启动失败时先检查该目录下是否生成了 `startup-error.log`。

## 跟踪一条日志记录

以样例第 45 行为例。若 Xid 79 没有出现在预期位置，先确定解析结果里是否有该事件，再检查界面的筛选和分组。

| 问题 | 从哪里查 |
| --- | --- |
| 窗口怎样连接本机服务？ | [main.py](../app/main.py) 处理启动和单实例逻辑，[desktop.py](../app/desktop.py) 创建 WebView2 窗口，[server.py](../app/server.py) 提供静态页面和本机接口。 |
| PCI 地址、设备和事件怎样关联？ | [gpu_summary_core.py](../app/gpu_summary_core.py) 读取输入，[parser.py](../app/parser.py) 将结果整理为报告。对照 `gpus`、`events` 和原文行号。 |
| 状态与拓扑从哪里来？ | [diagnostics.py](../app/diagnostics.py) 处理检查项和拓扑，[structured_events.py](../app/structured_events.py) 处理结构化诊断数据。 |
| 为什么同一事件在两个视图里显示不同？ | 查看 [ErrorsView.jsx](../frontend/src/views/ErrorsView.jsx) 的聚合与时间视图，以及 [analysis.js](../frontend/src/lib/analysis.js) 中的分析和配对逻辑。 |
| 点击行号后如何回到原文？ | 从 [LogDrawer.jsx](../frontend/src/components/LogDrawer.jsx) 跟到[完整日志阅读器](../frontend/src/reader)和 [log_reader.py](../app/log_reader.py)。 |

无需打开窗口即可验证样例。以下命令从仓库根目录运行，预期第 45、46 行均输出 `79 0000:c1:00.0`，第 47 行输出 `999 0000:c1:00.0`。

```powershell
python -c "import sys, pathlib; sys.path.insert(0, 'app'); from parser import analyze; r = analyze(pathlib.Path('app/demo.txt'))[0]; print(len(r['gpus'])); [print(e['line'], e['code'], e['address']) for e in r['events']]"
```

## 修改前端与运行测试

[持续集成](../.github/workflows/checks.yml) 在 Windows 和 Ubuntu 使用 Python 3.12、Node.js 24.22.1。先安装 `requirements-desktop.txt` 中适用于当前平台的依赖。在仓库根目录运行测试。

```sh
python -m unittest discover -s tests -v
node tests/test_frontend_analysis.mjs
```

修改 `frontend/src/` 后需要重新构建。[Vite 配置](../frontend/vite.config.js) 会清空并重写 `app/web/`，请在源码目录修改界面。以下命令执行完毕后回到仓库根目录，重新打开桌面窗口验证。

```sh
cd frontend
npm ci
npm run build
cd ..
```

## 构建 Windows x64 便携包

在 Windows 上完成上述前端构建后执行以下命令。

```sh
python -m pip install -r requirements-build.txt
python tools/build_windows.py
python tools/package_release.py
```

可执行文件位于 `dist/XidLens.exe`，便携 ZIP 和 SHA-256 清单位于 `dist/release/`。检查 PyInstaller 产物时请使用与构建时相同的 Python 小版本，以便读取压缩代码对象中的源码路径。发布脚本遇到无法读取或不支持的容器会停止打包。

解析规则和中文资料可独立更新，分别见[离线与在线规则](catalog.md)和[资料包构建](reference-packages.md)。HTTPS 下载使用随软件打包的 certifi 证书库，企业代理的证书链也需要通过该证书库校验。

## 提交前检查

首次配置本地仓库时，运行 `python tools/privacy_guard.py --install-hooks` 安装提交和推送钩子。提交前检查工作区、暂存内容与历史记录。

```sh
python tools/check_repository.py
git diff --check
git diff --cached --check
python tools/privacy_guard.py --staged
python tools/privacy_guard.py --history
```

使用公开署名和 GitHub noreply 邮箱。新增署名须先加入 [隐私策略](../.privacy-policy.json) 的允许名单。新增或替换图片时，逐张检查画面，再登记最终文件的 SHA-256。凭据、真实日志、运行数据和内部计划保存在仓库外。
