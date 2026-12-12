<p align="center"><img src="app/logo.png" width="68" alt="XidLens"></p>

<h1 align="center">XidLens</h1>

<p align="center">
  离线分析 NVIDIA GPU 日志的 Windows 工具
</p>

<p align="center">
  <a href="https://github.com/ohhellojie/xidlens/releases/latest">下载 Windows 版</a> ·
  <a href="docs/usage.md">使用说明</a> ·
  <a href="CHANGELOG.md">更新记录</a> ·
  <a href="README.en.md">English</a>
</p>

<p align="center">
  <a href="https://github.com/ohhellojie/xidlens/releases/latest"><img src="https://img.shields.io/github/v/release/ohhellojie/xidlens?label=Release" alt="Release"></a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-blue" alt="Platform">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/ohhellojie/xidlens" alt="License"></a>
</p>

**日志里出现了两次 Xid 79。是两张卡各报了一次，还是同一张卡报了两次？**

XidLens 把 NVIDIA 驱动日志里的错误、PCI 地址和 GPU 清单关联起来。选中一条记录，就能沿着行号回到原文，查看前后发生了什么。拿到第二份报告后，还可以核对同一张卡的状态变化。

[![设备状态页，左侧是 GPU 清单，右侧列出所选设备的身份、链路和错误记录](docs/images/devices.jpg)](docs/images/devices.jpg)

*界面截图使用合成数据。下方练习使用独立的三卡样例。*

## 试一份 47 行的日志

1. 下载 [Windows x64 便携包](https://github.com/ohhellojie/xidlens/releases/latest)，解压到可写目录，运行 `XidLens.exe`。需要 Windows 10 或 11 和 Microsoft Edge WebView2 Runtime。
2. 打开 [demo.txt](app/demo.txt)，在 GitHub 文件页下载原始文件。点击「导入日志」，选择该文件。
3. 打开「错误记录」，切换到「按时间顺序」。依次选中两条记录，点击右侧的行号，查看第 [45、46 行](app/demo.txt#L45-L46)，核对两条 Xid 79 的 PCI 地址。

两条记录都指向 `0000:c1:00.0`，在这份报告中对应 **GPU 2**。不过，同一设备在[第 32 行](app/demo.txt#L32)和[第 42 行](app/demo.txt#L42)的型号并不一致。[继续核对型号和 ECC 计数 →](docs/usage.md#核对样例中的三张卡)

## 从错误记录追到原文

「按类型聚合」适合找重复出现的错误，「按时间顺序」适合还原事件先后。查看 Xid、NVSwitch SXid、驱动初始化失败或 PCIe AER 时，可以按设备筛选，打开原文，再进入完整日志搜索上下文。

[![错误记录页展示 Xid 分组、原始日志和中英文目录说明](docs/images/errors.png)](docs/images/errors.png)

按 `Ctrl+K` 搜索 Xid 目录，查看中英文说明、Xid 144–150 解码表和关联的 Xid 154。需要进一步排查时，可从[交互式分流图](docs/images/manual.jpg)进入手册对应章节。

## 两张卡经过同一座 PCIe 桥吗？

在「机器拓扑」里选择 GPU 与另一张 GPU 或网卡的交叉格，右侧会展开两端路径。先看矩阵来源，再解读连接类型。

| 来源 | 能读到什么 |
| --- | --- |
| `nvidia-smi topo -m` 或 `-mp` | 日志中记录的矩阵。`-mp` 只显示 PCIe 路径。 |
| `lspci` 与 NUMA 信息 | 根据桥层级和节点归属推导 PCIe 路径。推导结果不包含 NVLink。 |

[![互联矩阵中选中 GPU 0 和 GPU 2，右侧展开两端的上游路径](docs/images/topology.jpg)](docs/images/topology.jpg)

## 两次采集之间，什么变了？

「日志对比」按唯一的 GPU 序列号或 UUID 配对，默认只显示变化项。点击「对比两侧原文」，把基准和当前报告的字段、数值与行号放在一起核对。比较累计 ECC 计数时，先确认两次采集覆盖同一统计周期。

[![两份报告中同一块 GPU 的累计未纠 ECC 计数与原文行号](docs/images/compare.jpg)](docs/images/compare.jpg)

## 文件与隐私

- **导入**　支持 `nvidia-bug-report`、`dmesg`、`journalctl`、`nvidia-smi`、`lspci` 和 DCGM 诊断 JSON 等文件，可直接读取 `.gz`、`.zip`、`.tar`、`.tar.gz` 和 `.tgz`。
- **导出**　设备清单可复制到 Excel 或导出 TSV，排障摘要为 TXT，完整记录为 JSON。对外分享前请检查设备标识和原文片段。
- **本地保存**　日志在本机解析。便携版默认把日志副本、报告、规则和设置放在程序旁的 `runtime/`，手动升级时请保留该目录。
- **联网更新**　「软件更新」可分别检查应用、解析规则、中文目录和排查手册。软件自动检查默认开启，可在此关闭。

## 文档与反馈

[使用指南](docs/usage.md) · [状态判定与拓扑采集](docs/diagnostics.md) · [DCGM、SXid 与实验性 GOE](docs/structured-events.md)

[Xid 规则](docs/catalog.md) · [资料包更新](docs/reference-packages.md) · [源码与构建](docs/development.md) · [贡献指南](CONTRIBUTING.md)

遇到解析问题，请在 [Issue](https://github.com/ohhellojie/xidlens/issues/new?template=bug_report.yml) 中附上能复现问题的最小脱敏片段，并说明预期结果和实际结果。

源码采用 [MIT 许可证](LICENSE)。中文 Xid 目录与排查手册由 NVIDIA 公开文档翻译整理，属于非官方译文，保留原始来源。第三方组件和资料的权利归属见 [NOTICE](NOTICE.md)。
