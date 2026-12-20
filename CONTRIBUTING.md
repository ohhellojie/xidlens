# 贡献说明

反馈问题时提供版本、日志类型、操作步骤、预期结果和实际结果。涉及解析时，优先提供能复现问题的最小片段。

日志样本请先脱敏，替换 SN、UUID、主机名、IP、姓名和敏感路径，保留原格式与关联关系。

按日志证据描述结果，将排查建议列为待核实步骤。保留字段缺失、冲突和规则适用条件。

运行方式、构建和提交前检查见[开发说明](docs/development.md)。

修改解析逻辑时，补充能证明行为的脱敏样本。修改 UI 时，检查设备、错误、拓扑之间的跳转，以及窄窗口和深色模式。

## 切换报告

修改报告切换、筛选或错误详情时，可用两份样例检查上一次的选择是否残留。

1. 保留 [demo.txt](app/demo.txt) 原件。在仓库根目录用 PowerShell 生成只含前 43 行的副本，命令会输出临时文件路径。

   ```powershell
   $sample = Join-Path $env:TEMP ("short-" + [guid]::NewGuid() + ".txt")
   Get-Content app/demo.txt -Encoding UTF8 -TotalCount 43 | Set-Content $sample -Encoding UTF8
   $sample
   ```

2. 导入两份文件。在完整报告的「错误记录」中选中 Xid 79，切换到短样例。应显示「当前日志未见错误记录」，先前的错误详情应消失。
3. 切回完整报告，再往返几次。按[样例说明](docs/usage.md#核对样例中的三张卡)打开两条 Xid 79 的原文，应分别定位到第 45、46 行，地址均为 `PCI:0000:c1:00`。

准备 Windows 便携版时，用最终 ZIP 中的程序复测，见[发布核验](docs/releasing.md)。
