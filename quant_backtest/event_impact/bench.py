# -*- coding: utf-8 -*-
"""对照组基准：market_ew/v1 —— 快照内**等权**、同锚同窗。

为什么不做加权/行业中性（本期）：
- 快照只有价格，没有市值与行业分类。任何「市值加权」都得外部数据，
  而外部数据的 as-of 一致性无法在本包内证明 —— 那会引入新的前视。
- 所以本期只做 `market_ew/v1`，并在结果里显式写版本串；要升级基准就换版本号，
  不允许在同一版本号下悄悄换口径。
"""
from __future__ import annotations

from .contracts import BENCHMARK_VERSION, UNKNOWN


def bench_return(bars, anchor, horizon, min_members=2):
    """等权市场收益：对**anchor 与 anchor+h 都有价**的标的最简单收益取均值。

    成员数 < `min_members`（默认 2）即视为**没有对照组** → unknown：
    单标的快照里「市场」等于该标的自己，算出来的超额恒为 0，那不是对照组而是同义反复。
    """
    target = None
    for sym, series in bars.items():
        if anchor in series:
            cal = sorted(series)
            i = cal.index(anchor)
            if i + horizon < len(cal):
                target = cal[i + horizon]
            break
    if target is None:
        return {"value": UNKNOWN, "n_used": 0, "version": BENCHMARK_VERSION,
                "reason": "beyond_snapshot"}

    rets = []
    for sym, series in bars.items():
        a, b = series.get(anchor), series.get(target)
        if a is None or b is None or a <= 0:
            continue
        rets.append(b / a - 1.0)
    if len(rets) < min_members:
        return {"value": UNKNOWN, "n_used": len(rets), "version": BENCHMARK_VERSION,
                "reason": "no_benchmark_members"}
    return {"value": sum(rets) / len(rets), "n_used": len(rets),
            "version": BENCHMARK_VERSION, "reason": "ok"}
