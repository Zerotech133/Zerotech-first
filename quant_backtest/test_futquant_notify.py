# -*- coding: utf-8 -*-
"""FutQuant 晨报哨兵的单测：产物名 / all-error 可读性 / 新旧日志格式。

2026-11-28 起 fut_scan/fut_strat/fut_walkforward 随 TradingView 退役，
产物检查只剩 cn_fut_backtest；_done() 需兼容旧四步格式与新单步格式。
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import futquant_notify as fn


def _write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.utime(path, None)


def test_today_artifacts_use_real_pipeline_names(tmp_path, monkeypatch):
    # TradingView 退役后仅 cn_fut_backtest 在产；退役三类不再检查
    _write(tmp_path / "cn_fut_backtest_20261105.json", {"ok": True})
    monkeypatch.setattr(fn, "OUT_DIR", str(tmp_path))

    arts = fn._today_artifacts()

    assert [name for name, _ in arts] == list(fn.ARTIFACT_PREFIXES)
    assert [name for name, _ in arts] == ["cn_fut_backtest"]
    assert all(ok for _, ok in arts)


def test_matrix_readout_flags_all_error(tmp_path, monkeypatch):
    rows = [
        {"symbol": "GC=F", "error": "Failed to fetch data: HTTP Error 403"},
        {"symbol": "SI=F", "error": "Failed to fetch data: HTTP Error 403"},
    ]
    _write(tmp_path / "fut_strat_20261105.json", {"results": rows})
    monkeypatch.setattr(fn, "OUT_DIR", str(tmp_path))

    m = fn._matrix_readout()

    assert m["n"] == 2
    assert m["n_ok"] == 0
    assert m["all_error"] is True
    assert "403" in m["sample_error"]


def test_matrix_readout_retired_when_no_today_json(tmp_path, monkeypatch):
    # 退役后 fut_strat 不再产出；无当日 json 必须显式标 retired，
    # 不得读退役前旧 json 冒充当日矩阵
    monkeypatch.setattr(fn, "OUT_DIR", str(tmp_path))

    assert fn._matrix_readout() == {"retired": True}


def test_summary_surfaces_degraded_f3_and_real_artifacts(monkeypatch):
    monkeypatch.setattr(
        fn,
        "_today_artifacts",
        lambda: [(name, True) for name in fn.ARTIFACT_PREFIXES],
    )
    monkeypatch.setattr(
        fn,
        "_matrix_readout",
        lambda: {
            "n": 14,
            "n_ok": 0,
            "beat": 0,
            "best": None,
            "all_error": True,
            "sample_error": "Failed to fetch data for 'GC=F': HTTP Error 403",
        },
    )

    text = fn._summary((0, 0, 0, 0), "2026-11-05T09:34:09")

    assert "⚠️" in text.splitlines()[0]
    assert "产物 cn_fut_backtest: ✅" in text
    assert "产物 fut_strat:" not in text  # 退役步骤不再报产物
    assert "F3 矩阵: ❌ 14/14 全部失败" in text
    assert "F3 矩阵: 不可用" not in text  # all_error 时不误报退役分支


def test_summary_marks_retired_steps(monkeypatch):
    monkeypatch.setattr(
        fn,
        "_today_artifacts",
        lambda: [("cn_fut_backtest", True)],
    )
    monkeypatch.setattr(fn, "_matrix_readout", lambda: {"retired": True})

    text = fn._summary((None, None, None, 0), "2026-11-30T09:30:29")

    assert "cn_fut exit=0 ✅ 已收尾" in text
    assert "退役" in text
    assert "F3 矩阵: 不可用" in text
    assert "❌ 缺" not in text
    assert "⚠️" not in text.splitlines()[0]


def test_done_parses_retired_format(tmp_path, monkeypatch):
    today = fn._today()
    log = tmp_path / "fut_daily_task.log"
    log.write_text(
        "cn_fut exit=0 %sT09:30:29  [retired: fut_scan/fut_backtest/fut_walkforward]\n"
        % today,
        encoding="utf-8",
    )
    monkeypatch.setattr(fn, "TASK_LOG", str(log))

    d = fn._done()

    assert d is not None
    assert d[0] == (None, None, None, 0)
    assert d[1].startswith(today + "T")


def test_done_still_parses_old_four_step_format(tmp_path, monkeypatch):
    today = fn._today()
    log = tmp_path / "fut_daily_task.log"
    log.write_text(
        "fut_scan exit=0 fut_backtest exit=2 fut_walkforward exit=0 "
        "cn_fut exit=0 %sT09:34:09\n" % today,
        encoding="utf-8",
    )
    monkeypatch.setattr(fn, "TASK_LOG", str(log))

    d = fn._done()

    assert d is not None
    assert d[0] == (0, 2, 0, 0)


def test_done_ignores_stale_timestamp(tmp_path, monkeypatch):
    log = tmp_path / "fut_daily_task.log"
    log.write_text(
        "cn_fut exit=0 2026-11-29T09:30:44  [retired: ...]\n", encoding="utf-8"
    )
    monkeypatch.setattr(fn, "TASK_LOG", str(log))

    assert fn._done() is None
