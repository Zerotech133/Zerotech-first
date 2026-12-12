# ADR-029：devtask 补齐 `reopen` 能力（在册单的 worktree/分支重建）

> 状态：**生效（A0 老田 2026-12-12 签；2026-12-12 已按 A0「乙」授权实施并实测）**
> 起草：2026-12-12 10:55（本席）
> 关联：ADR-025（并发闸/explore）、ADR-028（质量门执行契约）
> 涉及内核契约：`tools/devtask.py`（K8_governance）

## 1. 问题

`audit-worktrees`（W2-3 校验）对违规单打印的修法是：

```
修法：devtask.py new <TID> 重建 worktree，或 devtask.py drop <TID> 收口
```

但 `cmd_new` 在 L1674（当时行号）对**已存在 TID 无条件拒收**：

```python
if tid in tasks:
    raise SystemExit("工单 %s 已存在" % tid)
```

实测（2026-12-12，`devtask.py new D-20261208-002`）rc=2、`tasks.json` 与 worktree 数零变化。
**结论：这个修法提示不可执行。** 已登记单一旦 worktree/分支丢失，没有任何 devtool 路径能补建。

于是出现死锁：违规单既不能 `new`（已存在），也不该 `drop`（会丢真实待办），
只能人工改 `tasks.json` —— 绕过全部闸门与留痕。

## 2. 决策

新增 `devtask.py reopen <TID> [--reason "..."]`，语义为**非新建恢复**：

| 维度 | 规则 |
|---|---|
| 工单条目 | 不新增、不改 TID；必须已在 tasks.json |
| 状态 | `status` → `doing`（记 `status_before`/`prev_status`） |
| worktree/分支 | 缺则补建，见 §3 三形态 |
| desc/验收/归属 | **不动**（不篡改任务契约） |
| 执行态字段 | **不动** `execution_*`（那是执行体的账，reopen 不臆造结果） |
| 终态单 | 拒绝复活（`done/aborted/closed/archived`） |
| 留痕 | `reopened_at` / `reopened_by` / `reopen_count` / `reopen_reason` + `task_start` 事件 + checkpoint |
| 并发 | 读-改-写整段持 `_tasks_file_lock()`，落盘走 `_save_locked` |

## 3. 三形态判据（验收核心）

| # | 目录 | 分支 | 处置 | 理由 |
|---|---|---|---|---|
| ① | 缺 | 缺 | `worktree add <wt> -b <branch>` | 全新起，与 `new` 同构 |
| ② | 缺 | 在 | `worktree add <wt> <branch>` | **挂回既有分支**，该分支已有提交不丢、不复位 |
| ③ | 在 | 缺 | **拒绝** | 目录内容可能未提交，`-b` 重建会覆盖；须人工核查后 `drop` + `new` |
| — | 在 | 在 | 报「无需 reopen」 | 零副作用 |

### BR-1 分支在位时为什么必须 attach 而不是重建

若形态 ② 用 `-b` 新建同名分支，git 会拒（分支已存在）；若先删再建，
则**该分支上已有的工作提交全部丢失** —— 这正是 `reopen` 存在的意义。
`attach` 用 `worktree add <path> <existing-branch>`，不动 ref。

### BR-2 形态 ③ 为什么拒绝而不是猜测

`git worktree add` 对非空目录本就拒绝。"猜测它是否干净"需要 `git status` + 人为决策，
越出工具职责。拒绝并给人工路径，符合「不可逆先停」原则。

## 4. 闸门顺序（与 `new` 对齐）

```
_validate_tid → 锁内取单 → 终态闸 → 三形态判定
  → _enforce_worktree_cap（worktree add 之前，拒单不留空 worktree）
  → git worktree add
  → _seed_worktree_data（gitignored 运行数据，失败只 warn）
  → 锁内写账 → 解锁 → _ckpt + _emit
```

## 4.1 失败原子性（生产实测后补，补丁 `dd0c74efd`）

**实测暴露的真实缺陷**：主仓首次批量运行时，git `worktree add` 成功但
`_save_locked` 抛 `PermissionError [WinError 5]`（tasks.json 被并发句柄占用），
留下「worktree+分支已建、tasks.json 仍 review」的不一致态。
再跑 reopen 会被「已具备 worktree 与分支，无需 reopen」挡住 —— **无法自愈**。

现场：`D-20261206-002` 目录已 checkout 完整文件但 `.git` 指针未写（半成品）。

**修复**：git 副作用 + 落账包进 `try/except BaseException`，失败即回滚：

| 步骤 | 动作 |
|---|---|
| 1 | `git worktree remove --force <wt>`（失败则 `shutil.rmtree` 兜底） |
| 2 | 仅 `mode=create` 时 `git branch -D`（**attach 的既有分支必须保留**） |
| 3 | stderr 明示「状态未变更，可重试」，原异常继续抛出 |

### 4.2 为什么「必须回滚」而不是「失败就留痕」

不回滚的代价不是多一条脏目录，而是**该单从此无法用工具修复**：
下一次 reopen 走「三要素全在 → 无需 reopen」分支直接拒，只能人工
`worktree remove` + 改 tasks.json。工具若把「失败」变成「不可用」，
比它不做这件事更糟。

## 5. 验收判据（四条，全部实测）

| 判据 | 阈值 | 检验方式 |
|---|---|---|
| AC-1 形态 ① 可恢复 | rc=0 且 `audit-worktrees` 该单转绿 | 隔离仓造「无目录无分支」单 |
| AC-2 形态 ② 保提交 | rc=0 且分支 tip SHA **不变**，worktree 内能看到原提交 | 隔离仓造「有分支无目录」单，记 tip 前后 |
| AC-3 形态 ③ 拒绝 | rc≠0 且目录未被改动（文件数/mtime 不变） | 隔离仓造「有目录无分支」单 |
| AC-4 终态不复活 | rc≠0 且 `status` 仍为终态 | 隔离仓对 done 单执行 |
| AC-5 不用 reopen 时零副作用 | rc≠0「无需 reopen」且 tasks.json md5 不变 | 隔离仓对合规单执行 |

## 6. 影响面

- 只新增函数与命令分支；**不修改任何现有命令行为**（`new`/`close`/`merge`/`drop` 零 diff）
- 内核契约文件改动：`tools/devtask.py`，提交须带 `ADR-\d{3,}` 号
- 不改 `test_gate.ps1`、不改 baseline、不动 audit-worktrees 只读口径

## 7. 已知遗留（不在本 ADR 范围）

- `audit-worktrees` 的提示文案仍写「`new <TID>` 重建」，与 `cmd_new` 的拒收矛盾。
  建议同批改为「`reopen <TID>` 重建 / `drop <TID>` 收口」—— 但那是 `devtask.py` 另一处
  文案，改动极小，可与本 ADR 一并落（§8 实施记录里注明是否已改）。
- 2 条 A0 本人 md-only 卡（`D-20261203-004`、`D-20261208-013`）的 `exec=needs_evidence`
  不是 `failed`，不属 reopen 对象，待 A0 单独裁决。

## 8. 实施记录（2026-12-12 11:00–11:46 实测）

隔离仓 `C:\Temp\reopen-lab`（独立 git 仓、复制同一份 `tools/devtask.py`），零触碰主仓。

| # | 判据 | rc | 结论 | 实测证据 |
|---|---|---|---|---|
| AC-1 | 形态① create 可恢复 | 0 | **PASS** | 目录与 `task/R-1` 均建成 |
| AC-2 | 形态② attach 保提交 | 0 | **PASS** | `tip 870b8ebb→870b8ebb` 未变；`r2_work.txt` 在 worktree 内可见；输出 `mode=attach` |
| AC-3 | 形态③ 拒绝不覆盖 | 1 | **PASS** | 目录文件 `['dirty.txt']→['dirty.txt']` 原样 |
| AC-4 | 终态不复活 | 1 | **PASS** | `status` 仍为 `done` |
| AC-5 | 合规单零副作用（双样本 R-1/R-5） | 1 | **PASS** | `tasks.json` md5 `ee5b9f86` 前后一致，报「无需 reopen」 |
| AC-6 | 审计口径收敛 | 1 | **PASS** | `audit-worktrees` 仅剩 `R-3`（形态③，本应违规） |
| AC-7 | 拒绝路径不污染计数 | — | **PASS** | `R-1.reopen_count` 仍为 1（未被二次累加） |

### 8.1 首轮两项未过，均为**测试场景缺陷**而非代码缺陷

- **AC-5 首轮 rc=0**：构造 R-5 时只 `git branch task/R-5` 而**没建目录**，该单实际落在形态②
  （分支在/目录缺），reopen 正确地给它 attach 了 worktree ⇒ rc=0 是正确行为。
  补验改为对"已建成"的 R-1/R-5 各跑一次，双双 rc=1 + md5 不变。
- **AC-6 首轮期望 `{R-3,R-4}`**：`audit-worktrees` 只审 active 口径，`done` 的 R-4 本就不入列。
  补验期望改为 `{R-3}`，通过。

> 记录这一点的原因：首轮那个「FAIL」如果按"代码有 bug"去改实现，会写出一个
> 对合规单也误报错误的 `reopen`。断言写错比实现写错更难发现。

### 8.2 本机执行成本（供后续估算）

沙箱内 `python → subprocess(git)` 每次约 **24 秒**（`_branch_exists` 22.5s /
`_active_worktree_count` 23.9s / `_seed_worktree_data` 25.9s 实测），
而 bash 直接跑 git 仅 0.2s。一次 `reopen` 含 4–5 次 git 调用 ⇒ 约 100–120 秒。
主仓 7 条批量 reopen 需按 **15 分钟量级**预估，不要用默认超时试错。

### 8.3 附带修正

`audit-worktrees` 的修法提示原为「`devtask.py new <TID>` 重建 worktree」，
与 `cmd_new` 的「已存在即拒收」直接矛盾（§1）。本批一并改为
「`devtask.py reopen <TID>` 重建」。实测无测试断言该文案。

## 8.4 主仓 7 条真实单批量执行（2026-12-12 12:31–13:27）

| # | 结果 |
|---|---|
| 恢复 | **7/7**（全部 mode=create，review → doing，reopen_count=1，by=zhongben） |
| 重试 | 每条均「首次 PermissionError → 自动回滚 → 重试成功」（3 次重试窗口内） |
| 越界 | 变更条目 7 / 目标内 7 / **越界 0** |
| 耗时 | 每条 120–161s（含一次失败重试；主要开销是 `_seed_worktree_data` 复制 gitignored 运行数据，与 `new` 同源） |
| 审计 | `audit-worktrees` 违规 **9 → 2**，仅剩 A0 本人的 2 条 md-only 卡 |

> 「首次必失败」的确定性值得记：worktree 刚建成后立刻 `os.replace`
> 1.66 MB 的 tasks.json 被拒（疑似实时扫描/索引持有句柄），第二次即成功。
> 这是**环境特性**，已用「回滚 + 重试」覆盖，未改 `_save_locked`（非本 ADR 范围）。

## 8.5 附带发现：本机 spawn 慢 56 倍的根因（非本 ADR 范围，但影响所有验证）

`C:\Program Files\Python311\Lib\site-packages\sitecustomize.py`（老田装的
「治黑窗」补丁：给所有控制台子进程加 `CREATE_NO_WINDOW`）在每次 `Popen`
时把完整调用栈追加写入 `C:\Temp\py_spawn_trace.log`。该文件增长到 26 MB /
28 万行后，写入变为瓶颈：

| 状态 | 单次 `python→git` spawn |
|---|---|
| 日志 26 MB | **24 s** |
| 日志轮转后（新文件） | **0.43 s** |
| `python -S`（不加载 sitecustomize，但也失去 CREATE_NO_WINDOW） | 0.23 s（pytest 快）／ devtask 自身 spawn 反而 130 s |

**证据**：同一段代码、同一台机器，仅轮转该日志即从 24 s 降到 0.43 s（56×）。
此前两天的「门禁 45 分钟」「datawarehouse 17 分钟」「pytest 全局 timeout」
都是这一个原因。

处置：已可逆轮转（`py_spawn_trace.log.rotated-20261212-1208.log` 与
`.bak-20261212-1208` 双份保留）。**建议 A0 决定是否给该补丁加日志上限/开关** ——
本席未改系统文件。

## 9. 签署

| 角色 | 签署 | 日期 |
|---|---|---|
| 起草（本席） | ✅ | 2026-12-12 10:55 |
| A0（老田） | 待签（「乙」授权实施） | |
| 关羽（代码审计） | 待审 | |
