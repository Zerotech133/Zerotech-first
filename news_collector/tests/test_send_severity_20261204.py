# -*- coding: utf-8 -*-
"""告警分级（severity）单测 —— 2026-12-04 / V1 可跑版断言 C。

锁三件事：
  1) 缺省不穿透：severity=None / 垃圾值 → P1，critical 不透传（fail-closed）。
  2) 只有 P0 穿透：severity=P0 → critical=True 透传 hub 闸 1。
  3) 非 P0 被闸门 deny 时**必须落死信账**（deny ≠ 无声消失）。
反向断言同样写进来：不许把默认值改 True，不许非 P0 拿到穿透。
"""
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import send_feishu as S  # noqa: E402


# ── 档位归一 ────────────────────────────────────────────────────────────

def test_severity_defaults_to_p1_fail_closed():
    assert S.normalize_severity(None) == "P1"
    assert S.normalize_severity("") == "P1"
    assert S.normalize_severity("whatever") == "P1"
    assert S.normalize_severity("p9") == "P1"
    assert S.severity_is_critical(None) is False


def test_severity_aliases_map_to_p0():
    for v in ("P0", "p0", "critical", "CRITICAL"):
        assert S.normalize_severity(v) == "P0"
        assert S.severity_is_critical(v) is True
    assert S.normalize_severity("P2") == "P2"
    assert S.severity_is_critical("P2") is False


# ── critical 透传 ───────────────────────────────────────────────────────

class _FakeClient(types.ModuleType):
    def __init__(self):
        super().__init__("feishu_client")
        self.calls = []

    def send_msg(self, content, msg_type, receive_id, receive_id_type, **kw):
        self.calls.append({"rid": receive_id, "type": receive_id_type, "kw": kw})
        return True, "ok"


def _install_fake(monkeypatch):
    fake = _FakeClient()
    monkeypatch.setitem(sys.modules, "feishu_client", fake)
    return fake


def test_send_openapi_omits_critical_by_default(monkeypatch):
    fake = _install_fake(monkeypatch)
    ok, why = S._send_openapi(json.dumps({"text": "hi"}), "text")
    assert ok and why == "ok"
    assert "critical" not in fake.calls[0]["kw"]


def test_send_openapi_passes_critical_when_true(monkeypatch):
    fake = _install_fake(monkeypatch)
    S._send_openapi(json.dumps({"text": "hi"}), "text", critical=True)
    assert fake.calls[0]["kw"].get("critical") is True


def test_send_content_p0_passes_critical_p1_does_not(monkeypatch):
    fake = _install_fake(monkeypatch)
    S.send_content(json.dumps({"text": "p0"}), "text", kind="ops:task_alert", severity="P0")
    S.send_content(json.dumps({"text": "p1"}), "text", kind="ops:task_alert", severity="P1")
    S.send_content(json.dumps({"text": "none"}), "text")
    assert fake.calls[0]["kw"].get("critical") is True
    assert "critical" not in fake.calls[1]["kw"]
    assert "critical" not in fake.calls[2]["kw"]


# ── deny → 死信 ────────────────────────────────────────────────────────

def test_send_content_deny_registers_dead_letter(monkeypatch):
    """非 P0 在静默窗被 deny：返回 False，但必须留死信 + 打印 dead_letter id。"""
    fake = _FakeClient()

    def _deny(content, msg_type, receive_id, receive_id_type, **kw):
        fake.calls.append({"kw": kw})
        return False, "silent window"

    fake.send_msg = _deny
    monkeypatch.setitem(sys.modules, "feishu_client", fake)
    captured = {}
    monkeypatch.setattr(
        S, "_dead_letter_on_deny",
        lambda why, kind, target, payload=None: captured.update(
            {"why": why, "kind": kind, "target": target}
        ) or "dead-uuid-1",
    )
    ok = S.send_content(json.dumps({"text": "night alert"}), "text",
                        kind="ops:task_alert", severity="P1")
    assert ok is False
    assert captured["why"] == "silent window"
    assert captured["kind"] == "ops:task_alert"
    assert captured["target"] == S.USER_ID


def test_dead_letter_on_deny_is_fail_safe(monkeypatch):
    """portal 不可用时返回 None，不抛（告警登记不得反噬发送主链）。"""
    monkeypatch.setattr(S.os.path, "abspath", S.os.path.abspath)  # 无副作用，仅为可读
    real_import = __builtins__["__import__"] if isinstance(__builtins__, dict) else __builtins__.__import__

    def _boom(name, *a, **kw):
        if name == "dead_letter":
            raise ImportError("no portal")
        return real_import(name, *a, **kw)

    monkeypatch.setattr("builtins.__import__", _boom)
    assert S._dead_letter_on_deny("silent window", "k", "t") is None
