# DEV2 · 刘晔 — L0-1 自证包（IT1 实践载体）

- 迭代目标：模型评估与降级策略
- 计划载体（`DEV2.json` practice.tid 原文）：待定（下一任务；计划载体：选 1 席做 fallback 演练）
- 导师：DEV1｜签署入口：`SIGN_QUEUE.md`｜生成日：2026-12-12
- 自证范围：**只证「载体是否存在 + 验收命令实跑 rc」**；导师意见一栏留空，本包不代签、不改任何 `DEV2.json`。

载体路径：`agent_platform/tests/test_seat_fallback.py`（fallback 链实现与契约，含 `test_real_org_e3_chain_available` 对真实 org E3 链的可用性断言）；「选 1 席做 fallback 演练」的演练记录在仓内**无落盘物**（`git grep 'fallback 演练'` 只命中 `DEV2.json` 与 `docs/dev/capability_iterations.md` 的配置/文档提及）

验收命令原文：`python -X utf8 -m pytest agent_platform/tests/test_seat_fallback.py -q`

实跑输出：rc=0；关键行 `26 passed in 0.89s`；解释器 `C:\Program Files\Python311\python.exe`；cwd=`C:\项目\老田的AI助手`；实跑日 2026-12-12（本机 Asia/Shanghai）；stdin=DEVNULL

应标状态：not_done —— gate 是「演练记录 + 成本/延迟可解释」，两项均无产物；链实现跑绿只是前提证据，不等于演练做过。

> 备注：旁证：`26 passed in 0.89s`。
