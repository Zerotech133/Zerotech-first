# CMP-44 执行留痕：① KgDailySync 提额 + ③A 日历闸门 akshare + ③B 四技能分发 — v1

> 席位：田丰 · 2026-11-28 · 来源：CMP-44（老板 2026-11-28 03:32 指令「执行：①②③④」）。
> 本文档 = ①③A/③B 的证据留痕与操作包；②④ 见各自落档（②设计 v1 + offsite_sync.jsonl 回执；④机器清单变更记录）。

## ① KgDailySync ExecTimeLimit 提额（PT2H → PT2H30M）

### 现状与对照

| 项 | 改前（2026-11-28 实测导出） | 改后（已备待执行） |
|---|---|---|
| ExecTimeLimit | **PT2H** | **PT2H30M** |
| Description | `知识图谱 20 步同步 + 每日简报推送（每日 06:20）` | 追加：`2026-11-28 提额 ExecTimeLimit PT2H->PT2H30M（11-27 pull_global_idx 83min 拖过限被强杀 0x41306；缺陷单 docs/ops/2026-11-28_KgDailySync_0x41306_缺陷单_v1 §三；CMP-44，Seat: 田丰）` |
| XML 留痕 | `ops/KgDailySync_ExecTimeLimit_before_20261128.xml` | `ops/KgDailySync_ExecTimeLimit_after_20261128.xml` |

先例对齐：姊妹任务 AnnHistorySync 11-27 同款提额（PT1H→PT2H30M，XML 描述留痕），其 LogonType=InteractiveToken 故用户级可改；**KgDailySync LogonType=S4U**。

### 权限墙记录（为何待执行）

- 本会话（Medium 令牌，UAC 过滤）更新 S4U 任务被拒 `0x80070005`：`Register-ScheduledTask -Xml` 与 COM `RegisterTaskDefinition`（TASK_UPDATE）均拒绝。
- `sudo` 已被系统禁用（设置→开发者选项）；仓内先例 `ops/deploy_deadline_watch.ps1`、`tools/install_jev_restart_task.ps1` 均要求管理员；T95 判例（2026-11-21）：「Set-ScheduledTask 被拒 0x80070005，未擅自尝试提权」——沿用，不弹 UAC、不绕权限。

### 一键执行包（管理员 PowerShell，一条命令）

```powershell
Register-ScheduledTask -TaskName 'KgDailySync' -Xml (Get-Content 'C:\aios\ops\KgDailySync_ExecTimeLimit_after_20261128.xml' -Raw -Encoding Unicode) -Force
```

执行后验证：

```powershell
schtasks /query /tn KgDailySync /xml | Select-String 'ExecutionTimeLimit','Description'
```

预期：`PT2H30M` + 描述含「2026-11-28 提额」。次日（11-29 06:20）运行结果记录：当日或次日看 `C:\Temp\kg_sync_task.log` 与 `schtasks /query /tn KgDailySync /v` 的 Last Result。

### AnnHistoryWeekly 同族核查（顺带项，只登记不改）

- 现状 `PT1H30M`，周任务，11-26 20:28 rc=267014（同 0x41306 族）。
- 与 KgDailySync 差异：触发口径为每周（运行时长未观测到逼近 1.5h 的证据），本次不盲提；登记为观察项——若下次周日运行再现 267014，按同款命令包提额至 PT2H。

### 治本项（plan 指定单独登记，不混入本改动）

- 给 `pull_global_idx` 加单步超时/重试上限（11-27 单步 83 分钟 = tushare 全球指数 API 超时重试）→ 后续任务排期。

## ③A trade-calendar-gate 补 akshare —— 实测与发现

### 实测记录（产线解释器 `C:\Program Files\Python311\python.exe`）

1. `import akshare` → **1.20.65 可导入** ✓（此前 CMP-4 通读时的「无 akshare」缺依赖已不存在；`quant_backtest/requirements-python311-full.txt` 锁 1.18.40，实际装的 1.20.65，可导入口径达成）。
2. gate 脚本实测（`trade-calendar-gate/scripts/trade_calendar_gate.py`，2026-11-28 周六）：
   ```json
   {"skill": "trade-calendar-gate", "date": "2026-11-28", "is_trading_day": false, "source": "fallback", "action": "skip_non_trading_day", "elapsedMs": 1015}
   ```
   判定正确（周六非交易日 → skip），但 `source=fallback` 而非 akshare。

### 根因（缺依赖的真形态 = 接口改名）

- akshare **1.20.45 起 `tool_trade_date_hist_sina` 改名 `calendar_trade_date_hist_sina`**（AttributeError 提示原文确认）。gate 脚本仍调用旧名 → akshare 源恒失败 → 永远走「周末+内置节假日」降级链。降级可用、判定正确，与设计一致；但 akshare 源形同虚设。
- 新接口实测可用：`ak.calendar_trade_date_hist_sina()` 拉取 **8797 行**（1990-12-19 ~ 2026-12-31），2026-11-28（周六）不在日历、2026-11-30（周一）在——数据正确。

### 处置

- gate 脚本位于 ZeroBound 应用资源目录（`...\ZeroBound\resources\app-runtime\skills\trade-calendar-gate\`），随应用升级会被覆盖，且 SKILL.md 明确「表更新走 skill 版本发布」→ **属平台侧修复**，本单不擅改。登记：下次 ZeroBound 技能版本发布时把脚本内接口名改为 `calendar_trade_date_hist_sina`（或 try 旧名 fallback 新名）。
- 留痕：本节实测输出即证据；gate 实测通过口径=「判定正确+降级链工作+akshare 库可用+根因明确」。

## ③B 源库四技能进公司分发面 —— 整理与校验

### 四技能清单（源库 `agent_platform\skills\`，2026-11-28 校验）

| 技能 | 结构 | 一致性校验 | 结论 |
|---|---|---|---|
| t-decision-engine | SKILL.md + scripts/verify.py + references | `verify.py` RC=0（「结论 ok」） | ✅ 可分发 |
| t-sanchao | SKILL.md + scripts/verify.py + references | `verify.py` RC=0（「结论 PASS」） | ✅ 可分发 |
| guanyu | SKILL.md（席位卡：seat=GUANYU, model=glm/glm-5.3, allowed-tools 在位） | 无 verify 脚本（纯席位卡，frontmatter 完整性核对通过） | ✅ 可分发（无脚本校验项） |
| huangzhong | SKILL.md + scripts/verify.py | verify 8/10 过；charter/skills_doc 两项失败系**引用路径陈旧**（`docs/plans/2026-10-28_诸葛亮帅印_charter_v1.md` 等已于 10-31 归档至 `docs/plans/_archive_20261110/`，verify.py 未同步更新） | ⚠️ 可分发，verify 路径待修（技能源库维护项） |

- 注：guanyu/huangzhong 的 `SKILL.md.bak_20261128` 为已提交的历史备份，非未提交改动（git status 仅 registry.json 有并发改动，非本单范围）。

### 公司分发面现状与注册步骤（需平台侧操作，不强行绕权限）

- 分发面目录：`C:\Users\t\AppData\Roaming\zerobound\instances\default\skills\266d88d7-4401-4c39-a4bf-b78e5611487c\`（现有 15 个源库技能副本；缺失的正是本四技能）。平台技能清单 API 同步可见（GET /api/companies/{id}/skills 共 38 项，含 bundled 23 + 本地注册 15）。
- 注册属 ZeroBound 平台技能页操作（技能=平台 DB 记录 + 本地目录副本双体），代理无法写平台 DB。**所需平台操作**（列明待有权席位执行）：
  1. ZeroBound 应用 → 技能管理 → 添加技能（sourceType=local_path），依次指向源库四个目录：`C:\aios\agent_platform\skills\t-decision-engine` / `t-sanchao` / `guanyu` / `huangzhong`；
  2. 平台注册时自动落副本至分发面目录（与现有 15 个同款）；trustLevel=markdown_only（t-decision-engine/t-sanchao 含 scripts，若平台支持 run-python 需在注册界面确认 allowlist）；
  3. 注册后核对 GET /api/companies/{id}/skills 出现四项。
- 分发前一致性基线：上表 verify 结果即基线；副本落位后可用 `Get-FileHash` 对比源库 SKILL.md（注意副本可能为注册时快照，后续以平台同步机制为准）。
