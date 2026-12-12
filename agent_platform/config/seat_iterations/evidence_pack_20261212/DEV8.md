# DEV8 · 郝昭 — L0-1 自证包（IT1 实践载体）

- 迭代目标：数据可视化与空错态
- 计划载体（`DEV8.json` practice.tid 原文）：WO-P0-DEV8-METRICS-20261027
- 导师：DEV5｜签署入口：`SIGN_QUEUE.md`｜生成日：2026-12-12
- 自证范围：**只证「载体是否存在 + 验收命令实跑 rc」**；导师意见一栏留空，本包不代签、不改任何 `DEV8.json`。

载体路径：作战屏页面 `portal/dev_legion.html`（v1）+ `portal/dev_legion_v2.html`（v1.1 四区布局）+ 只读 API `portal/api_dev_legion.py`；契约 `docs/dev/legion_screen_contract.json`，实现口径 `docs/dev/dev_legion_v11.md`

验收命令原文：`python -X utf8 -m pytest agent_platform/tests/test_dev_legion_v2_ui.py agent_platform/tests/test_dev_legion_api.py -q`

实跑输出：rc=0；关键行 `23 passed, 1 skipped in 0.78s`；解释器 `C:\Program Files\Python311\python.exe`；cwd=`C:\项目\老田的AI助手`；实跑日 2026-12-12（本机 Asia/Shanghai）；stdin=DEVNULL

应标状态：passed —— 载体存在且验收命令实跑 rc=0（23 passed / 1 skipped），两态证据齐：有真源态由 `test_api_real_optional_and_compatible`+`test_live_api_readonly` 覆盖，无真源态由 `test_decisions_api_v2_and_fallback` / `test_missing_sources_none` 覆盖（缺真源时 `real` 字段不出现、不 500）。

> 备注：唯一 skip：`test_dev_legion_v2_ui.py:258` —— 「设 CAOCAO_PW=1 才跑 Playwright 证据（默认不依赖浏览器）」，即浏览器实拍证据本轮未跑，纯 DOM/契约层已验证。
