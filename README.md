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

XidLens 在本机解析 NVIDIA 日志。用 PCI 地址找到报错的 GPU，沿行号回到原文，再用序列号或 UUID 核对两次采集中的同一张卡。

[试用三卡样例](#试一份-47-行的日志) · [查看 PCIe 路径](#两张卡经过同一座-pcie-桥吗) · [核对跨卡线索](docs/usage.md#按过程查看故障)

**7 条 Xid，发生了几次故障？** 导入「八卡示例」，GPU 5 的 7 条记录里有 6 条可以配成 3 组。第一组中，Xid 48 报告不可纠正的 ECC 错误，3.825 秒后，Xid 63 记录了修复信息。切到「按类型」可查看全部 7 条记录。

[![排障概览，左侧按时间列出三组疑似故障，右侧显示 GPU 5 的身份和事件计数](docs/images/status.png)](docs/images/status.png)

*截图和练习均使用合成数据。疑似故障分组用于追查事件先后，根因仍需结合原文和拓扑核实。*

## 试一份 47 行的日志

1. 在[下载页](https://github.com/ohhellojie/xidlens/releases/latest)的 **Assets** 中选择 `XidLens_v2.1.0_Windows_x64.zip`，解压到可写目录，运行 `XidLens.exe`。需要 Windows 10 或 11 和 Microsoft Edge WebView2 Runtime。
2. 在欢迎页点击「导入三卡示例」，或在「导入日志」中选择「三卡示例」。也可以直接导入 [demo.txt](app/demo.txt)。
3. 打开「事件分析」，切换到「按时间顺序」。依次选中两条记录，点击下方的原文行，查看第 [45、46 行](app/demo.txt#L45-L46)，核对两条 Xid 79 的 PCI 地址。

两条记录都指向 `0000:c1:00.0`，在这份报告中对应 **GPU 2**。不过，同一设备在[第 32 行](app/demo.txt#L32)和[第 42 行](app/demo.txt#L42)的型号并不一致。[继续核对型号和 ECC 计数 →](docs/usage.md#核对样例中的三张卡)

「排障概览」将事件按设备和类型分组。点击 Xid 79，便能逐条核对原文。打开「检查结果」，点击行号核对读数。

## 从错误记录追到原文

「按类型聚合」适合找重复出现的错误，「按时间顺序」适合还原事件先后。查看 Xid、NVSwitch SXid、驱动初始化失败或 PCIe AER 时，可以按设备筛选，打开原文，再进入原始日志搜索上下文。

[![GPU 5 的事件分组、4 条 Xid 48 原文和 ECC 读数](docs/images/errors.png)](docs/images/errors.png)

按 `Ctrl+K` 搜索 Xid 目录，查看中英文说明、Xid 144–150 解码表和关联的 Xid 154。需要进一步排查时，可在[排查手册](docs/reference-packages.md)查看 GPU 分流流程图。

## 两张卡经过同一座 PCIe 桥吗？

在「连接拓扑」的「互联矩阵」里选择 GPU 与另一张 GPU 或网卡的交叉格，右侧会展开两端路径。先看矩阵来源，再解读连接类型。

| 来源 | 能读到什么 |
| --- | --- |
| `nvidia-smi topo -m` 或 `-mp` | 日志中记录的矩阵。`-mp` 只显示 PCIe 路径。 |
| `lspci` 与 NUMA 信息 | 根据桥层级和节点归属推导 PCIe 路径。推导结果不包含 NVLink。 |

[![互联矩阵中选中 GPU 0 和 GPU 2，右侧展开两端的上游路径](docs/images/topology.jpg)](docs/images/topology.jpg)

## 两次采集之间，什么变了？

「报告对比」按唯一的 GPU 序列号或 UUID 配对，默认隐藏未变项。单侧缺失的字段列为「待核对」，不计入变化数。点击「对照原文」，把基准和当前报告的字段、数值与行号放在一起核对。比较累计 ECC 计数时，先确认两次采集覆盖同一统计周期。

[![两份报告中同一块 GPU 的累计未纠 ECC 计数与原文行号](docs/images/compare.jpg)](docs/images/compare.jpg)

## 文件与隐私

- **导入**　支持 `nvidia-bug-report`、`dmesg`、`journalctl`、`nvidia-smi`、`lspci` 和 DCGM 诊断 JSON 等文件，可直接读取 `.gz`、`.zip`、`.tar`、`.tar.gz` 和 `.tgz`。
- **导出**　设备清单可复制到 Excel 或导出 CSV。完整报告保存为 JSON，原始日志保存为 TXT。分享前请核对设备标识及日志内容。
- **本地保存**　日志在本机解析。便携版默认把日志副本、报告、规则和设置放在程序旁的 `runtime/`，手动升级时请保留该目录。
- **联网更新**　「偏好设置 → 软件与资料版本」可检查应用更新。当前源码内置旧版 NVIDIA 英文资料和项目中文译文，随软件更新。NVIDIA 外部解析规则需单独检查。软件自动检查默认开启，可在此关闭。

## 文档与反馈

[使用指南](docs/usage.md) · [状态判定与拓扑采集](docs/diagnostics.md) · [DCGM、SXid 与实验性 GOE](docs/structured-events.md)

[Xid 规则](docs/catalog.md) · [内置双语资料](docs/reference-packages.md) · [源码与构建](docs/development.md) · [贡献指南](CONTRIBUTING.md)

遇到解析问题，请在 [Issue](https://github.com/ohhellojie/xidlens/issues/new?template=bug_report.yml) 中附上能复现问题的最小脱敏片段，并说明预期结果和实际结果。

## 许可

本仓库的 XidLens 自有代码在 v2.1.0 之后采用 [GNU AGPL 第 3 版](LICENSE)（`AGPL-3.0-only`）。允许商业使用。分发程序时须遵守相应的源码提供义务。若修改后的程序支持网络交互，须向通过网络与其交互的用户显著提供免费获取该版本对应源码的方式。

[已发布的 v2.1.0](https://github.com/ohhellojie/xidlens/tree/v2.1.0) 及更早的 MIT 版本保留[原许可](licenses/XidLens-MIT-LICENSE.txt)。内置的历史资料和相关译文不适用项目代码的 AGPL 许可。第三方组件和外部资料适用各自条款。其他授权须另行取得。详见[许可范围与依赖说明](NOTICE.md)。
