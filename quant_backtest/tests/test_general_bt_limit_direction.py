# -*- coding: utf-8 -*-
"""t90 涨跌停成交方向四格矩阵（数据全部显式 limit_up/limit_down，无缺列推导）。

只判一件事：开盘价正好等于涨/跌停价时，该方向能否成交。
  买 · 涨停开盘 → 不可成交（买方排队，买不到）
  买 · 跌停开盘 → 可成交（卖方排队，买得到）
  卖 · 跌停开盘 → 不可成交
  卖 · 涨停开盘 → 可成交
外加两组「不触发限价」对照：正常买、正常卖都必须成交。

修前：`_limit_blocked` 忽略 is_buy ⇒ 「买跌停」「卖涨停」被误拦（第 2、4 格红）。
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

from general_bt import get_result, run_general_job  # noqa: E402

D0, D1, D2, D3 = "20250102", "20250103", "20250106", "20250107"
SYM = "600000.SH"
CAL_SYM = "000001.SZ"      # 只为把 4 天都撑进日历


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GENERAL_BT_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("GENERAL_BT_SNAPSHOT_ROOT", str(tmp_path))
    return tmp_path


def _row(sym, d, px, lu, ld):
    return {"symbol": sym, "date": d, "open": px, "high": max(px, lu),
            "low": min(px, ld), "close": px, "volume": 100,
            "limit_up": lu, "limit_down": ld}


def _build(path, target_rows):
    """target_rows: [(date, open, limit_up, limit_down)]，共 4 天。"""
    rows = []
    for d in (D0, D1, D2, D3):
        rows.append(_row(CAL_SYM, d, 10.0, 11.0, 9.0))
    for d, px, lu, ld in target_rows:
        rows.append(_row(SYM, d, px, lu, ld))
    os.makedirs(path, exist_ok=True)
    fp = os.path.join(path, "bars.parquet")
    pd.DataFrame(rows).to_parquet(fp, index=False)
    h = hashlib.sha256(open(fp, "rb").read()).hexdigest()
    json.dump({"snapshot_id": "limit_dir", "bar_count": len(rows), "sha256": h,
               "created_at": "2026-12-13 19:00:00", "calendar_days": 4},
              open(os.path.join(path, "snapshot_manifest.json"), "w", encoding="utf-8"))
    return str(path)


def _run(snap, signals, limit_check=True):
    p = {"strategy_id": "limit_dir_probe", "snapshot_dir": snap,
         "params": {"d0": "20250101", "d1": "20251231", "top_n": 5,
                    "slot_pct": 0.2, "cost_per_side": 0.0,
                    "limit_check": limit_check},
         "signal_payload": {"schema": "general_signal/v1",
                            "strategy_id": "limit_dir_probe",
                            "strategy_version": "1", "asof": "20251231",
                            "signals": signals}}
    st, body = run_general_job(p)
    assert st == 200 and body["ok"], body
    return get_result(body["job"])[1]["result"]["trades"]


# ── 格 1：买 · 涨停开盘 → 拒 ─────────────────────────────────────────────
def test_buy_at_limit_up_is_rejected(tmp_path, env):
    snap = _build(str(tmp_path / "s1"), [
        (D0, 10.0, 11.0, 9.0),
        (D1, 11.0, 11.0, 9.9),      # 开盘 = 涨停（前收 10.0 × 1.1）
        (D2, 11.2, 12.3, 10.1), (D3, 11.3, 12.4, 10.2)])
    trades = _run(snap, [{"symbol": SYM, "signal_date": D0, "action": "buy"}])
    assert trades == [], "买在涨停开盘不可成交，实际 %s" % trades


# ── 格 2：买 · 跌停开盘 → 允（修前红）──────────────────────────────────
def test_buy_at_limit_down_is_allowed(tmp_path, env):
    snap = _build(str(tmp_path / "s2"), [
        (D0, 10.0, 11.0, 9.0),
        (D1, 9.0, 9.9, 9.0),        # 开盘 = 跌停（前收 10.0 × 0.9）
        (D2, 9.2, 10.1, 8.3), (D3, 9.3, 10.2, 8.4)])
    trades = _run(snap, [{"symbol": SYM, "signal_date": D0, "action": "buy"}])
    assert len(trades) == 1 and trades[0]["side"] == "buy", \
        "买在跌停开盘可成交（卖方排队），实际 %s" % trades
    assert trades[0]["exec_date"] == D1 and trades[0]["price"] == pytest.approx(9.0)


# ── 格 3：卖 · 跌停开盘 → 拒 ─────────────────────────────────────────────
def test_sell_at_limit_down_is_rejected(tmp_path, env):
    snap = _build(str(tmp_path / "s3"), [
        (D0, 10.0, 11.0, 9.0),
        (D1, 10.2, 11.2, 9.2),      # 正常价买入成交
        (D2, 9.18, 10.1, 9.18),     # 开盘 = 跌停（前收 10.2 × 0.9），卖不出
        (D3, 9.3, 10.2, 8.4)])
    trades = _run(snap, [
        {"symbol": SYM, "signal_date": D0, "action": "buy"},
        {"symbol": SYM, "signal_date": D1, "action": "sell"}])
    sides = [t["side"] for t in trades]
    assert sides == ["buy"], "卖在跌停开盘不可成交，实际 %s" % sides


# ── 格 4：卖 · 涨停开盘 → 允（修前红）──────────────────────────────────
def test_sell_at_limit_up_is_allowed(tmp_path, env):
    snap = _build(str(tmp_path / "s4"), [
        (D0, 10.0, 11.0, 9.0),
        (D1, 10.2, 11.2, 9.2),
        (D2, 11.2, 11.2, 10.1),     # 开盘 = 涨停（前收 10.2 × 1.1），卖得出
        (D3, 11.5, 12.6, 10.3)])
    trades = _run(snap, [
        {"symbol": SYM, "signal_date": D0, "action": "buy"},
        {"symbol": SYM, "signal_date": D1, "action": "sell"}])
    sides = [(t["side"], t["exec_date"], t["price"]) for t in trades]
    assert [s for s, _, _ in sides] == ["buy", "sell"], \
        "卖在涨停开盘可成交（买方排队），实际 %s" % sides
    assert sides[1][1] == D2 and sides[1][2] == pytest.approx(11.2)


# ── 对照：不触发限价的正常买 / 正常卖 ────────────────────────────────────
def test_normal_buy_and_sell_still_execute(tmp_path, env):
    snap = _build(str(tmp_path / "s5"), [
        (D0, 10.0, 11.0, 9.0), (D1, 10.1, 11.1, 9.1),
        (D2, 10.2, 11.2, 9.2), (D3, 10.3, 11.3, 9.3)])
    trades = _run(snap, [
        {"symbol": SYM, "signal_date": D0, "action": "buy"},
        {"symbol": SYM, "signal_date": D1, "action": "sell"}])
    assert [(t["side"], t["exec_date"]) for t in trades] == [("buy", D1), ("sell", D2)]


def test_limit_check_off_ignores_all_limits(tmp_path, env):
    """关掉 limit_check 时，四格一律成交（证明拦截确实来自该开关）。"""
    snap = _build(str(tmp_path / "s6"), [
        (D0, 10.0, 11.0, 9.0),
        (D1, 11.0, 11.0, 9.9),      # 涨停开盘
        (D2, 11.5, 12.6, 10.3), (D3, 11.5, 12.6, 10.3)])
    trades = _run(snap, [{"symbol": SYM, "signal_date": D0, "action": "buy"}],
                  limit_check=False)
    assert len(trades) == 1 and trades[0]["exec_date"] == D1
