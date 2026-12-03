# -*- coding: utf-8 -*-
"""alert_fail 告警分级单测（2026-12-04 / V1 可跑版断言 C）。

锁死三档语义与 fail-closed 方向：
  · P0 集合 = 数据自证链 / 交易链 / 告警链本体（压一夜会污染已发布数据）
  · 其余任务 = P1（尊重静默窗，但 deny 必落死信）
  · override / 环境变量非法值 → P1（写错档位不得意外获得穿透）
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import alert_fail as A  # noqa: E402


def test_critical_tasks_are_p0():
    for t in ("KgDailySync", "V2PgDailySync", "TEngine-DailySync-5F", "AlertWatch"):
        assert A.severity_for(t) == "P0"


def test_other_tasks_are_p1():
    assert A.severity_for("x5-picks-publish-check") == "P1"
    assert A.severity_for("SomeRandomTask") == "P1"
    assert A.severity_for("") == "P1"


def test_override_valid_wins():
    assert A.severity_for("KgDailySync", override="P2") == "P2"
    assert A.severity_for("SomeRandomTask", override="P0") == "P0"


def test_override_invalid_falls_back_to_p1_fail_closed():
    # 关键反向断言：非法 override 不能把 P0 任务降级成「靠 typo 拿到穿透」
    assert A.severity_for("KgDailySync", override="P9") == "P1"
    assert A.severity_for("KgDailySync", override="yes") == "P1"


def test_env_override_applies_and_invalid_is_p1(monkeypatch):
    monkeypatch.setenv("QUANT_ALERT_SEVERITY", "p0")
    assert A.severity_for("SomeRandomTask") == "P0"
    monkeypatch.setenv("QUANT_ALERT_SEVERITY", "garbage")
    assert A.severity_for("KgDailySync") == "P1"


def test_env_absent_uses_task_map(monkeypatch):
    monkeypatch.delenv("QUANT_ALERT_SEVERITY", raising=False)
    assert A.severity_for("KgDailySync") == "P0"
    assert A.severity_for("SomeRandomTask") == "P1"


# ── 文案合规（2026-12-02 老田定规：预警必须可执行）──────────────────────

class _StubProc:
    stdout = "[stub] SEND_OK"
    stderr = ""


def test_alert_body_has_no_imperative_without_entry(monkeypatch):
    """告警是纯文本（无可点动作）→ 文案只陈述事实 + 明确写「待派单」，
    不得出现「请处理/请核查/请关注」这类没有入口的祈使句。"""
    seen = {}

    def _fake_run(argv, **kw):
        seen["argv"] = argv
        with open(argv[2], encoding="utf-8") as f:
            seen["body"] = f.read()
        return _StubProc()

    monkeypatch.setattr(A.subprocess, "run", _fake_run)
    monkeypatch.delenv("QUANT_ALERT_SEVERITY", raising=False)
    A.alert("V1-ALERT-COPYCHECK", 1)
    body = seen["body"]
    for bad in ("请处理", "请核查", "请关注"):
        assert bad not in body
    assert "待派单" in body
    assert "--kind=ops:task_alert" in seen["argv"]
    assert "--severity=P1" in seen["argv"]
