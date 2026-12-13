# -*- coding: utf-8 -*-
"""可知时点 → 研究锚点（anchor）。核心防前视逻辑。

**口径（2026-12-13 曹操 t92 定稿 `strict_close`，captain 拍板）**：

    signal_date（= 研究锚点 T0）= 第一个「当日收盘 15:00 ≥ effective_at」的交易日
    执行 = 该日的**下一交易日开盘**（由 general_bt 决定，桥不得再 +1）

由此推出：
- 18:00 盘后发布 → T0 = 次日（周五 18:00 → 周一，跨周末）
- 周六 18:00      → T0 = 周一
- 08:00 盘前发布  → T0 = 当日（**但同日开盘不可成交**：general_bt 无当日成交路径）
- 10:00 盘中发布  → T0 = 当日（当日收盘已在事件之后）

收益一律以 **T0 当日收盘**为基准向后算（`T+n = close[T0+n]/close[T0] − 1`），
所以「发布当日收盘」永不作信号起点；同时也**不假设**任何时点可成交。

`first_open_after()` 保留作**对照字段**（最早可成交开盘），只用于算 `extra_lag_trading_days`，
**永不作为 signal_date**。
"""
from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

OPEN_TIME = time(9, 30)
CLOSE_TIME = time(15, 0)
TIMING_POLICY = "strict_close"


def _dt_on(day, tz_name, at):
    tz = ZoneInfo(tz_name)
    d = datetime.strptime(day, "%Y%m%d")
    return datetime(d.year, d.month, d.day, at.hour, at.minute, tzinfo=tz)


def market_open_dt(day, tz_name, at=OPEN_TIME):
    return _dt_on(day, tz_name, at)


def market_close_dt(day, tz_name, at=CLOSE_TIME):
    return _dt_on(day, tz_name, at)


def to_market_tz(dt, tz_name):
    return dt.astimezone(ZoneInfo(tz_name))


def resolve_anchor(calendar, effective_at, tz_name, close_at=CLOSE_TIME):
    """strict_close：第一个「当日收盘 ≥ effective_at」的交易日。

    返回 (anchor_day|None, rule)。rule ∈ {same_day_close_at_or_after_event,
    next_session_close, no_session_after_known}
    """
    local = to_market_tz(effective_at, tz_name)
    for day in calendar:                       # 升序
        if market_close_dt(day, tz_name, close_at) >= local:
            same_day = (day == local.strftime("%Y%m%d"))
            return day, ("same_day_close_at_or_after_event" if same_day
                         else "next_session_close")
    return None, "no_session_after_known"


def first_open_after(calendar, effective_at, tz_name, open_at=OPEN_TIME):
    """最早可成交开盘（对照用，**不是** signal_date）。"""
    local = to_market_tz(effective_at, tz_name)
    for day in calendar:
        if market_open_dt(day, tz_name, open_at) > local:
            return day
    return None


def shift_sessions(calendar, day, n):
    try:
        i = calendar.index(day)
    except ValueError:
        return None
    j = i + n
    return calendar[j] if 0 <= j < len(calendar) else None


def extra_lag_days(calendar, anchor, first_open):
    """signal_date=anchor 走 general_bt（次日开盘）时，比「最早可成交开盘」多延几个交易日。"""
    if anchor is None or first_open is None:
        return None
    try:
        return max(0, calendar.index(anchor) + 1 - calendar.index(first_open))
    except ValueError:
        return None
