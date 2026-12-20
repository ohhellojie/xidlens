# 资料更新

打开「偏好设置 → 软件与资料版本」，点击「检查更新」。检查完成后，可选择更新 Xid 双语目录或 GPU 排查手册。

资料保存在 `runtime/knowledge`，重启后继续使用。更新包完成下载、校验和保存后生效。更新范围为所选资料，解析规则和已有报告各自保存。

## 内容维护

从资料版 2.0.0 起，两份资料采用 XidLens 自编内容。保留编号、寄存器位和版本等可核对的技术字段。说明应从日志中的观察、验证办法和适用边界出发独立编写，使用链接指向延伸阅读。不要复制外部文档、工作簿、译文或流程图。驱动头文件与外部文档的许可范围见 [NOTICE](../NOTICE.md)。

- 修改内置中文条目时，同步 `app/xid_catalog.json` 与 `xid.json` 的 `content.cn`。在线安装的查询包不改写本地解析规则。
- `extra` 下的两个英文键用于兼容原有数据接口。解码记录按编号、子码和状态组织。修改掩码需复核新旧驱动分支和对应测试。
- 手册中英文主题使用相同编号和顺序。交互图在应用内渲染，变更图示或跳转目标要同步验证客户端。旧客户端可能仍会显示其自带图形。

## 制作资料包

内置资料位于 `app/knowledge/xid.json` 与 `app/knowledge/manual.json`，采用 JSON 格式，`schema` 为 `1`。修改内容时更新 `version`（三段数字版本号）、`updatedAt`（YYYY-MM-DD）及 `sources`，核对 `license` 和 `notice`。Xid 包包含中英文目录、未使用编号和解码表；手册包包含主题、步骤、可选图示（`figures`）、分支、表格与来源。

```sh
python tools/package_knowledge.py xid
python tools/package_knowledge.py manual
```

也可用 `--input` 指定资料 JSON，`--output` 指定输出目录。工具校验格式与引用后生成资料包和 SHA-256 清单，默认输出到 `dist/knowledge`。

## 发布格式

两类资料分别使用一个已发布的正式版 GitHub Release：

| 类型 | 标签格式 | 下载附件 |
| --- | --- | --- |
| Xid 查询 | `knowledge-xid-v2.0.0` | `XidLens-xid.json` |
| 排查手册 | `knowledge-manual-v2.0.0` | `XidLens-manual.json` |

标签版本须与 JSON 中的 `version` 一致，并高于当前资料版本。客户端从本项目 Releases 获取 JSON 数据包，核验附件地址、大小、GitHub 提供的 SHA-256、包类型和格式后载入。

发布时附上同一提交的 LICENSE、NOTICE.md、licenses/NVIDIA-DRIVER-LICENSE.txt 和对应源码链接。校验工具只能检查结构和声明，添加新资料仍需核对来源与分发权。
