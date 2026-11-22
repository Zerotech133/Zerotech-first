# A1 方案 A 执行回执 · 2026-11-18

- 批准：老田 08:35「重开 T1 窗口，批 A1 方案 A」（T1 原窗口 07:45–08:20 已过，由本指令重开）
- 批件：`C:/Users/t/WorkBuddy/2026-11-05-11-36-34/a1_five_elements_20261118.md`
- 执行时点：2026-11-18 08:35–08:45（距禁止窗口 09:30 之前，当日 09:36:30 生效）
- 性质：Windows 计划任务触发时刻变更（系统级动作），五要素齐备，**仅改一个时间值**
- 结论：**已执行，验收 PASS（falsifier 1 / 4 / SCHED）**；falsifier 2 / 3 / 5 为未来时点，标 PENDING

---

## 1. 五要素对照（按批件逐条落实）

| 要素 | 批件要求 | 实际执行 |
|---|---|---|
| 对象 | `\PaperTrade` 第一个 `MSFT_TaskDailyTrigger`；18:25 trigger / Action / Principal / Settings 全不动 | 前置断言 `Triggers.Count==2`、`trigger0==09:35:00`、`trigger1==18:25:00`、`State==Ready` 全通过后才改；统一字段集逐项比对，非 StartBoundary 字段全部 `SAME=True` |
| 动作 | `Export-ScheduledTask` 备份 → 取现有 trigger 对象改 StartBoundary → `Set-ScheduledTask -Trigger` → 读回 + XML 按字节 diff | 按序执行；**未**用 `New-ScheduledTaskTrigger` 重建；`DaysInterval=1` / `Enabled=True` / `Repetition` / `InteractiveToken` / `PT72H` / `IgnoreNew` 全部保留 |
| 时点 | T1（当日生效）或 T2（次日生效）；禁止 09:30–09:35 盘中改 | 老田重开 T1 ⇒ 08:35–08:45 执行，`NextRunTime = 2026-11-18 09:36:30` 由任务调度器确认**当日生效** |
| 回滚 | 备份 XML 落 `deliverables/`（按字节留档 + sha256） | `a1_papertrade_trigger_backup_20261118.xml`（1669 B / sha16 `0bdd9df21337c9cc`）+ UTF-16 BOM 副本（3340 B / sha16 `a5b51684145d29ad`）+ 可执行回滚脚本 `a1_rollback_papertrade_20261118.ps1`（1323 B / 纯 ASCII / sha16 `6166cc92c84fd321`） |
| 验收 | 5 条 falsifier，任一不过即回滚 | 见 §3；1 / 4 / SCHED PASS，2 / 3 / 5 为未来时点 PENDING |

## 2. 实际变更（唯一一处）

```
-      <StartBoundary>2026-11-14T09:35:00+08:00</StartBoundary>
+      <StartBoundary>2026-11-14T09:36:30+08:00</StartBoundary>
```

- 改前 XML：1669 B / sha16 `0bdd9df21337c9cc`；改后 XML：1669 B / sha16 `f0e3557164309191`
- unified diff `CHANGED_LINE_COUNT = 2`（一减一增）、`NON_STARTBOUNDARY_CHANGES = NONE`
- **把新 StartBoundary 换回旧值后与改前 XML 逐字节相等**（归一化 EOL 后）= `True`
- 日期部分 `2026-11-14` 与时区 `+08:00` 均保留；只改时刻
- 新字面量码点 `[50,48,50,54,45,49,49,45,49,52,84,48,57,58,51,54,58,51,48,43,48,56,58,48,48]`（无串味）

## 3. 验收结果

| 判据 | 结果 | 证据 |
|---|---|---|
| **falsifier 1** | **PASS** | XML diff 只有 StartBoundary 一处；State=Ready；trigger = `09:36:30` / `18:25:00`；统一字段集下 Actions / Principal / Settings 全 `SAME=True`；`DaysInterval=1`、`Enabled=True` 未变 |
| **FALSIFIER_SCHED**（补充） | **PASS** | `Get-ScheduledTaskInfo`：`NextRunTime = 2026-11-18 09:36:30`、`LastRunTime = 2026-11-17 18:25:01`、`LastTaskResult=0`、`NumberOfMissedRuns=0` |
| **falsifier 4** | **PASS**（按今日正式基线） | `latest.json` 22249 B / 07:36:00 / sha16 `9c7464516ec322c0`，与 `premarket_data_gate_20261118.json` 字节一致，`date=2026-11-18`、`DEGRADED PASS=31 FAIL=4`；08:30 后 `data_gate/` 零新文件 ⇒ 未被二次覆盖 |
| **falsifier 2** | **PENDING** | 09:25 核当日分钟首片 mtime（预期仍约 09:35:18，早于新触发 72 秒以上） |
| **falsifier 3** | **PENDING** | 09:36:30 后核 `C:/Temp/paper_open_20261118.log`：6 买单是否有可见价、有无 `[open][FAIL-LOUD]`；`trades.jsonl` 当日新增 BUY > 0；5 卖单单独记录不臆断 |
| **falsifier 5** | **PENDING（条件性）** | 若仍零成交 ⇒ 立即回滚 + 转方案 B + 补当日 P0 回执（须另批） |

### 3.1 falsifier 4 口径订正（重要）

批件原文写的是「07:30 `latest.json`（23,299 B / sha16 `5975f5e8264bfbea`）未被覆盖」——这是 **11-17 的旧基线**，已被 11-18 07:30 正式首跑覆盖。本次按**今日正式基线**验收「未被二次覆盖」，不拿旧哈希硬套，也不把正常的每日覆盖误判成双跑污染。

### 3.2 一次自纠：falsifier 1 初次假红

第一次验收脚本报 `FALSIFIER_1 = FAIL`，逐条归因后确认是**验收脚本构造错，不是任务被改坏**：改后探针少采集了 `TaskPath` / `Actions.WorkingDirectory` / `Settings.WakeToRun` 三个字段，导致字典字段集不对称而误报差异。XML 按字节 diff（权威判据）当时已全绿。处置是**重采统一字段集探针后重验**，未动任务、未回滚、未重试改动。重验后三项全 `SAME=True`。

## 4. 静态核查：改时刻是否会掉进错误分支

- `run_paper_trade.ps1:30-32` 用 `Get-Date -Format 'HHmm'` 分流：`$h -ge '0920' -and $h -lt '1200'` ⇒ open；`$h -ge '1501'` ⇒ review+equity；否则 skip。
- 实测 `09:36:30 → HHmm='0936'`，`NewInOpenWindow=true`、`Verdict=OPEN` ⇒ **不会掉进 skip 分支**，18:25 的 review 窗口不受影响。
- `paper_trade.py` 中 `0935` / `09:35` / `0936` / `09:36` 硬编码 count 全为 0；取价走 `resolve_visible_prices(codes, day, decision_time)` 从 `MINUTE_ROOT/d_<day>/part_*.parquet` 读，无写死时刻。
- `SESSIONS = (("09:30","11:30"),("13:00","15:00"))`，`_assert_session("09:36")` 通过。

### ★ 4.1 必须随结论携带的口径变化

`cmd_open(day, decision_time=None)` 里 `decision_time = decision_time or _now_hhmm()`，而启动器 `run_paper_trade.ps1` 调用 `python paper_trade.py open` **不带 `--decision-time`** ⇒ 决策时刻取运行时刻的 `HH:MM`。

改触发后 `decision_time` 从 `09:35` 变为 `09:36`，`resolve_visible_prices` 的 `cut` 由 `09:35:00` 推后到 `09:36:00`，成交价基准从「09:34 那根 close」变为「09:35 那根 close」。这符合「决策时点已可见价」的既有定义（09:36 决策时 09:35 那根确已可见），**不是 bug，也不是回填未来价**；但 11-20 一周复核与 `trades.jsonl` 的 `decision_time` / `price_visible_at` 字段必须按新口径解读，不得把它当异常或当成与 11-13 样本同口径混算。

## 5. 回滚（两条路径，均未执行）

**首选 · 对称回滚（零重注册风险，推荐）**
```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\aios\deliverables\a1_rollback_papertrade_20261118.ps1
```
脚本自带三条前置断言（trigger 数 / 当前 09:36:30 / 第二 trigger 18:25:00），不满足即 `ROLLBACK_ABORT` 不改动；改完读回 `ROLLBACK_TRIGGERS` / `ROLLBACK_STATE` / `ROLLBACK_NEXTRUN`。脚本**纯 ASCII、25 行 LF**，避免 PS 5.1 按 GBK 读 UTF-8 无 BOM 脚本吞换行的事故。

**备选 · XML 重注册（批件原路径）**
```powershell
Register-ScheduledTask -TaskName PaperTrade -Xml (Get-Content 'C:\aios\deliverables\a1_papertrade_trigger_backup_20261118_utf16.xml' -Raw)
```
注意：① `Register-ScheduledTask` **没有** `-LogonType` 参数，传了会整体注册失败却仍打印后续行；② 用 UTF-16 BOM 副本，与 XML 声明 `encoding="UTF-16"` 一致；③ 重注册会重建任务定义，风险高于对称回滚，故列为备选。

任一回滚后的验收：trigger = `09:35:00` / `18:25:00`、State=Ready、Action/Principal 与备份一致。

## 6. 边界

- **零脚本改动**：`paper_trade.py`（11-17 06:11:33 / 51668 B）、`run_paper_trade.ps1`（11-14 14:41:10 / 5062 B）mtime 与 size 未变。
- **零数据改动**：`todays_picks.json` / `account.json` / `trades.jsonl` / `equity.jsonl` 全部 untouched；未补单、未重跑 open、未生成任何 11-18 P0 回执。
- **零 git 操作**：未 `git add` / 未 commit / 未 push；本次 4 个新文件均为 `deliverables/` 下未跟踪资产。
- **零服务启停**、零 RULES/判据/参数改动。
- 07:30 数据降级 `DEGRADED PASS=31 FAIL=4` 仍在，今日恢复成交后任何观察结论仍须带降级标记。
- **open rc fail-loud 未修**：`paper open rc=0` 可能假绿，09:36:30 后必须看 `paper_open_20261118.log` 的 `[open][FAIL-LOUD]`，不能只看退出码。

## 7. 遗留待办（本批未授权，需老田另批）

1. **任务书措辞同步（P1）**：automation `2bcfce1e`（11-20 一周复核）任务书仍写「PaperTrade 触发已由老田明确批准改为 09:35 open / 18:25 review+equity」，现已过时。A2 裁定段未涉及触发时刻。需一句话授权把该措辞同步为 09:36:30，否则复核报告可能按旧时刻归因。
2. `paper_trade.py`（F2 修复）仍 ` M` 未入库 —— 换机丢失风险最大的一项，B2 只批了 `tools/premarket_data_gate.py`。
3. `run_paper_trade.ps1` 的 open rc fail-loud 未修（P1）。
4. 09:35 上游 `tdx_rtmin_roll` 落盘链路延迟未从根上修；若某天首片晚于 09:36:30 仍会零成交（批件已注明此残余风险）。

## 8. 下一节点

09:25 核分钟首片 mtime → **09:36:30** 后核 6 买 / 5 卖成交、`[FAIL-LOUD]`、`trades.jsonl` 新增行（falsifier 2/3）→ 18:25 review+equity → 11-20 15:30 一周复核（按 A2 性质键逐日判定；若 11-18 恢复成交有新建仓位 ⇒ 不满足第②项 ⇒ 该净值点**不排除**）。

若 falsifier 3 仍零成交，按 falsifier 5 立即回滚并转方案 B（须另批）。
