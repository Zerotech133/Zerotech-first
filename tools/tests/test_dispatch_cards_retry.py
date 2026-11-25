# -*- coding: utf-8 -*-
"""dispatch_daily_cards 推送重试的回归用例（2026-11-25）。

## 背景
`dispatch_cards` 最近 6 天失败 3 天（11-20 / 11-23 / 11-25），原因不是代码 ——
`zhuge_brief_push.py` 的 docstring 已实证：

    08:55:03 起 openapi 通道 dead_letter，08:56–09:10 又连续 7 条 dead_letter
    （comm_patrol / tianfeng:dispatch_cards 同挂），09:17 恢复；
    11:21 手工重发一次即 SEND_OK。

即**飞书通道抖动是常态**，一次性调用会把一次抖动放大成「整天丢一条」。

`zhuge_brief_push.py` 已有 `send_with_retry`；本文件守住
`dispatch_daily_cards.py` 的同类能力。

## 本文件守住
  1. 第一次失败、第二次成功 → 整体成功（这是抖动场景的标准形态）
  2. 全部失败 → 返回 False（不假绿）
  3. dry-run **完全不碰网络**（不调用发送函数）
  4. `DISPATCH_PUSH_RETRY=1` 可关闭重试（退回旧行为）
  5. 每次失败的**原因都进 log**（不吞）
"""
import importlib.util
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(REPO, "tools")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

_SRC = os.path.join(TOOLS, "dispatch_daily_cards.py")


def _load():
    """按路径加载模块（tools/ 不是包）。"""
    spec = importlib.util.spec_from_file_location("ddc_under_test", _SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def ddc():
    return _load()


@pytest.fixture
def fast_retry(monkeypatch):
    """把重试间隔压到 0，避免测试等 20/60 秒。"""
    monkeypatch.setenv("DISPATCH_PUSH_RETRY", "3")
    monkeypatch.setenv("DISPATCH_PUSH_DELAYS", "0.01,0.01")
    return None


CFG = {"dispatch_chat": "oc_test_chat"}


# ── 1. 抖动场景：第一次失败、第二次成功 ─────────────────────────
def test_retry_succeeds_on_second_attempt(ddc, fast_retry, monkeypatch):
    """第一次失败、第二次成功 → 整体 True（这是通道抖动的标准形态）。"""
    calls = {"n": 0}

    def fake_send(chat, text):
        calls["n"] += 1
        if calls["n"] == 1:
            return False, "dead_letter", None
        return True, "", "om_msg_ok"

    monkeypatch.setattr(ddc, "_send_via_feishu_client", fake_send)
    log = []
    ok = ddc.send_lark(CFG, "body", dry=False, log=log)

    assert ok is True, "第二次成功时应整体成功"
    assert calls["n"] == 2, "应尝试 2 次，实际 %d" % calls["n"]
    joined = "\n".join(log)
    assert "第 1/3 次失败" in joined, "第一次失败要进 log"
    assert "dead_letter" in joined, "失败原因要进 log（不吞）"
    assert "第 2 次尝试" in joined, "第二次成功要标明是重试得来"


# ── 2. 全部失败 → False（不假绿）────────────────────────────────
def test_all_attempts_fail_returns_false(ddc, fast_retry, monkeypatch):
    """全部失败 → False，且不假绿。"""
    calls = {"n": 0}

    def fake_send(chat, text):
        calls["n"] += 1
        return False, "dead_letter_%d" % calls["n"], None

    monkeypatch.setattr(ddc, "_send_via_feishu_client", fake_send)
    log = []
    ok = ddc.send_lark(CFG, "body", dry=False, log=log)

    assert ok is False, "全部失败必须返回 False"
    assert calls["n"] == 3, "默认试 3 次，实际 %d" % calls["n"]
    joined = "\n".join(log)
    for i in (1, 2, 3):
        assert "第 %d/3 次失败" % i in joined, "第 %d 次失败要进 log" % i


# ── 3. dry-run 完全不碰网络 ─────────────────────────────────────
def test_dry_run_never_calls_sender(ddc, monkeypatch):
    """dry=True 时不得调用发送函数（哪怕一次）。"""
    calls = {"n": 0}

    def fake_send(chat, text):
        calls["n"] += 1
        return True, "", "x"

    monkeypatch.setattr(ddc, "_send_via_feishu_client", fake_send)
    log = []
    ok = ddc.send_lark(CFG, "body", dry=True, log=log)

    assert ok is True, "dry-run 应视为成功"
    assert calls["n"] == 0, "dry-run 不得调用发送函数，实际 %d 次" % calls["n"]
    assert any("dry-run" in x for x in log)


# ── 4. DISPATCH_PUSH_RETRY=1 关闭重试 ───────────────────────────
def test_retry_one_disables_retry(ddc, monkeypatch):
    """`DISPATCH_PUSH_RETRY=1` → 只试一次（退回旧行为）。"""
    monkeypatch.setenv("DISPATCH_PUSH_RETRY", "1")
    monkeypatch.setenv("DISPATCH_PUSH_DELAYS", "0.01")
    calls = {"n": 0}

    def fake_send(chat, text):
        calls["n"] += 1
        return False, "boom", None

    monkeypatch.setattr(ddc, "_send_via_feishu_client", fake_send)
    ok = ddc.send_lark(CFG, "body", dry=False, log=[])

    assert ok is False
    assert calls["n"] == 1, "RETRY=1 时应只试 1 次，实际 %d" % calls["n"]


# ── 5. 参数解析的边界 ───────────────────────────────────────────
def test_retry_params_defaults(ddc, monkeypatch):
    """默认 3 次 + 20/60s 间隔。"""
    monkeypatch.delenv("DISPATCH_PUSH_RETRY", raising=False)
    monkeypatch.delenv("DISPATCH_PUSH_DELAYS", raising=False)
    n, delays = ddc._push_retry_params()
    assert n == 3
    assert delays[:2] == [20.0, 60.0]


def test_retry_params_clamped(ddc, monkeypatch):
    """越界值被夹到合法区间（1..6），不抛。"""
    monkeypatch.setenv("DISPATCH_PUSH_RETRY", "999")
    monkeypatch.setenv("DISPATCH_PUSH_DELAYS", "0")
    n, delays = ddc._push_retry_params()
    assert 1 <= n <= 6, "次数必须夹到 1..6，实际 %d" % n
    assert all(d >= 1.0 for d in delays), "间隔不得小于 1s"
