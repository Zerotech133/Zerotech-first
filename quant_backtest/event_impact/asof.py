# -*- coding: utf-8 -*-
"""可知时点 → 研究锚点（anchor）。核心防前视逻辑。

**anchor 定义**：开盘时刻**严格晚于** `effective_at` 的首个交易日。
- 08:00 发布（早于 09:30 开盘）⇒ anchor = 当日（当日开盘已在信息发布之后）
- 10:00 发布（盘中）  ⇒ anchor = 次日（不假设盘中可成交）
- 18:00 发布（盘后）  ⇒ anchor = 次日（**绝不把当日收盘当信号**）
- 周末/节假日发布      ⇒ anchor = 下一个交易日

收益一律以 **anchor 当日收盘** 为基准向后算（T+n = close[anchor+n]/close[anchor] − 1），
所以「发布当日收盘」永远只可能作为**某条路径的终点**，不会作为信号起点。
"""
from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

OPEN_TIME = time(9, 30)
CLOSE_TIME = time(15, 0)


def market_open_dt(day, tz_name, at=OPEN_TIME):
    """'YYYYMMDD' + IANA 时区 → 带时区的开盘时刻。"""
    tz = ZoneInfo(tz_name)
    d = datetime.strptime(day, "%Y%m%d")
    return datetime(d.year, d.month, d.day, at.hour, at.minute, tzinfo=tz)


def to_market_tz(dt, tz_name):
    return dt.astimezone(ZoneInfo(tz_name))


def resolve_anchor(calendar, effective_at, tz_name, open_at=OPEN_TIME):
    """返回 (anchor_day|None, rule_str)。

    rule 取值：`same_day_open_after_publish`（当日开盘在发布之后）
             / `next_session_open`（当日开盘在发布之前或当日非交易日）。
    """
    local = to_market_tz(effective_at, tz_name)
    for day in calendar:                      # calendar 已升序
        if market_open_dt(day, tz_name, open_at) > local:
            same_day = (day == local.strftime("%Y%m%d"))
            return day, ("same_day_open_after_publish" if same_day
                         else "next_session_open")
    return None, "no_session_after_known"


def shift_sessions(calendar, day, n):
    """从 day 起向后数 n 个交易日；不足则 None。"""
    try:
        i = calendar.index(day)
    except ValueError:
        return None
    j = i + n
    return calendar[j] if 0 <= j < len(calendar) else None
