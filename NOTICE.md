# XidLens 许可与第三方声明

Copyright (c) 2026 ohhellojie

## 代码许可

从 v2.1.0 之后的许可变更提交起，由项目权利人提供的 XidLens 原创代码（含前端、解析器和构建工具）按 GNU Affero General Public License 第 3 版授权，仅适用该版本。SPDX 标识为 `AGPL-3.0-only`。许可全文见 [LICENSE](LICENSE)。本程序不提供保证，适用法律另有规定的除外。

Original XidLens code after the licensing change following v2.1.0 is licensed under the GNU Affero General Public License, version 3 only. The program is provided without warranty to the extent permitted by law. Third-party material remains subject to its own terms.

- **历史版本**　v2.1.0 及此前已经按 MIT 提供的内容继续适用[原 MIT 许可](licenses/XidLens-MIT-LICENSE.txt)。旧许可不延伸至此后仅按 AGPL 提供的新增代码。此处保留历史声明，不提供对整个新版本的 MIT 选项。
- **其他授权**　AGPL 允许收费和商用。需要超出该许可范围的权利时，须另行与相应权利人订立协议。本仓库不授予额外的闭源再许可权。贡献规则见 [CONTRIBUTING.md](CONTRIBUTING.md)。
- **源码与构建**　[项目仓库](https://github.com/ohhellojie/xidlens)提供源码和构建脚本。正式发行时，下载页应直接列出同一提交的对应源码及构建说明。依赖的源码、许可证和必要的构建材料也需按相应条款提供。

## XidLens 目录、手册与外部资料

XidLens 独立开发，与 NVIDIA 没有隶属或背书关系。产品名和商标归相应权利人所有。

- 本机版内置历史 Xid 目录 1.0.0 与排查手册 1.2.0，收录 NVIDIA 英文资料和项目中文译文。中文为非官方翻译。NVIDIA 原文及相关图表保留原版权，未按项目代码许可重新授权。本机构建不用于公开分发。
- 从内置资料 2.0.0 起，XidLens 自编的双语条目、处置建议、字段说明、排查手册和交互图按 [AGPL-3.0-only](LICENSE) 提供。资料版本与应用版本分开编号。该声明不改变历史版本中第三方内容的权利归属。
- 目录保留日志识别所需的编号、符号、架构与版本信息，以及 NVLink 状态值和位掩码。部分符号可对照 NVIDIA 开源驱动的 [nverror.h](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/main/src/common/sdk/nvidia/inc/nverror.h)，随附其[版权和许可声明](licenses/NVIDIA-DRIVER-LICENSE.txt)。该文件的许可只适用于其覆盖的内容。
- [Xid 技术文档](https://docs.nvidia.com/deploy/xid-errors/latest/analyzing-xid-catalog.html)与 [GPU 调试指南](https://docs.nvidia.com/deploy/gpu-debug-guidelines/latest/index.html)供查证。原文、图、工作簿和译本的使用须另核权利，参见 [Xid 声明](https://docs.nvidia.com/deploy/xid-errors/latest/Notices.html)和[指南声明](https://docs.nvidia.com/deploy/gpu-debug-guidelines/latest/Notices.html)。项目许可不授予复制这些资料的权利。
- 用户导入的日志、规则及自行从外部获取的文件由相应权利人控制。分享报告前请核对是否包含原文、外部规则说明和设备身份信息。

The original XidLens entries, guide and interactive diagrams in reference packages starting at 2.0.0 are licensed under AGPL-3.0-only. External publications, user data and third-party materials retain their respective terms. See the bundled driver header notice for applicable NVIDIA identifiers.

## Windows 组件

下表列出 v2.1.0 Windows x64 包核对过的主要组件。对应许可和版本应随具体构建核验。项目许可不改变各组件的条款。

| 组件 | 许可与分发说明 |
| --- | --- |
| React、React DOM、scheduler、Vite 运行时代码 | MIT。保留前端许可证。构建期的 caniuse-lite 数据按 CC BY 4.0 提供，未发现其数据文件随安装包分发。 |
| [Phosphor](licenses/PHOSPHOR-LICENSE.txt)、[Lucide](licenses/LUCIDE-LICENSE.txt) | 分别为 MIT、ISC。保留图标声明。 |
| Python、Tk、[Tcl](licenses/TCL-LICENSE.txt)、Pillow | Python 许可及附带组件声明、Tcl/Tk 条款、MIT-CMU 及 Pillow 所带编解码库的各自条款。Windows 系统运行库仍适用微软条款。 |
| pywebview、pythonnet、clr_loader、cffi、pycparser、typing_extensions、bottle、[domJSON](licenses/DOMJSON-LICENSE.txt) | 分别保留 BSD、MIT 或 PSF 等上游声明。domJSON 内嵌文件署名为 Copyright (c) 2013 Alex Zaslavsky，另附上游 MIT 声明。 |
| [WebView2 SDK 1.0.3856.49](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3856.49/License) | 在 EXE 内核对了 Core、WinForms 和三种架构的 Loader。保留 [SDK 许可](licenses/WEBVIEW2-LICENSE.txt)及[第三方声明](licenses/WEBVIEW2-NOTICE.txt)。用户系统上的 Edge WebView2 Runtime 单独提供。 |
| [proxy_tools 0.1.0](https://pypi.org/project/proxy-tools/0.1.0/) | PyPI 标注 MIT，源码头声明 BSD。随包保留 [上游 BSD 声明](licenses/PROXY-TOOLS-LICENSE.txt)及 [Werkzeug 声明](licenses/WERKZEUG-LICENSE.txt)。 |
| openpyxl、et_xmlfile | MIT，后者另附 Python 衍生代码声明。 |
| [pcre2.py、PCRE2、SLJIT](licenses/PCRE2-LICENSE.txt) | 三方 BSD 与宽松许可。随包保留各层声明。 |
| [certifi](https://github.com/certifi/python-certifi) | MPL-2.0。证书数据独立保留原许可。可从 [PyPI 源码包](https://pypi.org/project/certifi/#files)取得相应版本的未修改源码。修改这些文件时须按 MPL 提供相应源码。 |
| setuptools、packaging 和内含组件 | MIT、BSD、Apache-2.0 等条款，保留相应许可。 |
| [PyInstaller](https://pyinstaller.org/en/stable/license.html) | GPL-2.0-or-later 附引导程序例外，部分文件为 Apache-2.0。使用原版引导程序，修改其代码时需另行核对义务。 |

许可清单涵盖项目使用的组件，不对独立软件、操作系统、商标或第三方文档作额外权利保证。
