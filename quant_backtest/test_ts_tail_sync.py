# -*- coding: utf-8 -*-
"""ts_tail_sync 纯逻辑测试（2026-11-05，全离线，不出网）。

铁律：日期/编号类断言不靠"看打印对不对"——字面量用 ord() 复核，
比较一律走字符串精确匹配。
"""

import datetime as dt

import pytest

import ts_tail_sync as tail

TODAY = dt.date(2026, 11, 5)
DAYS = ["20261029", "20261030", "20261102", "20261103", "20261104"]


def test_date_literals_are_clean():
    """码点复核：本机输出通道会把数字字形串味，源码字节必须干净。"""
    assert [ord(c) for c in "20261104"] == [50, 48, 50, 54, 49, 49, 48, 52]
    assert ord("0") == 48 and ord("9") == 57


def test_expected_last_day_conservative():
    """早盘跑批不把今天算缺口 → 昨日。"""
    assert tail.expected_last_day(TODAY, DAYS) == "20261104"


def test_expected_last_day_include_today():
    days = DAYS + ["20261105"]
    assert tail.expected_last_day(TODAY, days, include_today=True) == "20261105"


def test_missing_trading_days():
    assert tail.missing_days("20261029", "20261104", DAYS, calendar=False, max_days=30) == [
        "20261030", "20261102", "20261103", "20261104"]


def test_missing_days_watermark_at_last_returns_empty():
    assert tail.missing_days("20261104", "20261104", DAYS, calendar=False, max_days=30) == []


def test_missing_calendar_days_includes_weekend():
    """业绩快报按公告日：周末公告必须覆盖。10-31 是周六。"""
    out = tail.missing_days("20261030", "20261102", DAYS, calendar=True, max_days=30)
    assert out == ["20261031", "20261101", "20261102"]


def test_missing_days_capped_to_recent():
    """历史大洞不塞进日常批：只保留最近 N 天。"""
    out = tail.missing_days("20261014", "20261104", DAYS, calendar=False, max_days=2)
    assert out == ["20261103", "20261104"]


def test_missing_days_without_watermark():
    assert tail.missing_days(None, "20261104", DAYS, calendar=False, max_days=30) == []


def _manifest(**over):
    m = {t: {"done": True, "rows": 100} for t in tail.RECIPES}
    m.update(over)
    return m


def test_select_stale_picks_lagging():
    wm = {t: "20261104" for t in tail.RECIPES}
    wm["hk_daily"] = "20261029"
    picked, skipped = tail.select_stale(_manifest(), wm, DAYS, TODAY)
    assert picked == ["hk_daily"]
    assert any(x.startswith("irm_qa_sh ") and "已到位" in x for x in skipped)


def test_select_stale_skips_not_done():
    wm = {t: "20261001" for t in tail.RECIPES}
    picked, skipped = tail.select_stale(_manifest(hk_hold={"done": False}), wm, DAYS, TODAY)
    assert "hk_hold" not in picked
    assert any(x.startswith("hk_hold ") and "done=false" in x for x in skipped)


def test_select_stale_skips_no_watermark():
    wm = {t: "20261104" for t in tail.RECIPES}
    wm["forecast"] = None
    picked, skipped = tail.select_stale(_manifest(), wm, DAYS, TODAY)
    assert picked == []
    assert any(x.startswith("forecast ") and "无水位" in x for x in skipped)


def test_select_stale_only_and_deferred():
    """显式点名低频表时不硬拉，返回口径说明。"""
    wm = {t: "20261104" for t in tail.RECIPES}
    picked, skipped = tail.select_stale(
        _manifest(), wm, DAYS, TODAY, only=["hk_basic", "index_weight", "not_a_table"])
    assert picked == []
    assert any(x.startswith("hk_basic ") and "list_date" in x for x in skipped)
    assert any(x.startswith("index_weight ") and "月度" in x for x in skipped)
    assert any(x.startswith("not_a_table ") and "无配方" in x for x in skipped)


def test_only_restricts_scope():
    wm = {t: "20261001" for t in tail.RECIPES}
    picked, _ = tail.select_stale(_manifest(), wm, DAYS, TODAY, only=["top_inst"])
    assert picked == ["top_inst"]


def test_recipes_and_deferred_are_disjoint():
    """配方 ↔ 口径待修的边界（守语义，不写死数量）。

    2026-11-25：原断言为「8 张配方 + 2 张待修 = 10」（2026-11-05 当天快照），
    11-25 扩表（limit_list_d/stk_managers 入配方；us_basic/cb_basic/
    stk_holdernumber/cyq_chips/stk_mins 入待修）后本用例已经失败（assert 10 == 8），
    与任何后续改动无关。写死数量每扩一次表就红一次，改为守不变量。
    """
    assert tail.RECIPES, "配方表不能为空"
    assert set(tail.RECIPES).isdisjoint(tail.DEFERRED), "同一张表不能既进配方又列待修"
    for t in ("hk_basic", "index_weight"):
        assert t in tail.DEFERRED and t not in tail.RECIPES, "%s 属于口径问题，不该进日更批" % t
    # 2026-11-25 定案：stk_holdernumber 留在 DEFERRED（水位可读、远端可拉，但 part 追加会让
    # build_catalog 把 layout 判成 part、datamart 只读 part_* 丢历史；转正需先声明 layout）
    assert "stk_holdernumber" in tail.DEFERRED and "stk_holdernumber" not in tail.RECIPES


def test_local_watermark_rejects_unknown_scan():
    """2026-11-25：scan 改成白名单后，未知/拼错值必须当场 ValueError（带表名与非法值）。

    改前是裸 else 兜底成 by_code：配方拼错 scan 时扫描方式被悄悄换掉、水位仍像正常值，
    欠补不可见。本用例是「以后不会再静默」的机器证据。
    """
    for bad in ("by_cod", "BY_CODE", "part", "by_date ", "", None):
        with pytest.raises(ValueError) as ei:
            tail.local_watermark("irm_qa_sh", {"scan": bad, "dcol": "trade_date"})
        assert "irm_qa_sh" in str(ei.value), "报错必须带表名：%r" % (str(ei.value),)
        assert repr(bad) in str(ei.value), "报错必须带非法值：%r" % (str(ei.value),)


def test_recent_periods():
    assert tail.recent_periods(dt.date(2026, 11, 5), 2) == ["20260630", "20260930"]
    assert tail.recent_periods(dt.date(2027, 1, 8), 2) == ["20260930", "20261231"]


def test_periodic_under_sla_not_picked():
    """季频表滞后未超 SLA 不入选——上游确实没发，不是漏采。"""
    wm = {t: "20261104" for t in tail.RECIPES}
    wm["express"] = "20261021"  # 滞后 15 天
    picked, skipped = tail.select_stale(_manifest(), wm, DAYS, TODAY)
    assert "express" not in picked
    assert any(x.startswith("express ") and "SLA 45d" in x for x in skipped)


def test_periodic_over_sla_picked():
    wm = {t: "20261104" for t in tail.RECIPES}
    wm["express"] = "20260601"  # 滞后 157 天
    picked, _ = tail.select_stale(_manifest(), wm, DAYS, TODAY)
    assert "express" in picked


def test_plan_days_periodic_returns_periods():
    days = tail.plan_days("express", tail.RECIPES["express"], "20260601", "20261104",
                          DAYS, TODAY, max_backfill_days=30)
    assert days == ["20260630", "20260930"]


def test_plan_days_daily_returns_trading_days():
    days = tail.plan_days("top_inst", tail.RECIPES["top_inst"], "20261029", "20261104",
                          DAYS, TODAY, max_backfill_days=30)
    assert days == ["20261030", "20261102", "20261103", "20261104"]


def test_every_recipe_has_required_fields():
    for table, rec in tail.RECIPES.items():
        for k in ("api", "scan", "write", "pull", "dcol", "cap", "kind"):
            assert k in rec, "%s 缺 %s" % (table, k)
        assert rec["scan"] in {"by_date", "part_all", "by_code", "single"}
        assert rec["write"] in {"d_", "part", "single"}
        assert rec["pull"] in {"trade_date", "ann_date", "period"}
        assert rec["kind"] in {"daily", "periodic"}
        if rec["kind"] == "periodic":
            assert rec.get("sla_days"), "%s 季频表必须声明 sla_days" % table
        if rec["write"] == "part":
            assert rec.get("keys"), "%s part 追加必须声明去重键" % table
