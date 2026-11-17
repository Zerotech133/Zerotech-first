# -*- coding: utf-8 -*-
"""tools/test_trader_plan.py — Trader 层单测（2026-11-17 WO-TRADER-PLAN）。

覆盖：
1. BUY + 完整行情 → 分批方案（批次占比之和 == 风控总仓位、每批都有触发/失效/依据）
2. 紧止损（止损距离 ≤1×ATR）→ 一次性执行，不分批
3. HOLD / SELL / UNKNOWN / 上游否决 / 仓位 0 → 空计划 + 理由（不是一张 0 仓位表格）
4. 三席分歧大（position_range 跨度 ≥ 阈值）→ 按最保守席仓位、且不给加仓
5. 字段缺失（无 close / 无 ATR / 无 high20 / 无 stop_loss / 完全空计划）→ 不崩，且该写「需人工设定」就写
6. 缺 stop_loss 但有 max_drawdown_pct → 认错线由回撤线推出（不自己编价）
7. 仓位与风险预算自洽性核对（超预算 / 偏保守）
8. 纯函数：不改入参、可重复调用结果一致
9. 静态约束：本模块不 import 行情/网络/上游风控模块

跑法：python -X utf8 -m pytest tools/test_trader_plan.py -q
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import trader_plan as tp  # noqa: E402

# 合成风控计划：三席一致（range [5,7]，ratio=0.33 < 0.5）
PLAN = {
    "available": True,
    "seats_ok": 3,
    "position_pct": 6.0,
    "position_range": [5.0, 7.0],
    "risk_per_trade_pct": 1.0,
    "stop_loss": 13.95,
    "max_drawdown_pct": 8.0,
    "vetoed_by": [],
    "actionable": True,
    "note": None,
}
QUOTE = {"close": 15.50, "atr_pct_14": 3.2, "low20": 14.20, "high20": 16.80, "vol_ratio_20": 0.8}


def _sum(xs):
    return round(sum(xs), 6)


# --------------------------------------------------------------------------- #
# 1) BUY + 完整行情 → 分批方案
# --------------------------------------------------------------------------- #
def test_buy_with_quote_gives_staged_plan():
    out = tp.build_plan("BUY", PLAN, QUOTE, code="TEST")

    # 认错线：stop_loss=13.95 与 max_drawdown 推出的 14.26，取更紧的 14.26
    pc = out["price_context"]
    assert pc["effective_stop"] == 14.26
    assert pc["stop_distance_pct"] == 8.0
    assert pc["stop_distance_atr"] == 2.5          # 8.0 / 3.2
    # 2.5×ATR > 2.0×ATR → 宽止损 → 3 批
    assert out["mode"] == "staged"
    assert out["executable"] is True
    assert len(out["tranches"]) == 3
    # 批次占比等分且合计 100%，组合占比合计 == 风控给的 6%
    assert [t["pct_of_plan"] for t in out["tranches"]] == [33.33, 33.33, 33.34]
    assert _sum(t["pct_of_plan"] for t in out["tranches"]) == 100.0
    assert _sum(t["pct_of_portfolio"] for t in out["tranches"]) == 6.0
    assert out["sizing_pct"] == 6.0
    assert out["sizing_source"] == "risk_plan.position_pct"
    # 每批都必须有触发/失效/依据，且依据指向具体输入字段
    for t in out["tranches"]:
        assert t["trigger"] and t["invalidate"] and t["basis"]
        assert any(b.startswith(("quote.", "risk_plan.", "POLICY.", "price_context."))
                   for b in t["basis"]), t
    # 第 2 批价位 = close − 0.5×ATR% = 15.50 × (1 − 1.6%) = 15.25
    assert out["tranches"][1]["price"] == 15.25
    assert out["tranches"][2]["price"] == 16.80                     # 突破价用 high20（数据依据）
    assert "vol_ratio_20 ≥ 1.5" in out["tranches"][2]["trigger"]
    # 加仓、止损跟踪、放弃条件都不得为空
    assert len(out["add_on"]) == 2                                  # 第 2/3 批的条件加仓
    assert all("不放大" in a["cap_note"] for a in out["add_on"])
    assert [s["rule"] for s in out["stop_management"]] == ["保本", "锁利", "回撤刹车"]
    assert {a["rule"] for a in out["abort_conditions"]} >= {"认错线被破", "结构位破位", "未触发批次过期"}
    # 提示：回撤线比 stop_loss 更紧；仓位偏保守（6% vs 风险预算隐含 12.5%）
    joined = " / ".join(out["caveats"])
    assert "更紧" in joined and "偏保守" in joined
    assert out["consistency"]["status"] == "conservative"
    assert out["consistency"]["implied_position_pct"] == 12.5


# --------------------------------------------------------------------------- #
# 2) 紧止损 → 一次性执行
# --------------------------------------------------------------------------- #
def test_tight_stop_executes_single_tranche():
    quote = dict(QUOTE, atr_pct_14=10.0)        # 止损距离 8% = 0.8×ATR ≤ 1×ATR
    out = tp.build_plan("STRONG_BUY", PLAN, quote)

    assert out["mode"] == "single"
    assert len(out["tranches"]) == 1
    assert out["tranches"][0]["pct_of_plan"] == 100.0
    assert out["tranches"][0]["pct_of_portfolio"] == 6.0
    assert out["tranches"][0]["kind"] == "base"
    assert "一次性" in out["reason"] or "紧止损" in out["reason"]
    assert len(out["add_on"]) == 1 and "无批次级加仓" in out["add_on"][0]["rule"]


# --------------------------------------------------------------------------- #
# 3) HOLD / SELL / UNKNOWN / 否决 / 仓位 0 → 空计划 + 理由
# --------------------------------------------------------------------------- #
def test_gate_branches_have_manual_inputs_and_seats_note():
    """闸门分支（mode=none）也必须是**自洽**的空计划（2026-11-17 captain 指出）。

    旧版 reason 写「见 manual_inputs」但 manual_inputs 是空的、也没有 seats_note——
    指向不存在的东西比不写更糟。这里逐闸门断言：manual_inputs 非空、seats_note 有值。
    """
    cases = {
        "HOLD": tp.build_plan("HOLD", dict(PLAN, position_pct=0.0), QUOTE),
        "SELL": tp.build_plan("SELL", dict(PLAN, position_pct=0.0), QUOTE),
        "STRONG_SELL": tp.build_plan("STRONG_SELL", dict(PLAN, position_pct=0.0), QUOTE),
        "UNKNOWN": tp.build_plan("", PLAN, QUOTE),
        "veto": tp.build_plan("BUY", dict(PLAN, vetoed_by=["aggressive"]), QUOTE),
        "not_actionable": tp.build_plan("BUY", dict(PLAN, actionable=False, note="风控未放行"), QUOTE),
        "zero_position": tp.build_plan("BUY", dict(PLAN, position_pct=0.0), QUOTE),
        "no_plan": tp.build_plan("BUY", None),
        "unavailable": tp.build_plan("BUY", {"available": False, "reason": "三席均未给出可用结论"}),
    }
    for name, out in cases.items():
        assert out["mode"] == "none", name
        assert out["manual_inputs"], "%s：闸门分支的 manual_inputs 不得为空" % name
        assert all(m.get("item") and m.get("why") for m in out["manual_inputs"]), name
        legend = out["basis_legend"]
        assert legend.get("seats_note"), "%s：闸门分支也要有 seats_note" % name
        assert legend.get("manual") == [m["item"] for m in out["manual_inputs"]], name
        assert legend.get("seats_ok") == PLAN.get("seats_ok") or name in ("no_plan", "unavailable"), name
        # 通用项：退出节奏不在本层
        assert any("减仓/平仓" in m["item"] for m in out["manual_inputs"]), name

    sell = cases["SELL"]
    assert "见 manual_inputs" in sell["reason"], "reason 指向 manual_inputs 时，那边必须真的有东西"
    assert any("退出节奏" in m["item"] for m in sell["manual_inputs"])
    assert sell["basis_legend"]["seats_note"] == "风控 3/3 席参与"

    # 2/3 席参与的闸门：样本量要如实写出来
    partial = tp.build_plan("SELL", dict(PLAN, position_pct=0.0, seats_ok=2,
                                         seats_missing=["conservative"]), QUOTE)
    assert "2/3 席" in partial["basis_legend"]["seats_note"]
    assert "conservative" in partial["basis_legend"]["seats_note"]

    # 无 seats_ok 时不能编一个数字
    unknown = tp.build_plan("SELL", {"available": True, "position_pct": 0.0, "actionable": False},
                            QUOTE)
    assert unknown["basis_legend"]["seats_ok"] is None
    assert "未知" in unknown["basis_legend"]["seats_note"]


def test_hold_gives_empty_plan_with_reason():
    out = tp.build_plan("HOLD", dict(PLAN, position_pct=0.0), QUOTE)
    assert out["mode"] == "none"
    assert out["tranches"] == [] and out["add_on"] == []
    assert out["actionable"] is False and out["executable"] is False
    assert "HOLD" in out["reason"]
    # 空计划也必须是完整契约结构，下游不用判 None
    for key in ("divergence", "price_context", "consistency", "abort_conditions",
                "manual_inputs", "basis_legend", "sizing_pct"):
        assert key in out


def test_sell_gives_empty_plan_with_reason():
    out = tp.build_plan("SELL", dict(PLAN, position_pct=0.0), QUOTE)
    assert out["mode"] == "none" and out["tranches"] == []
    assert "不新建仓" in out["reason"]


def test_unknown_level_and_veto_and_zero_position():
    assert tp.build_plan("", PLAN, QUOTE)["mode"] == "none"
    vetoed = tp.build_plan("BUY", dict(PLAN, vetoed_by=["aggressive"]), QUOTE)
    assert vetoed["mode"] == "none" and "否决" in vetoed["reason"]
    zero = tp.build_plan("BUY", dict(PLAN, position_pct=0.0), QUOTE)
    assert zero["mode"] == "none" and "position_pct" in zero["reason"]
    not_actionable = tp.build_plan("BUY", dict(PLAN, actionable=False, note="风控未放行"), QUOTE)
    assert not_actionable["mode"] == "none" and "actionable" in not_actionable["reason"]


# --------------------------------------------------------------------------- #
# 4) 三席分歧大 → 最保守席仓位 + 不给加仓
# --------------------------------------------------------------------------- #
def test_wide_divergence_uses_most_conservative_tranche():
    plan = dict(PLAN, position_pct=8.0, position_range=[2.0, 14.0])   # (14-2)/8 = 1.5 ≥ 0.5
    out = tp.build_plan("BUY", plan, QUOTE)

    assert out["divergence"]["is_wide"] is True
    assert out["divergence"]["ratio"] == 1.5
    assert out["sizing_pct"] == 2.0, "分歧过大必须按最保守席（position_range[0]）执行"
    assert out["sizing_input_pct"] == 8.0                          # 原中位数仓位仍带出可回对
    assert "position_range[0]" in out["sizing_source"]
    assert out["add_on"] == [], "三席不一致时不允许加仓"
    assert "分歧" in out["reason"]
    assert _sum(t["pct_of_portfolio"] for t in out["tranches"]) == 2.0


def test_narrow_divergence_keeps_median_position():
    plan = dict(PLAN, position_pct=8.0, position_range=[7.0, 9.0])    # (9-7)/8 = 0.25 < 0.5
    out = tp.build_plan("BUY", plan, QUOTE)
    assert out["divergence"]["is_wide"] is False
    assert out["sizing_pct"] == 8.0 and out["sizing_source"] == "risk_plan.position_pct"
    assert out["add_on"], "一致时应当给出条件加仓"


# --------------------------------------------------------------------------- #
# 5) 字段缺失不崩，该写「需人工设定」就写
# --------------------------------------------------------------------------- #
def test_missing_inputs_do_not_crash_and_are_declared():
    # 完全空计划 / None
    for empty in (None, {}, {"available": False, "reason": "三席均未给出可用结论"}):
        out = tp.build_plan("BUY", empty)
        assert out["mode"] == "none" and out["tranches"] == []
        assert out["reason"]

    # 有仓位有止损，但没有任何行情字段
    bare = {"available": True, "position_pct": 5.0, "stop_loss": 13.95,
            "risk_per_trade_pct": 1.0, "max_drawdown_pct": 8.0, "actionable": True}
    out = tp.build_plan("BUY", bare, {})
    items = [m["item"] for m in out["manual_inputs"]]
    assert any("close" in x for x in items), items
    assert any("ATR" in x for x in items), items
    assert out["mode"] == "staged" and len(out["tranches"]) == 2, "缺 ATR 时退回固定 2 批"
    assert all(t["price"] is None for t in out["tranches"]), "缺价就必须留空，不能编一个数"
    assert out["executable"] is True, "stop_loss 已知时仍具备执行条件（价位按市价）"

    # 有 close + ATR → 按止损距离/ATR 决定批次数；缺 high20 时只剩突破价需人工
    partial = tp.build_plan("BUY", bare, {"close": 15.5, "atr_pct_14": 10.0})
    assert len(partial["tranches"]) == 1 and partial["mode"] == "single", "0.8×ATR 属紧止损"
    wide = tp.build_plan("BUY", bare, {"close": 15.5, "atr_pct_14": 3.2})
    items_wide = [m["item"] for m in wide["manual_inputs"]]
    assert len(wide["tranches"]) == 3
    assert any("high20" in x for x in items_wide), items_wide
    assert any("量比" in x for x in items_wide), items_wide
    assert wide["tranches"][2]["price"] is not None, "缺 high20 时突破价按 close+1×ATR 推导"


def test_no_stop_line_blocks_execution():
    plan = {"available": True, "position_pct": 5.0, "risk_per_trade_pct": 1.0,
            "actionable": True}                        # 无 stop_loss、无 max_drawdown_pct
    out = tp.build_plan("BUY", plan, {"close": 15.5, "atr_pct_14": 3.2})

    assert out["mode"] == "blocked"
    assert out["executable"] is False, "没有认错线就不许当可执行计划"
    assert any("认错线" in m["item"] for m in out["manual_inputs"])
    assert {a["rule"] for a in out["abort_conditions"]} >= {"无认错线"}
    assert "不自行编造止损" in out["reason"]


def test_missing_stop_loss_uses_drawdown_line():
    plan = dict(PLAN)
    plan.pop("stop_loss")
    out = tp.build_plan("BUY", plan, {"close": 15.5, "atr_pct_14": 3.2})
    assert out["price_context"]["effective_stop"] == 14.26           # 15.5 × (1−8%)
    assert out["price_context"]["stop_loss"] is None
    assert any("stop_loss 缺失" in c for c in out["caveats"])


# --------------------------------------------------------------------------- #
# 6) 仓位与风险预算自洽性核对
# --------------------------------------------------------------------------- #
def test_consistency_breach_when_position_exceeds_risk_budget():
    out = tp.build_plan("BUY", dict(PLAN, position_pct=20.0, position_range=[18.0, 22.0]), QUOTE)
    cons = out["consistency"]
    assert cons["implied_position_pct"] == 12.5                     # 1.0% ÷ 8%
    assert cons["status"] == "breach"
    assert any("超风险预算" in c for c in out["caveats"])


def test_consistency_ok_when_position_matches_budget():
    out = tp.build_plan("BUY", dict(PLAN, position_pct=12.5, position_range=[12.0, 13.0]), QUOTE)
    assert out["consistency"]["status"] == "ok"


# --------------------------------------------------------------------------- #
# 6b) F6 上限（position_cap）与 F7 样本量（seats_ok）—— 2026-11-17 补丁
# --------------------------------------------------------------------------- #
def test_capped_by_position_cap_explains_cause_not_budget_error():
    # 风控已夹上限：position=cap=10，风险预算允许 12.5% → 旧判定会说「偏保守」，其实是被上限压住
    plan = dict(PLAN, position_pct=10.0, position_cap=10.0, position_range=[8.0, 12.0])
    out = tp.build_plan("BUY", plan, QUOTE)

    cons = out["consistency"]
    assert cons["status"] == "capped"
    assert cons["cap"] == 10.0 and cons["cap_hit"] is True
    assert "上限" in cons["why"] and "非预算算错" in cons["why"]
    assert cons["gap_pct"] is not None, "预算差额仍要给（只作参考，不作为判定依据）"
    joined = " / ".join(out["caveats"])
    assert "pos_cap" in joined and "截断" in joined
    assert "偏保守" not in joined, "被上限压住时不能说成「偏保守」"
    assert out["position_cap"] == 10.0


def test_over_cap_clamps_execution_and_names_seat_overflow():
    # 上游没夹（F6 之前的行为）：position=30 > cap=10 → 判 over_cap，且本层把执行仓位收到 10
    plan = dict(PLAN, position_pct=30.0, position_cap=10.0, position_range=[25.0, 35.0])
    out = tp.build_plan("BUY", plan, QUOTE)

    cons = out["consistency"]
    assert cons["status"] == "over_cap"
    assert cons["clamped"] is True
    assert "席位越界" in cons["why"] and "非预算算错" in cons["why"]
    assert out["sizing_input_pct"] == 30.0, "原始值要留痕，便于回归对账"
    assert out["sizing_effective_input_pct"] == 10.0
    assert out["sizing_clamped_from"] == 30.0
    assert out["sizing_pct"] <= 10.0 + 1e-9, "执行仓位必须收到上限以内"
    assert _sum(t["pct_of_portfolio"] for t in out["tranches"]) <= 10.0 + 1e-9
    assert any("只收紧不放大" in c for c in out["caveats"])


def test_partial_panel_is_conservative_and_recorded():
    # 只有 2/3 席（conservative 缺席）：position_range 只覆盖 2 席，分歧率会被低估
    plan = dict(PLAN, seats_ok=2, seats_missing=["conservative"],
                position_pct=8.0, position_range=[7.0, 9.0])
    out = tp.build_plan("BUY", plan, QUOTE)

    assert out["basis_legend"]["seats_ok"] == 2
    assert "2/3 席" in out["basis_legend"]["seats_note"]
    assert out["divergence"]["partial_panel"] is True
    assert out["divergence"]["is_wide"] is False, "缺位不等于分歧大，两者要分开表达"
    assert out["sizing_pct"] == 7.0, "席位缺位 → 按已知最保守席仓位"
    assert "position_range[0]" in out["sizing_source"]
    assert out["add_on"] == [], "样本不全时不列条件加仓"
    assert any("仅 2/3 席参与" in c for c in out["caveats"])
    assert "缺位" in out["reason"] or "2/3 席" in out["reason"]

    full = tp.build_plan("BUY", dict(plan, seats_ok=3, seats_missing=[],
                                     position_range=[7.0, 9.0]), QUOTE)
    assert full["basis_legend"]["seats_ok"] == 3
    assert "3/3 席" in full["basis_legend"]["seats_note"]
    assert full["divergence"]["partial_panel"] is False
    assert full["sizing_pct"] == 8.0, "三席齐全时按原仓位（未超分歧阈值）"
    assert full["add_on"], "三席齐全且一致时保留条件加仓"


def test_basis_legend_separates_derived_from_policy():
    out = tp.build_plan("BUY", PLAN, QUOTE)
    legend = out["basis_legend"]
    assert legend["derived"], "必须列出用到的输入字段"
    assert not [b for b in legend["derived"] if b.startswith("POLICY.")], \
        "政策常量不能混进 derived（两者可复核性不同）"
    assert set(legend["policy"]) == set(tp.POLICY), "本层所有政策常量都要显式暴露"
    assert legend["policy_used"] and all(k in tp.POLICY for k in legend["policy_used"])
    assert legend["manual"] and all(isinstance(x, str) for x in legend["manual"])


# --------------------------------------------------------------------------- #
# 7) 纯函数：不改入参、重复调用一致
# --------------------------------------------------------------------------- #
def test_pure_function_no_mutation_and_stable():
    plan, quote = copy.deepcopy(PLAN), copy.deepcopy(QUOTE)
    before = json.dumps([plan, quote], sort_keys=True, ensure_ascii=False)
    a = tp.build_plan("BUY", plan, quote, code="X")
    b = tp.build_plan("BUY", plan, quote, code="X")
    after = json.dumps([plan, quote], sort_keys=True, ensure_ascii=False)
    assert before == after, "不得修改调用方传入的 dict"
    a.pop("collected_at", None)
    assert json.dumps(a, sort_keys=True, ensure_ascii=False) == \
        json.dumps(b, sort_keys=True, ensure_ascii=False), "同一输入必须得到同一输出"


def test_plan_never_exceeds_risk_sizing():
    for sizing, rng in ((3.0, [2.0, 4.0]), (6.0, [5.0, 7.0]), (12.0, [2.0, 20.0])):
        plan = dict(PLAN, position_pct=sizing, position_range=rng)
        out = tp.build_plan("BUY", plan, QUOTE)
        total = _sum(t["pct_of_portfolio"] for t in out["tranches"])
        assert total <= sizing + 1e-9, (sizing, rng, total)
        assert out["sizing_pct"] <= sizing + 1e-9, "仓位只许收紧，不许放大"


# --------------------------------------------------------------------------- #
# 8) 静态约束：不联网、不读行情、不 import 上游风控模块
# --------------------------------------------------------------------------- #
def test_module_has_no_network_or_quote_imports():
    src = (TOOLS / "trader_plan.py").read_text(encoding="utf-8")
    head = "\n".join(ln for ln in src.splitlines()
                     if ln.startswith(("import ", "from ")))
    for bad in ("requests", "urllib", "httpx", "aiohttp", "socket",
                "volume_profile", "research_dispatch", "risk_panel", "subprocess"):
        assert bad not in head, "trader_plan 只允许标准库纯函数，禁止 %s" % bad
