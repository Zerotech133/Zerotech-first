# -*- coding: utf-8 -*-
"""t145：`ts_top_list` → `lhb_research_candidate/v1` 适配器的正控与负控。

真实行来源：warehouse 只读读表（`ts_top_list`），**不联网、不写文件**。
"""
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "quant_backtest"))

from event_impact.adapters import (AdapterSchemaError, NotTradableError,  # noqa: E402
                                   SCHEMA, refuse_event_v1, to_research_candidates)


@pytest.fixture(scope="module")
def real_rows():
    """只读取真实行（离线 warehouse；若不可用则跳过真实样本用例）。"""
    try:
        import warehouse_reader as W
        df = W.WarehouseReader().read("ts_top_list", limit=400)
    except Exception as exc:  # pragma: no cover - 环境缺失时不算通过
        pytest.skip("warehouse 不可读：%s" % exc)
    return df.to_dict("records")


# ── 判据 1：≥5 条真实行 → research-only 候选；原文字面保存；全部不可交易 ──
def test_real_rows_become_research_candidates(real_rows):
    cands, rejects = to_research_candidates(real_rows)
    assert len(cands) >= 5, "真实行不足 5 条：cands=%d rejects=%d" % (len(cands), len(rejects))

    by_row = {r["ts_code"] + "|" + r["trade_date"] + "|" + str(r["reason"]): r for r in real_rows}
    for c in cands[:20]:
        assert c["schema"] == SCHEMA
        assert c["granularity"] == "date_only"
        assert c["trade_eligible"] is False
        assert c["timezone_proven"] is False
        assert c["first_seen_at"] == "unknown"
        assert c["asof_available"] == "unknown"
        assert c["event_v1_compatible"] is False
        assert "published_at" in c["unknown_fields"]
        assert "first_seen_at" in c["unknown_fields"]
        # 原文字面保存（逐字符等于源行）
        src = by_row.get(c["symbol"] + "|" + c["provenance"]["raw_date"] + "|"
                         + c["provenance"]["rank_reason"])
        assert src is not None
        assert c["raw_fetch_time"] == str(src["_fetched_at"])
        assert c["raw_trade_date"] == str(src["trade_date"])
        # 绝不出现被补出来的时区标记
        assert "+08:00" not in c["raw_fetch_time"]
        assert "+08:00" not in (c["first_seen_at"] or "")
        assert c["first_seen_at"] != c["raw_fetch_time"] + "+08:00"


# ── 判据 2a：同日同码不同 reason 均保留 ────────────────────────────────
def test_same_symbol_same_day_different_reason_kept(real_rows):
    grouped = {}
    for r in real_rows:
        grouped.setdefault((r["ts_code"], r["trade_date"]), []).append(r)
    target = next(((k, v) for k, v in grouped.items()
                   if len({str(x["reason"]) for x in v}) > 1), None)
    if target is None:
        # 真实数据里若这一批没有，构造一对"同码同日不同 reason"（其余字段取自真实行）
        base = dict(real_rows[0])
        rows = [dict(base, reason="当日换手率达到20%的前5只证券"),
                dict(base, reason="当日价格振幅达到30%的前5只证券")]
    else:
        rows = target[1]

    cands, rejects = to_research_candidates(rows)
    keys = {(c["symbol"], c["provenance"]["raw_date"], c["provenance"]["rank_reason"])
            for c in cands}
    assert len(keys) == len({(c["symbol"], c["provenance"]["raw_date"]) for c in cands}) + (len(keys) - 1)
    assert len(cands) >= 2, "同码同日不同 reason 被去重吃掉了：cands=%d rejects=%s" % (len(cands), rejects)
    assert len({c["provenance"]["rank_reason"] for c in cands}) >= 2


# ── 判据 2b：缺 _fetched_at / 早于 raw_date / 坏日期 各有拒收原因（真实负控） ──
def test_negative_controls_have_distinct_reasons(real_rows):
    base = dict(real_rows[0])
    bad = [
        dict(base, _fetched_at=None),                       # 缺失
        dict(base, _fetched_at="1999-01-01 17:00:00"),       # 早于 trade_date
        dict(base, trade_date="2026-09-23"),                 # 非 YYYYMMDD
        dict(base, trade_date="20261332"),                   # 非法日期
        dict(base, ts_code=""),                              # 缺标的
    ]
    cands, rejects = to_research_candidates(bad)
    assert cands == []
    reasons = [r["reason"] for r in rejects]
    assert "missing_fetched_at" in reasons
    assert "fetched_at_before_trade_date" in reasons
    assert reasons.count("bad_trade_date") == 2
    assert "missing_symbol" in reasons


def test_duplicate_key_rejected_but_distinct_reason_kept(real_rows):
    base = dict(real_rows[0])
    same = [dict(base), dict(base)]                                  # 完全重复
    cands, rejects = to_research_candidates(same)
    assert len(cands) == 1 and rejects[0]["reason"] == "duplicate_key"

    diff = [dict(base, reason="理由A"), dict(base, reason="理由B")]
    cands2, rejects2 = to_research_candidates(diff)
    assert len(cands2) == 2 and rejects2 == []


# ── 判据 2c：缺列必须可辨（不能静默返回空） ────────────────────────────
def test_missing_column_is_explicit():
    with pytest.raises(AdapterSchemaError) as ei:
        to_research_candidates([{"ts_code": "600000.SH", "trade_date": "20260923"}])
    assert "missing columns" in str(ei.value)
    assert "_fetched_at" in str(ei.value)


# ── 判据 3：不可进 event/v1 / 交易桥 / 研究引擎 ────────────────────────
def test_refuses_event_v1_and_trading_bridge(real_rows):
    cands, _ = to_research_candidates(real_rows[:3])
    assert cands
    for c in cands:
        with pytest.raises(NotTradableError) as ei:
            refuse_event_v1(c)
        msg = str(ei.value)
        assert "不可进入 event/v1" in msg
        assert "timezone_proven=False" in msg
        assert c["candidate_id"] in msg


def test_no_strategy_or_tradability_claim(real_rows):
    cands, _ = to_research_candidates(real_rows[:5])
    for c in cands:
        assert c["trade_eligible"] is False
        # 结构里不得出现任何"收益/edge"字段，避免被误当成业绩
        assert not any(k in c for k in ("return", "excess", "ret", "edge", "pnl"))
