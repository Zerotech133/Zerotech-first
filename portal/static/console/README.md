# 零界 · 主公台（console）

面向上层决策的可视化控制台。**只读投影**：不改任何账本、不派单、不裁决。

## 启动

```powershell
cd C:\项目\老田的AI助手
# 1) 生成/刷新数据（只读聚合 6 个来源）
python -X utf8 tools\build_console_data.py
# 2) 起服务（纯 stdlib，仅回环，默认 8099）
python -X utf8 tools\console_server.py --open
```

打开 <http://127.0.0.1:8099/>

> 为什么不挂在 8091 的 `/static/`：portal 的 static 是「平铺白名单」且不支持子目录，
> 挂进去要改生产文件并重启 8091（L2）。这里独立起服务，不动现有代码。

## 五个舱

| 舱 | 回答什么问题 | 数据源 |
|---|---|---|
| 战役督办舱 | 有多少没动、谁欠着、逾期多久 | tasks.json（doing/review）+ 质询卡 |
| 资产库 | 决策/行动/风险/问题/机制/信号/洞察 各多少、每条什么状态 | 6 个账本的投影 |
| 组织透视舱 | 每个 owner 名下多少任务、完成率、中止数 | tasks.json 按 owner 聚合 |
| 决策参谋舱 | 哪个任务被反复质询却无人答（议题卡五步） | 质询卡 ref_questions 聚合 |
| 经营早报 | 今天 P1–P4 建议、缺了几个源 | `/api/zhuge/brief` |
| **运转面** | 哪些账本该动没动、超了几倍、任务跑了但产出没更新 | mtime + 计划任务 + 期望周期声明 |

## 实时数据（v2）

前端优先请求 **`GET /api/data`**（服务内置，30 秒缓存，`?refresh=1` 强制刷新），
失败才回落到内联 `data.js` / 静态 `data.json`。

实测：首次 3.6s（含 8091 brief 调用 + PowerShell 任务查询），缓存命中 322ms。

## 运转面口径

`tools/build_console_data.py` 顶部 `SURFACE_SPEC` 是**人工声明的期望周期**，
不从 mtime 反推。判据：

| 态 | 判据 |
|---|---|
| 绿 | 实际间隔 ≤ 期望周期 |
| 黄 | ≤ 2×；或时间正常但 `rc≠0`（跑了但失败） |
| 红 | > 2× |
| 黑 | 文件不存在 / 从未成功 |

`by_design=True` 的资产（如记忆只在结案时写）最多判黄，不判红。

## 催办草稿

`python -X utf8 tools/build_capture_drafts.py` → `work/console/drafts/capture_drafts_<ts>.md|.json`

- **只出稿，不发送**：`status=draft`、`sent=false`，脚本内无任何发送调用。
- 同一责任人同一任务的 N 轮质询合并成一条，避免同一件事催 N 遍。
- 责任人不可解析（`UNOWNED` / `unknown-agent`）→ 草稿里标升级至 `A0`。
- 决策参谋舱顶部显示摘要（覆盖人数 / 任务数 / 问题数 / 是否已发送）。

## 口径（重要）

- **七类资产是投影，不是新分类**。每类都标注了「来源」，点进来源可追到原始账本。
- **问题资产做去重**：同 `target_task` + `dimension` 只留最新一条，轮次记在 `×N`。
  实测某任务被质询 48 轮、内容几乎相同——逐条展开会把议题淹没。
- **默认只显示 30 天内**（`含历史` 勾选可看全部）。43 天前的批量废弃任务属历史噪音。
- **UNOWNED 是真实读数**：历史质询卡没有责任人字段，只能按 `target_task` 反查；
  查不到就是 UNOWNED，会显示在矩阵第一行。

## 边界

- 只读：`build_console_data.py` 只读账本、只写一份 `data.json`/`data.js`。
- 不新增计划任务、不改 portal、不重启 8091。
- 未接实时刷新：数据时点写在右上角，需要新数据就重跑第 1 步。

## 文件

```
tools/build_console_data.py      数据导出（只读聚合）
tools/console_server.py          只读静态服务（127.0.0.1:8099）
portal/static/console/index.html 前端（单文件，无 CDN）
portal/static/console/data.json  快照（fetch 用）
portal/static/console/data.js    快照（file:// 内联用）
```

## 常驻（2026-11-24）

| 机制 | 路径 | 说明 |
|---|---|---|
| 计划任务 | `ZhugeConsoleServe` | 每 10 分钟跑 `ops/console_l2/run_console_serve.ps1`，幂等：已 serving 则 skip |
| 登录自启 | `Startup\ZhugeConsoleServe.cmd` | 用户级兜底，双保险（不需要管理员） |

启动器行为：先探 `http://127.0.0.1:8099/api/health` → 通了 skip；不通才起 → 起完再探一次才算成功。
日志：`C:\Temp\console_serve.log`。

> 注册方式用 `schtasks /sc minute /mo 10`（用户级即可）。
> `Register-ScheduledTask` 对这条会报 Access denied，但那是参数引号问题不是权限问题，别被它误导。
