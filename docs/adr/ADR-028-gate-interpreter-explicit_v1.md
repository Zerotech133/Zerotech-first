# ADR-028：质量门执行契约 —— 解释器显式化 + 输出捕获正确性

> 状态：**生效（A0 老田 2026-12-12 签）**
> 起草：2026-12-12 06:50（本席）；§8 追加 2026-12-12 09:25
> 关联工单：CMP-152（方案A）、CMP-157、CMP-415、CMP-424
> 候选提交：`f3469de4d`（CMP-152/CMP-157/CMP-356 清欠合并分支）

---

## 0. 元信息

| 字段 | 值 |
|---|---|
| 决策编号 | ADR-028 |
| 日期 | 2026-12-12 |
| 决策人 | A0 老田（2026-12-12 签） |
| 级别 | L1+（涉及 K8_governance gate 契约面，报 A0） |
| 相关工单 | CMP-152 / CMP-157 / CMP-415 / CMP-424 |
| 复盘日期 | 落库后 +14 天 |

## 1. 背景与问题

### 1.1 直接触发

`tools/kernel_guard.py` 将 `tools/test_gate.ps1`、`tools/devtask.py` 登记为 **K8_governance/gate 内核契约**。候选 `f3469de4d` 改动这两个文件但提交信息无 ADR 号，pre-merge hook 硬拒：

```
[kernel_guard] BLOCK: 2 个内核契约文件被改动，但未提供 ADR 号
  - tools/test_gate.ps1  (K8_governance/gate)
  - tools/devtask.py     (K8_governance/gate)
```

ADR 库里 025/026/027 均不覆盖「质量门红灯清欠」这类改动，故需新立。

### 1.2 为什么现在必须决策（不决策的代价）

质量门的**判定正确性**依赖「跑测试的解释器有 pytest」。本机实测存在三种解释器，包状态各不相同：

| 解释器 | 版本 | pytest | bottleneck | pyarrow | 后果 |
|---|---|---|---|---|---|
| `C:\Program Files\Python311`（门禁实际使用） | 3.11.9 | 9.0.2 | 缺 | 缺 | portal 4 模块 collection ERROR → `rc=2` |
| `C:\PythonSilent` | 3.11.9 | 9.0.2 | 缺 | 缺 | 同上 |
| PATH 另一路 3.13 | 3.13.14 | 9.1.1 | 缺 | 缺 | 同上 |

旧逻辑两处失真：
1. **假红**：pytest 退出码 2（collection error）被记成 `PYTEST_ABNORMAL_RC_2`，把一个「环境缺包」判成「代码红」；
2. **假绿**（更危险）：`rc=1` 且输出里既无 `FAILED/ERROR` 行、也无 pytest 摘要行时（典型：`No module named pytest`，0 用例实跑），旧逻辑按「0 条新增失败」**放行**。

## 2. 选项与证据

| 选项 | 优点 | 缺点/风险 | 证据 |
|---|---|---|---|
| A. 只装包，不改门禁 | 零代码改动 | ① 只修本机，CI/其他载体仍红；② 解释器有三路，装哪一路都可能被 PATH 绕过；③ 下次新载体复现同一坑 | 本轮实测：给 Program Files\Python311 装齐 bottleneck 1.6.1 + **pyarrow 16.1.0** + fastparquet 2026.11.0 后 portal 45 passed；但 pyarrow 26 需 numpy≥2，而该环境 numpy 1.26.4，版本锁死 |
| B. 解释器可配置 + 反假绿（候选方案） | ① 解释器显式传入，不再赌 PATH；② 0 用例实跑必红（fail-closed）；③ 默认行为不变（不配参数与今日完全一致） | 触及内核契约面，需 ADR | `-TestsPython` > `TEST_GATE_PYTHON` > 默认 PATH python；`PYTEST_MODULE_MISSING` / `PYTEST_NO_SUMMARY_RC1` 两判据；隔离树实测 `test_test_gate_b1.py`+`test_test_gate_tests_python.py` **11 passed** |
| C. 把 `PYTEST_ABNORMAL_RC_2` 登记进 baseline | 一条 JSON 改动 | **等于把整个套件的 collection 门放开**：今后任何新 collection error 都被静默放行 | 读 `test_gate.ps1`：`if ($rcBad) { $failed += "PYTEST_ABNORMAL_RC_$rc" }` —— 合成项是套件级 key，不分具体模块 |

**选 B**。C 明确否决（会开后门）。

## 3. 决策

- **选定**：B —— `tools/test_gate.ps1` 增加 `-TestsPython`（优先级：显式参数 > 环境变量 `TEST_GATE_PYTHON` > 默认 PATH `python`），并新增两条反假绿判据；`tools/devtask.py` 合并内联闸传 `sys.executable`。
- **理由**：解释器选择从「隐式依赖 PATH」变为「显式可审计」；两条反假绿判据把「0 用例实跑」这类静默放行堵死，直接对应 CMP-157 的原始缺陷。
- **影响面**：K8_governance/gate 契约文件 2 个（`test_gate.ps1`、`devtask.py`）+ 守卫测试 2 个（`tools/tests/test_test_gate_b1.py`、`tools/tests/test_test_gate_tests_python.py`）。这 4 个互为依赖，必须同批合入。
- **不可逆点**：无。所有新行为都在「显式传参」或「异常输出形态」时才生效；不传参、正常执行的路径与今日逐字节一致。

## 4. 回滚与观察

- **回滚方式**：仓库层 revert 该 4 文件提交即可；默认行为本就未变，revert 后门禁等价于 ADR 前状态。
- **观察指标**：连续 5 次 `test_gate.ps1 -Suite fast` 的 `New`（新增失败）列；`PYTEST_MODULE_MISSING` / `PYTEST_NO_SUMMARY_RC1` 触发次数。
- **触发回滚条件**：任一正常套件在未传 `-TestsPython` 时出现行为差异；或 `-TestsPython` 指向不存在解释器却未告警回退。

## 5. 执行与验收

- **执行工单**：CMP-152 / CMP-157（CMP-415 统一收口）
- **验收命令**：
  ```
  python -m pytest tools/tests/test_test_gate_b1.py tools/tests/test_test_gate_tests_python.py -q
  → 期望 11 passed
  powershell -NoProfile -ExecutionPolicy Bypass -File tools/test_gate.ps1 -Suite portal
  → 期望 GATE PASS（无新增失败）
  ```
- **执行结果**：2026-12-12 06:40 隔离树实测 11 passed；主仓 `-Suite portal` 实测 `GATE PASS`（RC=0）。

## 6. 附：本轮的版本约束（供后续装包与 CI 镜像参考）

| 包 | 版本 | 约束来源 |
|---|---|---|
| bottleneck | 1.6.1 | pandas 3.0.1 collection 期探测必需 |
| pyarrow | **16.1.0** | 该环境 numpy 1.26.4；pyarrow ≥17 要求 numpy ≥2，会 ImportError |
| fastparquet | 2026.11.0 | + cramjam / fsspec（--no-deps 时须手动补） |

**关键教训**：`pip install pyarrow` 默认拉最新（26.x），在 numpy 1.26 环境直接坏掉——门禁装包必须锁版本，否则「修了一个红、长出两个红」。

## 7. 双签

| 角色 | 签署 | 日期 |
|---|---|---|
| 起草（本席） | ✅ 2026-12-12 06:50 | 2026-12-12 |
| ARCH1（曹操） | 待签 | |
| A0（老田） | 待签 | |

---

## 8. 追加（2026-12-12 09:25）：同一根因的第二处 —— `*>` 输出捕获缺陷

### 8.1 为什么并进本 ADR

§1 的问题是「门禁隐式假设 python 是哪一个」；本节是「门禁隐式假设 python 会把 stdout 交回 PowerShell」。**同一根因：门禁对执行环境做隐式假设。** 不并进来就会开出 ADR-029 处理同一份文件、同一类判据，反而增加维护面。

### 8.2 缺陷事实

本机所有 `python.exe` 为 GUI 子系统（subsystem=2，与 pythonw 同 sha）。在 `python ... *> $log` 形式下 PowerShell **不等待进程、抓不到输出**，日志 0 B、`$LASTEXITCODE` 保持上一条命令的残留值。

- 残留值 = 1 → 检查项**假红**（2026-12-12 fast 门里 budget / nav / route 三项即此）；
- 残留值 = 0 → 检查项**假绿**（2026-12-11 预览树 `wtcheck` 报 `PASS [0.01s]`、日志空转，当时误判为「读空 tasks.json」，实为输出捕获层面就丢了）。

`398214654`（2026-11-29 诸葛亮）只修了 pytest 一行，注释明确写了该现象；**其余 7 处未同步**：`test_gate.ps1` 第 387 / 434 / 564 / 597 / 628 / 662 / 704 行。

### 8.3 决策

7 处一律改为管道写文件，与 pytest 行同款：

```powershell
python -X utf8 $tool --check 2>&1 | Out-File -FilePath $log -Encoding utf8
```

**禁止**再次出现 `python ... *> $log` 形式；建议在 `test_gate.ps1` 顶部加一行注释锁定该约束，并加一条静态自检：`grep -c '\*> \$'` 必须为 0。

### 8.4 验收判据（三条同时满足才算修好）

1. `grep -c '\*> \$' tools/test_gate.ps1` = 0；
2. fast 门里 budget / nav / route / wtcheck 四个子日志**大小 > 0**；
3. 每个子检查的 `rc` 与「直跑同一命令」的 rc 一致（对照法，防止再被残留值欺骗）。

### 8.5 影响面（为什么这条优先于合并）

fast 门不绿 → `devtask merge` 不放行（任何文件都合不进）；同时它是**假绿通道**：只要上一条命令恰好 rc=0，53 条 worktree 违规也会被静默放行。故权益顺序：**先修本 ADR 的捕获契约 → 再谈候选合并**。

详细取证见 `C:/零界/质量门重定向缺陷-P1-2026-12-12.md`。

### 8.6 第三处（2026-12-12 10:40）：原生输出按 GBK 解码 —— 日志乱码 + org JSON 解析失败

修好 8.3 后，子检查日志从 0 字节变成有内容，但**内容是乱码**，且 `org_gate` 从「空日志默认 fail=0」变成「输出无法解析为 JSON」。

根因：本机 console 代码页 **gb2312**，PowerShell 5.1 用 `[Console]::OutputEncoding` 解码原生进程 stdout；python 以 `-X utf8` 输出 UTF-8 字节，被按 GBK 解码 → 写入日志已是二次编码的坏文本。含中文的 JSON 出现畸形字符 → `ConvertFrom-Json` 失败。

修法（`test_gate.ps1` 顶部，6 行）：

```powershell
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }
```

实测对照（同命令、同管道写法）：

| 项 | before（gb2312） | after（utf-8） |
|---|---|---|
| org JSON | **PARSE_ERR**（Invalid control character） | **PARSE_OK：fail=3 warn=14 info=11** |
| wtcheck 日志首行 | `浠撳簱锛?C:\椤圭洰\...` | `仓库：C:\项目\老田的AI助手` |

**已知副作用（须记）**：本机 PS 5.1 若用外层 `| Out-File` 捕获门禁 stdout，外层仍按 GBK 解码会看到乱码——解决法是外层同样置 UTF-8。仅影响人读的控制台副本，**不影响门禁自身读取的日志文件与 ASCII 汇总表**。CI（pwsh 7 / 65001 控制台）上是 no-op。

### 8.7 §8 三条的共同根因与验收

三条缺陷同一根因：**门禁对执行环境做了隐式假设**——假设了 python 是哪个（§1 解释器）、假设了 `*>` 会等进程（8.3）、假设了 stdout 是 GBK 可解（8.6）。

验收（已全部实测通过）：

| 判据 | 结果 |
|---|---|
| 无代码行残留 `*>` | 0 |
| fast 门 4 个子日志大小 > 0 | budget 62B / nav 162B / route 59B / wtcheck 3998B |
| 各子检查 rc 与直跑一致 | budget/nav/route rc=0；wtcheck rc=1（真实 9 条） |
| org JSON 可解析 | PARSE_OK（fail=3 warn=14 info=11） |
| 完整 fast 门新增失败 | **5 → 1**（仅 wtcheck 真事） |
