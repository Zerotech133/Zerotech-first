# -*- coding: utf-8 -*-
"""信号层：外部信号 JSON 的读写 + 一条**纯行情**示例策略（ma_cross）。

为什么要自带示例策略：证明接入面不绑死 chanlun/double_knife。
ma_cross 只用收盘价，与缠论、双刀、评分、中枢全部无关。
"""
from __future__ import annotations

import json

from .contracts import ContractError, SCHEMA_SIGNAL, validate_signal_doc


def load_signal_file(path):
    fp = path
    try:
        doc = json.load(open(fp, encoding="utf-8"))
    except Exception as exc:
        raise ContractError("cannot read signal file: %s" % exc)
    return validate_signal_doc(doc)


def build_ma_cross(snapshot_bars, calendar, fast=5, slow=20, asof=None,
                   strategy_version="1"):
    """双均线示例策略：fast 上穿 slow → buy；下穿 → sell。

    **无前视**：第 i 日收盘才能算出第 i 日的均线，因此信号 `signal_date=cal[i]`，
    执行由 engine 放到 cal[i+1] 开盘。
    """
    if fast >= slow:
        raise ContractError("ma_cross requires fast < slow")
    asof = asof or (calendar[-1] if calendar else None)
    if not asof:
        raise ContractError("empty calendar")

    idx = {d: i for i, d in enumerate(calendar)}
    signals = []
    for sym in sorted(snapshot_bars):
        df = snapshot_bars[sym]
        closes = df["close"]
        days = [d for d in calendar if d in closes.index]
        if len(days) < slow + 1:
            continue
        vals = [float(closes[d]) for d in days]
        for i in range(slow, len(days)):
            d = days[i]
            if d > asof:
                break
            f_now = sum(vals[i - fast + 1:i + 1]) / fast
            s_now = sum(vals[i - slow + 1:i + 1]) / slow
            f_prev = sum(vals[i - fast:i]) / fast
            s_prev = sum(vals[i - slow:i]) / slow
            if f_prev <= s_prev and f_now > s_now:
                signals.append({"symbol": sym, "signal_date": d, "action": "buy"})
            elif f_prev >= s_prev and f_now < s_now:
                signals.append({"symbol": sym, "signal_date": d, "action": "sell"})
    doc = {
        "schema": SCHEMA_SIGNAL,
        "strategy_id": "ma_cross",
        "strategy_version": str(strategy_version),
        "asof": asof,
        "signals": signals,
        "generator": {"kind": "ma_cross", "fast": int(fast), "slow": int(slow),
                      "price_field": "close", "uses_chanlun": False},
    }
    return validate_signal_doc(doc)


REGISTRY = {
    "ma_cross": build_ma_cross,
}


def ensure_strategy(strategy_id):
    fn = REGISTRY.get(strategy_id)
    if fn is None:
        raise ContractError("unknown strategy_id %r（已注册：%s）"
                            % (strategy_id, ",".join(sorted(REGISTRY))))
    return fn
