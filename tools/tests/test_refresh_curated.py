# -*- coding: utf-8 -*-
"""tools/refresh_curated.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 8 个文件）。

894 行的「重建整理层 → 校验 → 切换」三阶段器。本文件只测不碰真数据的部分：

  1. check_shrink —— EXEC-R17 缩水护栏（2026-10-25 用户批准）：新层表数/行数
     不得少于旧 live 层。三条判据各有出处：
       · 表数减少永远不放行，且**直接返回**（真少了一张表）
       · 旧层有 footer 读不出的文件 → 行数基准不完整 → 只比表数
       · --allow-shrink 显式放行「行数缩水但表数不减」（2026-11-26 加：
         整理层做去重，实测 live 的 daily.parquet 有 696,600 行重复
         (ts_code, trade_date)，这是修正而不是丢数据）
  2. containment_error —— 三种必须拒绝的路径关系（审查 F4）：path==src 直接顶替
     原始层 / path 是 src 祖先会让 rmtree 删掉整个数据根 / path 在 src 之内会污染
     写入管线
  3. _kg_sync_active —— 只看日志语义不看进程与 mtime。三条实测踩空都写在它的
     docstring 里（进程名匹配不到、探测命令匹配到自己、mtime 被其它写入方干扰
     导致 2026-11-22 周日 09:00 重建被连拒 4 次、分钟线从 11-06 起停更 20 天）
  4. _tail / _real / _is_within / _archive_keep —— 小工具与 env 覆盖

所有用例都在 tmp_path 上跑；check_shrink 的旧层读数用 monkeypatch 注入。
"""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import refresh_curated as RC  # noqa: E402


# ------------------------------------------------------------------------- _tail
def test_tail_keeps_last_n_lines():
    text = "\n".join("L%d" % i for i in range(10))
    got = RC._tail(text, 3)
    assert got.split("\n") == ["L7", "L8", "L9"]


def test_tail_drops_blank_lines():
    assert RC._tail("a\n\n\nb\n\nc\n", 5) == "a\nb\nc"


def test_tail_limit_larger_than_content():
    assert RC._tail("a\nb", 100) == "a\nb"


@pytest.mark.parametrize("bad", ["", None])
def test_tail_empty(bad):
    assert RC._tail(bad) == ""


# ------------------------------------------------------------------------- _real
def test_real_is_normcased_absolute(tmp_path):
    got = RC._real(tmp_path / "a" / "b")
    assert os.path.isabs(got)
    assert got == got.lower() or os.path.normcase(got) == got


def test_real_does_not_require_existence(tmp_path):
    """不存在也按字面判断（不抛）。"""
    assert RC._real(tmp_path / "nope" / "x.parquet")


# --------------------------------------------------------------------- _is_within
def test_is_within_child_inside(tmp_path):
    assert RC._is_within(tmp_path / "a" / "b", tmp_path) is True


def test_is_within_same_dir_is_true(tmp_path):
    """commonpath 相等即算子目录（包含自身）。"""
    assert RC._is_within(tmp_path, tmp_path) is True


def test_is_within_parent_is_not_child(tmp_path):
    assert RC._is_within(tmp_path, tmp_path / "a") is False


def test_is_within_sibling_prefix_not_confused(tmp_path):
    """`.../a/b2` 不是 `.../a/b` 的子目录 —— 前缀字符串相似不算。"""
    assert RC._is_within(tmp_path / "ab", tmp_path / "abc") is False


def test_is_within_cross_drive_returns_false():
    """跨盘符 commonpath 抛 ValueError → 返回 False（不能崩）。"""
    assert RC._is_within(Path(r"D:\x\y"), Path(r"C:\x")) is False


# --------------------------------------------------------------- containment_error
def test_containment_same_dir_rejected(tmp_path):
    msg = RC.containment_error("--out", tmp_path, tmp_path)
    assert msg is not None and "同一个目录" in msg


def test_containment_path_is_ancestor_rejected(tmp_path):
    """path 是 src 的祖先 → rmtree 会把整个数据根（raw/写入区）一起删掉。"""
    src = tmp_path / "raw"
    src.mkdir()
    msg = RC.containment_error("--out", tmp_path, src)
    assert msg is not None and "祖先目录" in msg and "一起删掉" in msg


def test_containment_path_inside_src_rejected(tmp_path):
    """path 在 src 之内 → 产物混进原始层，污染后续写入管线。"""
    src = tmp_path / "raw"
    msg = RC.containment_error("--out", src / "curated", src)
    assert msg is not None and "落在 --src 之内" in msg and "混进原始层" in msg


def test_containment_safe_returns_none(tmp_path):
    src = tmp_path / "raw"
    out = tmp_path / "curated"
    assert RC.containment_error("--out", out, src) is None


# ------------------------------------------------------------------- check_shrink
class _FakeRows:
    """替换 count_product_rows：按预设返回 (行数, 表数, 读失败文件列表)。"""

    def __init__(self, rows, tables, failed=None):
        self.rows, self.tables, self.failed = rows, tables, failed or []

    def __call__(self, out):
        return self.rows, self.tables, self.failed


def test_shrink_first_replace_passes(tmp_path):
    """out 目录不存在 = 首次替换，直接通过（新层没有对手）。"""
    assert RC.check_shrink(tmp_path / "nope", 100, 5) == []


def test_shrink_table_drop_always_rejected(tmp_path, monkeypatch):
    """表数减少永远不放行 —— 那是真的少了一张表。"""
    monkeypatch.setattr(RC, "count_product_rows", _FakeRows(1000, 10))
    monkeypatch.setattr(RC, "_say", lambda *_: None)
    p = RC.check_shrink(tmp_path, new_rows=9999, new_tables=9)
    assert p and "表数 9 < 旧层 10" in p[0]


def test_shrink_table_drop_returns_immediately(tmp_path, monkeypatch):
    """表数减少时直接返回，不再叠行数理由（错误信息要单一）。"""
    monkeypatch.setattr(RC, "count_product_rows", _FakeRows(1000, 10))
    monkeypatch.setattr(RC, "_say", lambda *_: None)
    p = RC.check_shrink(tmp_path, new_rows=1, new_tables=9)
    assert len(p) == 1
    assert "行数" not in p[0]


def test_shrink_row_drop_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(RC, "count_product_rows", _FakeRows(1000, 10))
    monkeypatch.setattr(RC, "_say", lambda *_: None)
    p = RC.check_shrink(tmp_path, new_rows=900, new_tables=10)
    assert p and "行数 900 < 旧层 1,000" in p[0]
    assert "差 100" in p[0]


def test_shrink_equal_passes(tmp_path, monkeypatch):
    monkeypatch.setattr(RC, "count_product_rows", _FakeRows(1000, 10))
    monkeypatch.setattr(RC, "_say", lambda *_: None)
    assert RC.check_shrink(tmp_path, new_rows=1000, new_tables=10) == []


def test_shrink_growth_passes(tmp_path, monkeypatch):
    monkeypatch.setattr(RC, "count_product_rows", _FakeRows(1000, 10))
    monkeypatch.setattr(RC, "_say", lambda *_: None)
    assert RC.check_shrink(tmp_path, new_rows=2000, new_tables=11) == []


def test_shrink_old_footer_unreadable_compares_tables_only(tmp_path, monkeypatch):
    """旧层有 footer 读不出的文件 → 行数基准不完整 → 只比表数（行数缩水不算问题）。"""
    monkeypatch.setattr(RC, "count_product_rows",
                        _FakeRows(1000, 10, failed=["a.parquet", "b.parquet"]))
    monkeypatch.setattr(RC, "_say", lambda *_: None)
    assert RC.check_shrink(tmp_path, new_rows=1, new_tables=10) == []


def test_shrink_allow_reason_permits_row_drop(tmp_path, monkeypatch):
    """--allow-shrink 显式放行「行数缩水但表数不减」（2026-11-26 加）。"""
    monkeypatch.setattr(RC, "count_product_rows", _FakeRows(1000, 10))
    monkeypatch.setattr(RC, "_say", lambda *_: None)
    p = RC.check_shrink(tmp_path, new_rows=900, new_tables=10,
                        allow_reason="去重：daily.parquet 696,600 行重复 (ts_code, trade_date)")
    assert p == []


def test_shrink_allow_reason_cannot_override_table_drop(tmp_path, monkeypatch):
    """allow_reason 只放行行数，**放行不了表数** —— 表数减少在前面就 return 了。"""
    monkeypatch.setattr(RC, "count_product_rows", _FakeRows(1000, 10))
    monkeypatch.setattr(RC, "_say", lambda *_: None)
    p = RC.check_shrink(tmp_path, new_rows=900, new_tables=9, allow_reason="随便什么理由")
    assert p and "表数" in p[0]


# --------------------------------------------------------------- _kg_sync_active
def _log(tmp_path, lines):
    p = tmp_path / "kg.log"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def _ts(hours_ago=0.0):
    return (datetime.now() - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%S")


def test_kg_sync_no_markers_returns_none(tmp_path):
    p = _log(tmp_path, ["无关日志 1", "无关日志 2"])
    state, detail = RC._kg_sync_active(p)
    assert state is None and "没有 START/OK 标记" in detail


def test_kg_sync_missing_log_returns_none(tmp_path):
    state, detail = RC._kg_sync_active(tmp_path / "nope.log")
    assert state is None and "读不出" in detail


def test_kg_sync_start_after_ok_fresh_is_active(tmp_path):
    """START 晚于 OK 且 START 还新鲜 → 正在跑（True）。"""
    p = _log(tmp_path, [
        "%s | kg_sync START" % _ts(1.0),
    ])
    state, detail = RC._kg_sync_active(p, stale_hours=6)
    assert state is True
    assert "未闭合的 START" in detail


def test_kg_sync_stale_start_means_dead(tmp_path):
    """只有 START 没有 OK 且超 stale_hours → 判已死。

    这条兜底的作用：一个中途崩掉的批次不能把重建永久挡在门外。
    """
    p = _log(tmp_path, ["%s | kg_sync START" % _ts(48.0)])
    state, detail = RC._kg_sync_active(p, stale_hours=6)
    assert state is False
    assert detail.startswith("stale_start(")


def test_kg_sync_ok_after_start_is_finished(tmp_path):
    """OK 晚于 START → 已结束，不挡重建。"""
    p = _log(tmp_path, [
        "%s | kg_sync START" % _ts(3.0),
        "%s | kg_sync OK" % _ts(2.0),
    ])
    state, detail = RC._kg_sync_active(p)
    assert state is False
    assert "最后 OK 晚于 START" in detail


def test_kg_sync_ignores_other_writers(tmp_path):
    """关键：其它写入方（如 registry_align 每 5-10 分钟的 apply 行）不影响判断。

    2026-11-22 就是用 mtime 判断被这些行干扰，重建被连拒 4 次、
    分钟线从 11-06 起停更 20 天。这里锁住「只看 KG 自己的标记」。
    """
    p = _log(tmp_path, [
        "%s | kg_sync START" % _ts(3.0),
        "%s | kg_sync OK" % _ts(2.5),
        "%s | registry_align apply 42 rows" % _ts(0.1),   # 刚写过，但与本判断无关
        "%s | registry_align apply 7 rows" % _ts(0.05),
    ])
    state, _ = RC._kg_sync_active(p)
    assert state is False, "最近的其它写入方不应让 kg_sync 显得在跑"


def test_kg_sync_unparseable_timestamp_still_active(tmp_path):
    """START 行时间戳解析不出 → age 未知 → 按在跑处理（保守，不误放行重建）。"""
    p = _log(tmp_path, ["不是时间戳 | kg_sync START"])
    state, detail = RC._kg_sync_active(p)
    assert state is True


# ------------------------------------------------------------------ _archive_keep
def test_archive_keep_default(monkeypatch):
    monkeypatch.delenv(RC.ARCHIVE_KEEP_ENV, raising=False)
    assert RC._archive_keep() == RC.ARCHIVE_KEEP_DEFAULT


def test_archive_keep_env_override(monkeypatch):
    monkeypatch.setenv(RC.ARCHIVE_KEEP_ENV, "7")
    assert RC._archive_keep() == 7


@pytest.mark.parametrize("bad", ["abc", "", " "])
def test_archive_keep_bad_env_falls_back(monkeypatch, bad):
    monkeypatch.setenv(RC.ARCHIVE_KEEP_ENV, bad)
    assert RC._archive_keep() == RC.ARCHIVE_KEEP_DEFAULT
