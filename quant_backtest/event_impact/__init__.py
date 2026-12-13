# -*- coding: utf-8 -*-
"""事件影响研究引擎（event/v1）：可知时点、asof、对照组、覆盖率。

与既有 `quant_backtest/event_study.py` 的边界（2026-12-13 t93）：
- **复用概念**：T0 语义（事件日 → 可见首日，`pit_visibility.resolve_lag_days`）、
  `market_ew` 等权市场基准、`pit_t0(days, event_d, lag)`（event_study.py:385-390）。
- **不复用实现**：`EventStudy._window_rets`（:253-272）按标的自身日历滑动窗口、
  `_bench_rets`（:273-309）按**全市场池化**算基准，二者都假定「事件日 + 固定 lag 个交易日」
  且**没有时刻概念** —— 无法表达「18:00 发布」与「08:00 发布」的差别。
  本包改为**逐事件、带时区的可知时点**：anchor = 开市时刻严格晚于 known_at 的首个交易日。
- **不碰**仓内历史事件库与真实价格目录：只接受调用方传入的快照目录。

研究结论一律标 `event_study`（非交易收益），不假设可成交。
"""
from .contracts import (BENCHMARK_VERSION, ENGINE_VERSION, SCHEMA_EVENT,
                        SCHEMA_RESULT, ContractError)
from .engine import run_event_study

__all__ = ["run_event_study", "ContractError", "SCHEMA_EVENT", "SCHEMA_RESULT",
           "ENGINE_VERSION", "BENCHMARK_VERSION"]
