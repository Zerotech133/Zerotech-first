# -*- coding: utf-8 -*-
"""v2_bar_minute 读取器可用性测试（t8 堵口配套）。

背景
----
``PostgresBarSource`` 的 SELECT 曾多引用 ``close_at / available_at / closed /
adjustment / quality`` 五列。这五列在 ``v2_bar_minute`` 里**从未存在**
（V2 迁移 ``0003_bar_minute``（2026-08-18）只建了 14 列，全库 information_schema 亦无），
所以每次查询必然 ``UndefinedColumn``，整个读取器不可用 —— 且因为错误被包成
``SourceReadError`` 再静默降级，很长时间没人发现。

本文件钉住三件事：

1. **SQL 只引用真实存在的列**（回归防护，防止有人再把不存在的列加回来）
2. **缺可用性证据时诚实降级**：``quality="availability_estimated"``、
   ``close_at/available_at=None``、``closed=False``、``adjustment="none"``
   —— 不臆造「可用时间」
3. **能对真库跑通一次只读查询**；库不可达则 skip（不把 CI 变成必须连库）
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bar_sources as bs  # noqa: E402
from bar_dto import BarQuery  # noqa: E402

# v2_bar_minute 的真实列（迁移 0003_bar_minute + 线上 information_schema 实测一致）
REAL_COLUMNS = {
    "id", "instrument_id", "market", "symbol", "bar_time", "trade_date",
    "open", "high", "low", "close", "volume", "turnover", "source", "created_at",
}
PHANTOM_COLUMNS = ("close_at", "available_at", "closed", "adjustment", "quality")

ENV_LOCAL = Path(r"C:\项目\zhice-os-v2-windows-20260920\code\.env.local")


def _query(start, end, as_of=None):
    return BarQuery(start=start, end=end, as_of=as_of or end)


# ---------------------------------------------------------------- ① 列名回归防护
def test_sql_does_not_reference_phantom_columns():
    """SQL 不得引用那 5 个从未存在的列（这就是当初把读取器打死的原因）。"""
    sql = bs.V2_MINUTE_SQL.lower()
    for name in PHANTOM_COLUMNS:
        # 用词边界匹配，避免 available_at 命中 available 之类误判
        assert f" {name} " not in f" {sql} ", f"SQL 里仍出现不存在的列 {name}"
        assert f",{name}" not in sql and f"{name}," not in sql, f"SQL 里仍出现 {name}"


def test_sql_references_all_declared_columns():
    """V2_MINUTE_SQL 覆盖 V2_BAR_MINUTE_COLUMNS 里的每一列，且都属真实结构。"""
    sql = bs.V2_MINUTE_SQL
    for name in bs.V2_BAR_MINUTE_COLUMNS:
        assert name in sql, f"SQL 缺列 {name}"
        assert name in REAL_COLUMNS, f"声明的列 {name} 不在真实结构里"


def test_declared_columns_are_subset_of_real_schema():
    assert set(bs.V2_BAR_MINUTE_COLUMNS) <= REAL_COLUMNS
    assert not (set(bs.V2_BAR_MINUTE_COLUMNS) & set(PHANTOM_COLUMNS))


# ---------------------------------------------------------------- ② 诚实降级
class _FakeCursor:
    def __init__(self, rows, description):
        self._rows = rows
        self.description = [(name, None, None, None, None, None, None) for name in description]
        self.executed = None

    def execute(self, sql, params=None):
        self.executed = (sql, params)

    def fetchall(self):
        return list(self._rows)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor
        self.closed = False

    def cursor(self):
        return self._cursor

    def close(self):
        self.closed = True


def test_missing_availability_columns_degrade_honestly():
    """无 close_at/available_at 时：Bar 仍可构造，quality 标为 availability_estimated。"""
    desc = ["trade_time", "open", "high", "low", "close", "vol", "amount", "symbol"]
    rows = [
        (datetime(2026, 9, 18, 1, 30, tzinfo=timezone.utc), 11.68, 11.70, 11.66, 11.69, 1000, 1169000, "000001.SZ"),
        (datetime(2026, 9, 18, 1, 31, tzinfo=timezone.utc), 11.69, 11.72, 11.68, 11.71, 2000, 2342000, "000001.SZ"),
    ]
    cursor = _FakeCursor(rows, desc)
    conn = _FakeConn(cursor)
    src = bs.PostgresBarSource(lambda: conn)

    q = _query(datetime(2026, 9, 18, 1, 0, tzinfo=timezone.utc),
               datetime(2026, 9, 18, 2, 0, tzinfo=timezone.utc))
    bars = src.read(q, "000001.SZ", "CN")

    assert len(bars) == 2
    assert bars[0].dt == datetime(2026, 9, 18, 1, 30, tzinfo=timezone.utc)
    assert bars[0].close_at is None          # 表里没有这个字段，不臆造
    assert bars[0].available_at is None
    assert bars[0].closed is False
    assert bars[0].adjustment == "none"
    assert bars[0].quality == "availability_estimated"
    assert bars[0].o == 11.68 and bars[0].c == 11.69
    assert conn.closed is True               # 连接被关闭
    # 参数顺序：market, symbol, start, end
    assert cursor.executed[1][0] == "CN" and cursor.executed[1][1] == "000001.SZ"


def test_undefined_column_surfaces_as_source_read_error():
    """真出现缺列错误时必须上抛 SourceReadError（不能静默变空数据）。"""

    class _Boom(_FakeCursor):
        def execute(self, sql, params=None):
            raise RuntimeError('column "close_at" does not exist')

    src = bs.PostgresBarSource(lambda: _FakeConn(_Boom([], [])))
    q = _query(datetime(2026, 9, 18, 1, 0, tzinfo=timezone.utc),
               datetime(2026, 9, 18, 2, 0, tzinfo=timezone.utc))
    with pytest.raises(bs.SourceReadError, match="close_at"):
        src.read(q, "000001.SZ", "CN")


def test_requires_start_and_end():
    src = bs.PostgresBarSource(lambda: _FakeConn(_FakeCursor([], [])))
    with pytest.raises(bs.SourceReadError, match="start and end"):
        src.read(BarQuery(), "000001.SZ", "CN")


# ---------------------------------------------------------------- ③ 真库只读可用性
def _dsn():
    if not ENV_LOCAL.exists():
        return None
    for line in ENV_LOCAL.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("DB_MAIN_URL=") and "=" in line:
            dsn = line.split("=", 1)[1].strip().strip('"').strip("'")
            return dsn.replace("postgresql+psycopg2://", "postgresql://")
    return None


def test_live_read_only_query_returns_rows():
    """对真库跑通一次只读查询（2026-09-18 是时间戳未错位日，09:30 CST 起）。

    只做 SELECT：不开事务写、不改任何行。库不可达则 skip。
    """
    psycopg2 = pytest.importorskip("psycopg2")
    dsn = _dsn()
    if not dsn:
        pytest.skip("未找到 DB_MAIN_URL")
    try:
        probe = psycopg2.connect(dsn, connect_timeout=5)
        probe.close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"真库不可达，跳过：{exc!r}")

    def factory():
        conn = psycopg2.connect(dsn)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SET default_transaction_read_only = on")
        return conn

    src = bs.PostgresBarSource(factory)
    q = _query(datetime(2026, 9, 18, 1, 0, tzinfo=timezone.utc),
               datetime(2026, 9, 18, 3, 0, tzinfo=timezone.utc))
    bars = src.read(q, "000001.SZ", "CN")

    assert len(bars) > 0, "2026-09-18 的 000001.SZ 应当有分钟线"
    first = bars[0]
    assert first.dt.tzinfo is not None
    # 未错位日：首根应是北京 09:30
    cst = first.dt.astimezone(timezone(timedelta(hours=8)))
    assert cst.strftime("%H:%M") == "09:30", f"预期 09:30 CST，实际 {cst}"
    assert first.quality == "availability_estimated"
    assert first.source == "v2_bar_minute"
    assert first.source_trace == ("v2_bar_minute",)
