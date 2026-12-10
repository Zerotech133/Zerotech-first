# 提交期凭据扫描留痕（CMP-1043 复核补证）

本目录收录 CMP-1044 审计（结论「有条件 PASS」）要求补交的凭据扫描留痕，用于独立复核「141 HIGH_ENTROPY 均为误报 / 提交放行合规」。

## precommit_secrets.txt（原 `.log`，因仓 `.gitignore` 忽略 `*.log`，入库改用 `.txt` 同内容副本）
- 来源：`%LOCALAPPDATA%\Temp\precommit_secrets.log`（原机系统 TEMP；`C:\Users\t\AppData\Local\Temp\precommit_secrets.log`）。
- 内容：提交钩子 `scan_secrets` 历次运行的追加日志（含 `rc=` 与「未豁免命中数」）。
- 结转时副本 SHA256：`403576628E47587BDD7009FA94CF9B33715087128C2CC75B28849AFBAFEBCE29`（63585 字节）。
- 关键行：`=== 2026-12-10 22:09:00 rc=0 ===`，退出码 `0`（0 个未豁免命中 → 可通过），与 `17cdc5892` 提交时点一致。

> 注：审计环境未能解析到该日志，是因运行被置于隔离 TEMP（`...\zerobound-run-...\`），而日志写在系统 TEMP。本副本即从系统 TEMP 原样结转，供仓内可读复核。

## 口令脱敏（P2 闭环）
`verify/zb-wake3-land-20261210.js` 第 4 段（迁移 0383）已去掉明文口令字面量与写死连接，改由环境变量注入：
- 必备 `ZB_PG_PASSWORD`（或 `PGPASSWORD`）；缺失即抛错、安全失败，不回落任何默认口令。
- `ZB_PG_HOST/ZB_PG_PORT/ZB_PG_USER/ZB_PG_DB` 可选，缺省指向预期本机连接（127.0.0.1:54329/zerobound）。
