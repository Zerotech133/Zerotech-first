# -*- coding: utf-8 -*-
"""风控三席测试（2026-11-17 WO-RISK-PANEL）。

覆盖：三席参数表、ATR 止损参考、折中逻辑（中位数/最保守止损/否决/非方向归零）。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))


def _load():
    spec = importlib.util.spec_from_file_location(
        "risk_panel_t", REPO / "tools" / "risk_panel.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rp = _load()


def _seat(pos, rpt, mdd, stop=None, veto=False):
    return {"ok": True, "mode": "normal",
            "result": {"position_pct": pos, "risk_per_trade_pct": rpt,
                       "max_drawdown_pct": mdd, "stop_loss": stop,
                       "veto": veto, "veto_reason": "x" if veto else None}}


def test_profiles_ordered():
    """保守 < 中性 < 激进（风险预算与仓位上限）。"""
    assert (rp.PROFILES["conservative"]["risk_per_trade_pct"]
            < rp.PROFILES["neutral"]["risk_per_trade_pct"]
            < rp.PROFILES["aggressive"]["risk_per_trade_pct"])
    assert (rp.PROFILES["conservative"]["pos_cap"]
            < rp.PROFILES["neutral"]["pos_cap"]
            < rp.PROFILES["aggressive"]["pos_cap"])


def test_reconcile_median_position():
    seats = {"conservative": _seat(3, 0.5, 5, stop=30),
             "neutral": _seat(6, 1.0, 8, stop=31),
             "aggressive": _seat(10, 1.5, 12, stop=29)}
    plan = rp.reconcile(seats, "BUY")
    assert plan["position_pct"] == 6.0            # 中位数
    assert plan["risk_per_trade_pct"] == 1.0
    assert plan["stop_loss"] == 31.0              # 取最高=最保守
    assert plan["position_range"] == [3.0, 10.0]
    assert plan["actionable"] is True


def test_reconcile_hold_forces_zero():
    seats = {"neutral": _seat(6, 1.0, 8, stop=31)}
    plan = rp.reconcile(seats, "HOLD")
    assert plan["position_pct"] == 0.0
    assert "HOLD" in plan["note"]


def test_reconcile_sell_keeps_stop_for_holders():
    seats = {"neutral": _seat(0, 1.0, 8, stop=31)}
    plan = rp.reconcile(seats, "SELL")
    assert plan["position_pct"] == 0.0
    assert plan["stop_loss"] == 31.0              # 给已持仓者参考
    assert "不新建仓" in plan["note"]


def test_reconcile_veto_blocks_actionable():
    seats = {"conservative": _seat(0, 0.5, 5, veto=True),
             "neutral": _seat(6, 1.0, 8),
             "aggressive": _seat(10, 1.5, 12)}
    plan = rp.reconcile(seats, "BUY")
    assert plan["vetoed_by"] == ["conservative"]
    assert plan["actionable"] is False
    assert "一票否决" in plan["note"]


def test_reconcile_all_failed():
    plan = rp.reconcile({"neutral": {"ok": False, "mode": "degraded", "result": None}}, "BUY")
    assert plan["available"] is False


def test_stop_reference_uses_structure_when_valid():
    vol = {"daily": {"low20": 90.0, "pct_chg": -2.0, "vol_ratio_20": 1.0}}
    ref = rp.stop_reference("X", 100.0, vol)
    assert ref["structure_stop"] == 90.0
    assert ref["structure_stop_pct"] == 10.0


def test_stop_reference_flags_broken_structure():
    """20 日低点高于现价＝已破位，不能当止损位。"""
    vol = {"daily": {"low20": 122.71, "pct_chg": -11.5, "vol_ratio_20": 1.13}}
    ref = rp.stop_reference("X", 109.02, vol)
    assert "structure_stop" not in ref
    assert "已高于现价" in ref["low20_note"]
