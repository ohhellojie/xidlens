<p align="center"><img src="app/logo.png" width="68" alt="XidLens"></p>

<h1 align="center">XidLens</h1>

<p align="center">
  Offline NVIDIA GPU log analyzer for Windows
</p>

<p align="center">
  <a href="https://github.com/ohhellojie/xidlens/releases/latest">Download for Windows</a> ·
  <a href="docs/usage.md">Usage (Chinese)</a> ·
  <a href="CHANGELOG.md">Changelog</a> ·
  <a href="README.md">简体中文</a>
</p>

<p align="center">
  <a href="https://github.com/ohhellojie/xidlens/releases/latest"><img src="https://img.shields.io/github/v/release/ohhellojie/xidlens?label=Release" alt="Release"></a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-blue" alt="Platform">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/ohhellojie/xidlens" alt="License"></a>
</p>

XidLens analyzes NVIDIA logs locally on Windows. Trace a PCI address to the GPU that reported an error, open the original log line, then use the serial number or UUID to follow that GPU across captures.

[Try the sample](#try-a-47-line-log) · [Trace PCIe paths](#do-two-devices-share-a-pcie-bridge) · [Investigate incidents](docs/usage.md#按过程查看故障)

**How many incidents do seven Xid records represent?** Choose **导入八卡示例** to load the eight-GPU sample. Six of the seven records on GPU 5 form three pairs. In the first pair, Xid 48 reports an uncorrectable ECC error. After 3.825 seconds, Xid 63 reports that the driver recorded the repair information. Switch to **按类型** (By type) to inspect all seven records.

[![Overview with three possible incidents on the left and GPU 5 identifiers and event counts on the right](docs/images/status.png)](docs/images/status.png)

*The interface is in Simplified Chinese. All examples use synthetic data. Check the source lines and topology before drawing conclusions about the cause.*

## Try a 47-line log

1. Under **Assets** on the [release page](https://github.com/ohhellojie/xidlens/releases/latest), download `XidLens_v2.1.0_Windows_x64.zip`. Extract it to a writable folder and run `XidLens.exe`. You need Windows 10 or 11 and the Microsoft Edge WebView2 Runtime.
2. Choose **导入三卡示例** on the welcome screen or **三卡示例** under **导入日志**. You can also import [demo.txt](app/demo.txt).
3. Open **事件分析** (Events) and select **按时间顺序** (Timeline). Select each Xid 79 event and follow its line number to [lines 45 and 46](app/demo.txt#L45-L46).

Both events point to `0000:c1:00.0`, which maps to **GPU 2** in this report. The model names on [line 32](app/demo.txt#L32) and [line 42](app/demo.txt#L42) disagree. Open **原始日志** (Full log) and press `Ctrl+G` to inspect each source.

## Trace an event back to the log

Group events by type to spot recurring errors, or switch to the timeline to see what happened first. Filter by device to investigate Xid, NVSwitch SXid, driver initialization failures and PCIe AER. Open a source line and press `Ctrl+F` in the full log to search for related messages.

[![Grouped Xid events, four matching log lines and ECC counts for GPU 5](docs/images/errors.png)](docs/images/errors.png)

Press `Ctrl+K` to search the Xid catalog. It includes English and Chinese entries, decoding tables for Xids 144–150 and links to related Xid 154 events. The interactive triage diagrams link to the relevant sections of the troubleshooting guide.

## Do two devices share a PCIe bridge?

In **连接拓扑** (Topology), select a GPU–GPU or GPU–NIC cell to trace both paths upstream. Check the matrix source before interpreting the connection.

| Source | What the matrix shows |
| --- | --- |
| `nvidia-smi topo -m` or `-mp` | The matrix captured in the log. The `-mp` view covers PCIe paths only. |
| `lspci` and NUMA data | PCIe paths inferred from the bridge hierarchy and node placement. This view cannot establish NVLink connectivity. |

[![GPU 0 and GPU 2 selected in the connectivity matrix with both upstream paths on the right](docs/images/topology.jpg)](docs/images/topology.jpg)

## What changed between captures?

**报告对比** (Compare) matches GPUs by unique serial number or UUID and hides unchanged fields by default. Missing or conflicting readings are flagged for review and excluded from the change count. Choose **对照原文** to inspect both values and their original line numbers in one window. Before interpreting a change in aggregate ECC counts, check that both captures cover the same counting period.

[![Aggregate uncorrectable ECC counts in the baseline and current logs](docs/images/compare.jpg)](docs/images/compare.jpg)

## Files and privacy

- **Input** — Import `nvidia-bug-report`, `dmesg`, `journalctl`, `nvidia-smi`, `lspci` and DCGM diagnostic JSON. Supported archives include `.gz`, `.zip`, `.tar`, `.tar.gz` and `.tgz`.
- **Export** — Copy the inventory to Excel or save it as CSV. Export the full report as JSON or the original log as TXT. Check identifiers and raw log content before sharing.
- **Storage** — The portable app keeps log copies, reports, rules and settings in `runtime/` beside the executable by default. Keep this folder when upgrading manually.
- **Network access** — Open **偏好设置 → 软件与资料版本** (Updates) to check for app updates. The source tree bundles the historical English references and their Chinese translations. They update with the app. External NVIDIA rules have a separate, opt-in check. Automatic app update checks are enabled by default and can be turned off here.

## Documentation and feedback

The following guides are in Chinese.

[Usage](docs/usage.md) · [Diagnostics and topology](docs/diagnostics.md) · [DCGM, SXid and experimental GOE](docs/structured-events.md)

[Xid rules](docs/catalog.md) · [Reference packages](docs/reference-packages.md) · [Development and builds](docs/development.md) · [Contributing](CONTRIBUTING.md)

To [report a parsing issue](https://github.com/ohhellojie/xidlens/issues/new?template=bug_report.yml), include the smallest redacted excerpt that reproduces it and describe the expected and actual results.

## License

After v2.1.0, original XidLens code in this repository is licensed under the [GNU Affero General Public License, version 3 only](LICENSE) (`AGPL-3.0-only`). Commercial use is permitted. Follow the corresponding source requirements when distributing the program. If you modify it and your version supports remote network interaction, prominently offer those users access to its corresponding source at no charge.

[The v2.1.0 release](https://github.com/ohhellojie/xidlens/tree/v2.1.0) and earlier MIT releases retain their [original terms](licenses/XidLens-MIT-LICENSE.txt). The AGPL license for the code does not extend to the historical NVIDIA material or its translations. Third-party components and external publications retain their own terms. Alternative licensing requires a separate agreement. See [scope and dependency notices](NOTICE.md).
