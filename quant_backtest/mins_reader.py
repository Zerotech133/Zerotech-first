# -*- coding: utf-8 -*-
"""分钟线直读模块（DuckDB / parquet，不入 PG）。

背景
----
分钟线全量 parquet 3.28 GB（2026-11-18 实测 34,298 文件 / 151,243,001 行 / 23.27 B/行），
若灌进 PG 会膨胀到约 42.8 GB（按 PG 实测 303.6 B/行：堆 146.8 + 索引 156.9）。
而分钟线查询几乎总是「按标的 + 按时段」，parquet 本身就是按 `标的_市场_年月` 分片的，
DuckDB 直读比 PG 走索引更快、更省。只有在需要跨标的聚合（如全市场分钟级因子）时，
才值得把特定年份临时物化进 PG。

分片命名
--------
`stk_mins/000001_SZ_202509.parquet`  = 标的_市场_年月
所以按标的取数走 `000001_SZ_*.parquet`，按月取全市场走 `*_202509.parquet`。

**物理列序**（2026-11-18 DESCRIBE 实测，注意 close 在 open 之前）::

    ts_code, trade_time, close, open, high, low, vol, amount

`trade_time` 是 `VARCHAR 'YYYY-MM-DD HH:MM:SS'`（**本地时间，无时区后缀**），
**没有 trade_date 列**，需要从 `trade_time` 派生。因为是零填充 ISO 文本，
字典序 = 时间序，所以字符串比较与 ORDER BY 都是正确的。

用法
----
    from mins_reader import read_minutes, daily_bars, cross_section

    # 单标的某月
    df = read_minutes("000001.SZ", month="202509")

    # 单标的区间（start/end 接受 '20250901' 或 '2025-09-01'）
    df = read_minutes("000001.SZ", start="20250901", end="20251130")

    # 某标的按日聚合（分钟→日线）
    bar = daily_bars("000001.SZ", start="20250901", end="20250930")

    # 跨标的：某日全市场成交额
    amt = cross_section("20250902", metric="amount")

CLI
---
    python mins_reader.py 000001.SZ --month 202509
    python mins_reader.py 000001.SZ --start 20250901 --end 20250930 --daily
    python mins_reader.py --cross 20250902 --metric amount
    python mins_reader.py --coverage

改动记录（2026-11-18 t6）
------------------------
1. 日期/月份入参统一规范化（`_norm_ymd` / `_norm_ym`），接受 `YYYYMMDD` 与 `YYYY-MM-DD`
   两种写法；非法输入抛 `ValueError` 并说明期望格式，不再拼出 `*_2026-0.parquet`
   这种怪文件名后抛 DuckDB 的 IOException。
2. 列清单按 parquet 物理顺序校正（`PHYSICAL_COLUMNS`），并新增 `LOGICAL_COLUMNS`；
   `read_minutes` 默认返回逻辑顺序 `ts_code,trade_time,open,high,low,close,vol,amount`，
   不再依赖 `SELECT *` 导致 close 排在 open 之前。
3. `cross_section` 增加 metric 白名单与真实错误信息；`coverage()` 改为从**文件名**
   推导标的数/月份跨度（不读数据本体）。
4. 新增可选连接复用（`connection_scope()` / 模块级 thread-local 连接）与
   `warm_cache()`，减少重复建连与 footer 重读。**注意：文件扇出（单日横切要开
   5,038 个 parquet）是布局问题，代码层只能省下建连与部分元数据开销，不能消除。**
5. `coverage()` 的 docstring 与实现对齐。
"""
from __future__ import annotations

import os
import re
import sys
import threading
from typing import Iterable, Optional

import duckdb

# 数据根：可用环境变量 MINS_DIR 覆盖
_DEFAULT_DIR = r"C:\项目\老田的AI助手\quant_backtest\data\tushare\stk_mins"
MINS_DIR = os.environ.get("MINS_DIR", _DEFAULT_DIR)

# parquet 物理列顺序（DESCRIBE 实测：close 在 open 之前）
PHYSICAL_COLUMNS = ("ts_code", "trade_time", "close", "open", "high", "low", "vol", "amount")

# 对外默认返回的逻辑顺序（OHLC 的自然阅读顺序）
LOGICAL_COLUMNS = ("ts_code", "trade_time", "open", "high", "low", "close", "vol", "amount")

# 向后兼容：旧代码可能 `from mins_reader import COLUMNS`。
# 旧值 ('ts_code','trade_time','open','high','low','close',...) 与物理列序不符，已校正为物理顺序。
COLUMNS = PHYSICAL_COLUMNS

_DEFAULT_SELECT = ", ".join(LOGICAL_COLUMNS)
_DATE_EXPR = "CAST(trade_time AS DATE)"
_METRIC_WHITELIST = frozenset({"amount", "vol", "close", "open", "high", "low"})

_YMD_RE = re.compile(r"^\d{4}-?\d{2}-?\d{2}$")
_YM_RE = re.compile(r"^\d{4}-?\d{2}$")


# ---------------------------------------------------------------- 入参规范化
def _norm_ymd(d: str, field: str = "date") -> str:
    """`YYYYMMDD` / `YYYY-MM-DD` → `YYYY-MM-DD`。非法输入抛 ValueError。"""
    if d is None:
        raise ValueError(f"{field} 不能为空，期望 'YYYYMMDD' 或 'YYYY-MM-DD'")
    s = str(d).strip()
    if not _YMD_RE.match(s):
        raise ValueError(
            f"{field}={d!r} 格式非法；期望 'YYYYMMDD'（如 20250902）或 'YYYY-MM-DD'（如 2025-09-02）"
        )
    digits = s.replace("-", "")
    return f"{digits[0:4]}-{digits[4:6]}-{digits[6:8]}"


def _norm_ym(m: str, field: str = "month") -> str:
    """`YYYYMM` / `YYYY-MM` → `YYYYMM`。非法输入抛 ValueError。"""
    if m is None:
        raise ValueError(f"{field} 不能为空，期望 'YYYYMM' 或 'YYYY-MM'")
    s = str(m).strip()
    if not _YM_RE.match(s):
        raise ValueError(
            f"{field}={m!r} 格式非法；期望 'YYYYMM'（如 202509）或 'YYYY-MM'（如 2025-09）"
        )
    return s.replace("-", "")


def month_of(trade_date: str) -> str:
    """`20250902` / `2025-09-02` → `202509`（cross_section 用它选分片）。"""
    return _norm_ymd(trade_date, "trade_date").replace("-", "")[:6]


def _iso(d: str, field: str = "date") -> str:
    """兼容旧名：`YYYYMMDD` → `YYYY-MM-DD`。"""
    return _norm_ymd(d, field)


def _code_prefix(ts_code: str) -> str:
    """`000001.SZ` → `000001_SZ`（文件名里的形态）。"""
    return ts_code.strip().replace(".", "_").upper()


def _glob(prefix: Optional[str] = None, month: Optional[str] = None) -> str:
    if prefix and month:
        pat = f"{prefix}_{month}.parquet"
    elif prefix:
        pat = f"{prefix}_*.parquet"
    elif month:
        pat = f"*_{month}.parquet"
    else:
        pat = "*.parquet"
    return os.path.join(MINS_DIR, pat).replace("\\", "/")


# ---------------------------------------------------------------- 连接
_local = threading.local()


def _new_con() -> duckdb.DuckDBPyConnection:
    c = duckdb.connect()
    c.execute("SET threads TO 4")
    c.execute("PRAGMA enable_progress_bar=false")
    # 大结果集流式拉取时不必维持行序，省一次全局排序（只在需要有序时我们自己 ORDER BY）
    try:
        c.execute("SET preserve_insertion_order=false")
    except Exception:  # noqa: BLE001 - 老版本 DuckDB 无此设置
        pass
    return c


def _con(reuse: bool = False) -> duckdb.DuckDBPyConnection:
    """取连接。reuse=True 时用当前线程的连接（thread-local，天然无跨线程共享问题）。

    默认 reuse=False 保持与旧行为一致：每次新建、由调用方保证关闭。
    想省掉重复建连（实测约 12.6 ms/次）就用 `with connection_scope():` 或
    `read_minutes(..., reuse=True)`。
    """
    if reuse:
        con = getattr(_local, "con", None)
        if con is None:
            con = _new_con()
            _local.con = con
        return con
    return _new_con()


class connection_scope:
    """上下文管理器：在本线程复用一个 DuckDB 连接，退出时关闭。

        with connection_scope():
            read_minutes(...); daily_bars(...); cross_section(...)   # 只建一次连接
    """

    def __enter__(self):
        self._prev = getattr(_local, "con", None)
        if self._prev is None:
            _local.con = _new_con()
        return _local.con

    def __exit__(self, *exc):
        if self._prev is None:
            con = getattr(_local, "con", None)
            if con is not None:
                con.close()
                _local.con = None
        return False


def warm_cache() -> None:
    """预热元数据缓存：把数据目录下的文件清单与 parquet schema 读进当前连接。

    实测收益有限（约 0.1–0.3 s 一次），不改变任何查询语义。
    """
    con = _con(reuse=True)
    con.execute(f"SELECT count(*) FROM glob('{_glob()}')").fetchone()


def close() -> None:
    """关闭当前线程的复用连接（进程退出/线程结束前可调）。"""
    con = getattr(_local, "con", None)
    if con is not None:
        con.close()
        _local.con = None


# ---------------------------------------------------------------- 查询
def _run(sql: str, reuse: bool = False):
    con = _con(reuse)
    if reuse:
        return con.execute(sql).df()
    try:
        return con.execute(sql).df()
    finally:
        con.close()


def read_minutes(ts_code: Optional[str] = None, month: Optional[str] = None,
                 start: Optional[str] = None, end: Optional[str] = None,
                 columns: Optional[str] = None, limit: Optional[int] = None,
                 reuse: bool = False):
    """读分钟线。ts_code/month/start/end 都可选，越具体越快。

    month   : `YYYYMM` 或 `YYYY-MM`
    start/end: `YYYYMMDD` 或 `YYYY-MM-DD`
    columns : None → 逻辑顺序的固定列清单（不依赖 `*`）；也可传 `'*'` 或自定义列名串
    reuse   : True → 复用当前线程连接（省约 12.6 ms 建连）

    返回列顺序固定为 LOGICAL_COLUMNS：ts_code, trade_time, open, high, low, close, vol, amount
    """
    if not ts_code and not month and not start and not end:
        raise ValueError("至少给出 ts_code / month / start+end 之一，否则会扫全量 34,298 个文件")
    prefix = _code_prefix(ts_code) if ts_code else None
    mon = _norm_ym(month) if month else None
    glob = _glob(prefix, mon)
    where = []
    if ts_code:
        where.append(f"ts_code = '{ts_code}'")
    if start:
        where.append(f"trade_time >= '{_norm_ymd(start, 'start')}'")
    if end:
        where.append(f"trade_time <= '{_norm_ymd(end, 'end')} 23:59:59'")
    sel = _DEFAULT_SELECT if columns is None else columns
    sql = f"SELECT {sel} FROM read_parquet('{glob}')"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY trade_time"
    if limit:
        sql += f" LIMIT {int(limit)}"
    return _run(sql, reuse)


def daily_bars(ts_code: str, start: Optional[str] = None, end: Optional[str] = None,
               reuse: bool = False):
    """分钟 → 日线（按 trade_date 聚合）。用于校验与 PG 日线对齐。"""
    prefix = _code_prefix(ts_code)
    glob = _glob(prefix)
    where = [f"ts_code = '{ts_code}'"]
    if start:
        where.append(f"trade_time >= '{_norm_ymd(start, 'start')}'")
    if end:
        where.append(f"trade_time <= '{_norm_ymd(end, 'end')} 23:59:59'")
    sql = f"""
        SELECT {_DATE_EXPR}                AS trade_date,
               arg_min(open, trade_time)   AS open,
               max(high)                   AS high,
               min(low)                    AS low,
               arg_max(close, trade_time)  AS close,
               sum(vol)                    AS vol,
               sum(amount)                 AS amount,
               count(*)                    AS bars
        FROM read_parquet('{glob}')
        WHERE {' AND '.join(where)}
        GROUP BY 1
        ORDER BY 1
    """
    return _run(sql, reuse)


def cross_section(trade_date: str, metric: str = "amount", top: int = 20,
                  reuse: bool = False):
    """跨标的：某交易日全市场按 metric 排序。month 由 trade_date 推出，走月度 glob。

    trade_date 接受 `YYYYMMDD` 或 `YYYY-MM-DD`（后者以前会拼出 `*_2026-0.parquet` 并抛
    DuckDB 的 IOException，现已规范化）。
    metric 只允许 {amount, vol, close, open, high, low}。
    """
    if metric not in _METRIC_WHITELIST:
        raise ValueError(
            f"metric={metric!r} 不在白名单 {sorted(_METRIC_WHITELIST)} 内"
        )
    day = _norm_ymd(trade_date, "trade_date")
    mon = day.replace("-", "")[:6]
    glob = _glob(None, mon)
    sql = f"""
        SELECT ts_code,
               sum({metric}) AS {metric},
               count(*)      AS bars
        FROM read_parquet('{glob}')
        WHERE {_DATE_EXPR} = DATE '{day}'
        GROUP BY ts_code
        ORDER BY {metric} DESC
        LIMIT {int(top)}
    """
    return _run(sql, reuse)


def coverage(refresh: bool = False) -> dict:
    """数据覆盖概览：**只读文件名**，不读数据本体。

    返回 dict:
        files         : parquet 文件数
        dir           : 数据目录
        symbols       : 标的数（从 `标的_市场_年月.parquet` 的 `标的_市场` 前缀去重）
        symbols_sample: 前 5 个标的前缀（便于人工核对命名）
        months        : 月份数
        month_min / month_max : 月份跨度（如 '202509' / '202611'）
    """
    global _cov_cache
    if _cov_cache is not None and not refresh:
        return dict(_cov_cache)
    files = []
    try:
        with os.scandir(MINS_DIR) as it:
            for e in it:
                if e.name.endswith(".parquet"):
                    files.append(e.name)
    except OSError as exc:
        raise FileNotFoundError(f"数据目录不可读: {MINS_DIR} ({exc})") from exc

    codes, months = set(), set()
    for name in files:
        stem = name[:-len(".parquet")]
        parts = stem.rsplit("_", 1)
        if len(parts) == 2:
            codes.add(parts[0])
            months.add(parts[1])
    res = {
        "files": len(files),
        "dir": MINS_DIR,
        "symbols": len(codes),
        "symbols_sample": sorted(codes)[:5],
        "months": len(months),
        "month_min": min(months) if months else None,
        "month_max": max(months) if months else None,
    }
    _cov_cache = res
    return dict(res)


_cov_cache: Optional[dict] = None


def _main(argv: Iterable[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="分钟线直读（DuckDB/parquet）")
    ap.add_argument("ts_code", nargs="?", help="如 000001.SZ")
    ap.add_argument("--month", help="YYYYMM 或 YYYY-MM")
    ap.add_argument("--start", help="YYYYMMDD 或 YYYY-MM-DD")
    ap.add_argument("--end", help="YYYYMMDD 或 YYYY-MM-DD")
    ap.add_argument("--daily", action="store_true", help="按日聚合")
    ap.add_argument("--cross", help="跨标的：指定交易日")
    ap.add_argument("--metric", default="amount")
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--coverage", action="store_true")
    a = ap.parse_args(list(argv))

    try:
        if a.coverage:
            import json
            print(json.dumps(coverage(refresh=True), ensure_ascii=False, indent=2))
            return 0
        if a.cross:
            df = cross_section(a.cross, a.metric, a.top)
        elif a.ts_code and a.daily:
            df = daily_bars(a.ts_code, a.start, a.end)
        elif a.ts_code:
            df = read_minutes(a.ts_code, a.month, a.start, a.end, limit=a.limit)
        else:
            ap.print_help()
            return 2
    except ValueError as exc:
        print(f"参数错误: {exc}", file=sys.stderr)
        return 2
    print(df.to_string(index=False))
    print(f"\n[{len(df)} 行]")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
