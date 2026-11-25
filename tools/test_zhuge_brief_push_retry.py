# -*- coding: utf-8 -*-
"""test_zhuge_brief_push_retry.py — S0-1（2026-11-25）重试与落盘用例。

背景：2026-11-25 08:55:03 晨报 openapi 通道 dead_letter，08:56–09:10 又连续 7 条
dead_letter（comm_patrol / tianfeng:dispatch_cards 同挂），09:17 恢复。原实现只发
一次，通道抖动一次就整天丢一条晨报。本用例锁住「失败要重试、每次尝试要留证」。

不真发飞书：send_text 全部由 fake 注入。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import zhuge_brief_push as P  # noqa: E402


def _read_log(path: Path) -> list:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _setup(monkeypatch, tmp_path, retry="3", delays="0,0"):
    log = tmp_path / "push.log"
    monkeypatch.setenv("ZHUGE_PUSH_LOG", str(log))
    monkeypatch.setenv("ZHUGE_PUSH_RETRY", retry)
    monkeypatch.setenv("ZHUGE_PUSH_DELAYS", delays)
    # 模块级 LOG_PATH 在 import 时求值，用例内重建
    P.LOG_PATH = log
    return log


def test_first_attempt_ok(monkeypatch, tmp_path):
    """首试成功：attempts=1，日志只 1 行，不重试。"""
    log = _setup(monkeypatch, tmp_path)
    calls = []

    def fake(text, kind=None):
        calls.append(kind)
        print("SEND_OK")
        return True

    attempts, ok, err = P.send_with_retry(fake, "hello", "daily:zhuge_brief")
    assert (attempts, ok, err) == (1, True, "")
    assert len(calls) == 1
    rows = _read_log(log)
    assert len(rows) == 1 and rows[0]["ok"] is True and rows[0]["attempt"] == 1


def test_retry_then_ok(monkeypatch, tmp_path):
    """前一次失败、第二次成功：attempts=2，日志两行且首行 ok=False。"""
    log = _setup(monkeypatch, tmp_path)
    seq = iter([False, True])

    def fake(text, kind=None):
        ok = next(seq)
        print("SEND_OK" if ok else "SEND_FAIL openapi:dead_letter")
        return ok

    attempts, ok, err = P.send_with_retry(fake, "hello", "k")
    assert (attempts, ok, err) == (2, True, "")
    rows = _read_log(log)
    assert [r["ok"] for r in rows] == [False, True]
    assert "dead_letter" in rows[0]["detail"]


def test_all_fail_reports_reason(monkeypatch, tmp_path):
    """全失败：attempts=上限，last_error 带发送器原文，日志行数=上限。"""
    log = _setup(monkeypatch, tmp_path, retry="3")

    def fake(text, kind=None):
        print("SEND_FAIL openapi:99991663 lark-cli:no lark-cli")
        return False

    attempts, ok, err = P.send_with_retry(fake, "hello", "k")
    assert attempts == 3 and ok is False
    assert "99991663" in err and "no lark-cli" in err
    rows = _read_log(log)
    assert len(rows) == 3 and all(r["ok"] is False for r in rows)
    assert [r["attempt"] for r in rows] == [1, 2, 3]


def test_sender_exception_not_swallowed(monkeypatch, tmp_path):
    """发送器抛异常：不崩，last_error 含异常类型，日志留证。"""
    log = _setup(monkeypatch, tmp_path, retry="2")

    def fake(text, kind=None):
        raise OSError("socket closed")

    attempts, ok, err = P.send_with_retry(fake, "hello", "k")
    assert attempts == 2 and ok is False
    assert "OSError" in err and "socket closed" in err
    rows = _read_log(log)
    assert len(rows) == 2 and all(r["ok"] is False for r in rows)


def test_retry_env_clamped(monkeypatch, tmp_path):
    """ZHUGE_PUSH_RETRY 越界/非法要收敛到 1..5，不得 0 次或无限次。"""
    _setup(monkeypatch, tmp_path, retry="99")
    calls = []

    def fake(text, kind=None):
        calls.append(1)
        return False

    attempts, ok, _ = P.send_with_retry(fake, "x", "k")
    assert attempts == 5 and len(calls) == 5

    _setup(monkeypatch, tmp_path, retry="abc")
    calls.clear()
    attempts, ok, _ = P.send_with_retry(fake, "x", "k")
    assert attempts == P.DEFAULT_RETRY and len(calls) == P.DEFAULT_RETRY
