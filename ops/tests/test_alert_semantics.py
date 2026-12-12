# -*- coding: utf-8 -*-
"""ops/alert_semantics 的用例。

守的是 2026-11-26 建 P0 巡检时踩出来的三件事：
    ① DEFAULT 漏写 0: OK → 所有未登记任务的成功跑都被判 failed（自检第一版就抓到）
    ② 单靠「Rc != 0」判失败会让「无新数据 / 锁跳过」天天报警 → 需要 NOISE 档
    ③ LastTaskResult 可能是 Task Scheduler 状态码（>= 0x40000），不是脚本退出码

为什么这张表值得写用例（技能里的分类）：
    它是有行为分支的状态机（4 档 × N 个任务模式），
    以后很容易被人改坏（比如有人觉得「267014 被终止也算正常」直接塞进 NOISE）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

OPS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OPS))

import alert_semantics as AS  # noqa: E402


# ── ① DEFAULT 必须含 0: OK ──
def test_default_has_zero_ok():
    """漏了这条，所有未登记任务的成功跑都会被判 failed。

    2026-11-26 第一版就漏了：DEFAULT = dict(_COMMON_FAILED)（只有 1/2 是 failed），
    自检里 `DataHub-SyncRemote02 rc=0 -> failed` 立刻报出来。
    """
    assert AS.DEFAULT.get(0) == AS.OK


def test_unregistered_task_ok():
    assert AS.classify("某个从没见过的任务", 0) == AS.OK


@pytest.mark.parametrize("rc", [1, 2])
def test_unregistered_task_failed_common(rc):
    """未登记任务的 1/2 一律按失败处理（保守）。"""
    assert AS.classify("某个从没见过的任务", rc) == AS.FAILED


def test_unregistered_task_unknown_rc_failed():
    """未知退出码也按失败处理 —— 宁可多报，不可漏报。"""
    assert AS.classify("某个从没见过的任务", 7) == AS.FAILED


# ── ② NOISE 档：无新数据 / 锁跳过不告警 ──
@pytest.mark.parametrize("task", [
    "TdxSync_A_高频", "TdxSync_B_财务", "TdxSync_C_音频", "TdxSync_D_缺失",
])
@pytest.mark.parametrize("rc,want", [(3, AS.NOISE), (4, AS.NOISE), (0, AS.OK), (1, AS.FAILED)])
def test_tdx_sync_semantics(task, rc, want):
    """tdx_sync 的 3=锁跳过 / 4=无新数据，都不是故障。

    报出去的话：周末天天一条「无新数据」，三天后没人看 —— 比不报更糟。
    """
    assert AS.classify(task, rc) == want


def test_xmap_missing_credential_is_alert_not_noise():
    """xmap_sync 的 3 是 EXIT_MISSING_CREDENTIAL，**要人补**，不能当 NOISE。

    这条是「同一个退出码在不同脚本里含义不同」的对照：
    tdx_sync 的 3 是 NOISE，xmap_sync 的 3 是 ALERT。搞混了就会漏掉真问题。
    """
    assert AS.classify("XmapSync", 3) == AS.ALERT
    assert AS.classify("TdxSync_A_高频", 3) == AS.NOISE
    assert AS.classify("XmapSync", 3) != AS.classify("TdxSync_A_高频", 3), \
        "同一个 3 在两个脚本里必须区分"


# ── ③ Task Scheduler 状态码 ──
@pytest.mark.parametrize("rc,want", [
    (267009, AS.OK),      # 正在运行 —— 抓取时刻正好在跑
    (267010, AS.NOISE),   # 已禁用 —— 有意为之
    (267012, AS.NOISE),   # 无更多运行
    # 2026-12-12 t17 改口径（老田拍板：267014 不算执行失败）：
    # 原来这里锁的是 FAILED，等于把「关机打断 / 用户主动停」也算成真故障。
    # 现在无证据时归 UNKNOWN —— 不判 FAILED（会误报）也不判 NOISE（会洗白真事故）。
    (267014, AS.UNKNOWN),  # 被终止但未查事件日志 → 不猜
    (267011, AS.ALERT),   # 从未运行 = ALERT（刚重建的任务必然是这个状态，判 FAILED 会误报）
])
def test_task_scheduler_state_codes(rc, want):
    """LastTaskResult >= 0x40000 时是调度器状态码，不是脚本退出码。

    不处理它们的话，告警里只有一串 267014，没人知道是什么意思。
    """
    assert AS.classify("AnnHistoryWeekly", rc) == want


# ── ③b 267014 四子类（2026-12-12 t17）──
@pytest.mark.parametrize("kw,want,why", [
    (dict(shutdown_at="2026-11-22 15:51:02|1074"), AS.NOISE,
     "关机把进程带走：下次会自己重跑，不是故障"),
    (dict(event111_user="tianfeng"), AS.ALERT,
     "有人主动停：人的决定，不算失败但要知道"),
    (dict(run_seconds=1800, limit_seconds=1800), AS.FAILED,
     "跑满 ExecutionTimeLimit：要改时限或拆步"),
    (dict(run_seconds=60, limit_seconds=1800, evidence_checked=True), AS.FAILED,
     "查过事件日志、无旁证、也没跑满时限：真跑一半被杀"),
    (dict(), AS.UNKNOWN,
     "没查事件日志：既不猜失败也不猜正常"),
])
def test_terminated_subclasses(kw, want, why):
    """267014 的五个子类各自落到不同档位 —— 这是老田「区分用户终止与执行失败」的机器判据。"""
    assert AS.classify("AnnHistoryWeekly", 267014, **kw) == want, why


def test_terminated_never_plain_failed():
    """不带证据时**不许**直接判 FAILED —— 那正是改口径前的老毛病。"""
    assert AS.classify("任何任务", 267014) != AS.FAILED
    assert AS.classify("任何任务", 267014) == AS.UNKNOWN


def test_terminated_shutdown_is_not_noise_silently():
    """关机打断归 NOISE，但 explain 必须说清是"关机打断"，不能只剩一个 267014。"""
    e = AS.explain("AnnHistoryWeekly", 267014, shutdown_at="2026-11-22 15:51:02|1074")
    assert "关机" in e, e
    assert "267014" in e, e


def test_never_run_is_alert():
    """LastRunTime 为空（从未运行）→ 要人看一眼为什么从没跑过。"""
    assert AS.classify("某个任务", None) == AS.ALERT
    assert AS.classify("某个任务", "") == AS.ALERT


# ── ④ explain 要说人话 ──
def test_explain_includes_source():
    """说明里要带出处，否则半年后没人知道 4 是什么意思。"""
    e = AS.explain("TdxSync_B_财务", 4)
    assert "无新数据" in e
    assert "tdx_sync.py" in e


def test_explain_scheduler_state_readable():
    e = AS.explain("AnnHistoryWeekly", 267014)
    assert "终止" in e, "267014 必须说成「被终止」，不能只显示数字"


def test_explain_unregistered_is_honest():
    e = AS.explain("某个没登记的任务", 7)
    assert "未登记" in e


# ── ⑤ 内部一致性：语义表只允许五档（2026-12-12 t17 增加 UNKNOWN）──
def test_only_defined_tiers():
    allowed = {AS.OK, AS.NOISE, AS.ALERT, AS.FAILED, AS.UNKNOWN}
    for pattern, table, src in AS.TASK_SEMANTICS:
        for rc, sem in table.items():
            assert sem in allowed, "%s 的 rc=%s 归到了未定义档 %r" % (pattern, rc, sem)
        assert src, "%s 缺出处说明" % pattern


def test_never_run_267011_is_alert_not_failed():
    """267011（从未运行）归 ALERT，不归 FAILED。

    为什么必须这样：
        刚重建的任务必然是这个状态（LastRun=1999/11/30, Rc=267011）。
        判 FAILED 会让**每次重建后第一天就误报「失败」** ——
        2026-11-26 重注册 GlobalFutSync / TdxSyncProbe 后立刻踩到。

        这和 `rc=None`（LastRunTime 为空）应该同级：都是「还没跑过」，
        不是「跑了但失败了」。
    """
    assert AS.classify("刚重建的任务", 267011) == AS.ALERT
    assert AS.classify("刚重建的任务", None) == AS.ALERT
    # 对照：被终止**不再**等于 FAILED（2026-12-12 t17 改口径）。
    # 无证据时是 UNKNOWN；有"无旁证"证据（查过事件日志）才是 FAILED。
    assert AS.classify("被终止的任务", 267014) == AS.UNKNOWN
    assert AS.classify("被终止的任务", 267014, evidence_checked=True) == AS.FAILED


def test_partial_failure_is_alert_not_failed():
    """三类「主体成功、个别条目失败」的任务，rc=1 归 ALERT 不归 FAILED。

    2026-11-27 实测：
        TdxTailSync       [summary] tables_ran=60 pulled_rows=364 ...
                          [exit] 1 = FAILED: 1 table(s) FAILED: ts_fund_company
        TushareTailSync   [cyq_chips] ok=18 fail=5 rows=88380; picked=10 rows=92952 fail=5
        DataHubCollectGuba  $worst = max(各 dataset rc)，某 dataset 失败抬到 1

    都是「数据已入库、只个别条目失败」。判 FAILED 会让人以为要立刻处置，
    实际只有 5 只股票 / 1 张表缺失。rc>=2 仍必须是 FAILED（那是真失败）。
    """
    for task in ("TdxTailSync", "TushareTailSync", "DataHubCollectGuba"):
        assert AS.classify(task, 1) == AS.ALERT, "%s rc=1 应为 ALERT" % task
        assert AS.classify(task, 0) == AS.OK, "%s rc=0 应为 OK" % task
        # rc>=2 是真失败（缺参数 / spawn 失败 / 其它 dataset 全挂）
        assert AS.classify(task, 2) == AS.FAILED, "%s rc=2 应为 FAILED" % task


def test_partial_failure_explain_mentions_scope():
    """ALERT 的解释要带出「主体已入库」，让人一眼看出量级。"""
    for task in ("TdxTailSync", "TushareTailSync", "DataHubCollectGuba"):
        e = AS.explain(task, 1)
        assert "部分失败" in e, e
        assert "已入库" in e or "缺失" in e, e


def test_partial_failure_does_not_leak_to_other_tasks():
    """这三条的语义不能泄漏到别的任务（判据按任务名匹配，不按 rc）。"""
    assert AS.classify("DataHub-SyncRemote02", 1) == AS.FAILED
    assert AS.classify("某个没登记的任务", 1) == AS.FAILED
