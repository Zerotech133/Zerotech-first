# -*- coding: utf-8 -*-
"""tools/trader_plan.py — Trader 层：把风控计划变成**可执行的分批方案**（2026-11-17 WO-TRADER-PLAN）。

## 这一层解决什么

    四席 + 决胜席  → 方向（要不要做）
    风控三席       → 仓位与认错线（用多大仓位做、亏到哪认错）  ← tools/risk_panel.py
    Trader（本层） → 执行节奏（一次买还是分批、什么条件加、止损怎么上移）

本层**只消费 risk_panel.reconcile() 的输出 + 当日行情特征**，不重新判断方向、不改仓位总额。
它回答的是「用这个仓位，按什么节奏落地」，而不是「该不该买」。

    python -X utf8 tools/trader_plan.py --level BUY --position 6 --stop 13.95 \
        --risk 1.0 --max-dd 8 --close 15.50 --atr 3.2 --low20 14.20 --high20 16.80 --vol-ratio 0.8

## 输出契约 `trader_plan/v1`（下游按此读，勿改字段名）

| 字段 | 类型 | 含义 |
|---|---|---|
| `schema` | str | 固定 `"trader_plan/v1"` |
| `code` / `level` | str | 标的与上游档位（原样带出，用于回对） |
| `actionable` | bool | 是否**可执行**（方向为 BUY/STRONG_BUY 且上游无否决、仓位>0、有认错线） |
| `executable` | bool | 是否**已具备执行所需的关键价位**（缺 stop_loss 时为 false：不许无认错线建仓） |
| `mode` | str | `"none"`（空计划）/ `"single"`（一次性）/ `"staged"`（分批）/ `"blocked"`（有仓位但缺认错线，只能给结构） |
| `sizing_pct` | float | 本计划总仓位（占组合 %），**不放大风控给的上限** |
| `sizing_input_pct` | float | 风控原始 `position_pct`（审计用，未被本层改写） |
| `sizing_effective_input_pct` | float | 实际用于执行的输入仓位（上游超上限时已夹到 `position_cap`） |
| `sizing_clamped_from` | float 或 None | 若发生过收紧，记原值；未收紧为 `None` |
| `position_cap` | float 或 None | 风控上限（`risk_panel` F6 之后提供）；缺失为 `None` |
| `sizing_source` | str | 仓位取自哪个输入字段（分歧大/席位缺位时是 `position_range[0]`，最保守席） |
| `divergence` | dict | 三席仓位跨度的量化：`spread` / `median` / `ratio` / `threshold` / `is_wide` / `partial_panel` / `seats_ok` |
| `price_context` | dict | 本层实际用到的价位与波动：`close` / `atr_pct_14` / `stop_loss` / `dd_stop` / `effective_stop` / `stop_distance_pct` / `stop_distance_atr` / `low20` / `high20` / `vol_ratio_20` |
| `consistency` | dict | 仓位自洽性：`implied_position_pct` / `status`（`ok`/`conservative`/`breach`/`capped`/`over_cap`/`unknown`）/ `why` / `cap` / `cap_hit` / `clamped` |
| `tranches` | list | 分批：每批 `{seq, pct_of_plan, pct_of_portfolio, trigger, invalidate, price, basis, kind}` |
| `add_on` | list | 加仓/补执行条件 `{rule, trigger, invalidate, basis}`；分歧过大时为空 |
| `stop_management` | list | 止损跟踪规则 `{rule, trigger, action, basis}` |
| `abort_conditions` | list | 整体放弃条件 `{rule, condition, action, basis}` |
| `manual_inputs` | list | **必须人工设定**的项 `{item, why}` |
| `caveats` | list | 输入本身的问题（自相矛盾/偏保守/缺字段），只提示不阻断 |
| `reason` | str | 空计划或特殊处置的一句话理由 |
| `basis_legend` | dict | 依据分组：`derived`（由输入算出）/ `policy`（本层固定口径）/ `policy_used` / `manual`（需人工）/ `seats_ok`（样本量）/ `seats_note` |

## 三条设计判断（本次交付要交代的）

### 1) 数字从哪来：三分法，绝不凭空发明

本层的每个数字只允许有四种来源，且在 `basis` 里逐条标注：

- **derived（由输入算出）**：`close`、`stop_loss`、`max_drawdown_pct`、`atr_pct_14`、`low20`、`high20`、`vol_ratio_20`、
  `position_pct`、`risk_per_trade_pct`。例：止损距离 = (close − effective_stop)/close；
  回踩价 = close − 0.5×ATR；批次占比 = 100/n 等分；每批组合占比 = 总仓位×批次占比。
- **policy（本层固定口径，见 `POLICY`，可整体替换但不隐式变化）**：等分权重、ATR 倍数、放量阈值 1.5、
  分歧阈值 0.5、1R/2R 止损上移、未成交批次 3 个交易日后作废。这些是**约定**不是数据，
  所以在 `basis_legend.policy` 里连同取值一起列出来，下游可复核、可改。
- **manual（需人工设定）**：输入里没有的东西一律不编——`stop_loss` 缺失 → 不给认错线（`executable=false`，不建仓）；
  ATR 缺失 → 批次数退回 2 并标注；`high20` 缺失 → 突破价改由 ATR 推导但标注建议人工核结构位；
  **超出风控总仓位的加仓一律不给**（本层无权放大风险预算）。
- 唯一没有「数据依据」的是比例本身（等分还是金字塔）：等分是不引入先验的最小假设；
  金字塔权重需要胜率/赔率估计，那是 Researcher 的活，本层不产出——所以**不做递减权重**。

### 2) HOLD / SELL：空计划 + 明确理由，而不是「给个 0 仓位表格」

- 方向闸门放在最前面：`level` 不是 `BUY/STRONG_BUY`，或上游 `vetoed_by` 非空，或 `position_pct<=0`，
  或上游 `actionable=false` → `mode="none"`、`tranches=[]`、`add_on=[]`，并在 `reason` 里写清是哪一条闸门拦下的。
- `HOLD` 的 `reason` 会点明「风控给 0 仓位，本层不产生建仓节奏」；`SELL/STRONG_SELL` 点明
  「不新建仓，stop_loss 只供已持仓者参考（退出节奏不在本层）」。
- 不给「已持仓怎么减」：那需要持仓成本/持仓比例，属另一个输入契约，写进 `manual_inputs` 而不是假装有能力。

### 3) 三席分歧大：按**最保守席**的仓位执行，并且不给加仓

- `divergence.ratio = (position_range[1] − position_range[0]) / 中位仓位`；超过 `POLICY["divergence_threshold"]=0.5`
  即视为分歧过大。
- 处置：`sizing_pct = position_range[0]`（最保守席的仓位，不是中位数），`sizing_source` 写明这次改用了最保守批；
  `add_on=[]`（三席都不一致时不允许再加仓），`divergence.is_wide=true`。
- 为什么不直接取中位数：中位数是「折中」，在意见分裂时折中等于用最大不确定性承担风险；
  机构口径是「分歧取最保守、等一致再加」。

### 4) 上限与样本量（2026-11-17 补丁，因 risk_panel 加 F6/F7）

`risk_panel.reconcile()` 现在多给三样东西，本层必须跟着说对话：

- **`position_cap`（F6 仓位夹上限）**：仓位被上限压住时，`consistency` 判 `capped` 而不是
  `conservative`；上游若没夹（`position_pct > position_cap`）判 `over_cap`，并**把执行仓位收到上限**
  （本层只许收紧、不许放大），`caveats` 明确指出这是席位越界而非预算算错。
  `over_cap` 与 `breach` 的区别很重要：前者是「上游越界」，后者是「仓位超出风险预算」，
  两者要分别回到不同的地方修。
- **`seats_ok`（F7 席位缺位）**：2/3 席参与的执行方案与 3/3 席不是同一个置信度，
  所以 `basis_legend.seats_ok` / `seats_note` 显式记录样本量，`divergence.partial_panel=true`。
- **席位缺位时分歧率会被低估**（少一席就没有它的仓位参与 `position_range`）：
  因此缺位即按「分歧无法判定」处理——取已知 `position_range[0]`、不给加仓，
  而不是让 `ratio < 0.5` 静默放过去。
"""
from __future__ import annotations

import argparse
import json
from typing import Any

SCHEMA = "trader_plan/v1"

BUY_LIKE = ("BUY", "STRONG_BUY")
SELL_LIKE = ("SELL", "STRONG_SELL")

# 本层固定口径（不是数据，是约定；连取值一起出现在输出 basis_legend.policy 里，便于复核与替换）
POLICY = {
    "tranche_split": "equal",            # 等分：不引入胜率/赔率先验（金字塔权重需 Researcher 给估计）
    "atr_tight_multiple": 1.0,           # 止损距离 ≤1×ATR → 视为紧止损/近突破，一次性执行
    "atr_mid_multiple": 2.0,             # ≤2×ATR → 2 批；>2×ATR → 3 批
    "pullback_atr_multiple": 0.5,        # 回踩批次价位 = close − 0.5×ATR
    "breakout_atr_multiple": 1.0,        # 无 high20 时，突破批次价位 = close + 1.0×ATR
    "volume_surge_ratio": 1.5,           # 「放量」默认口径：vol_ratio_20 ≥ 1.5
    "divergence_threshold": 0.5,         # (max−min)/median ≥ 0.5 → 分歧过大，按最保守席
    "stop_move_at_r": 1.0,               # 盈利达 1R → 止损上移到成本
    "stop_move_to_r_at": 2.0,            # 盈利达 2R → 止损上移到 1R 位
    "pending_expiry_days": 3,            # 未触发批次 3 个交易日后作废（可人工改）
    "consistency_tolerance": 0.05,       # 仓位与风险预算隐含仓位的相对偏离容忍
    "cap_tolerance": 0.05,               # 仓位与风控上限（position_cap）的绝对值容忍
}


# --------------------------------------------------------------------------- #
# 小工具（全部纯函数，不改入参）
# --------------------------------------------------------------------------- #
def _f(v: Any) -> float | None:
    """宽松取数：None/''/非数字 → None（不抛，也不当 0）。"""
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def _r2(v: float | None) -> float | None:
    return None if v is None else round(v + 0.0, 2)


def _split(total: float, n: int) -> list[float]:
    """把 total 等分成 n 份，末位吸收四舍五入残差，保证 sum == total。"""
    n = max(1, int(n))
    base = round(total / n, 2)
    parts = [base] * (n - 1)
    parts.append(round(total - sum(parts), 2))
    return parts


def _seats_note(plan: dict) -> tuple[object, str]:
    """闸门分支也要能说清样本量：2/3 席参与的「不建仓」与 3/3 席不是同一个置信度。"""
    seats = plan.get("seats_ok")
    total = plan.get("seats_total") or 3
    if seats is None:
        return None, "风控未给 seats_ok：样本量未知"
    missing = [str(x) for x in (plan.get("seats_missing") or [])]
    if float(seats) < float(total):
        return seats, "风控 %s/%s 席参与（缺席：%s）" % (
            seats, total, "、".join(missing) or "未知")
    return seats, "风控 %s/%s 席参与" % (seats, total)


def _gate(reason: str, level: str, code: str | None, sizing: float = 0.0,
          plan: dict | None = None, manual: list[dict] | None = None) -> dict:
    """空计划骨架：mode=none，但仍带**完整且自洽**的契约字段，下游不用判空。

    2026-11-17 修补（captain 指出）：旧版闸门 reason 里写「见 manual_inputs」，
    但 gate 的 `manual_inputs` 是空列表、`basis_legend` 也没有 `seats_note`——
    **指向一个不存在的东西比不写更糟**（读者会以为数据丢了）。现在：
    - `manual_inputs` 一定非空：带上闸门专属那一项 + 通用的「减仓/平仓节奏不在本层」；
    - `basis_legend.seats_note` 从 `plan.seats_ok` / `seats_missing` 推出来。
    """
    plan = plan if isinstance(plan, dict) else {}
    seats, seats_note = _seats_note(plan)
    manuals = list(manual or [])
    if not any(("退出节奏" in (m.get("item") or "")) or ("减仓/平仓" in (m.get("item") or ""))
               for m in manuals):
        manuals.append({"item": "已持仓的减仓/平仓节奏",
                        "why": "本层只给「怎么建仓」，退出分批比例需要持仓成本与持仓比例，"
                               "本层不持有这些输入，需人工设定"})
    return {
        "schema": SCHEMA,
        "code": code, "level": level,
        "actionable": False, "executable": False, "mode": "none",
        "sizing_pct": round(float(sizing or 0.0), 2), "sizing_source": None,
        "divergence": {"spread": None, "median": None, "ratio": None,
                       "threshold": POLICY["divergence_threshold"], "is_wide": False},
        "price_context": {},
        "consistency": {"implied_position_pct": None, "status": "unknown", "gap_pct": None},
        "tranches": [], "add_on": [], "stop_management": [], "abort_conditions": [],
        "manual_inputs": manuals, "caveats": [], "reason": reason,
        "basis_legend": {"derived": [], "policy": dict(POLICY), "policy_used": [],
                         "manual": [m["item"] for m in manuals],
                         "seats_ok": seats, "seats_note": seats_note},
    }


def _divergence(plan: dict) -> dict:
    rng = plan.get("position_range")
    med = _f(plan.get("position_pct"))
    out = {"spread": None, "median": med, "ratio": None,
           "threshold": POLICY["divergence_threshold"], "is_wide": False}
    if isinstance(rng, (list, tuple)) and len(rng) >= 2:
        lo, hi = _f(rng[0]), _f(rng[1])
        if lo is not None and hi is not None:
            out["spread"] = _r2(hi - lo)
            out["low"], out["high"] = _r2(lo), _r2(hi)
            if med and med > 0:
                out["ratio"] = _r2((hi - lo) / med)
                out["is_wide"] = out["ratio"] >= POLICY["divergence_threshold"]
    return out


def _price_context(plan: dict, quote: dict) -> dict:
    """价位上下文：只用给定字段，缺就是 None（不估算、不拿别的东西替代）。"""
    close = _f(quote.get("close"))
    atr = _f(quote.get("atr_pct_14")) if "atr_pct_14" in quote else _f(quote.get("atr_pct"))
    low20 = _f(quote.get("low20"))
    high20 = _f(quote.get("high20")) or _f(quote.get("high_20"))
    vr = _f(quote.get("vol_ratio_20")) if "vol_ratio_20" in quote else _f(quote.get("vol_ratio"))
    stop = _f(plan.get("stop_loss"))
    maxdd = _f(plan.get("max_drawdown_pct"))

    dd_stop = _r2(close * (1 - maxdd / 100.0)) if (close and maxdd) else None
    # 两条认错线取**更紧（更高）**的一条：止损位与「可容忍回撤线」谁先到就按谁走
    cands = [s for s in (stop, dd_stop) if s is not None]
    effective_stop = _r2(max(cands)) if cands else None

    dist_pct = None
    if close and effective_stop and close > 0 and effective_stop < close:
        dist_pct = _r2((close - effective_stop) / close * 100.0)
    dist_atr = _r2(dist_pct / atr) if (dist_pct is not None and atr) else None

    return {
        "close": close, "atr_pct_14": atr, "stop_loss": stop, "dd_stop": dd_stop,
        "effective_stop": effective_stop,
        "effective_stop_basis": ("max(stop_loss, close×(1−max_drawdown_pct))：取更紧的一条"
                                if cands else None),
        "stop_distance_pct": dist_pct, "stop_distance_atr": dist_atr,
        "low20": low20, "high20": high20, "vol_ratio_20": vr,
    }


def _consistency(plan: dict, pc: dict, sizing: float, sizing_input: float | None = None) -> dict:
    """仓位 vs 风险预算自洽性：position ≈ risk_per_trade ÷ 止损距离。

    这是风控三席唯一必须算对的公式（见 risk_panel 注释）。本层只做**核对**，
    不替上游改仓位——发现超预算时提示，发现偏保守时也提示（那是浪费风险预算）。

    2026-11-17 补丁：风控层加了 F6「仓位夹上限」并输出 `position_cap`，
    于是「偏保守 / 超预算」这两种旧判定会**说错原因**：

        修 F6 前 position=30 → 旧判定 breach（其实那是席位越界，不是预算算错）
        修 F6 后 position=10(=cap) → 旧判定 conservative（其实那是被上限压住）

    因此先判上限，再判预算；`why` 明确写出是哪一种，下游不必猜。
    """
    rpt = _f(plan.get("risk_per_trade_pct"))
    dist = pc.get("stop_distance_pct")
    cap = _f(plan.get("position_cap"))
    base = _f(sizing_input) if sizing_input is not None else _f(sizing)
    out = {"implied_position_pct": None, "status": "unknown", "gap_pct": None,
           "cap": cap, "cap_hit": False, "clamped": False,
           "formula": "position_pct ≈ risk_per_trade_pct ÷ (止损距离% ÷ 100)"}

    # ---- 先判上限（F6 之后这一层才解释得对）----
    if cap is not None and base is not None and cap > 0:
        tol_cap = POLICY["cap_tolerance"]
        if base > cap + tol_cap:
            out["status"] = "over_cap"
            out["why"] = ("仓位 %.1f%% 超过风控上限 pos_cap=%.1f%%（席位越界或未夹上限），"
                          "非预算算错" % (base, cap))
        elif abs(base - cap) <= tol_cap:
            out["status"] = "capped"
            out["cap_hit"] = True
            out["why"] = "仓位受风控上限约束（pos_cap=%.1f%%），非预算算错" % cap

    if not rpt or not dist:
        out.setdefault("why", "缺 risk_per_trade_pct 或 止损距离，无法核对")
        return out
    implied = round(rpt / (dist / 100.0), 2)
    out["implied_position_pct"] = implied
    if not sizing:
        out.setdefault("why", "风控仓位为 0，无需核对")
        return out
    gap = round((sizing - implied) / implied * 100.0, 1) if implied else None
    out["gap_pct"] = gap
    if out["status"] in ("over_cap", "capped"):
        return out          # 上限原因优先，预算差额只作参考（gap_pct 仍给出）
    tol = POLICY["consistency_tolerance"] * 100.0
    if gap is not None and gap > tol:
        out["status"] = "breach"          # 仓位超过风险预算允许值 → 真正的超预算
        out["why"] = "仓位 %.1f%% 高于风险预算隐含的 %.2f%%（超 %.0f%%）" % (sizing, implied, gap)
    elif gap is not None and gap < -tol:
        out["status"] = "conservative"    # 仓位低于预算允许值 → 偏保守，可用但不经济
        out["why"] = "仓位 %.1f%% 低于风险预算隐含的 %.2f%%（少 %.0f%%），预算未用足" % (
            sizing, implied, -gap)
    else:
        out["status"] = "ok"
        out.setdefault("why", "仓位与风险预算一致")
    return out


def _tranche_plan(n: int, sizing: float, pc: dict) -> list[dict]:
    """等分 n 批；每批的价与条件都从 close / ATR / high20 / vol_ratio 推。"""
    shares = _split(100.0, n)
    amounts = _split(sizing, n)
    close, atr = pc.get("close"), pc.get("atr_pct_14")
    pull = _r2(close * (1 - POLICY["pullback_atr_multiple"] * atr / 100.0)) if (close and atr) else None
    if pc.get("high20"):
        brk, brk_basis = pc["high20"], ["quote.high20"]
    elif close and atr:
        brk, brk_basis = _r2(close * (1 + POLICY["breakout_atr_multiple"] * atr / 100.0)), \
            ["quote.close", "quote.atr_pct_14", "POLICY.breakout_atr_multiple"]
    else:
        brk, brk_basis = None, []
    stop = pc.get("effective_stop")

    inv = "收盘跌破认错线 %.2f 或触发任一 abort 条件 → 本批作废" % stop if stop \
        else "缺认错线：本批不得执行（见 manual_inputs）"

    t1 = {"seq": 1, "kind": "base", "pct_of_plan": shares[0], "pct_of_portfolio": amounts[0],
          "price": close,
          "trigger": ("现价 %.2f 附近成交（首批不等回踩：止损距离 %s%% 已把风险锁定）"
                      % (close, pc.get("stop_distance_pct"))) if close
                     else "首批按市价成交（close 未提供，价位无法回显）",
          "invalidate": inv,
          "basis": [b for b in ("quote.close", "price_context.stop_distance_pct") if close]}
    out = [t1]
    if n >= 2:
        out.append({"seq": 2, "kind": "pullback", "pct_of_plan": shares[1],
                    "pct_of_portfolio": amounts[1], "price": pull,
                    "trigger": ("回踩至 %.2f（= close − %s×ATR%%）且**收盘不低于该价**（用收盘确认，不用盘中最低）"
                                % (pull, POLICY["pullback_atr_multiple"])) if pull
                               else "回踩加仓：价位需人工设定（缺 close 或 ATR）",
                    "invalidate": inv,
                    "basis": ["quote.close", "quote.atr_pct_14",
                              "POLICY.pullback_atr_multiple"] if pull else []})
    if n >= 3:
        out.append({"seq": 3, "kind": "breakout", "pct_of_plan": shares[2],
                    "pct_of_portfolio": amounts[2], "price": brk,
                    "trigger": ("收盘突破 %.2f 且 vol_ratio_20 ≥ %s（放量确认）"
                                % (brk, POLICY["volume_surge_ratio"])) if brk
                               else "突破加仓：价位需人工设定（缺 high20 与 ATR）",
                    "invalidate": inv, "basis": brk_basis + ["POLICY.volume_surge_ratio"] if brk else []})
    for t, share in zip(out, shares):
        t["pct_of_plan"] = share
    for t, amt in zip(out, amounts):
        t["pct_of_portfolio"] = amt
    return out


# --------------------------------------------------------------------------- #
# 主函数
# --------------------------------------------------------------------------- #
def build_plan(level: str, risk_plan: dict | None, quote: dict | None = None,
               code: str | None = None) -> dict:
    """风控计划 + 当日行情特征 → 可执行的分批方案（纯函数，不联网、不改入参）。"""
    level = str(level or "UNKNOWN").strip().upper()
    plan = risk_plan if isinstance(risk_plan, dict) else {}
    q = quote if isinstance(quote, dict) else {}
    code = code or plan.get("code") or q.get("code")

    # ---- 闸门 1：风控层是否可用 ----
    if not plan:
        return _gate("未提供风控计划（risk_panel.reconcile() 的输出为空）：本层不产生执行方案",
                     level, code, plan=plan,
                     manual=[{"item": "风控计划",
                              "why": "上游没有 risk_plan（可能未启用风控三席或全部席失败）："
                                     "没有仓位与认错线可执行，需先跑风控"}])
    if plan.get("available") is False:
        return _gate("风控层不可用：%s" % (plan.get("reason") or "三席未给出可用结论"), level, code,
                     plan=plan,
                     manual=[{"item": "风控计划",
                              "why": "上游三席折中不可用，没有仓位/认错线可执行；"
                                     "需修好风控层或人工给出计划后重跑"}])

    sizing_input = _f(plan.get("position_pct")) or 0.0
    # ---- 闸门 2：方向 ----
    if level in SELL_LIKE:
        return _gate("方向为 %s：不新建仓（stop_loss 仅供已持仓者参考，减仓/平仓节奏不在本层，"
                     "见 manual_inputs）" % level, level, code, sizing_input, plan=plan,
                     manual=[{"item": "已持仓的退出节奏（减仓/平仓）",
                              "why": "方向为 %s 只说明不新建仓；退出分批比例需要持仓成本、"
                                     "持仓比例与建仓时点，这些输入本层不持有" % level}])
    if level not in BUY_LIKE:
        return _gate("方向为 %s：风控体系下 HOLD/UNKNOWN 不给仓位，本层不产生建仓节奏（观察条件由上游给）"
                     % level, level, code, sizing_input, plan=plan,
                     manual=[{"item": "观察条件转为建仓的触发口径",
                              "why": "HOLD/UNKNOWN 不给仓位；何时从观察到建仓由上游（决胜席/风控）给，"
                                     "本层不产生节奏"}])
    # ---- 闸门 3：上游否决 / 不可执行 / 仓位为 0 ----
    vetoes = plan.get("vetoed_by") or []
    if vetoes:
        return _gate("上游风控一票否决（%s）：即使方向为 %s 也不建仓" % ("、".join(map(str, vetoes)), level),
                     level, code, sizing_input, plan=plan,
                     manual=[{"item": "否决的解除条件",
                              "why": "一票否决期间不建仓；解除否决需要人工复核（%s）" % "、".join(map(str, vetoes))}])
    if plan.get("actionable") is False:
        return _gate("上游 actionable=false（%s）：不建仓"
                     % (plan.get("note") or "风控未放行"), level, code, sizing_input, plan=plan,
                     manual=[{"item": "风控放行条件",
                              "why": "护栏（F2/F3/F5 等）未放行；补足材料或修正止损后需重跑风控，"
                                     "本层不能自行放行"}])
    if sizing_input <= 0:
        return _gate("风控给出 position_pct=%s：无仓位可执行" % (plan.get("position_pct"),),
                     level, code, sizing_input, plan=plan,
                     manual=[{"item": "仓位口径",
                              "why": "position_pct=0 没有可执行额度；要执行需回风控层重新给仓位"}])

    # ---- 仓位：席位缺位 / 分歧过大 → 改用最保守席 ----
    div = _divergence(plan)
    seats_ok = plan.get("seats_ok")
    partial = seats_ok is not None and _f(seats_ok) is not None and float(seats_ok) < 3
    div["partial_panel"] = bool(partial)
    div["seats_ok"] = seats_ok
    sizing, sizing_input_eff = sizing_input, sizing_input
    sizing_source = "risk_plan.position_pct"
    cap = _f(plan.get("position_cap"))
    if cap is not None and sizing_input > cap + POLICY["cap_tolerance"]:
        # 上游没夹上限（F6 之前的行为）：本层只许收紧不许放大 → 夹到上限并报警
        sizing_input_eff = cap
        sizing_source = ("risk_plan.position_cap（上游 position_pct=%s 超上限，已夹到 %.1f%%）"
                         % (plan.get("position_pct"), cap))
    if div["is_wide"] or partial:
        sizing = float(div["low"]) if div.get("low") is not None else sizing_input_eff
        if div["is_wide"]:
            sizing_source = "risk_plan.position_range[0]（三席分歧过大，取最保守席的仓位）"
        else:
            sizing_source = ("risk_plan.position_range[0]（风控席位缺位，分歧无法判定，"
                             "按已知最保守席的仓位）")
    else:
        sizing = sizing_input_eff

    pc = _price_context(plan, q)
    cons = _consistency(plan, pc, sizing, sizing_input)
    cons["clamped"] = sizing_input_eff != sizing_input
    caveats: list[str] = []
    manual: list[dict] = []

    if cons["status"] == "over_cap":
        caveats.append("仓位 %s%% 超过风控上限 pos_cap=%s%%：是席位越界/上游未夹上限，"
                       "不是风险预算算错；本层已把执行仓位收到 %.1f%%（只收紧不放大）"
                       % (sizing_input, cons["cap"], sizing_input_eff))
    elif cons["status"] == "capped":
        caveats.append("仓位顶到风控上限 pos_cap=%s%%（不是预算算错，也不是刻意保守）："
                       "风险预算允许 %s%%，超出部分被上限截断"
                       % (cons["cap"], cons["implied_position_pct"]))
    elif cons["status"] == "breach":
        caveats.append("仓位超风险预算：按止损距离 %s%% 反推，risk_per_trade_pct=%s 只允许 %s%% 仓位，"
                       "而计划是 %s%%（超预算 %.0f%%）→ 建议执行前先回到风控层收紧仓位"
                       % (pc["stop_distance_pct"], plan.get("risk_per_trade_pct"),
                          cons["implied_position_pct"], sizing, cons["gap_pct"]))
    elif cons["status"] == "conservative":
        caveats.append("仓位低于风险预算允许值（%s%% vs 隐含 %s%%）：偏保守，可执行但风险预算未被用足"
                       % (sizing, cons["implied_position_pct"]))
    if partial:
        caveats.append("风控仅 %s/3 席参与（缺席：%s）：position_range 只覆盖这 %s 席，"
                       "分歧率可能被低估 → 已按已知最保守席的仓位执行，且不给加仓"
                       % (seats_ok, "、".join(map(str, plan.get("seats_missing") or [])) or "未知",
                          seats_ok))
    elif seats_ok is None:
        caveats.append("风控未给 seats_ok：本执行方案的样本量未知（无法判断是否 2/3 席）")

    # ---- 关键缺失：不许自己编认错线 ----
    if pc["effective_stop"] is None:
        manual.append({"item": "认错线（stop_loss / max_drawdown_pct）",
                       "why": "两项都缺失，本层不自行编造止损价；只有比例结构可给，建仓需人工先定认错线"})
    elif pc["stop_loss"] is None:
        caveats.append("stop_loss 缺失，认错线暂用 max_drawdown_pct=%s%% 推导的 %s（来自 close 与回撤上限），"
                       "上游补 stop_loss 后应替换" % (plan.get("max_drawdown_pct"), pc["dd_stop"]))
    elif pc["dd_stop"] is not None and pc["dd_stop"] > pc["stop_loss"]:
        caveats.append("max_drawdown_pct=%s%% 推出的回撤线 %.2f 比 stop_loss %.2f 更紧，已按更紧的一条执行"
                       % (plan.get("max_drawdown_pct"), pc["dd_stop"], pc["stop_loss"]))
    if pc["close"] is None:
        manual.append({"item": "现价 close", "why": "缺现价：批次比例可给，但每批成交价与回踩/突破价位无法回显"})
    if pc["atr_pct_14"] is None:
        manual.append({"item": "ATR(14)%",
                       "why": "缺 ATR：批次数量退回固定 2 批（不问数据也能执行，但节奏非波动自适应），"
                              "回踩价也无法推导"})

    # ---- 批次数：止损距离 ÷ ATR（紧止损一次性，宽止损分多批） ----
    if pc["stop_distance_atr"] is None:
        n = 2
        manual.append({"item": "批次数", "why": "止损距离或 ATR 缺失，无法按波动自适应，退回固定 2 批"})
    elif pc["stop_distance_atr"] <= POLICY["atr_tight_multiple"]:
        n = 1
    elif pc["stop_distance_atr"] <= POLICY["atr_mid_multiple"]:
        n = 2
    else:
        n = 3
    # 只有存在突破批次（n≥3）时，high20 与量比才是必需输入；否则不列为「需人工」
    if n >= 3 and pc["high20"] is None:
        manual.append({"item": "20 日高点 high20",
                       "why": "缺 high20：突破批次价改由 close+%s×ATR 推导（policy），建议人工核对结构位"
                              % POLICY["breakout_atr_multiple"]})
    if n >= 3 and pc["vol_ratio_20"] is None:
        manual.append({"item": "当日量比 vol_ratio_20",
                       "why": "缺量比：突破批次的「放量确认」无法自动判定，需人工看盘确认"})

    mode = "single" if n == 1 else "staged"
    if pc["effective_stop"] is None:
        mode = "blocked"     # 有仓位但无认错线：只给结构，不给「可执行」

    tranches = _tranche_plan(n, sizing, pc)

    # ---- 加仓：只在三席齐全、意见一致、且不放大总仓位时给 ----
    add_on: list[dict] = []
    if div["is_wide"]:
        reason_div = "三席分歧过大（仓位跨度 %.1f%%→%.1f%%，ratio=%s ≥ %s）：按最保守席仓位执行，且不给加仓" % (
            div["low"], div["high"], div["ratio"], POLICY["divergence_threshold"])
    elif partial:
        reason_div = ("风控仅 %s/3 席参与：分歧无法完整判定 → 按已知最保守席仓位执行，且不给加仓"
                      % seats_ok)
    else:
        reason_div = ""
        for t in tranches[1:]:
            add_on.append({
                "rule": "第 %d 批（%s）条件成交" % (t["seq"], t["kind"]),
                "trigger": t["trigger"],
                "invalidate": t["invalidate"],
                "basis": t["basis"] + ["risk_plan.position_pct"],
                "cap_note": "仅使用计划内剩余 %s%%，不放大风控给的 %s%% 总仓位"
                            % (t["pct_of_portfolio"], sizing),
            })
        if not add_on:
            add_on.append({"rule": "无批次级加仓（一次性执行）",
                           "trigger": "见 tranches[0]",
                           "invalidate": "见 tranches[0]",
                           "basis": ["POLICY.atr_tight_multiple"],
                           "cap_note": "紧止损场景一次建足，加仓会推高成本并放大单笔风险"})
    manual.append({"item": "超出计划额度的加仓",
                   "why": "本层无权放大风控给定的总仓位（%s%%）；要加仓须回风控层重新给 position_pct" % sizing})

    # ---- 止损跟踪（政策口径，逐条标注） ----
    stop_management: list[dict] = []
    if pc["close"] and pc["effective_stop"] and pc["stop_distance_pct"]:
        one_r = round(pc["close"] - pc["effective_stop"], 2)
        stop_management = [
            {"rule": "保本", "trigger": "盈利达 %sR（价格 %.2f）" % (POLICY["stop_move_at_r"],
                                                                pc["close"] + one_r),
             "action": "止损上移至成本价 %.2f（此后最差为平手）" % pc["close"],
             "basis": ["price_context.close", "price_context.effective_stop", "POLICY.stop_move_at_r"]},
            {"rule": "锁利", "trigger": "盈利达 %sR（价格 %.2f）" % (POLICY["stop_move_to_r_at"],
                                                                pc["close"] + POLICY["stop_move_to_r_at"] * one_r),
             "action": "止损上移至 1R 位 %.2f" % (pc["close"] + one_r),
             "basis": ["price_context.close", "price_context.effective_stop",
                       "POLICY.stop_move_to_r_at"]},
            {"rule": "回撤刹车", "trigger": "已建仓部分浮亏达 max_drawdown_pct=%s%%"
                                          % plan.get("max_drawdown_pct"),
             "action": "停止一切未成交批次并复核；不等同于认错线",
             "basis": ["risk_plan.max_drawdown_pct"]},
        ]
    else:
        manual.append({"item": "止损跟踪规则", "why": "缺 close 或认错线，1R/2R 价位算不出来"})

    # ---- 放弃条件 ----
    abort: list[dict] = []
    if pc["effective_stop"] is not None:
        abort.append({"rule": "认错线被破", "condition": "收盘 ≤ %.2f" % pc["effective_stop"],
                      "action": "清掉已建仓部分，全部未成交批次作废（不留「等回本」的余地）",
                      "basis": ["price_context.effective_stop"]})
    if vetoes:
        abort.append({"rule": "上游否决", "condition": "vetoed_by 非空：%s" % "、".join(map(str, vetoes)),
                      "action": "中止计划", "basis": ["risk_plan.vetoed_by"]})
    if pc["low20"] is not None and pc["close"] is not None:
        abort.append({"rule": "结构位破位", "condition": "收盘 < 20 日低点 %.2f" % pc["low20"],
                      "action": "停止加仓并复核（首次破位不改方向判断，但不再扩大仓位）",
                      "basis": ["quote.low20", "quote.close"]})
    abort.append({"rule": "未触发批次过期",
                  "condition": "%d 个交易日内触发条件未满足" % POLICY["pending_expiry_days"],
                  "action": "该批作废，不追价（过期按 policy 处理，可人工放宽）",
                  "basis": ["POLICY.pending_expiry_days"]})
    if pc["effective_stop"] is None:
        abort.append({"rule": "无认错线", "condition": "stop_loss 与 max_drawdown_pct 均缺失",
                      "action": "禁止建仓（executable=false）", "basis": ["risk_plan.stop_loss"]})

    all_refs = ({b for t in tranches for b in t["basis"]}
                | {b for x in add_on for b in x["basis"]}
                | {b for x in stop_management for b in x["basis"]}
                | {b for x in abort for b in x["basis"]})
    derived = sorted(b for b in all_refs if not b.startswith("POLICY."))
    policy_used = sorted(b.split(".", 1)[1] for b in all_refs if b.startswith("POLICY."))

    reason = ""
    if mode == "blocked":
        reason = "方向与仓位都成立，但缺认错线：只输出比例结构，未给出可执行价位（不自行编造止损）"
    elif pc["stop_distance_pct"] is None:
        reason = ("缺现价 close：无法算止损距离，批次数量退回固定 %d 批（非波动自适应），"
                  "每批价位需人工设定" % n)
    elif pc["stop_distance_atr"] is None:
        reason = ("止损距离 %.2f%% 已锁定，但缺 ATR：批次数量退回固定 %d 批，节奏非波动自适应"
                  % (pc["stop_distance_pct"], n))
    elif mode == "single":
        reason = ("止损距离 %.2f%% = %.2f×ATR（≤%s×ATR）：属紧止损/近突破形态，"
                  "分批会在推高成本的同时放大单笔风险 → 一次性建足"
                  % (pc["stop_distance_pct"], pc["stop_distance_atr"] or 0, POLICY["atr_tight_multiple"]))
    elif mode == "staged":
        reason = ("止损距离 %.2f%% = %s×ATR：宽止损需要分批降低平均成本，按等分 %d 批执行"
                  % (pc["stop_distance_pct"], pc["stop_distance_atr"], n))
    if reason_div:
        reason = (reason + "；" if reason else "") + reason_div

    return {
        "schema": SCHEMA,
        "code": code, "level": level,
        "actionable": True,
        "executable": pc["effective_stop"] is not None,
        "mode": mode,
        "sizing_pct": round(sizing, 2),
        "sizing_input_pct": round(sizing_input, 2),
        "sizing_effective_input_pct": round(sizing_input_eff, 2),
        "sizing_clamped_from": round(sizing_input, 2) if cons.get("clamped") else None,
        "sizing_source": sizing_source,
        "position_cap": _f(plan.get("position_cap")),
        "divergence": div,
        "price_context": pc,
        "consistency": cons,
        "tranches": tranches,
        "add_on": add_on,
        "stop_management": stop_management,
        "abort_conditions": abort,
        "manual_inputs": manual,
        "caveats": caveats,
        "reason": reason,
        "basis_legend": {"derived": derived,
                         "policy": dict(POLICY),
                         "policy_used": policy_used,
                         "manual": [m["item"] for m in manual],
                         # 样本量：2/3 席参与的执行方案与 3/3 席不是同一个置信度
                         "seats_ok": seats_ok,
                         "seats_note": (
                             "风控 %s/3 席参与（缺席：%s）" % (seats_ok, "、".join(
                                 map(str, plan.get("seats_missing") or [])) or "未知")
                             if partial else
                             ("风控 3/3 席参与" if seats_ok is not None
                              else "风控未给 seats_ok：样本量未知"))},
    }


# --------------------------------------------------------------------------- #
# CLI（演示用：从命令行参数拼一份风控计划，便于人工查看输出长什么样）
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Trader 层：风控计划 → 分批执行方案（演示用）")
    ap.add_argument("code", nargs="?", default="DEMO")
    ap.add_argument("--level", default="BUY")
    ap.add_argument("--position", type=float, default=6.0, help="风控给的 position_pct")
    ap.add_argument("--range", dest="pos_range", default=None,
                    help="三席仓位区间 low,high（如 2,14）；给了才会判分歧")
    ap.add_argument("--stop", dest="stop_loss", type=float, default=None)
    ap.add_argument("--risk", dest="risk_per_trade", type=float, default=None)
    ap.add_argument("--max-dd", dest="max_dd", type=float, default=None)
    ap.add_argument("--close", type=float, default=None)
    ap.add_argument("--atr", dest="atr_pct", type=float, default=None)
    ap.add_argument("--low20", type=float, default=None)
    ap.add_argument("--high20", type=float, default=None)
    ap.add_argument("--vol-ratio", dest="vol_ratio", type=float, default=None)
    ap.add_argument("--veto", default=None, help="否决席，逗号分隔（如 aggressive）")
    ap.add_argument("--cap", type=float, default=None, help="风控上限 position_cap（F6 之后由 risk_panel 给）")
    ap.add_argument("--seats", type=int, default=3, help="可用风控席数 seats_ok（2 表示有一席缺位）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    plan = {"available": True, "position_pct": args.position, "stop_loss": args.stop_loss,
            "risk_per_trade_pct": args.risk_per_trade, "max_drawdown_pct": args.max_dd,
            "vetoed_by": [x for x in (args.veto or "").split(",") if x],
            "actionable": True, "seats_ok": args.seats, "position_cap": args.cap}
    if args.pos_range:
        lo, hi = (float(x) for x in args.pos_range.split(","))
        plan["position_range"] = [lo, hi]
    quote = {"close": args.close, "atr_pct_14": args.atr_pct, "low20": args.low20,
             "high20": args.high20, "vol_ratio_20": args.vol_ratio}
    out = build_plan(args.level, plan, quote, code=args.code)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0

    print("标的 %s｜档位 %s｜mode=%s｜可执行=%s" % (out["code"], out["level"], out["mode"], out["executable"]))
    print("总仓位 %s%%（来源：%s）" % (out["sizing_pct"], out["sizing_source"]))
    print("自洽性 %s：%s" % (out["consistency"]["status"], out["consistency"].get("why") or "-"))
    print("样本量 %s" % (out["basis_legend"].get("seats_note") or "未知"))
    if out["reason"]:
        print("理由 %s" % out["reason"])
    for t in out["tranches"]:
        price_txt = ("%.2f" % t["price"]) if isinstance(t["price"], (int, float)) else "需人工"
        print("  第%d批 %5.1f%% / 组合%4.2f%%  价 %-8s 触发：%s"
              % (t["seq"], t["pct_of_plan"], t["pct_of_portfolio"], price_txt, t["trigger"]))
    for x in out["stop_management"]:
        print("  止损·%s：%s → %s" % (x["rule"], x["trigger"], x["action"]))
    for x in out["abort_conditions"]:
        print("  放弃·%s：%s → %s" % (x["rule"], x["condition"], x["action"]))
    for m in out["manual_inputs"]:
        print("  需人工·%s：%s" % (m["item"], m["why"]))
    for c in out["caveats"]:
        print("  提示：%s" % c)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
