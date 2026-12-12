# DEV6 · 胡昭 — L0-1 自证包（IT1 实践载体）

- 迭代目标：数据管道与可观测
- 计划载体（`DEV6.json` practice.tid 原文）：待定（v1.1 补证；原载体 WO-P0-DEV6-TRACE-20261027 已 aborted，详见 T19 降级关闭裁决 2026-10-31）
- 导师：DEV1｜签署入口：`SIGN_QUEUE.md`｜生成日：2026-12-12
- 自证范围：**只证「载体是否存在 + 验收命令实跑 rc」**；导师意见一栏留空，本包不代签、不改任何 `DEV6.json`。

载体路径：`tools/dev_metrics_daily.py`（C6 每日指标：采集份额≥5 / 归属率≥85% / 验证覆盖≥90% / E3 触发 4/4，落 `agent_platform/data/dev/daily_metrics.json`，`--check` 校验结构）+ 测试 `agent_platform/tests/test_dev_metrics_daily.py`

验收命令原文：`python -X utf8 -m pytest agent_platform/tests/test_dev_metrics_daily.py -q`

实跑输出：rc=0；关键行 `4 passed in 7.85s`；解释器 `C:\Program Files\Python311\python.exe`；cwd=`C:\项目\老田的AI助手`；实跑日 2026-12-12（本机 Asia/Shanghai）；stdin=DEVNULL

应标状态：passed —— 载体存在且验收命令实跑 rc=0（4 passed），`test_cli_write_and_check` 走真实 CLI 写+校验（对应 gate 的「验收 rc0」），`test_alerts_each_threshold` 逐阈值断言告警（对应「指标可解释」）。注意载体 docstring 自称 `WO-P0-DEV8-METRICS`（DEV8 的单），与本席 learning material 同源，签署时需确认归属。

> 备注：JSON practice.tid 明写原载体 `WO-P0-DEV6-TRACE-20261027` 已 aborted、v1.1 补证；本包以 dev_metrics_daily 代补证。
