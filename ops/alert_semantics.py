# -*- coding: utf-8 -*-
"""计划任务退出码的语义表 —— 区分「真失败」和「告警语义」。

为什么必须有这张表：
    2026-11-26 盘点发现 43 个数据仓任务里，`Rc != 0` 的有好几个，
    但只有一个是真故障（XmapSync 缺凭据），另外的：
        TdxSync_B_财务  Rc=4 = NO-ROWS（18 张表全跑完，本次实拉 0 行）
        Tdxtail*        Rc=3 = LOCK_SKIP（另一个实例在跑，主动跳过）
    如果直接把「Rc != 0」当失败去告警，会天天报「今天没有新数据」，
    人三天就不看了 —— 这比不告警更糟。

设计原则：
    ① **默认保守**：没登记的任务，`Rc != 0` 一律算 failed（宁可多报，不可漏报）；
    ② **白名单只放「已查清语义」的码**，每个都要有出处（脚本里的常量定义）；
    ③ 语义只有三档：
         ok        → 不告警
         alert     → 不是故障但要人知道（无新数据 / 锁跳过 / 缺凭据）
         failed    → 真故障，要立刻处理

    为什么「缺凭据」归 alert 而不是 failed：
    它不会自己恢复，但也不会每轮恶化 —— 属于「要人补一次的东西」，
    跟「每轮都失败」的掉数据不是一回事。分开才能让告警有优先级。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

# ── 267014 及其子类的语义真源（2026-12-12 t17）────────────────────────────
# 收敛前：267014 / 1073807364 / 各 SCHED_S_* 数字在 alert_semantics、api_common_sched、
# daily_ops_check、task_exit_audit 四处各写一份，且三处的判定互不相同（有判 FAILED、
# 有判"无触发器"、有拿 267011 当 267014）。现在只认一个真源：agent_platform/tools/
# task_exit_audit.py —— 它是唯一实现 267014 四子类判定的地方。
_ROOT = Path(__file__).resolve().parents[1]
_TEA_DIR = _ROOT / "agent_platform" / "tools"
if str(_TEA_DIR) not in sys.path:
    sys.path.insert(0, str(_TEA_DIR))

import task_exit_audit as TEA  # noqa: E402

# ── 语义档位 ──
OK = "ok"
NOISE = "noise"      # 已知的正常现象，**不告警**
ALERT = "alert"      # 不是故障但要人知道（缺凭据 / 从没跑过 / 用户主动停）
FAILED = "failed"    # 真故障，要立刻处理
# 2026-12-12 t17：第 5 档。267014 但**没查事件日志**时用这一档 ——
# 判 FAILED 是瞎猜（关机打断会被误报），判 NOISE 是洗白（真被杀会漏），
# 所以给 UNKNOWN：既不进失败桶，也不假装正常，单列出来等人补证据。
UNKNOWN = "unknown"

# 真故障：脚本里的 EXIT_FAILED / 未捕获异常 / 超时
_COMMON_FAILED = {1: FAILED, 2: FAILED}      # 2 多用于「参数错 / 前置检查失败」

# 默认：没登记的任务只认 0 是 ok，其余全算 failed
#   漏了 0: OK 会让所有未登记任务的成功跑都被判 failed —— 第一版就漏了，自检立刻抓到
DEFAULT = {0: OK, **_COMMON_FAILED}

# ── 按任务名（正则）登记已查清语义的退出码 ──
# 每条都要写清出处，否则半年后没人知道 4 是什么意思
TASK_SEMANTICS: list[tuple[str, dict[int, str], str]] = [
    # quant_backtest/tdx_sync.py  L100-108
    #     4 = NO-ROWS   本批所有表都跑完了，但本次实拉 0 行
    #     3 = LOCK_SKIP 另一个实例在跑，主动跳过
    #   注：3/4 只在 --exit-codes strict 时生效；默认 legacy 模式失败也返回 0
    #   3 = LOCK_SKIP  上一轮没跑完，主动跳过 —— 每天高频跑，属正常
    #   4 = NO-ROWS    本次实拉 0 行 —— 周末/节假日天天如此
    # 两个都归 NOISE：报出去三天就没人看了，比不报更糟
    (r"^TdxSync_[A-Z]_", {0: OK, 1: FAILED, 3: NOISE, 4: NOISE},
     "tdx_sync.py L100-108"),
    (r"^Tdxtail", {0: OK, 1: FAILED, 3: NOISE, 4: NOISE},
     "tdx_sync.py L100-108"),
    # 2026-11-27 实测：TdxTailSync rc=1 是「60 张表里 1 张失败」，
    #    [summary] tables_ran=60 pulled_rows=364 no_new_rows=57 elapsed=252.1s
    #    [exit] 1 = FAILED：1 table(s) FAILED: ts_fund_company
    # 主体已入库，不是整批失败 -> ALERT 而非 FAILED
    (r"^TdxTailSync$", {0: OK, 1: ALERT, 3: NOISE, 4: NOISE},
     "tdx_tail_sync.py: [exit] 1 = N table(s) FAILED, 其余已入库"),

    # aios/quant_backtest/xmap_sync.py L62
    #     3 = EXIT_MISSING_CREDENTIAL  缺凭据
    #     **不会自愈**，要人补一次，所以是 alert 不是 failed
    (r"^XmapSync$", {0: OK, 1: FAILED, 3: ALERT},
     "xmap_sync.py L62 EXIT_MISSING_CREDENTIAL"),

    # -- PARTIAL_FAILURE: 主体成功、个别条目失败的 rc=1（2026-11-27）--
    # TushareTailSync: [cyq_chips] ok=18 fail=5 rows=88380; ts_tail picked=10
    #                  rows=92952 fail=5 -> 92952 行已入库，只 5 只股票失败
    (r"^TushareTailSync$", {0: OK, 1: ALERT, 2: FAILED},
     "ts_tail_sync.py: 1=fail=N 部分失败 / 2=缺参数或 spawn 失败"),
    # DataHubCollectGuba: start_data_hub_collect.ps1 的 $worst = max(各 dataset rc)，
    #   某个 dataset 失败抬到 1，但其它 dataset 已写盘
    (r"^DataHubCollectGuba$", {0: OK, 1: ALERT, 2: FAILED},
     "start_data_hub_collect.ps1: $worst = max(各 dataset rc)"),

    # tools/supply_alert.py L68
    #     EXIT_OK, EXIT_ALERT, EXIT_DISABLED, EXIT_ERROR = 0, 10, 3, 1
    #     10 = 已发出「工作供给断流」告警 —— **告警语义，不是脚本故障**
    #          （R4；2026-12-12 老田批「按计划实施」）
    #      3 = kanban.supply_alert.enabled=false，刻意关闭，不是故障
    #      1 = 求值/IO 出错，真失败
    # 不登记的话 rc=10 会落进默认表被记成 failed —— 实测确认过（2026-12-12）。
    (r"^KanbanSupplyAlert$", {0: OK, 1: FAILED, 3: NOISE, 10: ALERT},
     "supply_alert.py L68 EXIT_ALERT=10 / EXIT_DISABLED=3 / EXIT_ERROR=1"),
]


# ── Task Scheduler 自己的状态码（>= 0x100，不是脚本退出码）──
# 计划任务的 LastTaskResult 有两套取值：脚本正常返回时是 0~255；
# 任务被调度器接管/终止时是这些 0x4xxxx 的状态码。
# 不解释它们，告警里就只有一串数字，等于没说。
# 2026-12-12 t17：文案与数字都取自真源，本文件不再写死任何一个 SCHED_S_* 数字。
TASK_SCHED_STATES = dict(TEA.SCHED_STATE_LABELS)


def semantics_for(task_name: str) -> dict[int, str]:
    """返回该任务的 {退出码: 语义}；未登记的用 DEFAULT。"""
    for pattern, table, _src in TASK_SEMANTICS:
        if re.search(pattern, task_name):
            return table
    return DEFAULT


def classify(task_name: str, rc: int | None, *,
             event111_user: str | None = None,
             shutdown_at: str | None = None,
             run_seconds: float | None = None,
             limit_seconds: float | None = None,
             evidence_checked: bool = False) -> str:
    """把 (任务名, Rc) 归到 ok / noise / alert / failed / unknown。

    rc 为 None / 空 → 从未运行，归 alert（要人看一眼为什么从没跑过）。

    2026-12-12 t17：**267014 不再判 FAILED**。老田口径（被终止≠执行失败）要求
    按"谁终止的"分四类，判据见真源 task_exit_audit.terminated_subclass()：
        shutdown_at     → 关机打断 → NOISE（下次会自己重跑）
        event111_user   → 用户终止 → ALERT（人的决定，但要知道）
        时长≈时限       → 超时被杀 → FAILED（要改时限或拆步）
        evidence_checked 且无旁证 → 孤儿终止 → FAILED（真跑一半被杀）
        啥证据都没有    → UNKNOWN（不猜：判 FAILED 会误报关机，判 NOISE 会洗白真事故）

    证据参数都可缺省；缺省 = 没查 = UNKNOWN。**不传证据时不猜**。
    """
    if rc is None or rc == "":
        return ALERT
    try:
        rc = int(rc)
    except (TypeError, ValueError):
        return FAILED

    # 先看是不是 Task Scheduler 自己的状态码（>= 0x40000）
    if rc >= 0x40000:
        if rc == TEA.RUNNING_EXIT:          # 正在运行 —— 抓取时刻正好在跑，正常
            return OK
        if rc in (TEA.SCHED_DISABLED_EXIT,  # 已禁用 / 无更多运行 —— 有意为之
                  TEA.SCHED_NO_MORE_RUNS_EXIT):
            return NOISE
        if rc == TEA.NEVER_RUN_EXIT:        # 从未运行
            # 和 rc=None（LastRunTime 为空）同一档：都是「这个任务还没跑过」。
            # 判 ALERT 而不是 FAILED，因为**刚注册的任务必然是这个状态**，
            # 判 FAILED 会让每次重建后第一天就误报「失败」。
            return ALERT
        if rc in TEA.TERMINATED_EXITS:
            # 2026-12-12 t17：被终止 → 按子类分档，不再一刀切 FAILED
            return _terminated_tier(rc, event111_user=event111_user,
                                    shutdown_at=shutdown_at,
                                    run_seconds=run_seconds,
                                    limit_seconds=limit_seconds,
                                    checked=evidence_checked)
        return FAILED

    return semantics_for(task_name).get(rc, FAILED)


def _terminated_tier(rc, *, event111_user=None, shutdown_at=None,
                     run_seconds=None, limit_seconds=None, checked=False) -> str:
    """子类 → 档位。**「算不算失败」由真源裁定**，本函数只做档位映射：
    真源说算失败（TIMEOUT / ORPHAN）→ FAILED；关机 → NOISE；用户停 → ALERT；没查 → UNKNOWN。
    """
    sub = TEA.terminated_subclass(rc, event111_user=event111_user,
                                 shutdown_at=shutdown_at,
                                 run_seconds=run_seconds,
                                 limit_seconds=limit_seconds,
                                 checked=checked)
    if sub == TEA.TERM_UNKNOWN:
        return UNKNOWN
    if TEA.terminated_is_failure(sub):
        return FAILED
    if sub == TEA.TERM_SHUTDOWN:
        return NOISE
    return ALERT        # TERM_USER_STOPPED



# ── 关机导致的任务中断（2026-11-27，2026-12-12 t17 并入真源）──
# Rc=267014 的语义是「任务已被终止（被 kill 或超时被杀）」，但它分好几种情况：
#   · 机器关机/重启把外层 PowerShell 带走 → 正常现象，第二天会自己重跑
#   · 有人主动 Stop-ScheduledTask          → 人的决定，不算故障
#   · 跑满时限被杀 / 无旁证被杀            → 真故障，要查
# 事件 ID 与判定逻辑现在只有一份真源（task_exit_audit），这里只做**别名**，
# 不再各写一份数字表 —— 这样「加了 6005 却在另一文件漏了」不会发生。
SHUTDOWN_EVENT_IDS = TEA.SHUTDOWN_EVENT_IDS


def is_shutdown_caused(rc: int | str | None, shutdown_at: str | None) -> bool:
    """Rc=267014（被终止）且同一次运行期间发生过系统关机 → 是关机导致的。

    参数：
        rc           任务最后结果码
        shutdown_at  关机事件时间（调用方查到才传，查不到传 None）

    **只对 267014 生效**：其它结果码即使伴随关机，也有自己的语义，不该被这条盖掉。
    新代码请直接用真源的 `task_exit_audit.terminated_subclass()`（它能区分四子类）；
    这个函数保留是为了兼容既有调用方与既有用例的语义。
    """
    try:
        code = int(rc)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    if code != TEA.TERMINATED_EXIT:
        return False
    return (TEA.terminated_subclass(code, shutdown_at=shutdown_at)
            == TEA.TERM_SHUTDOWN)


def explain(task_name: str, rc: int | None, *,
            event111_user: str | None = None,
            shutdown_at: str | None = None,
            run_seconds: float | None = None,
            limit_seconds: float | None = None,
            evidence_checked: bool = False) -> str:
    """给出一句人能读懂的解释（写进告警正文）。"""
    if rc is None or rc == "":
        return "从未运行（LastRunTime 为空）"
    try:
        rc = int(rc)
    except (TypeError, ValueError):
        return "退出码非数字：%r" % (rc,)
    if rc == 0:
        return "正常"
    if rc in TEA.TERMINATED_EXITS:
        # 2026-12-12 t17：终止类不再只说"要查为什么" —— 说清是哪一类
        sub = TEA.terminated_subclass(rc, event111_user=event111_user,
                                      shutdown_at=shutdown_at,
                                      run_seconds=run_seconds,
                                      limit_seconds=limit_seconds,
                                      checked=evidence_checked)
        tail = "（算执行失败，要查）" if TEA.terminated_is_failure(sub) else ""
        return "rc=%d 调度器状态：%s；子类=%s%s" % (
            rc, TASK_SCHED_STATES.get(rc, "终止"), TEA.TERM_SUBCLASS_LABELS.get(sub, sub), tail)
    if rc >= 0x40000 and rc in TASK_SCHED_STATES:
        return "rc=%d 调度器状态：%s" % (rc, TASK_SCHED_STATES[rc])
    for pattern, table, src in TASK_SEMANTICS:
        if re.search(pattern, task_name):
            sem = table.get(rc)
            if sem == NOISE:
                known = {
                    3: "锁跳过（上一轮未跑完，主动让路）",
                    4: "无新数据（表全跑完但本次实拉 0 行，正常）",
                }
                return "rc=%d 正常现象：%s  [出处 %s]" % (
                    rc, known.get(rc, "已知正常"), src)
            if sem == ALERT:
                known = {
                    1: "部分失败（主体已入库，个别表/标的数据缺失）",
                    3: "跳过（锁占用或凭据缺失）",
                    4: "无新数据（表全跑完但本次实拉 0 行）",
                    267011: "从未运行（刚注册的任务必然如此，等它跑一次）",
                }
                return "rc=%d 告警语义：%s  [出处 %s]" % (
                    rc, known.get(rc, "非故障"), src)
            if sem == FAILED:
                return "rc=%d 真失败  [出处 %s]" % (rc, src)
            return "rc=%d 未在该任务的语义表里，按失败处理  [出处 %s]" % (rc, src)
    return "rc=%d 未登记的任务，按失败处理（保守）" % rc


if __name__ == "__main__":
    # 自检：把已知的几个实例跑一遍
    cases = [
        ("TdxSync_B_财务", 4, NOISE),
        ("TdxSync_A_高频", 0, OK),
        ("TdxSync_A_高频", 1, FAILED),
        ("XmapSync", 3, ALERT),
        ("XmapSync", 1, FAILED),
        ("DataHub-SyncRemote02", 0, OK),
        ("DataHub-SyncRemote02", 2, FAILED),
        ("某个没登记的任务", 7, FAILED),
        ("某个没登记的任务", None, ALERT),
        ("刚重建的任务", 267011, ALERT),   # 从未运行 = ALERT 不是 FAILED
        # 2026-12-12 t17：267014 → 四子类，不再一刀切 FAILED
        ("AnnHistoryWeekly", 267014, UNKNOWN),      # 没查事件日志 → 不猜
        ("HermesWebUI-SessionSync", 267009, OK),  # 正在运行
        ("OffsiteSync", 267010, NOISE),         # 已禁用
    ]
    # 带证据的 267014 用例（classify 的 kwargs 版本，与上面三元组分开跑）
    ev_cases = [
        ("关机打断", dict(shutdown_at="2026-11-22 15:51:02|1074"), NOISE),
        ("用户终止", dict(event111_user="tianfeng"), ALERT),
        ("超时被杀", dict(run_seconds=1800, limit_seconds=1800), FAILED),
        ("孤儿终止", dict(evidence_checked=True), FAILED),
        ("没查证据", dict(), UNKNOWN),
    ]
    cases = [c for c in cases if c is not None]
    bad = 0
    for name, rc, want in cases:
        got = classify(name, rc)
        mark = "OK  " if got == want else "FAIL"
        if got != want:
            bad += 1
        print("  %s %-24s rc=%-5s -> %-7s  %s"
              % (mark, name, rc, got, explain(name, rc)[:60]))
    for label, kw, want in ev_cases:
        got = classify("AnnHistoryWeekly", 267014, **kw)
        mark = "OK  " if got == want else "FAIL"
        if got != want:
            bad += 1
        print("  %s %-24s %-8s -> %-7s  %s"
              % (mark, "AnnHistoryWeekly", label, got, explain("AnnHistoryWeekly", 267014, **kw)[:70]))
    total = len(cases) + len(ev_cases)
    print("\n  %d/%d 通过" % (total - bad, total))
    raise SystemExit(0 if not bad else 1)
