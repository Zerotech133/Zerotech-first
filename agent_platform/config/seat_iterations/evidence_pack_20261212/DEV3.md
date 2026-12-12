# DEV3 · 蒋济 — L0-1 自证包（IT1 实践载体）

- 迭代目标：策略数据契约与回测口径
- 计划载体（`DEV3.json` practice.tid 原文）：待定（下一任务；计划载体：v1.1 策略适配器（LV-02））
- 导师：DEV5｜签署入口：`SIGN_QUEUE.md`｜生成日：2026-12-12
- 自证范围：**只证「载体是否存在 + 验收命令实跑 rc」**；导师意见一栏留空，本包不代签、不改任何 `DEV3.json`。

载体路径：`portal/dev_legion_quant_real.py`（LV-02 策略运行聚合适配器，只读聚合、k≥5 掩码）+ 验收测试 `agent_platform/tests/test_dev_legion_real.py`；载体验收命令取自 `docs/dev/plan_dispatch_sample.json` 要素 E1 的 acceptance 字段（与 `docs/dev/dev_legion_v11.md` §四一致）

验收命令原文：`python -X utf8 -m pytest agent_platform/tests/test_dev_legion_real.py -q`

实跑输出：rc=0；关键行 `8 passed in 0.43s`；解释器 `C:\Program Files\Python311\python.exe`；cwd=`C:\项目\老田的AI助手`；实跑日 2026-12-12（本机 Asia/Shanghai）；stdin=DEVNULL

应标状态：passed —— 载体存在且验收命令实跑 rc=0（8 passed），测试覆盖 `test_quant_real_aggregate_only`（只聚合、不读标的明细）、`test_missing_sources_none`（缺真源返回 None 不 500）、`test_api_real_optional_and_compatible`（字段只增不改）。gate 的「抽样一致 / 脱敏审计」由上述两个断言机检；「导师 pass」归 DEV5 签名栏。

> 备注：JSON 里 practice.tid 仍是「待定（下一任务；计划载体：v1.1 策略适配器（LV-02））」——载体已实现但配置未回写，属本任务禁止改动的字段，故只在这里点出，供 DEV5 签署时一并裁决是否回写。
