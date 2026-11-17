# -*- coding: utf-8 -*-
"""风控三席（Risk Panel）：把「看法」变成「交易计划」（2026-11-17 WO-RISK-PANEL）。

## 为什么要有这一层

四席（T1/T2/N1/F1）+ 决胜席只回答**方向**（HOLD/SELL/…）。
真实投研机构在方向之后还有一道：**这个观点该用多大仓位去表达、亏到哪里认错**。
没有这一层，结论永远停在「看法」，不能变成「计划」。

设计参照 TradingAgents 的 Risk Management Team（激进 / 中性 / 保守三席 + facilitator 折中），
但**输出契约按国内机构通用做法定**，不是照搬论文里的自然语言讨论。

## 通用输出契约（三席回答同一组字段，取值不同）

| 字段 | 含义 | 行业口径 |
|---|---|---|
| `stance` | 风控倾向 | aggressive / neutral / conservative |
| `position_pct` | 建议仓位（占组合 %） | 单票通常 0–20% |
| `risk_per_trade_pct` | 单笔风险预算（占总资产 %） | 常见 0.5–2%（固定分数法） |
| `stop_loss` | 止损价 | 结构位或 ATR 距离 |
| `stop_loss_basis` | 止损依据 | 20日低点 / ATR / 固定% |
| `max_drawdown_pct` | 该笔可容忍最大回撤 | 与 risk_per_trade 一致 |
| `holding_period` | 预期持有期 | 交易日 |
| `exit_condition` | 离场条件 | 触发即走 |
| `veto` | 是否一票否决 | 触发风控硬约束时为 true |

**仓位与风险预算的关系（这是三席唯一必须算对的公式）**：

    position_pct ≈ risk_per_trade_pct / (止损距离% / 100)

即：先定「这笔最多亏总资产的百分之几」，再除以「止损距离」，得到仓位。
激进席用大风险预算 + 宽止损；保守席用小风险预算 + 紧止损。

    python -X utf8 tools/risk_panel.py 300476.SZ --level HOLD --json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

SCHEMA = ("{\"stance\":\"aggressive|neutral|conservative\",\"position_pct\":0-20,"
          "\"risk_per_trade_pct\":0.2-2,\"stop_loss\":价格,\"stop_loss_basis\":\"依据\","
          "\"max_drawdown_pct\":0-15,\"holding_period\":交易日,\"exit_condition\":\"条件\","
          "\"veto\":true|false,\"veto_reason\":\"若veto为true必填\",\"rationale\":\"一句话\"}")

# 三席的默认风险参数（行业常见区间，作为 fallback 与校验基准）
PROFILES = {
    "aggressive": {"risk_per_trade_pct": 1.5, "max_drawdown_pct": 12.0, "pos_cap": 15.0,
                   "note": "单笔风险预算偏大、止损偏宽、能容忍更深回撤"},
    "neutral":    {"risk_per_trade_pct": 1.0, "max_drawdown_pct": 8.0,  "pos_cap": 10.0,
                   "note": "风险预算与回撤容忍居中"},
    "conservative": {"risk_per_trade_pct": 0.5, "max_drawdown_pct": 5.0, "pos_cap": 5.0,
                     "note": "风险预算最小、止损最紧、仓位最低"},
}
SEATS = ("aggressive", "neutral", "conservative")


def _load_volume(code: str) -> dict:
    import volume_profile as vp
    try:
        return vp.profile(code) or {}
    except Exception:  # noqa: BLE001
        return {}


def atr_pct(code: str, n: int = 14) -> float | None:
    """近 n 日平均真实波幅（ATR）占收盘价的百分比——**止损距离的行业基准**。

    不用「当日跌幅×2」做止损距离：单日暴跌时那会得到 20%+ 的荒谬距离，
    而 ATR 反映的是常态波动，2×ATR 是常见止损口径。
    """
    import volume_profile as vp
    try:
        doc = vp._query("ts_daily", {"code": code, "limit": n + 2})
        rows = sorted(vp._rows(doc), key=lambda r: str(r.get("trade_date")))
    except Exception:  # noqa: BLE001
        return None
    if len(rows) < 3:
        return None
    trs = []
    for i in range(1, len(rows)):
        h = vp._f(rows[i].get("high"))
        lo = vp._f(rows[i].get("low"))
        pc = vp._f(rows[i - 1].get("close"))
        if None in (h, lo, pc):
            continue
        trs.append(max(h - lo, abs(h - pc), abs(lo - pc)))
    close = vp._f(rows[-1].get("close"))
    if not trs or not close:
        return None
    return round(statistics.fmean(trs) / close * 100, 2)


def stop_reference(code: str, close: float | None, vol: dict) -> dict:
    """止损参考：ATR 距离（主）、20 日结构位（辅，仅在低于现价时有效）。"""
    daily = vol.get("daily") or {}
    low20 = daily.get("low20")
    a = atr_pct(code)
    ref = {"close": close, "low20": low20, "pct_chg_today": daily.get("pct_chg"),
           "vol_ratio_20": daily.get("vol_ratio_20"), "atr_pct_14": a}
    if close and low20 and low20 < close:
        ref["structure_stop"] = low20
        ref["structure_stop_pct"] = round((close - low20) / close * 100, 2)
    elif close and low20:
        ref["low20_note"] = "20 日低点 %.2f 已高于现价，结构位失效（今日已破位）" % low20
    if a and close:
        ref["atr_2x_pct"] = round(a * 2, 2)
        ref["atr_2x_stop"] = round(close * (1 - a * 2 / 100), 2)
        ref["atr_1_5x_stop"] = round(close * (1 - a * 1.5 / 100), 2)
        ref["atr_2_5x_stop"] = round(close * (1 - a * 2.5 / 100), 2)
        ref["stop_basis"] = "ATR(14)=%.2f%%；止损距离按席别取 1.5/2.0/2.5 倍" % a
    else:
        ref["stop_basis"] = "ATR 不可得，止损距离需席位自行声明依据"
    return ref


def build_prompt(seat: str, item: dict, level: str, seats: dict, final: dict | None,
                 xsec: dict | None, fin: dict | None, vol: dict | None) -> tuple[str, str]:
    prof = PROFILES[seat]
    system = (
        "你是数字军团**风控席（%s）**。其他席位只给了方向，你负责把方向变成可执行的仓位与止损。\n"
        "你的岗位口径：%s。行业默认区间参考：单笔风险预算 %.1f%%、最大回撤容忍 %.1f%%、单票仓位上限 %.0f%%。\n"
        "硬规则：\n"
        "1) 只对**可交易方向**给仓位；若上一环节是 HOLD/UNKNOWN，position_pct 必须给 0 并说明观察条件；\n"
        "2) 若上一环节是 SELL/STRONG_SELL 且当前无持仓，position_pct=0，但要给出「若已持仓」的止损建议；\n"
        "3) 仓位与风险预算必须自洽：position_pct ≈ risk_per_trade_pct ÷ (止损距离%%÷100)，算出代入核对；\n"
        "4) 只用给定材料，不许编造价格；缺关键数据时在 rationale 里写明缺什么；\n"
        "5) 只输出 JSON。"
        % (seat, prof["note"], prof["risk_per_trade_pct"], prof["max_drawdown_pct"], prof["pos_cap"])
    )
    material = {
        "code": item.get("code"), "name": item.get("name"),
        "上一环节档位": level,
        "四席立场": {k: (v.get("result") or {}).get("stance") for k, v in (seats or {}).items()},
        "决胜席结论": (final or {}).get("rationale") if final else None,
        "xsec": xsec or {}, "finance": fin or {}, "volume": vol or {},
    }
    user = ("材料：\n%s\n\n请按此 JSON 输出你的风控意见：%s\n"
            "篇幅硬约束：rationale ≤ 80 字；不要输出多余字段。"
            % (json.dumps(material, ensure_ascii=False), SCHEMA))
    return system, user


def pos_cap_median() -> float:
    """三席 pos_cap 的中位数（5/10/15 → 10.0）——折中仓位的统一上限口径。

    为什么取中位数而不是最保守的 5%：
    `reconcile` 的全部折中口径都是**中位数**（仓位、风险预算、最大回撤），上限沿用同一口径
    才自洽；若取最保守值，等于让 conservative 的偏好单方面否决另外两席的合法仓位，
    与"三席平权折中"的设计前提矛盾。
    """
    return round(statistics.median([p["pos_cap"] for p in PROFILES.values()]), 1)


def reconcile(results: dict, level: str, close: float | None = None) -> dict:
    """三席折中：仓位取中位数（夹上限），风险预算取中位数，止损取最保守（最高）。

    护栏（2026-11-17 由 buy_path_probe 断点驱动加入，F2/F3/F5/F6/F7）：

    - **F6 仓位夹上限**：中位仓位超过 `pos_cap_median()` 时夹到上限，note 记原值与上限。
    - **F2 veto 清零**：任一席 veto → `actionable=False` **且 `position_pct=0.0`**
      （被否决的计划不该还挂着仓位数字）。
    - **F3 无止损不放行**：BUY/STRONG_BUY 且 `stop_loss is None` → `actionable=False`。
    - **F5 止损方向**：BUY/STRONG_BUY 且给了 `close` 时，`stop_loss >= close` →
      `actionable=False`（那种止损一建仓就触发）。
      未给 `close` 时不做该校验，但在 note 明写「未校验止损方向：无现价」——**不猜价格**。

    - **F7 席位缺位不放行/不静默**：可用席数 < 2 → `actionable=False` 并写明；
      恰好 2 席时保留 `actionable`，但 note 必须写「仅 2/3 席参与」，若缺席的是
      `conservative`（唯一会压低仓位的席）再追加「仓位可能偏激进」。
      参与情况同时以 `seats_usable` / `seats_missing` 显式字段给出，日报与 trader 层可直接读，
      不必从 note 里抠。理由：缺席被默认当成"没意见"，与「T1/T2 降级被当成无反对」是同一种病。

    `close` 由调用方从行情传入（`panel()` 取 `vol["daily"]["close"]`）。省略时行为退化为
    旧版（只做 F3/F2/F6/F7），并留下「未校验」痕迹，避免静默当作已校验。
    """
    ok = {k: v for k, v in results.items() if v.get("ok") and isinstance(v.get("result"), dict)}
    if not ok:
        return {"available": False, "reason": "三席均未给出可用结论"}
    pos = [float(x["result"].get("position_pct") or 0) for x in ok.values()]
    rpt = [float(x["result"].get("risk_per_trade_pct") or 0) for x in ok.values()]
    stops = [float(x["result"].get("stop_loss") or 0) for x in ok.values()
             if x["result"].get("stop_loss")]
    vetoes = [k for k, v in ok.items() if v["result"].get("veto") is True]
    usable = len(ok)
    missing = [s for s in SEATS if s not in ok]
    notes: list[str] = []
    pos_median = round(statistics.median(pos), 1)
    cap = pos_cap_median()

    out = {
        "available": True,
        "seats_ok": usable,
        "seats_usable": usable,
        "seats_total": len(SEATS),
        "seats_missing": missing,
        "position_pct": pos_median,
        "position_range": [round(min(pos), 1), round(max(pos), 1)],
        "risk_per_trade_pct": round(statistics.median(rpt), 2),
        "stop_loss": round(max(stops), 2) if stops else None,   # 取最高=最保守
        "max_drawdown_pct": round(statistics.median(
            [float(x["result"].get("max_drawdown_pct") or 0) for x in ok.values()]), 1),
        "vetoed_by": vetoes,
        "actionable": False,      # 逐条护栏判定后置 True
        "note": None,
        "position_cap": cap,
        "close": close,
    }

    # F7：席位缺位必须留痕（缺席 ≠ 默认同意）
    if usable < 2:
        notes.append("可用风控席 %d/3，不足两席，拒绝放行（缺席：%s）"
                     % (usable, "、".join(missing) or "无"))
    elif usable < len(SEATS):
        msg = "仅 %d/3 席参与，缺席：%s" % (usable, "、".join(missing))
        if "conservative" in missing:
            msg += "；conservative 缺席，仓位可能偏激进"
        notes.append(msg)

    if level in ("HOLD", "UNKNOWN"):
        notes.append("上一环节为 %s，仓位按 0 处理（只保留观察条件与已持仓止损）" % level)
        out["position_pct"] = 0.0
    elif level in ("SELL", "STRONG_SELL"):
        notes.append("上一环节为 %s，不新建仓；stop_loss 供已持仓者参考" % level)
        out["position_pct"] = 0.0

    # F6：仓位夹上限（只对仍为正的仓位生效）
    if out["position_pct"] > cap:
        notes.append("仓位 %.1f%% 超三席上限中位数 %.1f%%，夹到 %.1f%%"
                     % (out["position_pct"], cap, cap))
        out["position_pct"] = cap

    # F2：veto 清零
    if vetoes:
        notes.append("%s 席一票否决：%s，仓位已置 0"
                     % ("、".join(vetoes),
                        (ok[vetoes[0]]["result"].get("veto_reason") or "")))
        out["position_pct"] = 0.0

    # F3 / F5：BUY 的可执行性硬约束
    if level in ("BUY", "STRONG_BUY"):
        if out["stop_loss"] is None:
            notes.append("无可执行止损位（三席均未给出 stop_loss），拒绝放行建仓计划")
        elif close is None:
            notes.append("未校验止损方向：无现价")
        elif float(out["stop_loss"]) >= float(close):
            notes.append("止损价 %.2f 高于/等于现价 %.2f，建仓即触发，拒绝放行"
                         % (float(out["stop_loss"]), float(close)))
        else:
            pass

    stop_ok = out["stop_loss"] is not None and (
        close is None or float(out["stop_loss"]) < float(close))
    out["actionable"] = bool(level in ("BUY", "STRONG_BUY") and not vetoes
                             and usable >= 2
                             and out["position_pct"] > 0 and stop_ok)
    out["note"] = "；".join(notes) if notes else None
    return out


def panel(client, item: dict, level: str, seats: dict, final: dict | None,
          xsec: dict | None, fin: dict | None, vol: dict | None,
          model: str, max_tokens: int) -> dict:
    """跑三席 + 折中。返回 {seats, plan}。

    现价从 `vol["daily"]["close"]` 取（与 `slim_vol()` 的字段一致），传给 `reconcile`
    做止损方向校验（F5）；取不到就传 None，由 reconcile 在 note 里标注「未校验」，不猜价格。
    """
    import research_dispatch as rd
    results = {}
    for seat in SEATS:
        system, user = build_prompt(seat, item, level, seats, final, xsec, fin, vol)
        got = rd._call(client, system, user, model, max_tokens)
        got["seat"] = seat
        got["phase"] = "risk"
        results[seat] = got
    close = None
    if isinstance(vol, dict):
        daily = vol.get("daily")
        if isinstance(daily, dict) and isinstance(daily.get("close"), (int, float)):
            close = float(daily["close"])
    return {"seats": results, "plan": reconcile(results, level, close=close)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="风控三席（输出交易计划）")
    ap.add_argument("code")
    ap.add_argument("--level", default="HOLD")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    vol = _load_volume(args.code)
    close = (vol.get("daily") or {}).get("close")
    ref = stop_reference(args.code, close, vol)
    out = {"code": args.code, "level": args.level, "stop_reference": ref,
           "profiles": PROFILES,
           "note": "本工具只做止损参考与三席参数定义；跑席位需在 research_dispatch 内启用"}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
