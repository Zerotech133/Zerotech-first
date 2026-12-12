# ARCH1 · 曹操 — L0-1 自证包（IT1 实践载体）

- 迭代目标：研发计划拆解与验收标准
- 计划载体（`ARCH1.json` practice.tid 原文）：待定（下一任务；计划载体：下一项目 WBS→工单→验收样例）
- 导师：A0｜签署入口：`SIGN_QUEUE.md`｜生成日：2026-12-12
- 自证范围：**只证「载体是否存在 + 验收命令实跑 rc」**；导师意见一栏留空，本包不代签、不改任何 `ARCH1.json`。

载体路径：`docs/dev/plan_dispatch_sample.json`（WBS 样例，schema `plan_dispatch/v1`，2 要素 E1→DEV3 / E2→DEV4） + 校验器 `tools/plan_dispatch.py`；直接执行物是 dry-run 生成的 devtask/dispatch 命令串

验收命令原文：`python -X utf8 tools/plan_dispatch.py --plan docs/dev/plan_dispatch_sample.json`

实跑输出：rc=0；关键行 `PLAN_OK elements=2` / `ticket=WO-WAR-SCREEN-V1-1-M1-E1 owner=DEV3` / `ticket=WO-WAR-SCREEN-V1-1-M1-E2 owner=DEV4`；解释器 `C:\Program Files\Python311\python.exe`；cwd=`C:\项目\老田的AI助手`；实跑日 2026-12-12（本机 Asia/Shanghai）；stdin=DEVNULL

应标状态：passed —— 载体存在且验收命令实跑 rc=0（`PLAN_OK elements=2`，两要素均生成 `devtask new` + `tianfeng_dispatch` 命令，命令中带 owner 与 acceptance）；gate 的「计划可执行」已证。gate 的另一半「WBS 样例评审通过」属导师意见，归 SIGN_QUEUE 的 A0 签名栏，本包不代签。

> 备注：dry-run 只打印，不落库、不建单（`--apply` 未使用，`tools/plan_dispatch.py` 第 186 行以下才执行）。JSON 里 practice.tid 仍是「待定（下一任务；计划载体：下一项目 WBS→工单→验收样例）」。
