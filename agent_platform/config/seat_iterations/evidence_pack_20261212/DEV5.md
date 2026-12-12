# DEV5 · 邓艾 — L0-1 自证包（IT1 实践载体）

- 迭代目标：前端设计 tokens 与组件规范
- 计划载体（`DEV5.json` practice.tid 原文）：待定（v1.1 补证；原载体 WO-P0-DEV5-EVALCASES-20261027 已 aborted，详见 T19 降级关闭裁决 2026-10-31）
- 导师：ARCH1｜签署入口：`SIGN_QUEUE.md`｜生成日：2026-12-12
- 自证范围：**只证「载体是否存在 + 验收命令实跑 rc」**；导师意见一栏留空，本包不代签、不改任何 `DEV5.json`。

载体路径：设计系统三件套：`portal/static/tokens.css`（唯一物理真源）+ `portal/static/nav.js` + `portal/static/shortscreen.js`，统一器 `tools/unify_nav.py`，漂移门 `tools/check_tokens_drift.py`；被检页面 `portal/dev_legion.html`（三件套引用 + 无自绘 hex 色的落点）

验收命令原文：`python -X utf8 -m pytest agent_platform/tests/test_dev_legion_ui.py -q`

实跑输出：rc=0；关键行 `4 passed in 0.35s`；解释器 `C:\Program Files\Python311\python.exe`；cwd=`C:\项目\老田的AI助手`；实跑日 2026-12-12（本机 Asia/Shanghai）；stdin=DEVNULL

应标状态：passed —— 载体存在且验收命令实跑 rc=0（4 passed），其中 `test_three_piece` 断言页面引用 `/static/tokens.css` 与 `/static/nav.js`、`test_no_hardcoded_hex_colors` 断言 `<style>` 内无任何 hex 色 —— 正好是 gate 的「三件套 PASS + 无自绘色」两条。附证 `tools/check_tokens_drift.py --json` rc=0（scanned 3 / drift 0 / missing 0 / unexpected 0 / warnings 1）。

> 备注：JSON 里 practice.tid 明写原载体 `WO-P0-DEV5-EVALCASES-20261027` 已 aborted、v1.1 补证；本包用三件套作补证载体，与 TARGETS 的「1 个页面组件化改造」不完全同义 —— 是否算达成由 DEV5/ARCH1 签署时裁决。
