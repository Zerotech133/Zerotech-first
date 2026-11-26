# -*- coding: utf-8 -*-
"""ops/health_check_tasks 的用例：输出停滞检查 + log() 签名。

守的是 2026-11-26 一天里的两个反向错误：
    ① 原来 `Rc=267009` 一律判 ok → **真卡死发现不了**
    ② 我反过来用「CPU 20 秒不动」判僵尸 → **把跑到 81% 的任务杀了**

两个都源于「没有输出有没有在长这个客观信号」。
本用例守的就是那个信号本身。

另外守一个**原有隐藏 bug**：
    `log("...", file=sys.stderr)` —— log() 是自己写的文件日志函数，不收 file 参数。
    snapshot() 以前从没抛过异常所以没暴露；加停监查后第一次异常就 TypeError。
"""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

OPS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OPS))

import health_check_tasks as HC  # noqa: E402


@pytest.fixture()
def fake_log(tmp_path, monkeypatch):
    """把 OUTPUT_PROBES 指到 tmp_path 下的假日志，阈值调小方便测。"""
    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setattr(HC, "OUTPUT_PROBES", [
        (r"^FakeTask$", {
            "log_glob": str(logs / "fake-*.log"),
            "stall_min": 10,
            "warmup_min": 3,
        }),
    ])
    return logs


def _write_log(p: Path, *, ago_min: float, content: str = "[10:00:00] PROGRESS 100/500\n"):
    p.write_text(content, encoding="utf-8")
    t = time.time() - ago_min * 60
    os.utime(p, (t, t))
    return p


# ── ① 停滞检查的四种情形 ──
def test_stall_detected_when_old(fake_log):
    """日志 15 分钟没动 + Rc=正在运行 → 判停滞。"""
    _write_log(fake_log / "fake-2026-11-26.log", ago_min=15)
    r = HC.check_output_stall("FakeTask", HC.RC_RUNNING)
    assert r is not None
    assert r["stalled"] is True
    assert "15" in r["detail"] or "分钟无写入" in r["detail"]
    assert "PROGRESS 100/500" in r["detail"], "要附上最后一行，让人一眼看出停在哪"


def test_not_stalled_when_recent(fake_log):
    """刚有写入 → 不判停滞。"""
    _write_log(fake_log / "fake-2026-11-26.log", ago_min=1)
    r = HC.check_output_stall("FakeTask", HC.RC_RUNNING)
    assert r["stalled"] is False


def test_stall_skipped_when_not_running(fake_log):
    """不在运行（Rc=0 / 267014）→ 不适用，返回 None。"""
    _write_log(fake_log / "fake-2026-11-26.log", ago_min=15)
    assert HC.check_output_stall("FakeTask", 0) is None
    assert HC.check_output_stall("FakeTask", 267014) is None


def test_stall_skipped_for_unregistered_task(fake_log):
    """没登记日志的任务不查（不能假设所有任务都有实时日志）。"""
    _write_log(fake_log / "fake-2026-11-26.log", ago_min=15)
    assert HC.check_output_stall("DataHub-HealthCheck", HC.RC_RUNNING) is None


def test_warmup_period_not_stalled(fake_log):
    """刚启动 1 分钟、日志还很小 → 预热期不判停滞。"""
    _write_log(fake_log / "fake-2026-11-26.log", ago_min=1, content="START\n")
    r = HC.check_output_stall("FakeTask", HC.RC_RUNNING)
    assert r["stalled"] is False
    assert "刚启动" in r["detail"]


def test_missing_log_is_not_stalled(fake_log):
    """日志文件不存在（可能刚启动）→ 不判停滞，只说「没有日志」。"""
    r = HC.check_output_stall("FakeTask", HC.RC_RUNNING)
    assert r["stalled"] is False
    assert "没有日志" in r["detail"]


# ── ② 必须登记「实时日志」才查 —— wrapper 没改成实时转发的任务不能登记 ──
def test_only_registered_tasks_are_probed():
    """真 的 OUTPUT_PROBES 里只有 AnnHistoryWeekly。"""
    names = [p for p, _ in HC.OUTPUT_PROBES]
    assert any("AnnHistoryWeekly" in p for p in names)
    # 其它任务不该被登记（它们的日志不是实时增长的）
    for other in ("DataHub-IngestAuto", "DataHub-SyncRemote02", "XmapSync"):
        assert not any(other in p for p in names), \
            "%s 的日志不是实时增长，不能登记到 OUTPUT_PROBES" % other


# ── ③ log() 的签名：不许传 file= ──
def test_log_rejects_file_kwarg():
    """log() 是自己写的文件日志函数，**不收 file 参数**。

    2026-11-26 实测：`log("...", file=sys.stderr)` 会 TypeError。
    snapshot() 以前从没抛过异常所以没暴露；加停滞检查后第一次异常就炸。
    """
    with pytest.raises(TypeError):
        HC.log("test", file=sys.stderr)


def test_log_writes_file(tmp_path, monkeypatch):
    """log() 应该同时打屏与落文件。"""
    lf = tmp_path / "h.log"
    monkeypatch.setattr(HC, "_LOG_FILE", lf)
    HC.log("hello")
    assert lf.exists()
    assert "hello" in lf.read_text(encoding="utf-8")
