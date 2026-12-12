# OPS1 · 王基 — L0-1 自证包（IT1 实践载体）

- 迭代目标：部署/重启演练与五要素
- 计划载体（`OPS1.json` practice.tid 原文）：待定（下一任务；计划载体：一次受控重启演练（审批后））
- 导师：DEV1｜签署入口：`SIGN_QUEUE.md`｜生成日：2026-12-12
- 自证范围：**只证「载体是否存在 + 验收命令实跑 rc」**；导师意见一栏留空，本包不代签、不改任何 `OPS1.json`。

载体路径：`portal/start_portal_api.ps1`（portal API 启动器：K-RESTART 哨兵标志 `C:\Temp\PORTAL_API_RESTART.flag` 触发按端口 8091 杀孤儿后重启；K234 health-lock 绕过）；重启规范散在 `docs/CURRENT_RUNTIME_MATRIX_2026-10-17.md` 等全局文档里，**无 OPS1 专属「重启前后验证 + 回滚预案」产物**

验收命令原文：`powershell -NoProfile -Command "$e=$null;$t=$null;[System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path portal\start_portal_api.ps1).Path,[ref]$t,[ref]$e); $e.Count"`

实跑输出：静态解析 rc=0，`parse_errors=0（0 条语法错误）`；gate 要求的「重启前后验证 + 回滚预案」无产物、受控重启未执行；解释器 `C:\Program Files\Python311\python.exe`；cwd=`C:\项目\老田的AI助手`；实跑日 2026-12-12（本机 Asia/Shanghai）；stdin=DEVNULL

应标状态：not_done —— gate 是「一次受控重启演练（审批后）+ 重启前后验证 + 回滚预案」：演练未执行（脚本会 `Stop-Process` 8091 上的 live 进程，属不可逆操作且需审批），仓内也无本次演练的前后验证记录与回滚预案落盘。静态语法解析只证明脚本能解析，不构成 gate 验收，**不得据此标 passed**。

> 备注：实跑 `parse_errors=0`（0 条语法错误）。补证路径：申请一次受控重启窗口 → 落「重启前 8091 状态/重启后 8091 状态/回滚步骤」三段证据 → 再用同一条 gate 复判。
