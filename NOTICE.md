# 资料与来源

XidLens 是独立项目，与 NVIDIA 没有隶属或背书关系。

NVIDIA 名称及其商标属于对应权利人。

官方参考：

- [Xid Errors](https://docs.nvidia.com/deploy/xid-errors/analyzing-xid-catalog.html)
- [GPU Debug Guidelines](https://docs.nvidia.com/deploy/gpu-debug-guidelines/index.html)

内置 Xid 目录、中英文说明和排查参考依据 NVIDIA 官方资料整理。第三方资料及用户导入的规则保留其原有权利，不适用本项目代码的 MIT 授权。中文内容为非官方译文，各项保留官方来源。

Windows 打包使用 [PyInstaller](https://pyinstaller.org/)，其许可证及引导程序例外见官方项目。构建使用的 Python 及依赖保留各自许可证。

桌面窗口使用 [pywebview](https://pywebview.flowrl.com/) 和 Microsoft Edge WebView2。第三方许可证随下载包提供。

排查参考是对 NVIDIA GPU Debug Guidelines 与 Xid Errors 的简要整理，各项保留官方来源链接。在线规则直接从 NVIDIA 官方获取，内容权利归原权利人。

前端界面使用 React，许可证随下载包提供。

菜单展开图标来自 [Lucide](https://lucide.dev/)，采用 ISC 许可证；完整声明见 licenses/LUCIDE-LICENSE.txt。

部分界面图标来自 [Phosphor Icons](https://phosphoricons.com/)，采用 MIT 许可证，完整声明见 licenses/PHOSPHOR-LICENSE.txt。

Windows x64 版使用 PCRE2、SLJIT 及 [pcre2.py](https://github.com/grtetrault/pcre2.py) 加速日志匹配。完整许可声明见 licenses/PCRE2-LICENSE.txt。
