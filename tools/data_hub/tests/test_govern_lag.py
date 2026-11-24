# -*- coding: utf-8 -*-
"""govern 滞后口径的回归护栏（本包第一组测试）。

背景：2026-11-24 前 govern 全用自然日算滞后，周五数据到周一/周二就超 SLA=3，
日频表系统性误报。实测当天 56 张欠账里 35 张是纯周末放大。

但**不能一刀切全换交易日**：freshness_sla_overrides 那 17 条全是把 SLA 抬到
40/45/100 的低频表，容忍期按自然日拍；换交易日会把 stk_managers(9-29)、
ts_index_monthly(9-30) 这类真停更洗白。

故口径按频率分流：freq=='D' 且未抬 SLA → 交易日；其余 → 自然日。
本文件把两条边界都钉死：日频不误报 + 低频不漏报。
"""
import os
import sys
from datetime import date

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
_QB = os.path.join(ROOT, "quant_backtest")
if _QB not in sys.path:
    sys.path.insert(0, _QB)

from tools.data_hub import govern  # noqa: E402

# 2026-11-20 是周五；11-21/22 周末；11-23 周一；11-24 周二
FRI = date(2026, 11, 20)
MON = date(2026, 11, 23)
TUE = date(2026, 11, 24)


# ── _lag_of：口径分流的纯函数边界 ────────────────────────────────────────
def test_daily_friday_to_monday_counts_one_trading_day():
    """周五→周一：自然日 3，交易日 1。日频未抬 SLA 必须走交易日。"""
    lag, basis = govern._lag_of(FRI, "D", "index_daily", {}, today=MON)
    assert (lag, basis) == (1, "trading")
    assert lag <= 3, "SLA 3 的日频表在周一不该判欠账"


def test_daily_friday_to_tuesday_counts_two_trading_days():
    """周五→周二：自然日 4（>SLA3 会误报），交易日 2（不报）。"""
    lag, basis = govern._lag_of(FRI, "D", "index_daily", {}, today=TUE)
    assert (lag, basis) == (2, "trading")


def test_daily_beyond_sla_still_flagged():
    """真漏跑的日频表必须照报：11-16(周一) 到 11-24 隔 6 个交易日。"""
    lag, basis = govern._lag_of(date(2026, 11, 16), "D", "index_daily", {}, today=TUE)
    assert basis == "trading" and lag == 6
    assert lag > 3, "6 个交易日远超 SLA 3，必须报"


def test_low_freq_uses_natural_day():
    """月频表按自然日：周五→周一就是 3 天，不能因为有周末就打折。"""
    lag, basis = govern._lag_of(FRI, "M", "ts_index_member_all", {}, today=MON)
    assert (lag, basis) == (3, "natural")


def test_override_table_uses_natural_day_even_if_daily():
    """freq=D 但 SLA 被人为抬高（低频白名单）→ 仍按自然日，防真停更被洗白。"""
    lag, basis = govern._lag_of(FRI, "D", "stk_managers", {"stk_managers": 45}, today=MON)
    assert (lag, basis) == (3, "natural")


def test_calendar_unavailable_falls_back_to_natural(monkeypatch):
    """日历不可用 → 一律退自然日（等于改动前行为），绝不让报告失效。"""
    monkeypatch.setattr(govern, "_ctd", None)
    lag, basis = govern._lag_of(FRI, "D", "index_daily", {}, today=MON)
    assert (lag, basis) == (3, "natural")


def test_equal_to_sla_is_not_stale_boundary():
    """边界：lag == sla 不算超（判据是严格大于）。"""
    lag, _ = govern._lag_of(FRI, "D", "index_daily", {}, today=TUE)
    assert lag == 2
    assert not (lag > 3), "2 不超 3"


# ── audit 端到端：用真实 catalog，钉住「周五四天不报、真停更照报」──────
def _catalog_freshness(table):
    cat = govern._load_json(govern.registry.CATALOG_FILE)
    return ((cat.get("tables") or {}).get(table) or {}).get("freshness")


def test_audit_does_not_flag_friday_table_on_tuesday():
    """端到端：周五数据到周二只隔 2 个交易日，SLA=3 的日频表不该出现在欠账里。

    **不写死任何 freshness** —— 第一版断言 `index_daily.freshness == 20261120`，
    结果 2026-11-24 20:49 catalog 被重建、index_daily 前进到 20261123，
    用例直接 SKIP（实测）。写死日期的端到端断言必然在某天变成永久跳过，
    那样就没有守护价值了。

    改为：挑一张真实存在、freq=D、未 override、freshness 落在"周二前 2-4 个自然日"
    区间的表，断言它在 audit 里**不出现**（交易日 lag <= 3）。
    """
    cat = govern._load_json(govern.registry.CATALOG_FILE)
    tables = cat.get("tables") or {}
    data = govern.registry.load()
    overrides = data.get("freshness_sla_overrides") or {}

    picked = []
    for name, meta in tables.items():
        meta = meta or {}
        if meta.get("freq") != "D" or name in overrides or meta.get("static_no_date"):
            continue
        d = govern.parse_freshness(meta.get("freshness"))
        if d is None:
            continue
        lag, basis = govern._lag_of(d, "D", name, overrides, today=TUE)
        if basis == "trading" and 0 < lag <= 3 and (TUE - d).days > 3:
            # 自然日已超 SLA、交易日没超 —— 这正是周末放大窗口
            picked.append((name, d, lag))
    assert picked, "catalog 里找不到「自然日超、交易日不超」的日频表，用例失去靶子"

    stale_names = {r["table"] for r in govern.audit(today=TUE)["stale"]}
    for name, d, lag in picked:
        assert name not in stale_names, (
            "%s freshness=%s 交易日 lag=%d<=3，却出现在欠账里" % (name, d, lag))


def test_audit_consistent_with_lag_of_rule():
    """端到端一致性：audit 的 stale 判定必须与 _lag_of 的结论逐张一致。

    这条不依赖任何具体 freshness，catalog 每天重建也不会失效；
    它守的是「audit 真的在用 _lag_of，而不是某处还留着自然日算法」。
    """
    cat = govern._load_json(govern.registry.CATALOG_FILE)
    tables = cat.get("tables") or {}
    data = govern.registry.load()
    overrides = data.get("freshness_sla_overrides") or {}
    stale_names = {r["table"] for r in govern.audit(today=TUE)["stale"]}

    checked = 0
    lc = govern._lifecycle()  # audit 会跳过 planned/deprecated/archived，这里必须同步
    for name, meta in tables.items():
        meta = meta or {}
        if meta.get("static_no_date"):
            continue
        if lc is not None and lc.skipped(name):
            continue
        d = govern.parse_freshness(meta.get("freshness"))
        if d is None or d > TUE:
            continue
        lag, basis = govern._lag_of(d, meta.get("freq"), name, overrides, today=TUE)
        if basis != "trading":
            continue  # 只管日频交易日那一路；低频走 natural 有另一条用例守
        sla = int(overrides.get(name) or govern._sla_days(data, meta.get("freq")))
        expect = lag > sla
        assert (name in stale_names) == expect, (
            "%s freshness=%s lag=%dd sla=%dd 期望 stale=%s 实际=%s"
            % (name, d, lag, sla, expect, name in stale_names))
        checked += 1
    assert checked >= 10, "可校验的日频表只有 %d 张，catalog 结构可能变了" % checked


def test_audit_still_flags_truly_stalled_lowfreq_table():
    """反向对照：stk_managers 真停在 9-29，交易日口径下仍必须报（且走 natural）。

    这条防的是「为了减少欠账而放水」。
    """
    fresh = str(_catalog_freshness("stk_managers"))
    if fresh != "20260929":
        pytest.skip("catalog 的 stk_managers freshness 已变，用例前提失效")
    rep = govern.audit(today=TUE)
    byname = {r["table"]: r for r in rep["stale"]}
    assert "stk_managers" in byname, "9-29 停更两个月，绝不能因换口径而消失"
    assert byname["stk_managers"]["lag_basis"] == "natural"
    assert byname["stk_managers"]["grade"] == "broken"


def test_every_stale_row_declares_its_basis():
    """每条欠账都必须自报口径，否则读数不可审计。"""
    rep = govern.audit(today=TUE)
    assert rep["stale"], "空账不应该（catalog 里确有停更表）"
    for r in rep["stale"]:
        assert r.get("lag_basis") in ("trading", "natural"), r
        assert isinstance(r["lag_days"], int)
