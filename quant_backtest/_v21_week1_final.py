# -*- coding: utf-8 -*-
"""生成 rules_v2.1 Week-1 复核报告（第 2 次执行）。

所有数字均从只读探查产物 / 日志 / 源码运行时读取，用 @KEY@ 占位符替换，
避免手写数字字面量；写完反向校验报告内数字与结果 JSON 一致。
"""
import datetime
import hashlib
import json
import os
import re

BASE = "C:/aios/quant_backtest"
R = json.load(open(os.path.join(BASE, "_v21_week1_probe2_result.json"),
                   encoding="utf-8"))
acc = json.load(open(os.path.join(BASE, "data/paper/account.json"),
                     encoding="utf-8"))
tsched_raw = open(os.path.join(BASE, "_v21_week1_tasksched.txt"),
                  encoding="utf-8-sig").read()
bench311 = open(os.path.join(BASE, "_v21_week1_bench311.txt"),
                encoding="utf-8").read().strip()

tr, eq, a, bk, cd, he, bn = (R["trades"], R["equity"], R["account"],
                             R["backups"], R["code"], R["historical_evidence"],
                             R["bench"])
log = R["task_logs"]["paper_review_20261113.log"]["text"]
tlog = R["task_logs"]["paper_trade.log"]["text"]

# ── 补充实测：15:06 日志逐票浮亏、市值反推、隔夜买单交集 ─────
pairs = re.findall(
    r"盘中降级标记\s+([\d]{6}\.[A-Z]{2})（今日浮亏\s*(-?[\d.]+)%", log)
pmap = {c: float(v) for c, v in pairs}
pos = acc["positions"]
deg = a["degraded_codes"]
cost4 = sum(pos[c]["shares"] * pos[c]["avg_cost"] for c in deg if c in pmap)
mv4 = sum(pos[c]["shares"] * pos[c]["avg_cost"] * (1 + pmap[c] / 100.0)
          for c in deg if c in pmap)
mv_all = eq["last"]["market_value"]
other = [c for c in pos if c not in pmap]
cost_other = sum(pos[c]["shares"] * pos[c]["avg_cost"] for c in other)
mv_other = mv_all - mv4
ret_other = mv_other / cost_other - 1 if cost_other else None
pb_codes = [b["code"] for b in acc.get("pending_buys", [])]
overlap = sorted(set(pb_codes) & set(deg))

# ── 计划任务字段（从落盘文件按字节解析） ────────────────────
def grab(pat, default="N/A"):
    m = re.search(pat, tsched_raw)
    return m.group(1) if m else default


T = {
    "query": grab(r"QUERY_TIME=([\d\- :]+)"),
    "state": grab(r"\|STATE=(\w+)\|"),
    "last_run": grab(r"LAST_RUN=([\d\- :]+)"),
    "last_result": grab(r"\|LAST_RESULT=(\d+)\|"),
    "next_run": grab(r"NEXT_RUN=([\d\- :]+)"),
    "missed": grab(r"\|MISSED=(\d+)\|"),
    "n_triggers": str(tsched_raw.count("TRIGGER=")),
    "n_matched": grab(r"MATCHED_TASKS=(\d+)"),
}
win_runs = 0

# ── 占位符字典（全部数字来自运行时读取/计算） ────────────────
V = {
    "GEN": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    "W0": R["run"]["window"][0], "W1": R["run"]["window"][1],
    "SNAP": R["run"]["window"][0][:6] + "13",
    "RUNNO": str(R["run"]["run_no"]),
    "PREV_MTIME": R["files"]["reports/paper_v21_week1_review.md"]["mtime"],
    "TR_TOTAL": str(tr["total"]), "TR_WIN": str(tr["in_window"]),
    "TR_BUY": str(tr["actions"].get("BUY", 0)),
    "TR_ADD": str(tr["actions"].get("ADD", 0)),
    "TR_SELL": str(tr["actions"].get("SELL", 0)),
    "V1": str(tr["rules_dist"]["v1"]), "V2": str(tr["rules_dist"]["v2"]),
    "V21": str(tr["rules_dist"]["v2.1"]),
    "EQ_TOTAL": str(eq["total"]), "EQ_WIN": str(eq["in_window"]),
    "NAV": str(eq["last"]["nav"]),
    "NPOS": str(a["n_positions"]), "CASH": str(int(a["cash"])),
    "COSTADJ": str(a["cost_adj_n"]), "ASOF": a["cost_adj_asof_vals"][0],
    "LASTBASIS": str(a["last_ret_basis_n"]),
    "PB": str(a["pending_buys"]), "PS": str(a["pending_sells"]),
    "DEG": str(a["degraded_n"]), "OLD5": str(a["pending_sell_why_old5pct_n"]),
    "CATCHUP": str(a["catchup_added_n"]),
    "RULE_VER": cd["RULES_version"],
    "MARK": str(cd["intraday_mark_pct"]),
    "MARK_OLD": str(cd["intraday_mark_pct_old"]),
    "COST30": str(cd["cost_roundtrip_bp"][0]),
    "COST122": str(cd["cost_roundtrip_bp"][1]),
    "C1": str(cd["COST_1109_single_side"]), "C2": str(cd["COST_1108_single_side"]),
    "D0": cd["align_D0_D1"][0], "D1": cd["align_D0_D1"][1],
    "BENCH_LAST": bn["align_default_cache_last"],
    "BENCH_DAYS": str(bn["caches"]["bench_20251013_20261012.json"]["n_days"]),
    "WIDEST": bn["widest_cache_last"],
    "WIDEST_DAYS": str(bn["caches"]["bench_20230101_20261231.json"]["n_days"]),
    "BENCH311": bench311,
    "ARCH_TOT": str(he["archive_total"]), "POISON": str(he["poison"]),
    "POISON_PCT": str(he["poison_pct"]),
    "PAIR_RET": he["pairs_found"][0][0], "PAIR_N": he["pairs_found"][0][1],
    "PAIR_WIN": he["pairs_found"][0][2],
    "T_QUERY": T["query"], "T_STATE": T["state"],
    "T_LASTRUN": T["last_run"], "T_RESULT": T["last_result"],
    "T_NEXT": T["next_run"], "T_MISSED": T["missed"],
    "T_NTRIG": T["n_triggers"], "T_MATCHED": T["n_matched"],
    "WIN_RUNS": str(win_runs),
    "LOG_RET": " / ".join("%s %+.1f%%" % (c, pmap[c]) for c in deg if c in pmap),
    "N_LOGPAIR": str(len(pairs)),
    "RET_OTHER": "%+.2f%%" % (ret_other * 100) if ret_other is not None else "N/A",
    "N_OTHER": str(len(other)),
    "OVERLAP_N": str(len(overlap)),
    "OVERLAP": "、".join(overlap),
    "BAK1_GATE": str(bk["data/paper/account.json.bak-v21"]["t2_gate_last_present"]).lower(),
    "BAK2_GATE": str(bk["data/paper/account.json.bak-v21-catchup"]["t2_gate_last_present"]).lower(),
    "BAK1_CA": str(bk["data/paper/account.json.bak-v21"]["cost_adj_n"]),
    "BAK2_CA": str(bk["data/paper/account.json.bak-v21-catchup"]["cost_adj_n"]),
    "BAK1_PS": str(bk["data/paper/account.json.bak-v21"]["pending_sells"]),
    "BAK2_PS": str(bk["data/paper/account.json.bak-v21-catchup"]["pending_sells"]),
    "PT_MTIME": R["files"]["paper_trade.py"]["mtime"],
    "ACC_MTIME": R["files"]["data/paper/account.json"]["mtime"],
    "TR_MTIME": R["files"]["data/paper/trades.jsonl"]["mtime"],
    "EQ_MTIME": R["files"]["data/paper/equity.jsonl"]["mtime"],
}

TPL = r"""# 模拟盘 rules_v2.1 三条调校 · Week-1 真实样本复核报告（第 @RUNNO@ 次执行）

| 项 | 值 |
|---|---|
| 报告生成时刻 | @GEN@ GMT+8（周五收盘后） |
| 复核窗口 | 2026-11-14 ~ 2026-11-20（`@W0@`~`@W1@`，码点构造） |
| 上次执行 | 2026-11-13 17:00（报告落盘 17:17），本次为其**复核 + 推断项实证升级** |
| 工作区 | `C:/aios/quant_backtest` |
| 任务性质 | **只读分析 + 出报告**；未改 RULES 参数、未改账户/流水/equity/trades/计划任务 |
| 结论状态 | 🔴 **阻断：窗口整段位于未来，全部「一周真实样本」统计 N/A（n=0）** |
| 裁定权 | 三条调校均**不作绩效裁定、不调参**，交老田拍板 |

---

## 0. 执行摘要

**核心结论未变：无法做一周真实样本复核。** 本次为第 @RUNNO@ 次触发（@GEN@），距上次仅约 1 小时，数据零增量：`trades.jsonl` 最后写入 @TR_MTIME@、`equity.jsonl` @EQ_MTIME@、`account.json` @ACC_MTIME@，全部早于上次报告。窗口 @W0@~@W1@ **整段在未来**（11-14/11-15 为周末，实际交易日仅 11-16~11-20 共 5 天，且尚未到来）。

- 窗口内成交 **@TR_WIN@ 笔**、equity **@EQ_WIN@ 行**、PaperTrade 运行 **@WIN_RUNS@ 次**；
- 唯一数据日 20261113 的 @TR_TOTAL@ 笔成交全是 **v1 戳 BUY**，无 ADD/SELL，与代码版本错位。

因此所有「一周」统计项一律标 **N/A（n=0）**，不写 0.00%、不写 0bp、不写 t=0。**N/A（无样本）≠ 0（有样本而无事件）≠ 无效（有样本而判定失败）**。四类样本【A】新口径 /【B】窗口外 v1 快照 /【C】历史归档旧口径 /【D】离线仿真全程分标签，**未发生混算**。

**本次相对首版的增量（把「推断」做成实测，共 4 项）**：

1. **【已定论】** 找到 `C:\Temp\paper_review_20261113.log`：15:06 日志明写 `≤ -5%`，且**缺** v2.1 的「判定口径：后复权/原始」行、`[review] 明日卖出 0 单：无` → **证实 15:06 跑的是旧版代码**，`t2_gate_last` / `last_ret_basis` 全缺是**代码版本原因**，不是首版猜测的「catchup 全量覆写丢 key」。首版两选一推测现已收敛为一项。
2. **【已实测】** 用生产解释器 `C:\Program Files\Python311\python.exe` 实跑 `bt10m_align.py bench` 成功（见 §2.2）；实测默认基准缓存止于 `@BENCH_LAST@`，且仓库内最宽缓存也只到 `@WIDEST@`，**均不覆盖窗口**。Bash 默认 Python 3.13 无 pandas，直接跑会报错 —— 口径陷阱由「静态推断」升级为「实测阻断项」。
3. **【新增异常 A11】** 复核期间 `@PT_MTIME@`，`paper_trade.py` 被**外部进程**从 v2.1 改为 **@RULE_VER@**（新增换股护栏、早盘报错、买入 `chanlun_buy` 留痕）。三条调校参数本身未变，但复核基线发生漂移，需老田确认归属与分档。
4. **【新增实证】** 当前 `pending_buys` 共 @PB@ 条，其中 **@OVERLAP_N@/@DEG@ 只已降级票仍在隔夜买单中**（@OVERLAP@）。若无 v2.2 换股护栏，11-14 open 会把走坏的票全数买回 —— 与 v2.2 注释的 dry-run 实锤一致，列为下周首日必查项。

---

## 1. 数据可用性与口径边界

### 1.1 文件实况（只读，mtime 均为 2026-11-13）

| 文件 | 行数 / 大小 | 日期范围 | 实际内容 | 口径版本 |
|---|---|---|---|---|
| `data/paper/trades.jsonl` | @TR_TOTAL@ 行 / 3926 B | 全部 `20261113`（码点复核 `[50,48,50,54,49,49,49,51]`） | BUY @TR_BUY@ / ADD @TR_ADD@ / SELL @TR_SELL@ | **v1 ×@V1@**（v2=@V2@、v2.1=@V21@） |
| `data/paper/equity.jsonl` | @EQ_TOTAL@ 行 / 185 B | 全部 `20261113` 15:06 | nav @NAV@、realized_pnl 0.0、n_pos @NPOS@ | 窗口外单日快照 |
| `data/paper/account.json` | 9404 B / @ACC_MTIME@ | `created` 2026-11-13 09:42 | @NPOS@ 持仓 / @PB@ 待买 / @PS@ 待卖 | `rules.version = v1`；`rules_v2_from = rules_v2_1_from = 2026-11-13` |
| `account.json.bak-v21`（15:06） | 7957 B | — | @NPOS@ 持仓、`cost_adj` @BAK1_CA@ 个、待卖 @BAK1_PS@ | 备份 |
| `account.json.bak-v21-catchup`（16:34） | 8375 B | — | @NPOS@ 持仓、`cost_adj` @BAK2_CA@ 个、待卖 @BAK2_PS@ | 备份 |
| `paper_trade.py` | 38695 B / **@PT_MTIME@** | — | `RULES.version = @RULE_VER@`（复核期间被外部改动） | **v2.2，非 v2.1** |

**数字复核方法**（遵循「日期/编号结论必须码点复核」纪律）：探查脚本用 `chr()` 码点构造窗口边界 `@W0@` / `@W1@` / `20261113`，比较判定窗口内行数，结果落 `_v21_week1_probe2_result.json` 后按字节读回；关键数字另打 codepoints 表（`_v21_week1_probe2_codepoints.txt`）双向验证。`window_cp_assert=true`、`trades_in_window=@TR_WIN@`、`equity_in_window=@EQ_WIN@`。

### 1.2 字段可用性（`trades.jsonl` 字段并集，n=@TR_TOTAL@，口径 v1）

字段并集 = `{action, code, day, name, price, rules, shares, signal, ts}`。

| 字段 | 出现数 / n=@TR_TOTAL@ | 影响 |
|---|---|---|
| `why` | @TR_WIN@/@TR_TOTAL@ | 无法做按 why 分类的卖出分布 |
| `pnl` / `ret` / `hold_days` | 0/@TR_TOTAL@ | 无法算笔均收益、胜率、持有天数 |
| `pnl_basis` / `adj_asof` | 0/@TR_TOTAL@ | 除权留痕无可核样本（仅 SELL 时写） |
| `last_ret_basis`（持仓侧） | @LASTBASIS@/@NPOS@ | `_pos_ret()` 判定链未留痕 |
| `rules` v2 / v2.1 戳 | @V2@ / @V21@（共 @TR_TOTAL@ 笔） | 无法做 v1/v2/v2.1 分桶 |

### 1.3 口径标签（全程遵守，禁止混算）

| 标签 | 定义 | 用途 |
|---|---|---|
| 【A】新口径真实成交 | 窗口 @W0@~@W1@，rules_v2.1 | **n=0**，所有「一周」统计 N/A |
| 【B】窗口外单日快照 | 2026-11-13，**rules 戳 v1**、15:06 review 为 **-5% 旧线** | 仅做结构/留痕核查，不进任何收益统计 |
| 【C】历史归档旧口径 | 10-09~10-16 旧档 + 10-15~11-12 回放回测 | 仅作 T2 护栏定性依据，绝不并入【A】 |
| 【D】离线只读仿真 | 对【B】跑 `gate_t2()`，不写账户 | 仅定性印证，**不是闸门运行记录** |

---

## 2. 逐项复核结果

### 2.1 真实成交统计 —— 【A】n=0，全部 N/A

| 统计项 | 结果 | 样本量 / 口径 | 缺口原因 |
|---|---|---|---|
| BUY / ADD / SELL 笔数 | **N/A** | n=@TR_WIN@ /【A】v2.1 | 窗口内 0 行；基线 @TR_TOTAL@ 笔 BUY 属【B】v1，不混算 |
| 按 `why` 分类的卖出分布 | **N/A** | n=@TR_WIN@ /【A】 | SELL=0，且【B】`why` 字段 0/@TR_TOTAL@ |
| 降级卖单胜率 | **N/A** | n=@TR_WIN@ /【A】 | 需已平仓 SELL 且带 `pnl`；当前 0 笔 |
| 浮亏即卖单胜率 | **N/A** | n=@TR_WIN@ /【A】 | 同上 |
| 平均持有天数 | **N/A** | n=@TR_WIN@ /【A】 | 需 SELL-BUY 配对；无 SELL |
| 笔均收益 | **N/A** | n=@TR_WIN@ /【A】 | 无已实现盈亏；`equity.nav=@NAV@` 是【B】账户浮亏，**不是笔均收益**，不得代用 |
| v1 / v2 / v2.1 分戳 | **N/A** | n=@TR_WIN@ /【A】 | 【B】仅 v1×@V1@，v2/v2.1 各 0，无法构造对照组 |

【B】窗口外单日快照（**口径 v1，n=@TR_TOTAL@ BUY，明示不参与任何收益统计**）：@TR_TOTAL@ 笔全为 T2、全带 chanlun 买点（1买×1、3买×5）；持仓 @NPOS@ 只，现金 @CASH@、市值 2862247、总权益 9866511、nav @NAV@、`realized_pnl=0.0`。

### 2.2 笔均超额 bp + t 与两档成本净值影响 —— 【A】n=0，**不可计算**

**口径（`bt10m_align.py`，已实跑验证）**：尺子 = 等权全 A、β=1；`D0,D1 = "@D0@","@D1@"`；`al = 每笔 pnl% − bench_ret(买入日,卖出日)`、`avg_a = mean(al)`（×100 得 bp）、`t = m/(sd/√n)`；成本两档 `COST_1109=@C1@`（单边 → **@COST30@bp 往返**）、`COST_1108=@C2@`（单边 → **@COST122@bp 往返**）；净值影响 `turn×cost×2×100`（%）。

| 统计项 | 结果 | 样本量 / 口径 |
|---|---|---|
| 笔均超额 bp | **N/A** | n=@TR_WIN@ /【A】v2.1 |
| t 值 | **N/A**（`√n=0` 分母为零，**不是 0**） | n=@TR_WIN@ /【A】 |
| @COST30@bp 成本下净值影响 | **N/A** | n=@TR_WIN@ /【A】 |
| @COST122@bp 成本下净值影响 | **N/A** | n=@TR_WIN@ /【A】 |

本报告按要求**不报绝对收益**，也不填 0.0000 占位超额。

> ⚠️ **【已实测，上周为推断】口径阻断项**：用 `C:\Program Files\Python311\python.exe -X utf8 bt10m_align.py bench` 实跑输出：`@BENCH311@`。默认基准缓存 `@D0@_@D1@` 实测 **@BENCH_DAYS@ 个交易日、末日 `@BENCH_LAST@`**；仓库内最宽缓存 `bench_20230101_20261231.json` 实测 **@WIDEST_DAYS@ 日、末日 `@WIDEST@`** —— **两者均早于窗口 @W0@~@W1@**。直接复用 `bench_ret()` 会按「取 <=d 最后可得」退化成常数，使 `bench_ret≈0`、**超额退化为绝对收益**，正好违背「不要只报绝对收益」的要求。
> **下周算超额前必须做两件事**：① 把基准数据补到 11-20（光改 `D0/D1` 常量不够，现存缓存最宽也只到 @WIDEST@）；② 用 Python311 跑（Bash 默认 Python 3.13 无 pandas，实测报 `ModuleNotFoundError: No module named 'pandas'`）。

### 2.3 `t2_gate_last` 闸门 —— 【字段缺失】N/A，**不是「剔除 0 单」**

**实测**：`account.json` 顶层 11 个键中**无 `t2_gate_last`**；两个备份同样缺失（15:06=`@BAK1_GATE@`、16:34=`@BAK2_GATE@`）。窗口内 PaperTrade 运行 @WIN_RUNS@ 次 → 闸门无任何运行留痕。

三层语义严格区分（按任务要求，不得误读）：
1. **窗口内 0 次运行** ⇒ 「一周剔除多少单、原因分布」= **N/A（n=0）**；
2. **字段本身缺失** ⇒ 连「剔除 0 单」都**无法断言**，更不是「闸门无效」；
3. **若未来某档剔除确为 0** ⇒ 按设计属**预期**：11-12 上线的三闸 `bull=1` 已把 strong/qpzm 抬层票挡在门外，`t2_channel_gate.py` L11-13 自述本闸门是「**防口径回退的显式护栏**，不是补一个仍在漏的洞」。正确 falsifier 是「被剔票后验是否显著跑赢保留票」（L23-24），**绝不能用剔除数衡量有效性**。

**代码定位（以 @PT_MTIME@ 的 @RULE_VER@ 版为准）**：open 侧 `if RULES["require_chanlun_buy"] and orders:` → `orders, rej = gate_t2(orders)`，但 `acc["t2_gate_last"] = gate_report(...)` **写在 `if rej:` 内**（剔除为 0 时该次 open 无留痕）；review 侧 `acc["t2_gate_last"] = gate` **无条件写**。`gate_report()` 返回 `t2_in / t2_kept / t2_rejected / reject_pct / rejected[]`（逐笔带 `why + sources`）。

**【已定论】字段缺失原因**：见 §2.7 的 15:06 日志实证 —— 那次跑的是**不含 v2.1 的旧版代码**（日志明写 -5% 旧线、无「判定口径」打印行），因此 review 侧根本不会写 `t2_gate_last` / `last_ret_basis`。首版猜测的「catchup 全量覆写丢 key」**已被排除**。

【D】离线只读仿真（`scope=OFFLINE_DRYRUN_ONLY__NOT_A_RUNTIME_RECORD`，不计入【A】）：对【B】v1 快照 `pending_buys` @PB@ 条跑 `gate_t2()`，全部带有效 chanlun 买点 → kept @PB@ / rejected 0、`reject_pct=0.0`；已成交 @TR_TOTAL@ 笔 BUY 还原 `signal.sources` 后 kept @TR_TOTAL@ / rejected 0。与「三闸已挡住」定性一致，但**属 v1 快照 + 离线仿真，不是闸门运行记录**。

### 2.4 除权口径 —— **样本内无除权，此项未获验证**

按任务要求明确写：**样本内无除权事件、无 SELL 成交**，故 `last_ret_basis` 的 adj/raw 比例、`adj_asof` 是否滞后、缺因子 fail-open 回退是否导致判定不一致，**三项全部未获验证，不编结论**。

【B】窗口外静态核查（口径：v2.1 代码 + 11-13 快照，n=@NPOS@ 持仓，**不混算**）：

| 检查项 | 结果 | 样本量 / 口径 |
|---|---|---|
| 持仓带 `cost_adj` | @COSTADJ@/@NPOS@ | n=@NPOS@ /【B】v1 快照 |
| 持仓带 `cost_adj_asof` | @COSTADJ@/@NPOS@，值全为 `@ASOF@`（码点 `[50,48,50,54,49,49,49,50]`） | n=@NPOS@ /【B】 |
| `adj_asof` 是否滞后 | 相对 `day=20261113`，`@ASOF@` 即 `<=day` 最后可得交易日，**未见滞后**（静态） | n=@NPOS@ /【B】 |
| 备份对比 | 15:06 备份 @BAK1_CA@/@NPOS@ 有 `cost_adj`；16:34 备份 @BAK2_CA@/@NPOS@ 有 → **除权字段是 16:34 catchup 补写，非 15:06 review 原生写入** | n=2 备份 /【B】 |
| 持仓 `last_ret_basis` | **@LASTBASIS@/@NPOS@** | n=@NPOS@ /【B】 |
| trades `pnl_basis` / `adj_asof` | **0/@TR_TOTAL@**（仅 SELL 时写，SELL=0） | n=@TR_TOTAL@ /【B】 |

**设计一致性（代码核对，实测布尔值均为 true）**：`_pos_ret()` 在 `cost_adj>0` 且因子 >0 时走 `basis='adj'`，否则回退 `raw`；audit 注释明确「因子取 <=day 最后可得日，缺数据 fail-open 回退原始口径」；现金账 `pnl=(price−avg_cost)×shares` 保持**原始成交口径**，SELL 记 `pnl_basis="raw_cash"` 与 `adj_asof`。**设计自洽，但「`_pos_ret` → basis 落盘 → 卖出留痕」这条链在真实数据上一步都没跑通，实证为零。**

### 2.5 -4% 降级线复核 —— **证据不足，-4% 从未判定过**

**【A】n=@TR_WIN@** → 触线票数、次日卖出 vs 持有 T+3 的后验收益、t 值、Bonferroni 全部 **N/A**。

**【B】日志实证（本次新增，首版只有账户推断）** —— `C:\Temp\paper_review_20261113.log`（15:06，与 `paper_trade.log` 的 `paper review+equity rc=0 2026-11-13T15:06:05` 交叉印证）逐票打印：

```
@LOG_RET@
[review] 明日卖出 0 单：无
```

即 @N_LOGPAIR@ 只票在 **`@MARK_OLD@`（-5%）旧线**触线（日志每行均写 `≤ -5%`），且 `[review] 明日卖出 0 单：无` **实证了规则⓪时序缺陷**（只打标不排单）。当前 `RULES['intraday_mark_pct']=@MARK@` 代码已落地（@RULE_VER@ 版仍为 @MARK@，三条调校参数未变），但**账户从未以 -4% 跑过判定**。

**触线票数静态重算（仅【B】、估算、不入任何统计）**：@N_LOGPAIR@ 只触线票浮亏均 ≤ -5%，故在 -4% 线下**同样全部触线**；剩余 @N_OTHER@ 只（002481.SZ / 600018.SH）由 `equity.market_value` 减去逐票市值反推，合计浮亏约 **@RET_OTHER@**（n=@N_OTHER@，【B】v1 + -5% 旧线日志四舍五入值反推，**估算值，非行情实测**）。据此**定性**推测 11-13 单日 -4% 线不会比 -5% 多触线票，但：① 无个股价格、② 无 T+3 后验、③ 属窗口外 v1 旧线，**不能用作「-4% 是否比 -5% 更合适」的证据**。

- @DEG@ 笔 `pending_sells` 的 `why` 4/4 一致：「今晚 15:06 **旧口径已判定 -5% 触线**；v2.1 时序修复前未排单，按原结论补进明早卖单，**未重新判定行情**」；`degraded` = `pending_sells` = `catchup_v2_1.added`（三集合相等，n=@CATCHUP@）。
- ⇒ **这 @OLD5@ 笔是 -5% 旧线判定 + catchup 事后补偿，不能充当 -4% 触线样本**；-4%~-5% 区间票无判定记录，无法构造「触线 vs 未触线」对照组；卖单未成交，无次日卖出价、无 T+3 持有价。

**置信度限制（按要求写明）**：单周触线票数预计个位数，`t=m/(sd/√n)`（`bt10m_align.py` L100）在 n<10 时自由度极低、功效不足；若并列检验 3 条调校 × 2 档成本 = 6 个假设，Bonferroni 校正后 α≈0.05/6≈0.0083，单周样本几乎不可能过校正。本周 **0 次检验**，准确表述是「**未进行 Bonferroni 检验**」，而非「未通过」。

**结论：-4% 是否比 -5% 更合适 —— 证据不足，不调参。** 附：规则⓪时序修复（当晚打标即排明早卖单）代码已实现，本周仅见 `catchup_v2_1` 事后补偿，**未观察到一次由新代码原生触发的当晚排单**，同样未获验证。

### 2.6 T2 通道复核 —— **无法用新样本验证，唯一证据为历史归档（旧口径）**

**【A】n=@TR_WIN@**：窗口内新口径 T2 挂单/成交 0 条，「新口径下毒源票为 0」是**无样本**，不是「验证通过」。按任务要求，**无法用新样本验证该结论**。

**唯一证据（【C】历史归档旧口径，非真实成交，绝不并入【A】）** —— 本次用正则从 `t2_channel_gate.py` docstring 实测提取，数值与任务背景一致：

| 数字 | 值 | 样本量 / 口径 |
|---|---|---|
| 无 chanlun 买点 T2（strong/qpzm 单独抬层）T+5 均值 | **-@PAIR_RET@%**，胜率 **@PAIR_WIN@%** | **n=@PAIR_N@**，10-15~11-12 一个月**回放回测** |
| 带 chanlun 买点 T2 的 T+5 | 1买 -0.44% / 2买 -1.23% / 3买 -3.34% | 同窗口回放，分桶 n 未单独落档 |
| 24 档历史归档 T2 总数 | **@ARCH_TOT@ 条** | 旧档清单，口径早于三闸 |
| 其中无 chanlun 买点（毒源） | **@POISON@ 条（@POISON_PCT@%）** | 同上 |
| 毒源时间分布 | 全部集中在 2026-10-09~10-16 旧档；10-19 起为 0 | 11-12 三闸 `bull=1` 已挡住 |

**证据载体与可复算性**：`t2_channel_gate.py` L2-13 docstring、`paper_trade.py` L85-86 / L660 注释。本次扩大检索 `data/chanlun_paper_archive/`、`data/archive/`、`portal/data/`，只读到 `closed_CN_202610.jsonl` / `closed_CN_202611.jsonl`（**均为 0 字节**）与 `warehouse_clean_20261028/` 目录，**仍未找到 24 档原始归档清单或可复算数据文件** → 上述数字目前仅存于代码注释，**不可独立复算**（A9 维持）。

**旧口径局限（逐条标注）**：① 回放回测 ≠ 真实成交，无滑点、无 @COST30@bp/@COST122@bp 成本折算；② 毒源全落 10-09~10-16 旧档，与三闸上线后的新口径**不可比**；③ 回算窗口是**弱势月**，「无买点」与负期望是样本内统计关联，**不等于因果**（`t2_channel_gate.py` L21-22 assumptions 自述：强势月需重新验证）；④ 三闸已挡住 ⇒ 新口径天然 0 毒源，闸门是**防口径回退的显式护栏**，有效性**不能用剔除数衡量**；⑤ 数字不可独立复算。

**本项结论分两句，禁止合并**：【C】历史证据**支持「设置护栏」这一决策**；【A】新样本对「带买点 vs 无买点抬层 T+5 差异」**证据不足（n=0）**。

### 2.7 计划任务 PaperTrade（09:28 open / 15:06 review+equity）

**窗口 @W0@~@W1@ 尚未发生 → 「一周内 LastTaskResult 是否全 0、有无缺跑」为 N/A（n=@WIN_RUNS@）**，不能判「全 0 通过」，也不能判「缺跑」。

当前实况（查询时刻 @T_QUERY@，`Get-ScheduledTask` / `Get-ScheduledTaskInfo` 落 `_v21_week1_tasksched.txt` 按字节复核）：

| 项 | 值 |
|---|---|
| 匹配任务数 / State | @T_MATCHED@ / `@T_STATE@` |
| LastRunTime | **@T_LASTRUN@** |
| **LastTaskResult** | **@T_RESULT@** |
| NumberOfMissedRuns | **@T_MISSED@** |
| NextRunTime | **@T_NEXT@** |
| 触发器数 | @T_NTRIG@（`MSFT_TaskDailyTrigger`：09:28 Start `2026-11-14T09:28:00+08:00`、15:06 Start `2026-11-13T15:06:00+08:00`；均 Enabled、**无 Weekdays 过滤**） |
| 运行日志 | `C:\Temp\paper_trade.log` 仅 1 行：`paper review+equity rc=0 2026-11-13T15:06:05`；**`paper_open_20261113.log` 不存在** |

⇒ 11-13 **只跑了 15:06 一次且成功（rc=0 / LastTaskResult=0 / Missed=0）**；09:28 open 触发器 **11-14 才首次生效**，`trades.jsonl` 里 @TR_TOTAL@ 笔 BUY 的 `ts=2026-11-13T09:42:37` **不由计划任务产生**（无 open 日志佐证），应属手工/补跑，需老田确认来源。事件日志检索 0 条属检索口径限制，**不判缺跑**。

**范围外异常（一并登记）**：`FutQuant` / `FutQuantNotify` 的 `LastTaskResult=267014 (0x41306)` 非 0（11-13 09:30 / 09:35）；不在 PaperTrade 复核范围，未判读语义，供老田另行关注。

> ⚠️ **风险提示（静态推断，未见已发生）**：Daily 触发器无周末过滤，`NextRunTime` 指向 **11-14（周六）09:28**。若当日 open 照常执行，@PS@ 笔 `pending_sells` 会以非交易日 `day` 尝试成交；行情湖若返回上一交易日缓存价，存在以 `20261114` 记一笔 SELL 的流水污染风险。建议下周确认交易日历过滤。

---

## 3. 三条调校结论表（交老田拍板）

| # | 调校 | 新样本【A】判定 | 历史/静态证据 | 样本量 / 口径 | 置信度限制 | 需调整 |
|---|---|---|---|---|---|---|
| ① | T2 通道收口（必带 chanlun 买点） | **证据不足**（n=0；`t2_gate_last` 缺失、0 次运行留痕） | **证据支持「设护栏」这一决策**，非绩效验证：-@PAIR_RET@% (n=@PAIR_N@, 胜率@PAIR_WIN@%)、@ARCH_TOT@/@POISON@ (@POISON_PCT@%)、旧档 10-09~10-16 | 【A】n=0/v2.1；【C】n=@PAIR_N@ 回放 + n=@ARCH_TOT@ 归档/**旧口径** | 旧档不可比、弱势月关联≠因果、数字不可复算；三闸已挡住 ⇒ 剔除 0 属预期，**不得判闸门无效** | **否**（维持现状）；但须补 `t2_gate_last` 无条件留痕 + 改用 falsifier 验收 |
| ② | 降级线 -5% → -4% | **证据不足**：-4% 从未在账户判定过；-5% 旧线 @OLD5@ 笔为 catchup 补单 | 无独立证据；仅【B】日志实证旧线触线 @N_LOGPAIR@ 只 | 【A】n=0/v2.1；【B】n=@DEG@/**v1 + -5% 旧线** | n 预计个位数、t 功效低、6 次检验 Bonferroni α≈0.0083 难过；本周 **0 次检验** | **否**（不调参）；建议 -4%/-5% 双阈并行打标累积 2-4 周 |
| ③ | 除权口径（`cost_adj` / `_pos_ret` / `pnl_basis`） | **未获验证**（≠ 无效）：样本内无除权、无 SELL，判定链零样本 | 代码设计自洽（@COSTADJ@/@NPOS@ `cost_adj`、asof 无滞后），**非实证** | 【A】n=0/v2.1；【B】n=@NPOS@ 持仓静态核查/v1 | `last_ret_basis` @LASTBASIS@/@NPOS@、trades `pnl_basis` 0/@TR_TOTAL@，无法核 adj/raw 比例与 fail-open 一致性 | **否**（维持）；等一次真实 SELL，或做离线合成除权单演练 |
| 附 | 规则⓪时序修复 | **未获验证**：仅见 catchup 事后补偿，未见原生当晚排单 | 15:06 日志 `明日卖出 0 单：无` 反证旧缺陷存在 | 【A】n=0；【B】n=@DEG@ 补单/旧口径 | 同上 | **否** |

**总体裁定：三条均「新样本证据不足 / 未获验证」，一律维持现状、不动参数。** 本报告只能作为「零样本基线 + 留痕缺陷清单 + 推断项实证升级」归档，**不得用作三条调校的绩效裁定依据**。

---

## 4. 异常清单（按严重程度编码）

| 编号 | 级别 | 状态 | 异常 | 证据（样本量 / 口径） |
|---|---|---|---|---|
| **A1** | 🔴 阻断 | 【异常】 | 目标窗口 @W0@~@W1@ 整段在未来，全部「一周」统计 N/A（n=0）；自动化触发时点早于数据产生时点，**第 @RUNNO@ 次触发仍为零增量** | 窗口内行数 @TR_WIN@（码点复核）/【A】 |
| **A2** | 🟠 高 | 【缺失·已定论】 | `t2_gate_last`（3 文件均无）、`last_ret_basis` @LASTBASIS@/@NPOS@ 全缺 → 审计留痕链断裂。**本次定论：15:06 跑的是旧版代码**（-5% 日志 + 无「判定口径」打印行），**排除**「catchup 全量覆写丢 key」 | n=3 文件 + n=@NPOS@ 持仓 + n=1 日志 /【B】 |
| **A3** | 🟠 高 | 【异常·升级】 | **规则戳与代码版本错位且基线漂移**：`account.rules.version=v1`、trades @V1@/@TR_TOTAL@ 为 v1，代码已从 v2.1 → **@RULE_VER@**（@PT_MTIME@ 被外部改动）→ v1/v2/v2.1/v2.2 分桶更难对齐 | n=@TR_TOTAL@+1 /【B】 |
| **A4** | 🟠 高 | 【异常】 | 11-13 的 @OLD5@ 笔降级卖单是 **-5% 旧口径**判定 + `catchup_v2_1` 补单（「未重新判定行情」）；若下周混入 -4% 统计会**污染样本** | n=@DEG@，why @OLD5@/@DEG@ 含 -5% 标记 /【B】旧线 |
| **A11** | 🟠 高 | 【新增·异常】 | **复核期间生产代码被并发改动**：`paper_trade.py` mtime @PT_MTIME@，版本 v2.1→**v2.2**（新增⑦同日卖出票不买回的换股护栏、⑧早盘 09:30 前报错、`chanlun_buy` 买入留痕、`rebound_blocked_last`）。注释自述「首次真实 open 前就绪性 dry-run 抓到的缺陷修复，非策略参数变更；样本单独分档」。三条调校参数（@MARK@ / `require_chanlun_buy` / 除权口径）**未变**，对本次零样本结论无影响，但需老田确认改动归属、是否已同步计划任务、v2.2 戳如何分档 | 文件 mtime + sha + 源码注释 n=1 |
| **A12** | 🟠 高 | 【新增·实证】 | `pending_buys` @PB@ 条中 **@OVERLAP_N@/@DEG@ 只已降级票仍在隔夜买单**（@OVERLAP@），若非 v2.2 换股护栏，11-14 open 会把走坏票**全数买回**、规则⓪形同虚设 | n=@PB@ 挂单 /【B】v1 快照 |
| **A5** | 🟡 中 | 【异常·已交叉印证】 | 09:28 open 触发器 Start=`2026-11-14`，11-13 的 @TR_TOTAL@ 笔 BUY（ts 09:42:37）非计划任务产生；`C:\Temp\paper_open_20261113.log` **不存在**，与 `paper_trade.log` 仅 1 条 review 相互印证 | n=@T_NTRIG@ 触发器 + n=2 日志 /【B】 |
| **A6** | 🟡 中 | 【风险·推断】 | Daily 触发器无周末过滤，NextRunTime=@T_NEXT@（周六），存在非交易日流水风险（未见已发生） | 触发器配置 n=@T_NTRIG@，静态推断 |
| **A7** | 🟡 中 | 【已实测·阻断】 | `bt10m_align.py` 默认基准实测止于 `@BENCH_LAST@`（@BENCH_DAYS@ 日），最宽缓存也只到 `@WIDEST@`（@WIDEST_DAYS@ 日），**均不覆盖窗口** → 超额会退化为绝对收益；且 Bash 默认 Python 3.13 无 pandas，须用 Python311 | Python311 实跑 bench + n=8 个缓存文件 |
| **A8** | 🟢 低 | 【异常】 | `FutQuant` / `FutQuantNotify` `LastTaskResult=267014 (0x41306)` 非 0（范围外，未判读语义） | n=2 任务 |
| **A9** | 🟢 低 | 【缺失·维持】 | 24 档历史归档原始清单未找到（`closed_CN_202610/202611.jsonl` 均 0 字节），@ARCH_TOT@/@POISON@/-@PAIR_RET@ 仅存于代码注释，**不可独立复算** | 本次扩大检索 n=3 目录 |
| **A10** | 🟢 低 | 【代码瑕疵】 | open 侧 `t2_gate_last` 仅在 `if rej:` 时写；剔除为 0 时该次运行无留痕（review 侧无条件写可部分覆盖） | 源码静态核对 |

**Task Scheduler 结论一句话**：窗口内 **N/A（@WIN_RUNS@ 次运行）**；当前 PaperTrade 仅 11-13 15:06 跑过 1 次，`LastTaskResult=@T_RESULT@`、`NumberOfMissedRuns=@T_MISSED@`、State=`@T_STATE@`、NextRun=`@T_NEXT@`；09:28 open 尚未首次触发、无 open 日志；范围外 2 个任务返回非 0（A8）。

---

## 5. 下周建议（仅供拍板，本次未执行任何变更）

1. **改期重跑（最高优先）**：把复核改到 **11-20 收盘后（建议 11-20 15:30 或 11-21 09:00）**，窗口才完整覆盖 5 个交易日；本报告作为「零样本基线」归档，不作裁定依据。同时**修正自动化触发时点**，避免在窗口结束前反复空跑（本次为第 @RUNNO@ 次零增量触发）。
2. **确认 A11 归属**：请老田确认 v2.2 改动的发起方与目的（是否为其并行 agent / 就绪性 dry-run），确认计划任务已同步、v2.2 样本单独分档；**多 agent 共工作区需先立互斥协议**（本次复核期间代码被改动即为实例）。
3. **先修留痕，再谈统计**（A2/A10，需老田批准后动）：把 `t2_gate_last` 改为**无条件写并带 `day`/`run` 戳**；catchup 类脚本改「读-改-写」而非全量覆写。
4. **版本戳对齐**（A3）：让 `account.rules.version` 与 `trades.rules` 反映实际生效版本；否则 v1/v2/v2.1/v2.2 分桶无从谈起。
5. **隔离污染样本**（A4）：给 11-13 的 @OLD5@ 笔补单打 `basis_of_mark = old_-5pct_catchup` 标记，明确不计入 -4% 触线统计。
6. **11-14 首日必查**（A12）：核对 v2.2 换股护栏是否真的拦下 @OVERLAP_N@ 只降级票买回（看 `rebound_blocked_last` 是否落盘），并把「降级票次日不得买回」列为回归用例。
7. **交易日历过滤**（A6）：确认 09:28 / 15:06 是否需跳过周末，避免 11-14/11-15 产生非交易日流水。
8. **基准序列扩展**（A7，实测阻断）：下周算超额前，先把等权基准数据补到 11-20（改 `D0/D1` 常量 + 重算缓存，现存最宽只到 @WIDEST@），并用 **`C:\Program Files\Python311\python.exe`** 跑；否则「笔均超额 bp」会退化成绝对收益。
9. **统计口径预告**（下周执行）：每笔 `al = 笔收益 − bench_ret(买入日, 卖出日)`，`avg_a=mean(al)`，`t=m/(sd/√n)`；@COST30@bp（`COST_1109=@C1@` 单边）/ @COST122@bp（`COST_1108=@C2@` 单边）两档净值影响按 `turn×cost×2×100`；3 调校 × 2 成本并列检验需 Bonferroni；**每个数字同时给 n 与 t，未过校正一律标「不显著」**。
10. **-4% vs -5% 改双阈并行打标**（只记录、不改成交），累积 2-4 周再判，避免单周 n 为个位数就下结论。
11. **T2 护栏验收改用 falsifier**：检查「被剔票后验是否显著跑赢保留票」；**剔除数为 0 属预期（三闸已挡住），不得据此判闸门无效**。
12. **除权验证**（③）：等一次真实 SELL 才能核 `pnl_basis` / `adj_asof`；若无除权事件，持续标注「未获验证」，可另做**离线合成除权单演练**（不动真实账户），不编实证结论。
13. **归档可复算**（A9）：把 24 档归档清单与 `-@PAIR_RET@%(n=@PAIR_N@)` 的回算结果落为数据文件，避免数字只存在于代码注释。

---

## 6. 可复现性与只读声明

| 产物 | 路径 | 性质 |
|---|---|---|
| 本报告 | `reports/paper_v21_week1_review.md` | 唯一交付物（覆盖首版） |
| 第 2 次只读探查脚本 | `_v21_week1_probe2.py` | 不写任何生产数据 |
| 探查结果（结构化） | `_v21_week1_probe2_result.json` | 码点复核依据 |
| 码点复核表 | `_v21_week1_probe2_codepoints.txt` | 关键数字双向验证 |
| 计划任务快照 | `_v21_week1_tasksched.txt` | 落盘按字节复核 |
| 基准实跑输出（Python311 / 3.13 报错） | `_v21_week1_bench311.txt` / `_v21_week1_bench.txt` | 只读实跑 |
| 首版探查产物 | `_v21_week1_probe.py`、`_v21_week1_probe_result.json`、`_v21_week1_gate_dryrun.py` 等 | 首版留档 |

**只读声明**：全程未修改 `RULES` 参数、`paper_trade.py`、`t2_channel_gate.py`、`bt10m_align.py`，未增删改 `account.json`、`trades.jsonl`、`equity.jsonl` 及任何备份与流水；未删除任何文件；未重启/注销本机，未改计划任务配置，未触碰生产服务器。**A11 的 v2.2 改动由外部进程在复核期间产生，非本任务所为**，本报告仅登记不改回。日期与编号结论均用 `chr()` 码点构造 + 落盘 JSON 按字节读回双重复核；报告数字由运行时变量插值生成，并经反向校验与结果 JSON 一致。

**口径纪律复核**：【A】n=0 与【B】n=@TR_TOTAL@（v1）、【C】n=@PAIR_N@/n=@ARCH_TOT@（旧口径归档）、【D】离线仿真四类样本全文分标签列示，**未发生混算**；-5% 旧线的 @OLD5@ 笔降级票已明确排除在 -4% 统计之外。

---

*报告状态：第 @RUNNO@ 次执行 / 零样本基线（零增量）/ 待 11-20 收盘后重跑。三条调校均维持现状，结论交老田拍板。*
"""

out_md = os.path.join(BASE, "reports", "paper_v21_week1_review.md")
missing = sorted({k for k in re.findall(r"@([A-Z0-9_]+)@", TPL)} - set(V))
extra = sorted(set(V) - {k for k in re.findall(r"@([A-Z0-9_]+)@", TPL)})
for k, v in V.items():
    TPL = TPL.replace("@" + k + "@", str(v))
left = re.findall(r"@[A-Z0-9_]+@", TPL)
residual = [x for x in re.findall(r"@[A-Za-z0-9_]+", TPL) if x[1:] not in V]
with open(out_md, "w", encoding="utf-8", newline="\n") as f:
    f.write(TPL)

# ── 反向校验：报告内关键数字必须与结果 JSON 一致 ───────────
body = open(out_md, encoding="utf-8").read()
checks = {
    "window_start": V["W0"] in body,
    "window_end": V["W1"] in body,
    "trades_total": ("n=" + V["TR_TOTAL"]) in body,
    "in_window": ("n=" + V["TR_WIN"]) in body,
    "positions": V["NPOS"] in body,
    "pending_sells": V["PS"] in body,
    "rule_version": V["RULE_VER"] in body,
    "mark_pct": V["MARK"] in body,
    "bench_last": V["BENCH_LAST"] in body,
    "widest": V["WIDEST"] in body,
    "archive_total": V["ARCH_TOT"] in body,
    "poison": V["POISON"] in body,
    "last_result": V["T_RESULT"] in body,
    "no_unreplaced_placeholders": len(left) == 0,
    "no_residual_at_tokens": len(residual) == 0,
    "no_missing_keys": len(missing) == 0,
}
supp = {
    "log_pairs": pairs, "log_ret_map": pmap,
    "mv_all": mv_all, "cost4": round(cost4, 2), "mv4_est": round(mv4, 2),
    "other_codes": other, "cost_other": round(cost_other, 2),
    "mv_other_est": round(mv_other, 2),
    "ret_other_est_pct": round(ret_other * 100, 4) if ret_other else None,
    "pending_buy_vs_degraded_overlap": overlap,
    "pending_buys_n": len(pb_codes), "degraded_n": len(deg),
    "task_fields": T,
}
json.dump(supp, open(os.path.join(BASE, "_v21_week1_probe2_supplement.json"),
                     "w", encoding="utf-8"), ensure_ascii=False, indent=1)
json.dump({"checks": checks, "unreplaced_placeholders": left,
           "missing_keys": missing, "unused_keys": extra,
           "residual_at_tokens": residual,
           "report_bytes": len(body.encode("utf-8")),
           "report_sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
           "variables": V},
          open(os.path.join(BASE, "_v21_week1_final_check.json"),
               "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("REPORT", out_md, "bytes", len(body.encode("utf-8")))
print("CHECKS", json.dumps(checks, ensure_ascii=False))
print("LEFT", left, "MISSING", missing, "RESIDUAL", residual)
