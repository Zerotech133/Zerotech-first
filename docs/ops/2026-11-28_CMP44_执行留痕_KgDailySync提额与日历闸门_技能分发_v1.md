# CMP-44 执行留痕：① KgDailySync 提额 + ③A 日历闸门 akshare + ③B 四技能分发 — v1

> 席位：田丰 · 2026-11-28 · 来源：CMP-44（老板 2026-11-28 03:32 指令「执行：①②③④」）。
> 本文档 = ①③A/③B 的证据留痕与操作包；②④ 见各自落档（②设计 v1 + offsite_sync.jsonl 回执；④机器清单变更记录）。

## ① KgDailySync ExecTimeLimit 提额（PT2H → PT2H30M）

### 现状与对照

| 项 | 改前（2026-11-28 实测导出） | 改后（2026-11-28 14:24 已落地，见下） |
|---|---|---|
| ExecTimeLimit | **PT2H** | **PT2H30M** |
| Description | `知识图谱 20 步同步 + 每日简报推送（每日 06:20）` | 追加：`2026-11-28 提额 ExecTimeLimit PT2H->PT2H30M（11-27 pull_global_idx 83min 拖过限被强杀 0x41306；缺陷单 docs/ops/2026-11-28_KgDailySync_0x41306_缺陷单_v1 §三；CMP-44，Seat: 田丰）` |
| XML 留痕 | `ops/KgDailySync_ExecTimeLimit_before_20261128.xml` | `ops/KgDailySync_ExecTimeLimit_after_20261128.xml` |

先例对齐：姊妹任务 AnnHistorySync 11-27 同款提额（PT1H→PT2H30M，XML 描述留痕），其 LogonType=InteractiveToken 故用户级可改；**KgDailySync LogonType=S4U**。

### 权限墙记录（为何待执行）

- 本会话（Medium 令牌，UAC 过滤）更新 S4U 任务被拒 `0x80070005`：`Register-ScheduledTask -Xml` 与 COM `RegisterTaskDefinition`（TASK_UPDATE）均拒绝。
- `sudo` 已被系统禁用（设置→开发者选项）；仓内先例 `ops/deploy_deadline_watch.ps1`、`tools/install_jev_restart_task.ps1` 均要求管理员；T95 判例（2026-11-21）：「Set-ScheduledTask 被拒 0x80070005，未擅自尝试提权」——沿用，不弹 UAC、不绕权限。

### 2026-11-28 13:3x 复验与包文件修复（老板 CMP-4 指令「按计划实施」）

- **发现并修复包文件缺陷**：after XML 此前落盘为「无 BOM 的 UTF-16-LE + XML 声明重复两份」，管理员执行原命令包也必失败（实测 `0x8004131a` XML 格式无效，声明不在文档起始位）。已就地修复为单声明 + BOM（与 before 包同款标准格式），.NET `[xml]` 加载通过、`ExecutionTimeLimit=PT2H30M` 与描述留痕核对无误。
- 修复后以既定命令原样重试注册：`HRESULT 0x80070005 拒绝访问`（Medium 令牌更新 S4U 任务，权限墙如实复现）——按 T95 判例不提权不弹 UAC。**管理员一键命令包现已真实可用**（原包缺陷已排除，命令原文不变）。
- 待办不变：管理员执行本节「一键执行包」→ 次日 06:20 观察运行结果（Last Result + `C:\Temp\kg_sync_task.log`）。

### 2026-11-28 14:24 落地实录（老板于管理员 PowerShell 执行一键命令包）✅

- 老板在管理员会话原样执行本节既定命令包，回显 `\KgDailySync  State=Ready` —— S4U 权限墙由有权侧打通，**提额正式落地**。
- 本席复验（`Export-ScheduledTask` + `Get-ScheduledTask`，四项断言全过）：
  - `ExecutionTimeLimit="PT2H30M"` ✓（旧值 PT2H 已不在 XML）；
  - 描述含留痕 `2026-11-28 提额 ExecTimeLimit PT2H->PT2H30M` ✓（DescLen=186）；
  - `State=Ready`、`NextRun=2026-11-29 06:20:00` ✓。
- 今日（11-28）06:20 的 `LastTaskResult=0x1` 系旧限值下运行 + 重注册后的字段口径，非本次改动结论，不作判读；**验证点 = 11-29 06:20 新限值首跑**（Last Result 与 `C:\Temp\kg_sync_task.log`，当日 task-exit-audit 汇总会覆盖）。
- §① 状态：「待有权执行」→「已落地，待次日观察」；无其他待办。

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

### 公司分发面现状（2026-11-28 上午盘点）

- 分发面目录：`C:\Users\t\AppData\Roaming\zerobound\instances\default\skills\266d88d7-4401-4c39-a4bf-b78e5611487c\`（当时 15 个源库技能副本；缺失的正是本四技能）。平台技能清单 API 同步可见（GET /api/companies/{id}/skills 当时 38 项）。

### 2026-11-28 13:3x 平台注册完成（老板 CMP-4 指令「按计划实施」——前结论修正：代理可经平台 API 注册）

- **前结论修正**：「注册属技能页操作、代理无法写平台 DB」不成立——平台有完整技能 API（`references/company-skills.md`）：`POST /api/companies/{id}/skills`（managed local create，仅建脚手架）与 `POST /api/companies/{id}/skills/import`（外部源导入，支持本地路径）。
- **路径发现**：首试 `POST /skills`（name+sourceType+sourceLocator）得 201 但内容为模板壳（副本 SKILL.md=占位符，fileInventory 仅 SKILL.md）×4 —— 4 个壳记录已全部 `DELETE /skills/{id}` 清理（200×4）。改走 import 时命中工作区边界：`skill_workspace_boundary_denied`（C:\aios 源不在已配置工作区根，本地导入仅接受已配置工作区或公司托管技能目录）。按平台 remediation 走合规路径：**技能拷入公司托管技能目录 → 从该目录 import**。
- **实施**：四技能（剔除 `__pycache__`/`*.bak*`）拷入 `...\instances\default\skills\266d88d7-4401-4c39-a4bf-b78e5611487c\{t-decision-engine,t-sanchao,guanyu,huangzhong}` → `POST /skills/import {"source": <托管目录路径>}` ×4 全部 201。全程以本席自身令牌（Bearer + X-ZeroBound-Run-Id）调用，未绕任何权限边界。
- **核验（全绿）**：GET /skills 总数 38→42，四记录 key=`company/266d88d7-.../<name>`；fileInventory 完整（references+scripts 如实纳入）；trustLevel 由平台按内容自动分级 = `scripts_executables`（t-decision-engine/t-sanchao/huangzhong，与公司现有 15 个本地技能口径一致）、`markdown_only`（guanyu 纯席位卡）；托管副本 SKILL.md 与源库 sha256 **4/4 全等**。计划口径「markdown_only」按平台原生分级落地（平台自分类，非本席强行升档；如需降档为一键可改，待老板示意）。
- **遗留**：四技能已入库**未挂 agent**（attachedAgentCount=0）——挂到哪些席位属分配决策（技能同步 API `POST /api/agents/{id}/skills/sync` 就绪），待排期；huangzhong verify.py 归档路径陈旧为源库维护项不变。

### 2026-11-28 17:52 技能挂接落地（老板 CMP-4 指令「按建议挂」——上节遗留收窄）

- **决策**：老板 2026-11-28 09:45 UTC 在 CMP-4 会话对「四技能默认挂法建议」批复**「按建议挂」**：t-decision-engine、t-sanchao → 赵云席位；guanyu、huangzhong 待对应席位创建（CMP-40/41 十三席位扩编线）时挂接。
- **执行**：`POST /api/agents/263df8b8-b25f-40df-a36f-d4c176bf518b/skills/sync`（mode=add，desiredSkills=[`local/c8b26d73ff/t-decision-engine`, `local/9a18815915/t-sanchao`]）→ **200**。赵云席位=263df8b8（legion_evolution_officer，田丰下辖，做T线，与 t-approval-terminal 同链）。全程本席自身令牌（Bearer + X-ZeroBound-Run-Id）。
- **核验（全绿）**：回读 desiredSkills=5 项（3 内置运行时 + 两目标，原集合未动，mode=add 幂等）；GET /skills 复核 t-decision-engine / t-sanchao **attachedAgentCount 0→1**；平台 warning「OpenCode 走共享技能目录（~/.claude/skills）分发」属适配器已知口径，非错误。
- **guanyu / huangzhong**：按决策保持未挂（attachedAgentCount=0），挂接条件=席位创建。
- **遗留收窄**：原「四技能已入库未挂 agent」→ 仅剩 guanyu/huangzhong（条件挂接）；huangzhong verify.py 归档路径维护项不变。
