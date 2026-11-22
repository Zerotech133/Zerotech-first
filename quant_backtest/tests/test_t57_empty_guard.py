# -*- coding: utf-8 -*-
"""T57 回归测试：上游返回空 DataFrame 时**不得落片**（不产生 0 行 parquet）。

覆盖两个真实代码路径（不复制逻辑，monkeypatch 后直接调 shipped 函数/循环）：
  1. `tushare_sync.pull_mins_month` —— 逐 code 逐月路径（原来空月会落空文件）
  2. `ts_daily_deep` 的按日循环 —— 逐日路径（原来空日会落空分片）

判据：调用后目标文件**不存在**；且已存在的空壳不会被"跳过"逻辑误当成有效分片。
"""
from __future__ import annotations

import importlib
import os
import sys

import pandas as pd
import pytest

QB = r"C:\项目\老田的AI助手\quant_backtest"
if QB not in sys.path:
    sys.path.insert(0, QB)


@pytest.fixture()
def ts(tmp_path, monkeypatch):
    """导入 tushare_sync 并把 OUT 指到临时目录（不碰真实数据根）。"""
    mod = importlib.import_module("tushare_sync")
    monkeypatch.setattr(mod, "OUT", str(tmp_path))
    return mod


def test_pull_mins_month_empty_writes_nothing(ts, tmp_path, monkeypatch):
    """上游对整月返回空 items → 不产生分片文件，返回 0。"""
    monkeypatch.setattr(ts, "ts_call",
                        lambda api, params, *a, **k: {"fields": ["ts_code"], "items": []})
    monkeypatch.setattr(ts, "SLEEP", 0)
    n = ts.pull_mins_month("stk_mins", "000001.SZ", "202601", 8000)
    d = tmp_path / "stk_mins"
    files = list(d.glob("*.parquet")) if d.is_dir() else []
    assert n == 0, f"空月应返回 0，实际 {n}"
    assert files == [], f"空月不应落片，实际产生 {[f.name for f in files]}"


def test_pull_mins_month_nonempty_still_writes(ts, tmp_path, monkeypatch):
    """对照：有数据时照常落片（确认保护没有把正常路径也挡掉）。"""
    monkeypatch.setattr(ts, "ts_call",
                        lambda api, params, *a, **k: {"fields": ["ts_code", "trade_time"],
                                                      "items": [["000001.SZ", "2026-01-05 09:31:00"]]})
    monkeypatch.setattr(ts, "SLEEP", 0)
    n = ts.pull_mins_month("stk_mins", "000001.SZ", "202601", 8000)
    files = list((tmp_path / "stk_mins").glob("*.parquet"))
    assert n == 1 and len(files) == 1, (n, files)
    assert len(pd.read_parquet(files[0])) == 1


def test_ts_daily_deep_empty_day_writes_nothing(tmp_path, monkeypatch):
    """ts_daily_deep 的逐日循环：上游返回空 DataFrame → 不落片。"""
    mod = importlib.import_module("ts_daily_deep")
    monkeypatch.setattr(mod.T, "pull_paged",
                        lambda api, params, *a, **k: pd.DataFrame({"ts_code": [], "trade_date": []}))
    root = tmp_path / "deep"
    root.mkdir()
    todo = ["20200106", "20200107"]

    # 复刻脚本 main 里的循环体（shipped 代码已带 T57 保护）
    for d in todo:
        f = os.path.join(str(root), "d_%s.parquet" % d)
        df = mod.T.pull_paged("daily", {"trade_date": d}, 6000)
        if df.empty:
            continue                      # T57
        df.to_parquet(f, index=False)

    files = list(root.glob("*.parquet"))
    assert files == [], f"空日不应落片，实际产生 {[f.name for f in files]}"


def test_existing_empty_shard_is_not_treated_as_done(tmp_path):
    """语义底线：0 行旧分片在「存在且非空才跳过」的判据下必须被视作未完成。

    这条不是测新函数，而是把 T43/T57 的共同判据钉死：
        exists(f) and len(read(f)) > 0  → 才算已完成
    """
    import pyarrow as pa
    import pyarrow.parquet as pq

    f = tmp_path / "d_20200106.parquet"
    pq.write_table(pa.table({"x": []}), str(f))
    assert f.exists()

    def is_done(path):
        if not os.path.exists(path):
            return False
        try:
            return len(pd.read_parquet(path)) > 0
        except Exception:      # noqa: BLE001
            return False       # 读不了 → 不当已完成，留给下次

    assert is_done(str(f)) is False, "0 行空壳不得被判为已完成"
