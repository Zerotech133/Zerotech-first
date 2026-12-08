---
name: command-console
description: 指挥台（zhuge-c2）开发维护：接口/视图/派单/重启。当改指挥台代码或派单时用。
---

# 指挥台工程（zhuge-c2 · 指挥体系总工程师）

## 何时用
- 改/加 zhuge-c2 的聚合接口、视图层、指令通道（落地 P1 能看 / P2 能派 / P3 能追 / P4 能建议）
- 派单（调 devtask 建任务单）、重启 8130/8140、修指挥台缺陷

## 架构速查

| 件 | 端口 | 内容 |
|---|---|---|
| api/（FastAPI） | 8130 | `GET /api/c2/state`（四面快照）、`GET /api/c2/health`、`POST /api/c2/order`（P2 派单） |
| web/ | 8140 | index.html（一屏四区）+ selftest.html（验收自检）+ serve.py（静态+反代） |
| api/collectors/ | — | situation / seats / data / orders / tasks / seat_extras / state |
| api/config.py | — | C2_* 环境变量覆盖路径；数据源全只读 |

四面 = situation（态势）/ seats（席位）/ data（数据）/ orders（指令）。每个数字都带 `source`（路径或 URL），响应体无裸数值——这是 P1 判据，加字段时要保持。

## 派单（P2 指令通道）

**只调 `devtask.py new`（tasks.json 的合法写者），不直接写账本、不改 devtask 源码。** 派单端点 = POST `/api/c2/order` → subprocess 调 devtask new → 落账。

devtask new（cmd_new）关键机制：
- **owner 从环境变量推断，没有 --owner 参数**：`AGENT_NAME`（否则 `DEVTOOL_AGENT`）。派单给谁 = subprocess 的 env 设 `AGENT_NAME=<承接人>`。
- **`--acceptance` 只有显式带 `--dept` 时才落 `acceptance_cmd`**（否则该字段不落账）。要落验收判据必带 `--dept`（general 也行）。
- **`due`（期限）账本 schema 有、但当前 cmd_new 不写它**（无 --due 参数，命令退化）：历史单里有 due 字段 ≠ 建单命令支持期限。期限暂以 desc 后缀 `[due:YYYY-MM-DD]` 承载，待补 --due 再正式落字段。
- 无 abort 命令；`--explore` 开 explore 单（status=explore、不进 active 列表、不建 worktree/分支）——用 explore 做端到端自测，副作用最小。
- 成功判据：returncode==0 且 stdout 含「已开」。
- subprocess 用 list 传参（无 shell 注入）；cwd = devtask REPO 根（`TASKS_SCRIPT` 的 parent.parent）。

## 重启 / 部署

8130 的 `uvicorn.run` 无 reload——改完代码必须 kill 旧进程重拉，否则在线接口还是旧模块（函数级验证对了、在线却还是旧值）。
- kill：`taskkill /PID <pid> /F`（`netstat -ano | grep :8130` 找 pid）
- 拉起（**用 serve_guard 认可的命令格式**）：`python -X utf8 -m uvicorn api.app:app --host 127.0.0.1 --port 8130`（cwd=zhuge-c2）。serve_guard 的 `looks_like_ours` 要求命令行同时含「uvicorn」和「api.app:app」，别用 `run_server.py`（命令行是 `python run_server.py`，不含这俩字样，守护认不出、会重复拉起）。

## 关键 pitfall

- **未闭环/待办是跨记录累积状态，不是单文件快照**：解析要遍历所有记录累积（定案派单 ∪ − 已闭环 ∪），不要只取最新一份——最新那份可能还没定案（无「## 定案」小节），会把上一份定案但未闭环的欠账沉底成 null。
- **验收/判据优先于交付物标题**：commit / 标题写「已交付 P2」不算数，判据原文（写动作 + 账本字段 + 通知链路）优先。
- **判字段支持与否，追到建单命令的落账代码**：账本里某字段有值，可能是历史单或别的命令写的（命令退化），别只看账本就判「支持」。
- **验收「能看」要真打开一屏跑自检，别只验接口层 JSON 带 source**：接口层四面都有数字、无裸数值，仍可能掩盖「某个面关键数字是 null」的真缺陷（如关羽卡 todo=null）。真缺陷只在浏览器点开每一格、断言每个数字时才暴露。验收 = 跑 `web/selftest.html`（headless Edge `--dump-dom` 或浏览器），看 PASS/FAIL 计数，不是看接口返回。

## 台账留痕（flow.py → 飞书 Base）

- flow.py（`dsh-desktop/.../trabalho/flow.py`）经 `lark-cli` 写飞书 Base 多维表格（军机流转表）。
- 迁到 hermes 后要 `lark-cli config bind --source hermes --identity bot-only`——bind 是写操作、锁定身份策略，**必须先让用户确认 identity（bot-only/user-default），默认 bot-only**，不确认不碰 bind。
- flow.py 硬编码 `--as user`，与 bot-only 的 strict mode 冲突：bot-only 下要去掉 `--as user`，用 bot 身份记台账（记录内容不变，只是身份变了）。

### 「留痕失败: null」排查（真因藏在 lark-cli 返回里，别在 flow.py 里猜）

flow.py 的 `run_cli` 在 lark-cli 返回非预期 JSON 时只吐「留痕失败: null」，把真实 error 吞了。
**直接跑同款 lark-cli 命令看返回**（`lark-cli.cmd base +record-list --base-token <B> --table-id <T> --format json`），错误会落到下面四层之一，逐层修：

1. `not_configured` → 没 bind（`config show` 确认），先 `config bind --source hermes --identity bot-only`。
2. `strict mode is "bot", only bot-identity commands available` → 带了 `--as user` 但 bind 是 bot-only，去掉 `--as user`。
3. `app_scope_not_applied`（99991672）→ bot 应用没申请该 scope。**scope 逐项独立**：`base:record:read`（读记录）、`base:record:create`（写记录）、`base:field:read`（读字段）各要单独申请，读通了 ≠ 写通。写台账要 `base:record:create`；只有应用管理员能在开放平台点，scope-apply 链接由错误信息直接给出。
4. `--json invalid JSON file path ... outside the built-in allowlist` → lark-cli 的 `--json @file` 只认「当前工作目录 / 账户临时目录 / home/files」三个根，flow.py 把 `_tmp_flowcreate.json` 写在自己目录（dsh-desktop/.../trabalho）不在内。改 `--json` 直接传 JSON 字符串（`--json json.dumps({'create_records':[row]}, ensure_ascii=False)`，list 形式传参）绕开 @file。
