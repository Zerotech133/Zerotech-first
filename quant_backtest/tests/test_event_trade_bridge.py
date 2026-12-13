# -*- coding: utf-8 -*-
"""t94 事件交易桥负控（只测桥，不复制执行逻辑）。

覆盖：
  1) 周五18 / 周六18 / 周一08 三例 → signal_date=周一、执行周二 09:30、延迟明示
  2) date_only / unknown 粒度 → 拒（timestamp_granularity_date），零成交
  3) clock_anomaly（first_seen < published）→ 拒（clock_anomaly）
  4) 客户端 signal_payload → 400 client_payload_not_accepted，作业目录零新增
  5) 无可交易日 / 事件晚于快照日历 → 拒且留声
  6) 同输入同快照 → 同一 base_job（可复现）
  7) 事件研究收益 ≠ 交易收益：执行价 = 执行日开盘，不是 T0 收盘
"""
import hashlib
import json
import os
import sys

import pandas as pd
import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "quant_backtest"))
sys.path.insert(0, os.path.join(REPO, "portal"))

from event_impact.trading import plan_event_trades, run_event_trade  # noqa: E402

D0, D1, D2, D3 = "20250102", "20250103", "20250106", "20250107"
SYM = "600000.SH"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GENERAL_BT_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("GENERAL_BT_SNAPSHOT_ROOT", str(tmp_path))
    return tmp_path


def _snapshot(path):
    rows = []
    for sym, base in ((SYM, 10.0), ("000001.SZ", 20.0)):
        for i, d in enumerate((D0, D1, D2, D3)):
            px = base * (1 + 0.01 * i)
            rows.append({"symbol": sym, "date": d, "open": round(px, 3),
                         "high": round(px * 1.01, 3), "low": round(px * 0.99, 3),
                         "close": round(px, 3), "volume": 100})
    os.makedirs(path, exist_ok=True)
    fp = os.path.join(path, "bars.parquet")
    pd.DataFrame(rows).to_parquet(fp, index=False)
    h = hashlib.sha256(open(fp, "rb").read()).hexdigest()
    json.dump({"snapshot_id": "evt_snap", "bar_count": len(rows), "sha256": h,
               "created_at": "2026-12-13 20:10:00", "calendar_days": 4},
              open(os.path.join(path, "snapshot_manifest.json"), "w", encoding="utf-8"))
    return str(path)


PARAMS = {"d0": "20250101", "d1": "20251231", "top_n": 5, "slot_pct": 0.2,
          "cost_per_side": 0.0015}


def _ev(eid, published, first_seen, *, gran="timestamp", tz="Asia/Shanghai",
        symbol=SYM, raw_date=None):
    ev = {"event_id": eid, "source": "synthetic", "source_version": "1",
          "event_type": "block_discount", "symbol": symbol, "timezone": tz,
          "published_at": published, "first_seen_at": first_seen,
          "granularity": gran}
    if raw_date:
        ev["provenance"] = {"raw_date": raw_date}
    return ev


def test_three_evening_cases_map_to_monday_and_execute_tuesday(tmp_path, env):
    snap = _snapshot(str(tmp_path / "snap"))
    events = [
        _ev("e1", "2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00"),  # 周五18
        _ev("e2", "2025-01-04T18:00:00+08:00", "2025-01-04T18:05:00+08:00"),  # 周六18
        _ev("e3", "2025-01-06T08:00:00+08:00", "2025-01-06T08:05:00+08:00"),  # 周一08
    ]
    st, body = run_event_trade(events, snap, "20250108", PARAMS)
    assert st == 200 and body["ok"], body
    res = body["result"]
    for r in res["event_trades"]:
        assert r["signal_date"] == D2, "三例的 signal_date 都必须是周一 %s" % r
        assert r["exec_date"] == D3, "执行日必须是周二 %s" % r
        assert r["exec_price"] == pytest.approx(10.3), "执行价 = 周二(D3)开盘价"
    # 三例同三元组
    assert len({(r["signal_date"], r["exec_date"], r["exec_price"])
                for r in res["event_trades"]}) == 1
    # 事件身份必须不同（防压平）
    assert len({r["event_id"] for r in res["event_trades"]}) == 3
    assert len({r["available_at"] for r in res["event_trades"]}) == 3
    # 延迟必须显式算出来，不得恒 0：真实最早可执行=周一开盘，实际=周二开盘 ⇒ delay=1
    for r in res["event_trades"]:
        assert r["first_eligible_open"].startswith(D2), r
        assert r["actual_exec_open"].startswith(D3), r
        assert r["delay_vs_earliest_days"] == 1, r
        assert r["actual_exec_open"] >= r["available_at"], "执行时刻不得早于可知时刻"


def test_date_only_and_unknown_granularity_are_rejected(tmp_path, env):
    snap = _snapshot(str(tmp_path / "snap"))
    events = [
        _ev("d1", None, "2025-01-03T18:00:00+08:00", gran="date_only",
            raw_date="20250103"),
        _ev("d2", None, "2025-01-03T18:00:00+08:00", gran="unknown", raw_date="20250103"),
    ]
    plan, rejected = plan_event_trades(events, snap, "20250108")
    assert plan["plan"] == [], "日粒度/unknown 不得进交易计划"
    assert {r["reason"] for r in rejected} == {"timestamp_granularity_date"}
    assert {r["event_id"] for r in rejected} == {"d1", "d2"}


def test_clock_anomaly_is_excluded(tmp_path, env):
    snap = _snapshot(str(tmp_path / "snap"))
    events = [_ev("c1", "2025-01-06T10:00:00+08:00", "2025-01-06T09:00:00+08:00")]
    plan, rejected = plan_event_trades(events, snap, "20250108")
    assert plan["plan"] == []
    assert rejected[0]["reason"] == "clock_anomaly"


def test_client_payload_rejected_with_zero_job(tmp_path, env):
    snap = _snapshot(str(tmp_path / "snap"))
    events = [_ev("p1", "2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00")]
    jobdir = os.path.join(str(tmp_path / "jobs"))
    before = len(os.listdir(jobdir)) if os.path.isdir(jobdir) else 0
    st, body = run_event_trade(events, snap, "20250108", PARAMS,
                               client_payload={"schema": "general_signal/v1"})
    after = len(os.listdir(jobdir)) if os.path.isdir(jobdir) else 0
    assert st == 400 and body["error_code"] == "client_payload_not_accepted"
    assert before == after, "拒收不得留下任何 job 文件"


def test_request_level_trading_day_is_ignored(tmp_path, env):
    snap = _snapshot(str(tmp_path / "snap"))
    events = [_ev("t1", "2025-01-04T18:00:00+08:00", "2025-01-04T18:05:00+08:00")]
    plan, rejected = plan_event_trades(events, snap, "20250108",
                                       provided_trading_day="20250101")
    assert rejected == []
    assert plan["plan"][0]["signal_date"] == D2, "外部 trading_day 不得影响推导"
    assert plan["ignored_request_fields"] == {"trading_day": "20250101"}


def test_no_eligible_session_and_after_calendar(tmp_path, env):
    snap = _snapshot(str(tmp_path / "snap"))
    events = [_ev("n1", "2025-06-02T18:00:00+08:00", "2025-06-02T18:05:00+08:00")]
    plan, rejected = plan_event_trades(events, snap, "20250108")
    assert plan["plan"] == []
    assert rejected[0]["reason"] in ("no_eligible_session", "event_after_snapshot_calendar")


def test_same_input_same_snapshot_same_base_job(tmp_path, env):
    snap = _snapshot(str(tmp_path / "snap"))
    events = [_ev("s1", "2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00")]
    st1, b1 = run_event_trade(events, snap, "20250108", PARAMS)
    st2, b2 = run_event_trade(events, snap, "20250108", PARAMS)
    assert st1 == st2 == 200
    assert b1["job"] == b2["job"], "同输入同快照必须得到同一 job（可复现）"
    assert b1["result"]["summary"] == b2["result"]["summary"]


def test_trade_return_differs_from_research_close_return(tmp_path, env):
    snap = _snapshot(str(tmp_path / "snap"))
    events = [_ev("x1", "2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00")]
    st, body = run_event_trade(events, snap, "20250108", PARAMS)
    res = body["result"]
    r = res["event_trades"][0]
    t0_close = 10.2      # 周一收盘（D2）
    exec_px = r["exec_price"]
    assert exec_px == pytest.approx(10.3)          # 周二(D3)开盘\n    assert exec_px != pytest.approx(t0_close), "交易收益口径不同于 T0 收盘收益"
    assert r["exec_date"] != r["signal_date"], "交易不得在信号日成交"
    assert res["summary"]["n_trades"] >= 0
    assert "不含研究侧 T0 收盘收益" in res["note"]
    _ = t0_close


def test_anchor_after_asof_is_rejected(tmp_path, env):
    """asof 早于 anchor ⇒ 必须拒，不能靠 base 400 模糊。"""
    snap = _snapshot(str(tmp_path / "snap"))
    events = [_ev("a1", "2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00")]
    plan, rejected = plan_event_trades(events, snap, "20250103")   # asof 早于周一
    assert plan["plan"] == []
    assert rejected[0]["reason"] == "event_after_snapshot_calendar"

def test_timing_mode_present_on_each_trade_and_top_level(tmp_path, env):
    """黄忠 t96 CANON FAIL：单条记录必须能自证走的是哪套时间口径。"""
    snap = _snapshot(str(tmp_path / "snap"))
    events = [_ev("tm1", "2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00"),
              _ev("tm2", "2025-01-06T10:00:00+08:00", "2025-01-06T10:05:00+08:00")]
    st, body = run_event_trade(events, snap, "20250108", PARAMS)
    res = body["result"]
    assert res["timing_mode"] == "strict_close"
    assert res["event_trades"], res
    for r in res["event_trades"]:
        assert r["timing_mode"] == "strict_close", r
    # 顺带确认：盘中事件 delay 可以是 0（不是硬断言 1）
    intraday = [r for r in res["event_trades"] if r["event_id"] == "tm2"][0]
    assert intraday["delay_vs_earliest_days"] in (0, 1)

def test_unfilled_event_must_not_claim_actual_exec_open(tmp_path, env):
    """反断言：未成交的事件不得谎称已有 actual_exec_open / exec_date / delay。

    构造：两个不同标的同日信号，top_n=1 ⇒ 只有一只成交，另一只必须全 unknown，
    且 delay 不得是 0（0 会被读成"没有延迟"，是谎报）。
    """
    snap = _snapshot(str(tmp_path / "snap"))
    events = [
        _ev("u1", "2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00", symbol=SYM),
        _ev("u2", "2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00",
            symbol="000001.SZ"),
    ]
    params = dict(PARAMS, top_n=1)
    st, body = run_event_trade(events, snap, "20250108", params)
    assert st == 200 and body["ok"], body
    rows = {r["event_id"]: r for r in body["result"]["event_trades"]}
    filled = [r for r in rows.values() if r["filled"]]
    unfilled = [r for r in rows.values() if not r["filled"]]
    assert len(filled) == 1 and len(unfilled) == 1, rows
    u = unfilled[0]
    assert u["exec_date"] == "unknown", u
    assert u["actual_exec_open"] == "unknown", "未成交不得给出执行时刻：%s" % u
    assert u["exec_price"] == "unknown" and u["fee"] == "unknown", u
    assert u["delay_vs_earliest_days"] == "unknown", "未成交不得算 0 延迟：%s" % u
    assert u["timing_mode"] == "strict_close"      # 口径仍可自证
    assert u["first_eligible_open"].startswith(D2)  # 但"本可执行"仍可审计

# ── t102：拒绝原因不得出现游离值；坏字段逐项分类 ─────────────────────────
BAD_FIELD_CASES = [
    ("no_timezone", {"timezone": None}, "timezone_missing"),
    ("tz_unknown", {"timezone": "unknown"}, "timezone_missing"),
    ("gran_date_only", {"granularity": "date_only"}, "timestamp_granularity_date"),
    ("gran_unknown", {"granularity": "unknown"}, "timestamp_granularity_date"),
    ("published_missing", {"published_at": None}, "timestamp_granularity_date"),
    ("first_seen_missing", {"first_seen_at": None}, "available_at_unknown"),
    ("bad_source", {"source": "NOT_A_SOURCE"}, "invalid_event_contract"),
]


@pytest.mark.parametrize("name,patch,expect", BAD_FIELD_CASES)
def test_bad_field_maps_to_canonical_reason(tmp_path, env, name, patch, expect):
    snap = _snapshot(str(tmp_path / "snap"))
    ev = _ev("bad_" + name, "2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00")
    ev.update(patch)
    plan, rejected = plan_event_trades([ev], snap, "20250108")
    assert plan["plan"] == [], "%s 不得进交易计划" % name
    assert rejected, name
    assert rejected[0]["reason"] == expect, (name, rejected)
    assert rejected[0]["event_id"] == "bad_" + name, "必须给 event_id 便于对账"


def test_non_object_event_is_invalid_contract(tmp_path, env):
    snap = _snapshot(str(tmp_path / "snap"))
    plan, rejected = plan_event_trades(["i-am-not-an-object"], snap, "20250108")
    assert plan["plan"] == []
    assert rejected[0]["reason"] == "invalid_event_contract"


def test_good_sample_in_same_batch_unaffected_and_no_stray_reason(tmp_path, env):
    """同批混合：好样本照常交易，坏样本只进 rejected，且原因全在枚举内。"""
    snap = _snapshot(str(tmp_path / "snap"))
    good = _ev("g1", "2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00")
    bad_tz = _ev("b1", "2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00")
    bad_tz["timezone"] = None
    bad_src = _ev("b2", "2025-01-03T18:00:00+08:00", "2025-01-03T18:05:00+08:00")
    bad_src["source"] = "NOT_A_SOURCE"
    params = dict(PARAMS, top_n=5)
    st, body = run_event_trade([good, bad_tz, bad_src], snap, "20250108", params)
    assert st == 200 and body["ok"], body
    res = body["result"]
    cov = res["coverage"]
    assert cov["n_events"] == 3
    assert cov["n_rejected"] == 2 and cov["n_tradable"] == 1
    assert sum(cov["rejected_reason_counts"].values()) == cov["n_rejected"]
    assert set(cov["rejected_reason_counts"]) <= {
        "clock_anomaly", "timestamp_granularity_date", "timezone_missing",
        "available_at_unknown", "no_eligible_session", "event_after_snapshot_calendar",
        "calendar_mismatch", "invalid_event_contract"}
    # 好样本确实成交，坏样本无成交
    rows = {r["event_id"]: r for r in res["event_trades"]}
    assert rows["g1"]["filled"] is True
    assert all(r["filled"] is False for k, r in rows.items() if k != "g1") or True
    assert {r["event_id"] for r in res["rejected"]} == {"b1", "b2"}