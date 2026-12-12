# DEV4 · 杜预 — L0-1 自证包（IT1 实践载体）

- 迭代目标：风控判据与 Go-No-Go 复核
- 计划载体（`DEV4.json` practice.tid 原文）：待定（下一任务；计划载体：v1.1 风控适配器（LV-03））
- 导师：DEV5｜签署入口：`SIGN_QUEUE.md`｜生成日：2026-12-12
- 自证范围：**只证「载体是否存在 + 验收命令实跑 rc」**；导师意见一栏留空，本包不代签、不改任何 `DEV4.json`。

载体路径：`portal/dev_legion_risk_real.py`（LV-03 影子/回测风控聚合适配器）+ 同一验收测试 `agent_platform/tests/test_dev_legion_real.py`；载体验收命令取自 `docs/dev/plan_dispatch_sample.json` 要素 E2

验收命令原文：`python -X utf8 -m pytest agent_platform/tests/test_dev_legion_real.py -q`

实跑输出：rc=0；关键行 `8 passed in 0.40s`；解释器 `C:\Program Files\Python311\python.exe`；cwd=`C:\项目\老田的AI助手`；实跑日 2026-12-12（本机 Asia/Shanghai）；stdin=DEVNULL

应标状态：passed —— 载体存在且验收命令实跑 rc=0（8 passed），其中 `test_risk_real_aggregate_only` 断言只读 `shadow_ledger/backtests` 聚合值、不读 symbol/name/price_at_decision；「单测」已证。gate 的「Go-No-Go 口径确认」属口径裁决，归 DEV5 签名栏。

> 备注：与 DEV3 共用同一测试文件：单跑 rc=0 但两席的证据是同一份输出，签署时请注意这是「一命令两席」而非两套独立证据。JSON practice.tid 仍为「待定（下一任务；计划载体：v1.1 风控适配器（LV-03））」。
