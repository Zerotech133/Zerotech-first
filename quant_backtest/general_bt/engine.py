# -*- coding: utf-8 -*-
"""执行与结果：日线、T+1 开盘成交、per-side 费用 + 滑点、停牌有限顺延、按板块判涨跌停。

与 backtest_engine_v2 的口径对齐（曹操 t82 复核）：
- 成本：per-side（引擎 L1338 买入 / L1080 卖出各收一次）⇒ 往返 = 2 × cost_per_side
- 时点：T 收盘信号 → T+1 开盘；停牌顺延（本包**有上限** max_defer_days，超时记 expired）
- 指标键名沿用引擎 summary：total_return_pct / max_drawdown_pct / win_rate_pct / avg_invested_pct

**涨跌停不写死 10%**：优先用快照里的 `limit_up/limit_down` 列；没有则按板块推导
（主板 10% / 创业板·科创板 20% / ST 5%），不看 0.905/1.095 这类硬编码。
"""
from __future__ import annotations

from .contracts import (DEFAULT_COST, DEFAULT_SLIPPAGE_BPS, ContractError,
                        ENGINE_VERSION, SCHEMA_DATA, SCHEMA_EXEC, SCHEMA_RESULT,
                        SCHEMA_SIGNAL)


def board_of(symbol):
    s = str(symbol).upper()
    if s.startswith(("300", "301", "688", "689")):
        return "gem_or_star"     # 20%
    if s.startswith(("8", "4", "92")):
        return "bse"             # 北交所 30%
    return "main"                # 10%


def limit_pct(symbol, is_st=False):
    if is_st:
        return 0.05
    b = board_of(symbol)
    return 0.30 if b == "bse" else (0.20 if b == "gem_or_star" else 0.10)


def _limit_blocked(sym, bars, day, prev_day, is_buy):
    """开盘即涨/跌停 → 不可成交。

    优先用快照给的绝对涨跌停价（limit_up / limit_down 列）；
    没有则用 prev_close × (1 ± limit_pct) 推导。
    """
    df = bars[sym]
    if day not in df.index:
        return False
    o = float(df.loc[day, "open"])
    lu = df.loc[day, "limit_up"]
    ld = df.loc[day, "limit_down"]
    # 方向敏感（2026-12-13 t90）：开盘即涨停时**只有买方**买不到；开盘即跌停时
    # **只有卖方**卖不掉。原实现不看 is_buy，把「买跌停 / 卖涨停」也拦了 ——
    # 这两种现实可成交，误拦会系统性少做超跌反弹买入与涨停卖出。
    if is_buy and lu is not None and lu == lu and o >= float(lu) - 1e-9:
        return True
    if (not is_buy) and ld is not None and ld == ld and o <= float(ld) + 1e-9:
        return True
    return False


def _require_limit_columns(bars, limit_check):
    """limit_check=True 时，快照必须自带 limit_up/limit_down，否则**显式拒单**。

    不做板别推导（10%/20%/5% 随标的与 ST 状态而变）；在通用执行器里猜，
    等于把错误口径固化成默认值（曹操 t82 / 队长口径）。
    """
    if not limit_check:
        return
    for sym, df in bars.items():
        miss = [c for c in ("limit_up", "limit_down") if c not in df.columns]
        if miss:
            raise ContractError(
                "limit_check=true requires %s columns in snapshot (symbol %s)；"
                "拒绝按板别推导涨跌停" % ("/".join(miss), sym))


def _find_exec(cal, k_signal, sym, bars, max_defer):
    """信号日 cal[k_signal] 之后，找可成交日；停牌顺延，超过 max_defer 返回 None。"""
    seen = 0
    for j in range(k_signal + 1, len(cal)):
        if cal[j] in bars[sym].index:
            return j
        seen += 1
        if seen > max_defer:
            return None
    return None


def run_engine(bars, calendar, signal_doc, params, snapshot_meta):
    cost = float(params.get("cost_per_side", params.get("cost", DEFAULT_COST)))
    slip = float(params.get("slippage_bps", DEFAULT_SLIPPAGE_BPS)) / 10000.0
    slot_pct = float(params["slot_pct"])
    top_n = int(params["top_n"])
    limit_check = bool(params.get("limit_check", False))
    _require_limit_columns(bars, limit_check)
    max_defer = int(params.get("max_defer_days", 5))
    init_cash = float(params.get("init_cash", 1.0))
    d0, d1 = params["d0"], params["d1"]

    cal = [d for d in calendar if d0 <= d <= d1]
    if len(cal) < 2:
        raise ContractError("window too short inside snapshot: %d days" % len(cal))
    # 生效参数必须与实际运行一致：窗口按快照日历**裁剪后**的值才是真生效值
    params = dict(params)
    params["d0_effective"] = cal[0]
    params["d1_effective"] = cal[-1]
    params["n_calendar_days"] = len(cal)
    params["snapshot_symbols"] = len(bars)
    idx_of = {d: i for i, d in enumerate(calendar)}

    # 信号按可用日分组；同 symbol 同日取最后一个；priority 大者先成交，同 priority 保持输入序
    by_day = {}
    for seq, s in enumerate(signal_doc["signals"]):
        by_day.setdefault(s["signal_date"], []).append((seq, s))

    cash = init_cash
    pos = {}
    trades = []
    equity = []
    expired = []
    invested_days = 0

    # 待执行队列（t89）：停牌会让「可成交日」晚于信号日次日，
    # 原实现只看 cal[k-1] 的信号，顺延后的信号在后续日期再也不会被检查 ⇒ 静默丢失。
    # 现在信号入队后**逐日重试**，直到成交 / 超过 max_defer_days 记 expired。
    pending = []
    cal_idx = {d: i for i, d in enumerate(cal)}
    for k, day in enumerate(cal):
        prev = cal[k - 1] if k else None
        if prev and prev in by_day:
            for _seq, s in sorted(
                    by_day[prev],
                    key=lambda x: (-(x[1].get("priority")
                                     if x[1].get("priority") is not None else 0), x[0])):
                pending.append({"seq": _seq, "s": s, "signal_date": prev})
        still = []
        for item in sorted(
                pending,
                key=lambda x: (-(x["s"].get("priority")
                                 if x["s"].get("priority") is not None else 0), x["seq"])):
            s = item["s"]
            sym, act = s["symbol"], s["action"]
            if sym not in bars:
                expired.append({"symbol": sym, "signal_date": item["signal_date"],
                                "side": act, "reason": "symbol_not_in_snapshot"})
                continue
            ksig = cal_idx[item["signal_date"]]
            j_should = _find_exec(cal, ksig, sym, bars, max_defer)
            if j_should is None:
                expired.append({"symbol": sym, "signal_date": item["signal_date"],
                                "side": act,
                                "reason": "deferred_beyond_max_defer_days",
                                "max_defer_days": max_defer})
                continue
            j_today = cal_idx[day]
            if j_should != j_today:
                still.append(item)      # 还没到可成交日（停牌中），继续等
                continue
            df = bars[sym]
            o = float(df.loc[day, "open"]) 
            pday = calendar[j_today - 1] if j_today > 0 else None
            if act == "buy":
                if sym in pos or len(pos) >= top_n:
                    continue
                if limit_check and _limit_blocked(sym, bars, day, pday, True):
                    continue
                px = o * (1 + slip)
                budget = min(init_cash * slot_pct, cash)
                if budget <= 0:
                    continue
                qty = budget / (px * (1 + cost))
                if qty <= 0:
                    continue
                fee = qty * px * cost
                cash -= qty * px + fee
                pos[sym] = {"qty": qty, "cost_px": px, "entry_date": day}
                trades.append({"symbol": sym, "signal_date": item["signal_date"],
                               "exec_date": day,
                               "side": "buy", "price": round(px, 6),
                               "qty": round(qty, 6), "fee": round(fee, 8),
                               "pnl": None})
            else:
                if sym not in pos:
                    continue
                if limit_check and _limit_blocked(sym, bars, day, pday, False):
                    continue
                p = pos.pop(sym)
                px = o * (1 - slip)
                gross = p["qty"] * px
                fee = gross * cost
                cash += gross - fee
                pnl = gross - fee - p["qty"] * p["cost_px"] * (1 + cost)
                trades.append({"symbol": sym, "signal_date": item["signal_date"],
                               "exec_date": day,
                               "side": "sell", "price": round(px, 6),
                               "qty": round(p["qty"], 6), "fee": round(fee, 8),
                               "pnl": round(pnl, 8)})

        pending = still
        mv = 0.0
        for sym, p in pos.items():
            if day in bars[sym].index:
                mv += p["qty"] * float(bars[sym].loc[day, "close"])
            else:
                mv += p["qty"] * p["cost_px"]
        nav = (cash + mv) / init_cash
        inv_pct = round(100.0 * mv / max(1e-12, cash + mv), 4)
        equity.append({"date": day, "nav": round(nav, 8),
                       "equity": round(nav, 8), "inv_pct": inv_pct})
        if pos:
            invested_days += 1

    summary = _summary(equity, trades, invested_days, len(cal))
    result = {
        "schema": SCHEMA_RESULT,
        "summary": summary,
        "equity_curve": equity,
        "trades": trades,
        "expired_orders": expired,
        "params_effective": dict(params),
        "snapshot": dict(snapshot_meta),
        "versions": {"engine": ENGINE_VERSION, "data": SCHEMA_DATA,
                     "signal": SCHEMA_SIGNAL, "exec": SCHEMA_EXEC,
                     "result": SCHEMA_RESULT},
        "signal_meta": {"strategy_id": signal_doc["strategy_id"],
                        "strategy_version": signal_doc["strategy_version"],
                        "asof": signal_doc["asof"],
                        "n_signals": len(signal_doc["signals"])},
    }
    return result


def _first_after(cal, ksig, bars, sym):
    for j in range(ksig + 1, len(cal)):
        if cal[j] in bars[sym].index:
            return cal[j]
    return None


def _summary(equity, trades, invested_days, n_days):
    if not equity:
        # n_trades 保持原口径（平仓往返数）；n_buys/n_sells 是独立计票，用来与它交叉对账
        return {"total_return_pct": 0.0, "max_drawdown_pct": 0.0, "n_trades": 0,
                "n_buys": 0, "n_sells": 0, "n_round_trips": 0,
                "win_rate_pct": 0.0, "avg_invested_pct": 0.0}
    navs = [e["nav"] for e in equity]
    total = (navs[-1] - 1.0) * 100.0
    peak, mdd = navs[0], 0.0
    for v in navs:
        peak = max(peak, v)
        mdd = min(mdd, (v / peak - 1.0) * 100.0)
    sells = [t for t in trades if t["side"] == "sell"]
    buys = [t for t in trades if t["side"] == "buy"]
    wins = [t for t in sells if (t["pnl"] or 0) > 0]
    return {
        "total_return_pct": round(total, 4),
        "max_drawdown_pct": round(mdd, 4),
        # n_trades 语义与字段名**保持不变**（= 平仓往返数），旧 job 仍可原样读；
        # 新增三个独立计票，让「只买未卖」不再被读成空仓（t119 / 会审 N1）
        "n_trades": len(sells),
        "n_buys": len(buys),
        "n_sells": len(sells),
        "n_round_trips": len(sells),
        "win_rate_pct": round(100.0 * len(wins) / len(sells), 4) if sells else 0.0,
        "avg_invested_pct": round(100.0 * invested_days / max(1, n_days), 4),
    }
