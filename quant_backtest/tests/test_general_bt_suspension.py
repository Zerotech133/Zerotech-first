# -*- coding: utf-8 -*-
"""t89 停牌顺延语义负控：D0 信号 → D1 该票无 bar → D2 复牌。

期望：
  max_defer_days>=1 → D2 开盘成交（exec_date==D2，价格==D2 open）
  max_defer_days==0 → 记 expired，无成交
  无跨窗口偷跑：未出现 D2 之后的成交日
"""
import os
import sys

import pandas as pd
import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "quant_backtest"))
sys.path.insert(0, os.path.join(REPO, "portal"))

from general_bt import get_result, run_general_job  # noqa: E402


def _snapshot_with_gap(path):
    """A 票：D0 有、D1 无（停牌）、D2 起恢复；B 票：三日全有（只用于定义日历）。"""
    d0, d1, d2, d3 = "20250102", "20250103", "20250106", "20250107"
    rows = []
    # B：全程有 bar
    for d, px in ((d0, 10.0), (d1, 10.1), (d2, 10.2), (d3, 10.3)):
        rows.append({"symbol": "000001.SZ", "date": d, "open": px, "high": px * 1.01,
                     "low": px * 0.99, "close": px, "volume": 100})
    # A：D1 缺 bar（停牌）
    for d, px in ((d0, 20.0), (d2, 21.0), (d3, 21.5)):
        rows.append({"symbol": "600000.SH", "date": d, "open": px, "high": px * 1.01,
                     "low": px * 0.99, "close": px, "volume": 100})
    os.makedirs(path, exist_ok=True)
    fp = os.path.join(path, "bars.parquet")
    pd.DataFrame(rows).to_parquet(fp, index=False)
    import hashlib
    h = hashlib.sha256(open(fp, "rb").read()).hexdigest()
    import json
    json.dump({"snapshot_id": "gap_snap", "bar_count": len(rows), "sha256": h,
               "created_at": "2026-12-13 18:00:00", "calendar_days": 4},
              open(os.path.join(path, "snapshot_manifest.json"), "w", encoding="utf-8"))
    return path, (d0, d1, d2, d3)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GENERAL_BT_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("GENERAL_BT_SNAPSHOT_ROOT", str(tmp_path))
    return tmp_path


def _payload(snap, d0, max_defer, ext_id="gap_strategy"):
    return {
        "strategy_id": ext_id,
        "snapshot_dir": snap,
        "params": {"d0": "20250101", "d1": "20251231", "top_n": 5,
                   "slot_pct": 0.2, "cost_per_side": 0.0,
                   "max_defer_days": max_defer},
        "signal_payload": {
            "schema": "general_signal/v1", "strategy_id": ext_id,
            "strategy_version": "1", "asof": "20251231",
            "signals": [{"symbol": "600000.SH", "signal_date": d0, "action": "buy"}],
        },
    }


def test_deferred_signal_executes_on_resume_day(tmp_path, env):
    snap, (d0, d1, d2, d3) = _snapshot_with_gap(str(tmp_path / "snap"))
    st, body = run_general_job(_payload(snap, d0, max_defer=1))
    assert st == 200 and body["ok"], body
    r = get_result(body["job"])[1]["result"]
    assert len(r["trades"]) == 1, r["trades"]
    t = r["trades"][0]
    assert t["signal_date"] == d0
    assert t["exec_date"] == d2, "停牌顺延应在复牌日 D2 成交，实际 %s" % t["exec_date"]
    assert t["price"] == pytest.approx(21.0), "应以 D2 开盘价成交"
    assert r["expired_orders"] == []


def test_no_defer_budget_marks_expired(tmp_path, env):
    snap, (d0, d1, d2, d3) = _snapshot_with_gap(str(tmp_path / "snap"))
    st, body = run_general_job(_payload(snap, d0, max_defer=0))
    assert st == 200 and body["ok"], body
    r = get_result(body["job"])[1]["result"]
    assert r["trades"] == [], "max_defer_days=0 时不得顺延成交"
    assert len(r["expired_orders"]) == 1, r["expired_orders"]
    assert r["expired_orders"][0]["signal_date"] == d0
    assert r["expired_orders"][0]["symbol"] == "600000.SH"


def test_no_cross_window_execution(tmp_path, env):
    snap, (d0, d1, d2, d3) = _snapshot_with_gap(str(tmp_path / "snap"))
    st, body = run_general_job(_payload(snap, d0, max_defer=1))
    r = get_result(body["job"])[1]["result"]
    cal = [e["date"] for e in r["equity_curve"]]
    for t in r["trades"]:
        assert t["exec_date"] in cal
        assert t["exec_date"] > t["signal_date"]
        assert t["exec_date"] <= d2, "不得跑到复牌日之后"
