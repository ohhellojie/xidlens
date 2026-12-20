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
| 点击行号后如何回到原文？ | 从 [LogDrawer.jsx](../frontend/src/components/LogDrawer.jsx) 跟到[原始日志阅读器](../frontend/src/reader)和 [log_reader.py](../app/log_reader.py)。 |

无需打开窗口即可验证样例。以下命令从仓库根目录运行，预期第 45、46 行均输出 `79 0000:c1:00.0`，第 47 行输出 `999 0000:c1:00.0`。

```powershell
python -c "import sys, pathlib; sys.path.insert(0, 'app'); from parser import analyze; r = analyze(pathlib.Path('app/demo.txt'))[0]; print(len(r['gpus'])); [print(e['line'], e['code'], e['address']) for e in r['events']]"
```

### 大日志的分块读取

[解析器](../app/parser.py) 的 `plain_prefix` 只检查缓冲区内的完整行。普通背景行、Fabric Manager 周期消息和子网扫描记录必须整行匹配。陌生后缀、半行、活动中的设备表格与独立 JSON 输入仍逐行处理。新增规则时，检查 `_PLAIN_ROW` 和 `_FABRIC_BLOCK` 是否也能匹配该记录，在 [分块测试](../tests/test_bulk_parser.py) 中加入反例。

Windows x64 版使用 PCRE2 加速固定格式的字节匹配。模式从缓冲区首字节开始匹配，不能跨过未知行。组件不可用或匹配触及引擎限制时，使用 Python 标准库重新检查同一缓冲区。独立 JSON、模块声明、端口表和故障记录沿用原来的解析路径。运行源码时建议在虚拟环境安装依赖，打包后无需单独安装。

gzip 输入通过 `read1` 分块解压，每次最多读到字节上限后的第一个字节。测试应包含缓冲区边界、连续 gzip 成员、损坏尾部、解压上限，以及关闭加速后的逐行对照。

[端口表](../app/subnet_history.py) 的模块声明和响应头始终逐行解析。确认模块身份后，只有紧接响应头、行号连续且不超过剩余表长的条目才能批量读取。读完后再写入原始行，保留末尾空格，沿用原有的端口编号、LID 和完整性校验。每份输入最多缓存 16 组完整端口表和 16 行模块声明。前缀只用于查找候选表，逐字节一致时才能复用长度。每次响应仍记录当前模块、行号并检查身份冲突。所有字节仍参与摘要计算，行号和解压上限不变。

带时间戳的系统消息仍检查事件、设备身份和 CSV 表头。只有在没有活动表格、命令或特殊字段时，才跳过与该行格式不相符的表格解析。Fabric Manager 的探测请求和物理设备记录逐行送入拓扑和身份历史模块，保留每次观察及冲突证据。新增日志格式时，用夹杂 Xid、UUID 变化和半行截断的输入对照完整解析路径。

[原文索引](../app/log_reader.py) 在首次查看时单独构建。首行、混合编码、嵌入 NUL 和没有换行符的末行都需要核对。用 [test_log_reader.py](../tests/test_log_reader.py) 检查每个偏移量对应的文本和章节目录。

比较性能时，分别计时文件导入到概览可用、解析、跨来源核对和首次打开原文。使用相同输入、并发数和程序构建方式，逐份对照内容摘要、设备身份、事件原始行号、配对关系、故障过程和拓扑。

## 修改前端与运行测试

[持续集成](../.github/workflows/checks.yml) 在 Windows 和 Ubuntu 使用 Python 3.12、Node.js 24.22.1。先安装 `requirements-desktop.txt` 中适用于当前平台的依赖。在仓库根目录运行测试。

```sh
python -m unittest discover -s tests -v
node tests/test_frontend_analysis.mjs
```

修改前端源码、入口页面或内置示例 `app/demo.txt` 后需要重新构建。[Vite 配置](../frontend/vite.config.js) 会清空并重写 `app/web/`，请在源码目录修改界面。以下命令执行完毕后回到仓库根目录，重新打开桌面窗口验证。

```sh
cd frontend
npm ci
npm run build
cd ..
```

可选的界面回归需在 Windows 上安装 Edge 和 Python 的 `playwright` 包。运行 `python tools/smoke_ui.py` 检查当前构建的页面，或在构建预览版后加上 `--preview` 检查 EXE 内的页面。测试使用独立临时目录和合成数据，覆盖导入、原文搜索、CSV、JSON 和 TXT 导出、翻页、报告切换、对比和删除。桌面原生文件对话框需另外验证。

## 构建 Windows x64 便携包

打包时需要前端依赖中的许可文本。首次构建前请先在 `frontend` 目录执行 `npm ci`，再返回根目录。

本机试用时，安装构建依赖后可运行 `python tools/build_windows.py --preview`。程序和构建记录放在 `dist/preview/`，不会替换 `dist/XidLens.exe` 或发布用的构建记录。

在 Windows 上完成上述前端构建后执行以下命令。

```sh
python -m pip install -r requirements-build.txt
python tools/build_windows.py
python tools/package_release.py
```

构建生成 `dist/XidLens.exe` 和 `dist/build-receipt.json`。打包后，`dist/release/` 中应有本次的独立 EXE、便携 ZIP 和 `SHA256SUMS.txt`。按[发布核验](releasing.md)检查版本、构建记录和包内外的 EXE，再用解压出的程序验证报告切换。

检查 PyInstaller 产物时请使用与构建时相同的 Python 小版本，以便读取压缩代码对象中的源码路径。发布脚本遇到无法读取或不支持的容器会停止打包。

外部解析规则和双语资料可独立更新，分别见[离线与在线规则](catalog.md)和[资料包构建](reference-packages.md)。HTTPS 下载使用随软件打包的 certifi 证书库，企业代理的证书链也需要通过该证书库校验。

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

## NVLink 遮表回放

在仓库根目录运行 `python tools/replay_fabric.py report.log.gz`，可追加多个独立的普通文本或 gzip 报告。需要 Node 和项目 Python 环境。工具先在临时副本中清空远端查询并保留行号，调用正式解析器和前端关联逻辑，再读原文件打分。每份报告输出两组计数。

- `inventory` 按 GPU UUID 和查询序号，对比可展示的端口与原表。
- `traces` 按故障时段、GPU 地址和 Xid 74 链路号，对比告警端点。

远端地址与端口都吻合才算正确。无对应实测行的推断记为 `unverified`，未给出推断的实测行记为 `missing`。同一设备多次采集会重复计数。需要单独核对样本独立性。


### HGX 模块回放

用 `python tools/replay_host.py <report.log.gz>` 分开核对 PCI 树与总线范围、DMI 与设备标记。加 `--kernel` 可对照内核启动记录和 sysfs 路径，路径相符不能验证机箱丝印。

用 `python tools/replay_calibration.py a.log.gz b.log.gz c.log.gz` 轮流遮掉目标报告的端口表、模块、探测和直接 Fabric 身份记录。保留普通 GPU UUID 用于排除重复机器。其余报告中，只有实测模块能提供机型模板参照。输出按 SMI 模块号核对命中、错误、未定位与无参照建议，另列模板、约束推算和双候选数量。双候选计入未定位，固件推算不作为实测答案。模板复核允许使用采集时间较晚的独立机器，同一台机器的历史校准则要求相同时区且早于当前报告。

使用 `python tools/replay_calibration.py --single report.log.gz` 禁用其他报告并遮掉本机直接配对，核对可追溯的 PCIe 路径、双层交换芯片、NUMA 和模块命中数。改用 `--hide-slot 4` 只隐藏 SMI 模块 4 的所有副本，同时遮掉探测和 Fabric 身份，检查仍有本机实测位置的情况。两种口径分开统计。主机位置与模块编号分别计数。

约束推算只使用同平台、当前卡数一致的 SMI 记录。先固定两台独立机器共同实测或目标机直接测到的位置，再对最多两条未定路径枚举模块排列。参照机器的可见 PCI 路径集合映射后，必须与该机实测模块的无序集合一致。历史 FM 清单不能替代当前集合。单份参照中的独有配对只可否决矛盾结果。已知位置不足、路径冲突、设备身份重叠或结果不唯一时，不产生单一推算编号。

用 `python tools/replay_modules.py <report.log.gz>` 在本机分别遮挡完整探测记录、遮挡探测地址和 SMI 模块号。两轮均移除 SMI Fabric GUID、PDI 与 NVLSM 连接表。按成功探测中的 PCI 地址、模块号和 GUID 比对，每张卡只计一次。UUID 轮保留探测中的 UUID、模块和 GUID，用于核对隐藏的地址。两轮共享原始报告，不能相加计算独立样本量。

用 `python tools/replay_fabric.py <report.log.gz>` 单独验证端口配对。只有直接测量的端口可以充当参照。没有实测对照的输出单列为 `unverified`。
