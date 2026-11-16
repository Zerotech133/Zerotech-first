# -*- coding: utf-8 -*-
"""每日任务状态检查测试（2026-11-16 WO-DISPATCH-STATUS）。

覆盖：健康判定、缺日志、exit≠0、无 END、产出缺失、降级、索引不一致。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def _load():
    spec = importlib.util.spec_from_file_location(
        "dispatch_status_t", REPO / "tools" / "dispatch_status.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ds = _load()
DAY = "2026-11-17"


def _setup(tmp_path, monkeypatch, log_text=None, files=None, index_rows=None):
    logdir = tmp_path / "logs"
    research = tmp_path / "research"
    idx = tmp_path / "research_index.jsonl"
    logdir.mkdir(parents=True, exist_ok=True)
    research.mkdir(parents=True, exist_ok=True)
    if log_text is not None:
        (logdir / ("%s.log" % DAY.replace("-", ""))).write_text(log_text, encoding="utf-8")
    for code, level, deg in (files or []):
        d = research / DAY.replace("-", "")
        d.mkdir(parents=True, exist_ok=True)
        (d / ("%s.json" % code)).write_text(json.dumps(
            {"code": code, "summary": {"recommendation_level": level,
                                       "seats_degraded": deg}}), encoding="utf-8")
    if index_rows is not None:
        idx.write_text("\n".join(json.dumps({"code": c, "pool_date": DAY}) for c in index_rows),
                       encoding="utf-8")
    monkeypatch.setattr(ds, "LOGDIR", logdir)
    monkeypatch.setattr(ds, "RESEARCH", research)
    monkeypatch.setattr(ds, "INDEX", idx)


GOOD_LOG = """==============================================================================
START 2026-11-17 10:10:00
SCRIPT research_dispatch.py
CMD   x
------------------------------------------------------------------------------
22:46:59   -> 603596.SH HOLD conf=60.0
------------------------------------------------------------------------------
END   2026-11-17 10:36:59  exit=0  elapsed=1619.2s
"""


BRIDGE_LOG = """==============================================================================
START 2026-11-17 10:00:00
SCRIPT acad1_pool_bridge.py
CMD   x
------------------------------------------------------------------------------
END   2026-11-17 10:00:05  exit=0  elapsed=5.0s
"""


def test_healthy_day(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, BRIDGE_LOG + GOOD_LOG,
           [("A", "HOLD", 0), ("B", "SELL", 0)], ["A", "B"])
    r = ds.check(DAY)
    assert r["healthy"] is True
    assert r["log"]["exit"] == 0 and r["log"]["elapsed_s"] == 1619.2
    assert r["output"]["files"] == 2 and r["output"]["levels"] == {"HOLD": 1, "SELL": 1}
    assert r["index_rows"] == 2


def test_missing_log(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, None, [], [])
    r = ds.check(DAY)
    assert r["healthy"] is False
    assert any("没触发" in p for p in r["problems"])


def test_exit_code_2_means_empty_pool(tmp_path, monkeypatch):
    """退出码 2 = 池为空，与普通失败要区分（都算异常，但原因不同）。"""
    _setup(tmp_path, monkeypatch, GOOD_LOG.replace("exit=0", "exit=2"), [], [])
    r = ds.check(DAY)
    assert r["healthy"] is False
    assert any("池内无可处理标的" in p for p in r["problems"])


def test_nonzero_exit(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, GOOD_LOG.replace("exit=0", "exit=1"), [("A", "HOLD", 0)], ["A"])
    r = ds.check(DAY)
    assert r["healthy"] is False
    assert any("退出码" in p for p in r["problems"])


def test_no_end_means_interrupted(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, "==============================================================================\nSTART 2026-11-17 10:10:00\nSCRIPT research_dispatch.py\n",
           [("A", "HOLD", 0)], ["A"])
    r = ds.check(DAY)
    assert any("无 END" in p or "中断" in p for p in r["problems"])


def test_degraded_flagged(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, GOOD_LOG, [("A", "HOLD", 2)], ["A"])
    r = ds.check(DAY)
    assert r["healthy"] is False
    assert any("降级" in p for p in r["problems"])


def test_index_mismatch_flagged(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, GOOD_LOG, [("A", "HOLD", 0), ("B", "SELL", 0)], ["A"])
    r = ds.check(DAY)
    assert any("索引只登记" in p for p in r["problems"])


def test_no_output_flagged(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, GOOD_LOG, [], [])
    r = ds.check(DAY)
    assert any("没有产出" in p for p in r["problems"])
