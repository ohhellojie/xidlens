# 验证 Windows 便携版

[开发说明](development.md) · [更新记录](../CHANGELOG.md) · [应用更新器](../app/online.py)

下面的检查适用于 Windows x64 正式版。在仓库根目录使用 PowerShell。只改文档时，通常可以跳过这份清单。

## 许可与对应源码

- 已发布的 v2.1.0 和此前的 MIT 版本保留原标签、下载文件和许可。后续发行使用新版本号。在[声明](../NOTICE.md)核对项目自有代码、独立依赖和 NVIDIA 参考资料的授权范围。对目录、手册和交互图，按[资料维护说明](reference-packages.md)复核独立编写与第三方声明，确认包含驱动头文件许可。无法确认时，应在分发前替换相应内容或排除相应资料并验证功能。
- 核对前端锁文件及 EXE 实际包含的模块和 DLL。更新 WebView2、Tcl、PCRE2 等组件时同步核对随附声明。检查单独 EXE 内「软件与资料版本 → 许可与源码」及 ZIP 内 LICENSE、NOTICE.md、licenses。
- 在发布页与二进制文件同处提供该提交的完整对应源码下载、构建及安装说明。保留生成脚本、所需依赖及变更的源码，核对第三方源码可用性。仅指向不断变化的默认分支或只有打包后的 JavaScript 均不充分。远程提供修改版交互时按 AGPL 第 13 条核对源码获取入口。
- 商业版或其他授权版本另行核对贡献和依赖的再许可权。避免把未获授权的第三方内容或仅获 AGPL 授权的贡献转入闭源发行。

## 1. 保持版本一致

以 [app/version.py](../app/version.py) 的 `VERSION` 为准。下表用 `X.Y.Z` 表示正式版号。

| 检查位置 | 应当一致的内容 |
| --- | --- |
| [应用版本](../app/version.py) 和 [界面备用值](../frontend/src/lib/api.js) | `VERSION` 与 `APP_VERSION` 的备用值均为 `X.Y.Z`。启动时 [server.py](../app/server.py) 把实际版本写入页面，正常界面可能掩盖过期的备用值 |
| [前端项目](../frontend/package.json) 和 [锁文件](../frontend/package-lock.json) | 项目版本、锁文件顶层版本、`packages[""].version` 三处一致，保留依赖自己的版本 |
| [Windows 版本资源](../packaging/windows-version.txt) | `filevers` 和 `prodvers` 都为 `(X, Y, Z, 0)`，`FileVersion` 和 `ProductVersion` 两个字符串都为 `X.Y.Z` |
| [随包说明](../packaging/使用说明.txt) 和 [更新记录](../CHANGELOG.md) | 说明首行以 `vX.Y.Z` 结尾，更新记录写明对应版本、日期和用户可感知的变化 |

保留 [frontend/index.html](../frontend/index.html) 中的 `__APP_VERSION__` 占位符。按[开发说明](development.md)重建前端，检查 `app/web/` 的变更，不直接编辑生成文件。两个 README 的下载入口指向最新发布页，无需每次修改链接。

## 2. 从候选提交构建

先运行测试和仓库检查，记录 `git rev-parse HEAD`。用干净的候选提交重新执行前端构建。`git status --short` 应无输出，第二条命令应返回 0。`git diff --check` 只检查空白错误等问题，无法确认生成文件与提交一致。若生成文件有差异，先核对候选提交与构建环境。

```powershell
git status --short
git diff --exit-code HEAD -- app/web
```

按[开发说明](development.md)构建 EXE 并打包。`build_windows.py` 生成 `dist/XidLens.exe` 和 `dist/build-receipt.json`。[打包脚本](../tools/package_release.py)核验构建记录中的输入、EXE 与证书库，再检查版本资源字符串、随包说明和压缩包内容。构建记录涵盖 `app/web/`，不能证明它已经从最新的 `frontend/src/` 生成。源文件或 EXE 不匹配时重新构建。

## 3. 核验本次产物

`dist/release/` 可能留有其他版本的 ZIP。只选择本次的三个文件。在构建用的 Python 环境中执行以下核验。只有输出 `Verified X.Y.Z` 才算通过。

```powershell
$ErrorActionPreference = 'Stop'
$version = python -c "from app.version import VERSION; print(VERSION)"
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') { throw 'Invalid version' }
$dir = 'dist/release'
$zip = "XidLens_v${version}_Windows_x64.zip"
$exe = Join-Path $dir 'XidLens.exe'
$info = (Get-Item -LiteralPath $exe).VersionInfo
if ($info.ProductVersion -ne $version -or $info.FileVersion -ne $version) { throw 'EXE version mismatch' }
$fixedFile = "$($info.FileMajorPart).$($info.FileMinorPart).$($info.FileBuildPart).$($info.FilePrivatePart)"
$fixedProduct = "$($info.ProductMajorPart).$($info.ProductMinorPart).$($info.ProductBuildPart).$($info.ProductPrivatePart)"
if ($fixedFile -ne "$version.0" -or $fixedProduct -ne "$version.0") { throw 'Fixed version mismatch' }
$manifest = @(Get-Content -LiteralPath (Join-Path $dir 'SHA256SUMS.txt'))
if ($manifest.Count -ne 2) { throw 'Expected two SHA-256 entries' }
foreach ($name in @('XidLens.exe', $zip)) {
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $dir $name)).Hash.ToLowerInvariant()
    if ($manifest -cnotcontains "$hash  $name") { throw "Checksum mismatch for $name" }
}
@'
from pathlib import Path
import sys, zipfile
from tools.build_receipt import verify

verify(Path.cwd())
dist = Path('dist')
with zipfile.ZipFile(dist / 'release' / sys.argv[1]) as archive:
    if archive.testzip() is not None:
        raise SystemExit('ZIP integrity check failed')
    packed = archive.read('XidLens/XidLens.exe')
for exe in [dist / 'XidLens.exe', dist / 'release' / 'XidLens.exe']:
    if exe.read_bytes() != packed:
        raise SystemExit(f'Executable mismatch in {exe}')
'@ | python - $zip
if ($LASTEXITCODE -ne 0) { throw 'Release verification failed' }
Write-Output "Verified $version"
```

解压这份 ZIP 到空目录。把 `GPU_LOG_DATA_DIR` 指向独立的可写目录，启动解压出的程序，核对界面版本。按[贡献指南](../CONTRIBUTING.md#切换报告)验证两份报告和原文跳转。保留已测的三个文件及各自的哈希，重新打包后重新核验。

## 4. 发布与下载复核

1. 确认 [Checks](../.github/workflows/checks.yml) 和 [Privacy](../.github/workflows/privacy.yml) 对应候选提交。两项工作流负责测试和检查，Windows 交付包需另行构建与实测。确认 `vX.Y.Z` 标签解析到已测提交。
2. 在 [GitHub Release 草稿](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)中只附上已测的 `XidLens.exe`、`XidLens_vX.Y.Z_Windows_x64.zip` 和 `SHA256SUMS.txt`。保留独立 EXE 的原名，勿上传整个目录、运行数据或构建记录。
3. **公开的预发布版可能被客户端发现。** 当前 `select_release` 跳过草稿，仍可能选中版本更高且附件合格的 `-rc.N` 或 `-preview.N`。仅供内部验证时使用本地包或保留草稿。
4. 发布后重新下载这三个附件到独立目录。将下载的清单及两份文件逐一对照本地已测文件的 SHA-256，再核对 ZIP 内的 EXE。检查 [GitHub 附件元数据](https://docs.github.com/en/rest/releases/assets)中独立 EXE 的名称、下载地址、字节数和 `sha256:` 摘要。仅有 ZIP 或清单时，客户端无法据此提供应用更新。
5. 用隔离目录中的旧版验证发现、下载、校验、安装、重启和版本显示，确认样例报告与偏好保留。分别记录哪些步骤已实测，下载校验通过不能代替升级验证。
