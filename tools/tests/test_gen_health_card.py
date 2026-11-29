# -*- coding: utf-8 -*-
"""tools/gen_health_card.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 12 个文件）。

7281 行的健康卡生成器（本仓最大的工具）。它只有 2 条历史修复注释
（L3352 改用 schtasks Last Result、L5953 从快照升级为窗口对比），
所以价值来自它那一批「判读小工具」——这些函数决定卡片上一个数字
是显示真实值、显示「—」、还是干脆判「不可比」。

锁定的判据，按「宁可显示不可比，也不硬算」这条主线分组：

  1. _delta_or_none / _pct_text / _signed_bytes —— 差值与百分比。
     任一侧不是整数就返回 None（不拿 0 冒充「差值为 0」）；
     分母为 0 不算百分比；None 显示为「—」而不是 0。
  2. _adjusted_drift_totals —— 总量扣掉被排除目录。
     **扣成负数就判不可比（None）**：总量字段与 dirs 不自洽时宁可不说。
  3. _is_transient_data_dir / _split_drift_dirs —— 重建瞬态与回滚代不是数据资产
     （2026-10-25 EXEC-R23 假红修复）：*.tmp/*.prev/*.old/__pycache__/.pytest_cache。
  4. _catalog_change —— 四态 same / changed / absent_both / unknown。
     两边都有 sha 才比 sha；都没有文件才 absent_both；其余都是 unknown。
  5. _rate_level —— 利率新鲜度：shibor 日频 >4 黄 >8 红；lpr 历史 >14 黄 >60 红。
     边界是**严格大于**，lag 恰好等于阈值仍是上一档。
  6. _normalize_day / _parse_iso / _as_int / _valid_date_dir —— 输入形态归一。
     _as_int 排除 bool（bool 是 int 子类）；_normalize_day 支持 int/str/ISO/date。
"""
from __future__ import annotations

import datetime as dt
import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import gen_health_card as GH  # noqa: E402


# -------------------------------------------------------------------- _parse_iso
def test_parse_iso_with_offset():
    got = GH._parse_iso("2026-11-29T10:00:00+08:00")
    assert got is not None and got.utcoffset() == dt.timedelta(hours=8)


def test_parse_iso_z_is_same_instant_as_utc():
    """`_parse_iso` 末尾 `.astimezone()` 转成本机时区 —— 所以不比 utcoffset，
    比的是**同一时刻**（2026-11-29T02:00Z 与 10:00+08:00 是同一个瞬间）。
    """
    got = GH._parse_iso("2026-11-29T02:00:00Z")
    assert got is not None
    assert got == dt.datetime(2026, 11, 29, 2, 0, tzinfo=dt.timezone.utc)
    assert got.tzinfo is not None      # 一定带时区（naive 会被补）


def test_parse_iso_naive_gets_local_tz():
    got = GH._parse_iso("2026-11-29T10:00:00")
    assert got is not None and got.tzinfo is not None


@pytest.mark.parametrize("bad", [None, "", "   ", "not-a-date", 123, ["x"], True])
def test_parse_iso_invalid(bad):
    assert GH._parse_iso(bad) is None


def test_parse_iso_strips_whitespace():
    assert GH._parse_iso("  2026-11-29T10:00:00+08:00  ") is not None


# ---------------------------------------------------------------------- _as_int
@pytest.mark.parametrize("v,expect", [
    (0, 0), (42, 42), (-7, -7), ("42", 42), (" 42 ", 42), ("-7", -7), ("0", 0),
])
def test_as_int_accepts(v, expect):
    assert GH._as_int(v) == expect


@pytest.mark.parametrize("bad", [
    True, False,          # ★ bool 是 int 子类，必须排除
    3.9, "3.9", "abc", "", None, [], {},
])
def test_as_int_rejects(bad):
    assert GH._as_int(bad) is None


# -------------------------------------------------------------------- _age_hours
def test_age_hours_none():
    assert GH._age_hours(None, dt.datetime.now()) is None


def test_age_hours_positive():
    now = dt.datetime.now(dt.timezone.utc)
    assert GH._age_hours(now - dt.timedelta(hours=3), now) == 3.0


def test_age_hours_future_is_negative():
    """未来时间给出负数（调用方自己决定要不要夹到 0）。"""
    now = dt.datetime.now(dt.timezone.utc)
    assert GH._age_hours(now + dt.timedelta(hours=2), now) == -2.0


# ----------------------------------------------------------------- _valid_date_dir
@pytest.mark.parametrize("name,expect", [
    ("2026-11-29", True),
    ("1999-01-01", True),
    ("2026-13-01", False),      # 格式对但月份非法
    ("2026-02-30", False),      # 日期不存在
    ("20261129", False),        # 少横线
    ("2026-11-29x", False),
    ("", False),
    ("abc", False),
])
def test_valid_date_dir(name, expect):
    assert GH._valid_date_dir(name) is expect


# ---------------------------------------------------------------- _delta_or_none
def test_delta_two_ints():
    assert GH._delta_or_none(10, 4) == 6
    assert GH._delta_or_none(4, 10) == -6


@pytest.mark.parametrize("a,b", [
    (None, 4), (4, None), ("10", 4), (10, "4"), (3.9, 4),
])
def test_delta_returns_none_when_not_int(a, b):
    """★ 任一侧不是整数就 None —— 不拿 0 冒充「差值为 0」。"""
    assert GH._delta_or_none(a, b) is None


def test_delta_bool_quirk():
    """已知怪行为：isinstance(True, int) 为真，所以 bool 会被当成 1/0 参与运算。

    _as_int 专门排了 bool，但 _delta_or_none 没有。生产上差值的入参来自
    _as_int / 计数读取，不会是 bool，所以不修；锁住是为了将来有人误传时先红。
    """
    assert GH._delta_or_none(True, False) == 1


# -------------------------------------------------------------------- _pct_text
def test_pct_positive():
    assert GH._pct_text(5, 100) == "+5.00%"


def test_pct_negative():
    assert GH._pct_text(-5, 100) == "-5.00%"


def test_pct_zero_denominator_is_none():
    """★ 分母为 0 不算百分比（不是 0%，也不是 inf）。"""
    assert GH._pct_text(5, 0) is None


@pytest.mark.parametrize("d,p", [(None, 100), (5, None), (5, "100")])
def test_pct_invalid_inputs(d, p):
    assert GH._pct_text(d, p) is None


def test_pct_rounds_to_two_decimals():
    assert GH._pct_text(1, 3) == "+33.33%"


# ------------------------------------------------------------------- _signed_bytes
def test_signed_bytes_none_is_dash():
    """★ None 显示「—」而不是 0 B —— 避免把「不知道」画成「没变化」。"""
    assert GH._signed_bytes(None) == "—"


def test_signed_bytes_zero():
    assert GH._signed_bytes(0) == "0 B"


def test_signed_bytes_positive_has_plus():
    got = GH._signed_bytes(1024)
    assert got.startswith("+") and "B" in got


def test_signed_bytes_negative_has_minus():
    got = GH._signed_bytes(-1024)
    assert got.startswith("-") and "B" in got


# -------------------------------------------------------- _is_transient_data_dir
@pytest.mark.parametrize("name", [
    "curated.tmp", "curated.prev", "curated.old",
    "__pycache__", ".pytest_cache",
    "CURATED.TMP", "__PYCACHE__",       # 大小写不敏感
    "  x.tmp  ",                        # 前后空白
])
def test_transient_true(name):
    assert GH._is_transient_data_dir(name) is True


@pytest.mark.parametrize("name", [
    "curated", "daily", "tdx", "shibor", "tmpdir", "previous", "olddata",
])
def test_transient_false(name):
    """只认后缀与固定名 —— 名字里含 tmp/prev/old 的正常目录不能误排除。"""
    assert GH._is_transient_data_dir(name) is False


# ------------------------------------------------------------- _split_drift_dirs
def _manifest(dirs, total_files=None, total_bytes=None):
    m = {"dirs": dirs}
    if total_files is not None:
        m["total_files"] = total_files
    if total_bytes is not None:
        m["total_bytes"] = total_bytes
    return m


def test_split_keeps_normal_excludes_transient():
    m = _manifest({
        "daily": {"files": 10, "bytes": 1000},
        "daily.tmp": {"files": 2, "bytes": 200},
        "__pycache__": {"files": 1, "bytes": 10},
        "catalog.prev": {"files": 3, "bytes": 300},
    })
    kept, excluded = GH._split_drift_dirs(m)
    assert set(kept) == {"daily"}
    assert [e["name"] for e in excluded] == ["__pycache__", "catalog.prev", "daily.tmp"]


def test_split_kind_classification():
    m = _manifest({
        "a.tmp": {"files": 1, "bytes": 1},
        "__pycache__": {"files": 1, "bytes": 1},
        "b.prev": {"files": 1, "bytes": 1},
        "c.old": {"files": 1, "bytes": 1},
    })
    _, excluded = GH._split_drift_dirs(m)
    kinds = {e["name"]: e["kind"] for e in excluded}
    assert kinds["a.tmp"] == "transient"
    assert kinds["__pycache__"] == "cache"
    assert kinds["b.prev"] == "rollback"
    assert kinds["c.old"] == "rollback"


def test_split_empty():
    kept, excluded = GH._split_drift_dirs(_manifest({}))
    assert kept == {} and excluded == []


def test_split_missing_dirs_key():
    assert GH._split_drift_dirs({}) == ({}, [])


# --------------------------------------------------------- _adjusted_drift_totals
def test_adjusted_subtracts_excluded():
    m = _manifest({}, total_files=20, total_bytes=2000)
    ex = [{"name": "a.tmp", "files": 5, "bytes": 500}]
    r = GH._adjusted_drift_totals(m, ex)
    assert r == {"files": 15, "bytes": 1500}


def test_adjusted_no_excluded_passes_through():
    m = _manifest({}, total_files=20, total_bytes=2000)
    assert GH._adjusted_drift_totals(m, []) == {"files": 20, "bytes": 2000}


def test_adjusted_negative_result_becomes_none():
    """★ 扣成负数 = 总量字段与 dirs 不自洽 → 判不可比，不硬算。"""
    m = _manifest({}, total_files=3, total_bytes=100)
    ex = [{"name": "a.tmp", "files": 10, "bytes": 5000}]
    r = GH._adjusted_drift_totals(m, ex)
    assert r["files"] is None
    assert r["bytes"] is None


def test_adjusted_missing_total_is_none():
    r = GH._adjusted_drift_totals(_manifest({}), [{"name": "a", "files": 1, "bytes": 1}])
    assert r == {"files": None, "bytes": None}


def test_adjusted_excluded_with_bad_fields_ignored():
    """excluded 里 files/bytes 不是整数的条目不计入扣减。"""
    m = _manifest({}, total_files=20, total_bytes=2000)
    ex = [{"name": "a", "files": None, "bytes": "很多"}]
    assert GH._adjusted_drift_totals(m, ex) == {"files": 20, "bytes": 2000}


# ----------------------------------------------------------------- _catalog_change
def test_catalog_same_by_sha():
    assert GH._catalog_change({"sha256": "a"}, {"sha256": "a"}) == "same"


def test_catalog_changed_by_sha():
    assert GH._catalog_change({"sha256": "a"}, {"sha256": "b"}) == "changed"


def test_catalog_absent_both():
    """两期都没有 catalog.json —— 这不是漂移，是本来就没有。"""
    assert GH._catalog_change({"present": False}, {"present": False}) == "absent_both"


def test_catalog_changed_by_presence():
    assert GH._catalog_change({"present": True}, {"present": False}) == "changed"
    assert GH._catalog_change({"present": False}, {"present": True}) == "changed"


def test_catalog_unknown_when_both_present_no_sha():
    assert GH._catalog_change({"present": True}, {"present": True}) == "unknown"


def test_catalog_unknown_when_one_side_missing_info():
    assert GH._catalog_change({}, {"present": True}) == "unknown"
    assert GH._catalog_change({"present": False}, {}) == "unknown"


# ------------------------------------------------------------------ _normalize_day
@pytest.mark.parametrize("v,expect", [
    (dt.datetime(2026, 11, 29, 13, 45), "2026-11-29"),
    (dt.date(2026, 11, 29), "2026-11-29"),
    (20261129, "2026-11-29"),
    ("20261129", "2026-11-29"),
    ("2026-11-29", "2026-11-29"),
    ("2026-11-29T13:45:00", "2026-11-29"),
    (" 2026-11-29 ", "2026-11-29"),
])
def test_normalize_day_accepts(v, expect):
    assert GH._normalize_day(v) == expect


@pytest.mark.parametrize("bad", [
    None, "", "abc", "2026-13-01", "2026-02-30", "202611", "1129", 202611,
])
def test_normalize_day_rejects(bad):
    assert GH._normalize_day(bad) is None


# --------------------------------------------------------------- _curated_lag_days
def test_lag_none_when_either_missing():
    assert GH._curated_lag_days(None, 1.0) is None
    assert GH._curated_lag_days(1.0, None) is None


def test_lag_positive_when_raw_newer():
    """原始层比整理层新 2 天 → lag = 2.0。"""
    assert GH._curated_lag_days(200000.0, 200000.0 - 2 * 86400) == 2.0


def test_lag_negative_when_curated_newer():
    """负数 = 整理层比原始层还新（异常但允许表达）。"""
    assert GH._curated_lag_days(100000.0, 100000.0 + 86400) == -1.0


# --------------------------------------------------------------------- _rate_level
@pytest.mark.parametrize("lag,expect", [
    (0, "green"), (4, "green"),      # 恰好 4 不算黄（严格大于）
    (5, "yellow"), (8, "yellow"),    # 恰好 8 仍是黄，不算红
    (9, "red"), (100, "red"),
])
def test_rate_level_shibor(lag, expect):
    assert GH._rate_level(lag, "shibor_daily")[0] == expect


@pytest.mark.parametrize("lag,expect", [
    (0, "green"), (14, "green"),      # 恰好 14 不算黄
    (15, "yellow"), (60, "yellow"),   # 恰好 60 仍是黄
    (61, "red"),
])
def test_rate_level_lpr(lag, expect):
    """LPR 用 14/60 阈值。注意 source 必须传 `"lpr"`（真实值，见下条）。"""
    assert GH._rate_level(lag, "lpr")[0] == expect


@pytest.mark.parametrize("source,lag,expect", [
    ("shibor-curated", 5, "yellow"),   # 日频：>4 黄
    ("shibor-raw", 5, "yellow"),
    ("shibor-curated", 9, "red"),      # 日频：>8 红
    ("lpr", 5, "green"),               # LPR：5 天还很新
    ("lpr", 20, "yellow"),
    ("lpr", 90, "red"),
])
def test_rate_level_real_source_values(source, lag, expect):
    """★ 锁住生产里实际传的三个 source 值：
    `"shibor-curated"` / `"shibor-raw"` 走日频 4/8；`"lpr"` 走 14/60。

    这三个值来自 collect_shibor_lpr_freshness 的 candidates 列表，
    改名字会让判级口径静默错档，所以单独钉住。
    """
    assert GH._rate_level(lag, source)[0] == expect


def test_rate_level_prefix_routing_is_a_hazard():
    """已知隐患：路由用 `startswith("shibor")` 而不是白名单。

    传一个自然命名 `"shibor_lpr"` 会被当成日频 → lag=9 天就判红，
    而 LPR 是月频序列、9 天完全正常。生产当前没这么传（只传 "lpr"），
    但将来有人按文件名起名就会踩。锁住：
      · "shibor_lpr" → 日频阈值（red）
      · "lpr"        → LPR 阈值（green）
    """
    assert GH._rate_level(9, "shibor_lpr")[0] == "red"
    assert GH._rate_level(9, "lpr")[0] == "green"


def test_rate_level_unknown_source_falls_to_lpr():
    """非 shibor 前缀一律走 LPR 阈值（默认分支）。"""
    assert GH._rate_level(5, "other")[0] == "green"


def test_rate_level_second_element():
    assert GH._rate_level(0, "shibor")[1] == "fresh"
    assert GH._rate_level(99, "shibor")[1] == "stale"
