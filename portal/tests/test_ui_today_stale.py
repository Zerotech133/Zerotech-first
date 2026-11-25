# -*- coding: utf-8 -*-
"""api_ui_today.read_today 的过期检测用例（2026-11-25 断点 1）。

## 缺陷
`read_today()` 原来只 `json.load(文件)` —— 只要文件在就直接返回，
**不检查文件里的 asof 是否已经落后于池的当前数据日**。

而 `write_today()` 只挂在 `pool_daily.py`（18:30 的 PoolDailyPipeline）上，
持仓池 `ChanlunScan` 是 07:20 更新的。于是 **07:20 ~ 18:30 之间，
`/api/ui/today.json` 一直返回前一天的数据**：

    实测 11-25 09:00：文件停在 asof=20261123 / candidates=34，
    而池里已有 2026-11-24 的 657 条信号。

## 修法
读文件后比对「文件 asof」与「池当前最大 detect_date」，不一致就 `build_today()` 现算
（**不落盘** —— 读路径不写文件），并在结果里加 `_cache_stale` 说明原因。

本文件守住：
  1. 缓存落后时必须现算（asof 跟上）
  2. 缓存新鲜时必须走缓存（不白算 —— 端点性能依赖这条）
  3. 现算路径**不写文件**（读请求不该改磁盘）
  4. `_current_pool_day()` 只读尾部，不全量扫
  5. 现算时结果里带 `_cache_stale`，缓存命中时**没有**该字段
"""
import json
import os
import sys

import pytest

PORTAL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QB = os.path.join(os.path.dirname(PORTAL), "quant_backtest")
for p in (PORTAL, QB):
    if p not in sys.path:
        sys.path.insert(0, p)

import api_ui_today as T  # noqa: E402


def _write_cache(path, asof, counts=None):
    doc = {
        "asof": asof,
        "generated_at": "2026-11-25T03:49:15+08:00",
        "stale": False,
        "gate": {"state": "block", "grade": "RED", "primary": "", "note": ""},
        "counts": counts or {"candidates": 34},
        "top": [],
        "todo": [],
        "jobs": [],
    }
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return doc


# ── 1. 核心：缓存落后必须现算 ────────────────────────────────────
def test_stale_cache_triggers_rebuild(tmp_path):
    """缓存 asof 落后于池当前日 → 必须现算，且 asof 跟上。

    这是断点 1 的直接回归：修前此用例拿到的 asof 会是缓存里的旧值。
    """
    live = T._current_pool_day()
    if not live:
        pytest.skip("池文件不可读，测不到过期分支")
    # 造一个明确更旧的缓存（把 live 的年份减 1，保证严格落后）
    old = "2020" + live[4:] if len(live) == 8 else "20200101"
    cache = tmp_path / "today.json"
    _write_cache(cache, old)

    doc = T.read_today(str(cache))
    assert doc["asof"] == live, (
        "缓存 asof=%s 落后于池当前 %s，read_today 应现算并返回 %s，实际 %s"
        % (old, live, live, doc["asof"]))
    assert "_cache_stale" in doc, "现算时应带 _cache_stale 说明原因"
    assert doc["_cache_stale"]["cached_asof"] == old
    assert doc["_cache_stale"]["live_asof"] == live


# ── 2. 缓存新鲜必须走缓存（端点性能依赖这条）────────────────────
def test_fresh_cache_is_used_as_is(tmp_path):
    """缓存 asof 等于池当前日 → 直接返回，不现算、不带 _cache_stale。"""
    live = T._current_pool_day()
    if not live:
        pytest.skip("池文件不可读")
    cache = tmp_path / "today.json"
    marker = {"candidates": -999}      # 便于识别「返回的确实是缓存」
    _write_cache(cache, live, counts=marker)

    doc = T.read_today(str(cache))
    assert doc["asof"] == live
    assert doc["counts"] == marker, "缓存新鲜时应原样返回缓存内容"
    assert "_cache_stale" not in doc, "缓存命中时不该带 _cache_stale"


# ── 3. 读路径不写文件 ──────────────────────────────────────────
def test_stale_rebuild_does_not_write_file(tmp_path):
    """现算路径**不落盘** —— 读请求不该改磁盘。"""
    live = T._current_pool_day()
    if not live:
        pytest.skip("池文件不可读")
    old = "2020" + live[4:] if len(live) == 8 else "20200101"
    cache = tmp_path / "today.json"
    _write_cache(cache, old)
    before = cache.read_bytes()
    mtime_before = os.path.getmtime(cache)

    T.read_today(str(cache))

    assert cache.read_bytes() == before, "read_today 不得修改缓存文件内容"
    assert os.path.getmtime(cache) == mtime_before, "read_today 不得触碰缓存文件 mtime"


# ── 4. 池日期的读取方式（只读尾部）───────────────────────────────
def test_current_pool_day_is_eight_digit():
    """`_current_pool_day()` 返回 8 位数字串（或空串）。"""
    d = T._current_pool_day()
    if not d:
        pytest.skip("池文件不可读")
    assert len(d) == 8 and d.isdigit(), "应返回 8 位 YYYYMMDD，实际 %r" % d


def test_current_pool_day_matches_full_scan():
    """尾部读的结果必须与全量扫一致（防止尾部 256KB 截断导致漏最新日）。"""
    tail_day = T._current_pool_day()
    if not tail_day:
        pytest.skip("池文件不可读")
    best = ""
    with open(T.POOL_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = T._d8(json.loads(line).get("detect_date"))
            except Exception:  # noqa: BLE001
                continue
            if d > best:
                best = d
    assert tail_day == best, (
        "尾部读=%s 与全量扫=%s 不一致 —— 256KB 可能不够覆盖最新批次"
        % (tail_day, best))


# ── 5. 缓存缺失时现算 ────────────────────────────────────────────
def test_missing_cache_falls_back_to_build(tmp_path):
    """文件不存在 → 现算（原有行为不变）。"""
    doc = T.read_today(str(tmp_path / "nope.json"))
    assert isinstance(doc, dict)
    assert doc.get("asof"), "现算结果应有 asof"
    assert "counts" in doc and "gate" in doc
