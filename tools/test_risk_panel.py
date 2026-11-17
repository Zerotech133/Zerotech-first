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


# --------------------------------------------------------------------------- #
# BUY 路径护栏（2026-11-17 buy_path_probe 断点 F2/F3/F5/F6 驱动）
# --------------------------------------------------------------------------- #
def test_buy_blocks_stop_above_close():
    """F5：止损价高于现价 → 建仓即触发，必须拒绝放行。"""
    seats = {"conservative": _seat(5, 0.5, 5, stop=10.8),
             "neutral": _seat(10, 1.0, 8, stop=10.5),
             "aggressive": _seat(12.5, 1.5, 12, stop=10.6)}
    plan = rp.reconcile(seats, "BUY", close=10.0)
    assert plan["stop_loss"] == 10.8            # 仍如实回报最保守止损（透明）
    assert plan["actionable"] is False
    assert "高于/等于现价" in plan["note"] and "建仓即触发" in plan["note"]
    assert plan["close"] == 10.0


def test_buy_blocks_missing_stop():
    """F3：BUY 但三席都没给 stop_loss → 没有认错位，不放行。"""
    seats = {"conservative": _seat(5, 0.5, 5),
             "neutral": _seat(10, 1.0, 8),
             "aggressive": _seat(12.5, 1.5, 12)}
    plan = rp.reconcile(seats, "BUY", close=10.0)
    assert plan["stop_loss"] is None
    assert plan["actionable"] is False
    assert "无可执行止损位" in plan["note"]


def test_buy_without_close_notes_unverified():
    """未给现价时不做方向校验，但必须留下「未校验」痕迹（不猜价格）。"""
    seats = {"conservative": _seat(5, 0.5, 5, stop=9.2),
             "neutral": _seat(6, 1.0, 8, stop=9.0),
             "aggressive": _seat(8, 1.5, 12, stop=8.8)}
    plan = rp.reconcile(seats, "BUY")            # close 省略
    assert plan["close"] is None
    assert plan["actionable"] is True            # 三席齐、止损在、仓位>0 → 结构上可执行
    assert "未校验止损方向：无现价" in plan["note"]


def test_buy_normal_still_actionable():
    """正向回归：止损低于现价、无 veto、仓位在上限内 → 仍可执行。"""
    seats = {"conservative": _seat(5, 0.5, 5, stop=9.2),
             "neutral": _seat(10, 1.0, 8, stop=9.0),
             "aggressive": _seat(12.5, 1.5, 12, stop=8.8)}
    plan = rp.reconcile(seats, "BUY", close=10.0)
    assert plan["actionable"] is True
    assert plan["position_pct"] == 10.0 and plan["stop_loss"] == 9.2
    assert plan["note"] is None                  # 全绿时不留噪音


def test_veto_zeroes_position():
    """F2：被否决的计划不该还挂着仓位数字。"""
    seats = {"conservative": _seat(5, 0.5, 5, stop=9.2, veto=True),
             "neutral": _seat(10, 1.0, 8, stop=9.0),
             "aggressive": _seat(12.5, 1.5, 12, stop=8.8)}
    plan = rp.reconcile(seats, "BUY", close=10.0)
    assert plan["vetoed_by"] == ["conservative"]
    assert plan["position_pct"] == 0.0
    assert plan["actionable"] is False
    assert "仓位已置 0" in plan["note"]


def test_position_clamped_to_cap():
    """F6：中位仓位超三席上限中位数 → 夹到上限并留痕。"""
    assert rp.pos_cap_median() == 10.0           # 5 / 10 / 15 的中位数
    seats = {"conservative": _seat(30, 0.5, 5, stop=9.2),
             "neutral": _seat(30, 1.0, 8, stop=9.0),
             "aggressive": _seat(30, 1.5, 12, stop=8.8)}
    plan = rp.reconcile(seats, "BUY", close=10.0)
    assert plan["position_pct"] == 10.0
    assert plan["position_cap"] == 10.0
    assert "超三席上限中位数" in plan["note"] and "夹到 10.0%" in plan["note"]


def test_clamp_not_applied_under_cap():
    """仓位在上限内时不得改动（避免全表被夹）。"""
    seats = {"neutral": _seat(8.5, 1.0, 8, stop=9.0)}
    plan = rp.reconcile(seats, "BUY", close=10.0)
    assert plan["position_pct"] == 8.5
    assert "夹到" not in (plan["note"] or "")


class _FakeClient:
    """最小 LLM 替身：按 system prompt 里的席位名回固定 JSON（不联网）。"""

    def __init__(self, payloads):
        self.payloads = payloads

    def chat_full(self, msgs, model=None, temperature=None, max_tokens=None):
        import json as _json
        system = msgs[0]["content"]
        seat = next(s for s in rp.SEATS if ("风控席（%s）" % s) in system)
        return {"content": _json.dumps(self.payloads[seat], ensure_ascii=False)}


def test_panel_passes_close_from_volume_into_guards():
    """接线回归：panel 从 vol.daily.close 取现价，F5 护栏在真实调用链上生效。"""
    payloads = {
        "aggressive": {"position_pct": 12.5, "risk_per_trade_pct": 1.5, "stop_loss": 10.9,
                       "max_drawdown_pct": 12.0, "veto": False},
        "neutral": {"position_pct": 10.0, "risk_per_trade_pct": 1.0, "stop_loss": 10.7,
                    "max_drawdown_pct": 8.0, "veto": False},
        "conservative": {"position_pct": 5.0, "risk_per_trade_pct": 0.5, "stop_loss": 10.5,
                         "max_drawdown_pct": 5.0, "veto": False},
    }
    vol = {"daily": {"close": 10.0, "low20": 9.0, "vol_ratio_20": 1.8}}
    res = rp.panel(_FakeClient(payloads), {"code": "X", "name": "x"}, "BUY", {},
                   None, {}, {}, vol, "fake", 100)
    plan = res["plan"]
    assert plan["close"] == 10.0                 # 现价确实从 volume 传进来了
    assert plan["stop_loss"] == 10.9
    assert plan["actionable"] is False            # 三个止损都高于现价 → 全部拦下
    assert "建仓即触发" in plan["note"]


def test_panel_without_close_marks_unverified():
    """volume 没 close 时 panel 传 None，reconcile 标注未校验而不是假装校验过。"""
    payloads = {s: {"position_pct": 5.0, "risk_per_trade_pct": 0.5, "stop_loss": 9.0,
                    "max_drawdown_pct": 5.0, "veto": False} for s in rp.SEATS}
    res = rp.panel(_FakeClient(payloads), {"code": "X", "name": "x"}, "BUY", {},
                   None, {}, {}, {"daily": {"low20": 9.0}}, "fake", 100)
    plan = res["plan"]
    assert plan["close"] is None
    assert "未校验止损方向：无现价" in plan["note"]


# --------------------------------------------------------------------------- #
# F7：席位缺位（缺席 ≠ 默认同意）
# --------------------------------------------------------------------------- #
def test_one_seat_rejects_buy():
    """"<2 席可用 → 拒绝放行，且写明缺谁。"""
    seats = {"neutral": _seat(9.0, 1.0, 8, stop=9.0)}
    plan = rp.reconcile(seats, "BUY", close=10.0)
    assert plan["actionable"] is False
    assert plan["seats_usable"] == 1 and plan["seats_total"] == 3
    assert plan["seats_missing"] == ["aggressive", "conservative"]
    assert "不足两席，拒绝放行" in plan["note"]


def test_two_seats_missing_conservative_warns():
    """缺的正是 conservative（唯一会压低仓位的席）→ 放行但必须警告仓位可能偏激进。"""
    seats = {"neutral": _seat(10.0, 1.0, 8, stop=9.0),
             "aggressive": _seat(12.5, 1.5, 12, stop=8.8)}
    plan = rp.reconcile(seats, "BUY", close=10.0)
    assert plan["actionable"] is True
    assert plan["seats_usable"] == 2
    assert plan["seats_missing"] == ["conservative"]
    assert "仅 2/3 席参与" in plan["note"]
    assert "conservative 缺席，仓位可能偏激进" in plan["note"]


def test_two_seats_missing_other_warns_without_bias_hint():
    """缺的是 aggressive/neutral → 仍需声明参与席数，但不加「偏激进」提示。"""
    seats = {"neutral": _seat(10.0, 1.0, 8, stop=9.0),
             "conservative": _seat(5.0, 0.5, 5, stop=9.2)}
    plan = rp.reconcile(seats, "BUY", close=10.0)
    assert plan["actionable"] is True
    assert plan["seats_missing"] == ["aggressive"]
    assert "仅 2/3 席参与" in plan["note"]
    assert "偏激进" not in plan["note"]


def test_three_seats_note_has_no_participation_noise():
    """三席齐时不得出现参与度提示（避免每份计划都被噪音刷屏）。"""
    seats = {"neutral": _seat(10.0, 1.0, 8, stop=9.0),
             "conservative": _seat(5.0, 0.5, 5, stop=9.2),
             "aggressive": _seat(12.5, 1.5, 12, stop=8.8)}
    plan = rp.reconcile(seats, "BUY", close=10.0)
    assert plan["seats_usable"] == 3 and plan["seats_missing"] == []
    assert plan["note"] is None


def test_participation_fields_survive_non_buy_levels():
    """HOLD/SELL 也要给出参与度字段（日报/trader 层要能读，不靠 note 抠）。"""
    seats = {"neutral": _seat(10.0, 1.0, 8, stop=9.0),
             "aggressive": _seat(12.5, 1.5, 12, stop=8.8)}
    plan = rp.reconcile(seats, "HOLD", close=10.0)
    assert plan["seats_usable"] == 2 and plan["seats_missing"] == ["conservative"]
    assert plan["position_pct"] == 0.0
    assert "仅 2/3 席参与" in plan["note"]
