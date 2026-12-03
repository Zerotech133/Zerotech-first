# -*- coding: utf-8 -*-
"""send_feishu 群兜底单测（W3）：openapi 失败后 lark-cli chat 兜底、失败如实留证。"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import send_feishu as sf  # noqa: E402


class _Run:
    def __init__(self, stdout="", stderr="", rc=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = rc


def test_group_fallback_success(monkeypatch, capsys):
    monkeypatch.setattr(
        sf,
        "_send_openapi",
        lambda *a, **kw: (False, "openapi_fallback: err HTTP 400 bad"),
    )
    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")
    monkeypatch.setattr(sf, "_flow_record", lambda ok, target: None)
    monkeypatch.setattr(
        sf.subprocess,
        "run",
        lambda *a, **kw: _Run(
            stdout=json.dumps({"ok": True, "data": {"message_id": "om_fb"}})
        ),
    )
    ok = sf.send_content_to("oc_x", "chat_id", '{"text":"hi"}', "text")
    assert ok is True
    assert "SEND_OK" in capsys.readouterr().out


def test_group_fallback_failure_reports_both(monkeypatch, capsys):
    monkeypatch.setattr(
        sf,
        "_send_openapi",
        lambda *a, **kw: (False, "openapi_fallback: err HTTP 400 bad"),
    )
    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")
    monkeypatch.setattr(sf, "_flow_record", lambda ok, target: None)
    monkeypatch.setattr(
        sf.subprocess,
        "run",
        lambda *a, **kw: _Run(stdout="", stderr="cli denied", rc=1),
    )
    ok = sf.send_content_to("oc_x", "chat_id", '{"text":"hi"}', "text")
    assert ok is False
    out = capsys.readouterr().out
    assert "SEND_FAIL" in out and "lark-cli" in out


def test_openid_target_has_no_cli_fallback(monkeypatch, capsys):
    called = {"run": 0}
    monkeypatch.setattr(
        sf, "_send_openapi", lambda *a, **kw: (False, "openapi_fallback: err")
    )
    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")

    def _run(*a, **kw):
        called["run"] += 1
        return _Run(stdout=json.dumps({"ok": True}))

    monkeypatch.setattr(sf.subprocess, "run", _run)
    monkeypatch.setattr(sf, "_flow_record", lambda ok, target: None)
    ok = sf.send_content_to("ou_x", "open_id", '{"text":"hi"}', "text")
    assert ok is False and called["run"] == 0


def test_lark_cli_send_chat_parses_notice_and_json(monkeypatch):
    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")
    out = 'WARN some notice\n{\n  "ok": true,\n  "message_id": "om_9"\n}'
    monkeypatch.setattr(sf.subprocess, "run", lambda *a, **kw: _Run(stdout=out))
    ok, detail = sf._lark_cli_send_chat('{"text":"hi"}', "text", "oc_x")
    assert ok is True and detail == "om_9"


def test_lark_cli_send_chat_no_binary(monkeypatch):
    monkeypatch.setattr(sf, "find_lark_cli", lambda: None)
    ok, detail = sf._lark_cli_send_chat('{"text":"hi"}', "text", "oc_x")
    assert ok is False and "no lark-cli" in detail


# ── 2026-10-25 收口：lark-cli 网络类失败重试一次 ─────────────
_TRANSIENT = (
    '{\n  "ok": false,\n  "identity": "bot",\n  "error": {\n'
    '    "type": "network",\n    "subtype": "transport",\n'
    '    "message": "API transport error"\n  }\n}'
)
_OK_OUT = '{\n  "ok": true,\n  "message_id": "om_retry"\n}'


def test_send_content_retries_transient_network(monkeypatch, capsys):
    calls = {"n": 0}

    def fake_run(*a, **kw):
        calls["n"] += 1
        return _Run(stdout=_TRANSIENT if calls["n"] == 1 else _OK_OUT)

    monkeypatch.setattr(
        sf, "_send_openapi", lambda *a, **kw: (False, "hub HTTP 503")
    )
    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")
    # b1 桩：域未知（whoami 不可用）→ 校验放行，本用例只测瞬时重试语义
    monkeypatch.setattr(sf, "_lark_cli_app", lambda exe: None)
    monkeypatch.setattr(sf, "_target_registered_app", lambda uid: None)
    monkeypatch.setattr(sf.subprocess, "run", fake_run)
    monkeypatch.setattr(sf.time, "sleep", lambda s: None)
    monkeypatch.setattr(sf, "_flow_record", lambda ok, target: None)
    ok = sf.send_content('{"text":"hi"}', "text")
    assert ok is True and calls["n"] == 2  # 第一次 network，重试成功


def test_lark_cli_chat_retries_transient_network(monkeypatch):
    calls = {"n": 0}

    def fake_run(*a, **kw):
        calls["n"] += 1
        return _Run(stdout=_TRANSIENT if calls["n"] == 1 else _OK_OUT)

    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")
    monkeypatch.setattr(sf.subprocess, "run", fake_run)
    monkeypatch.setattr(sf.time, "sleep", lambda s: None)
    ok, detail = sf._lark_cli_send_chat('{"text":"hi"}', "text", "oc_x")
    assert ok is True and detail == "om_retry" and calls["n"] == 2


def test_lark_cli_retry_exhausted_returns_last(monkeypatch):
    calls = {"n": 0}

    def fake_run(*a, **kw):
        calls["n"] += 1
        return _Run(stdout=_TRANSIENT)

    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")
    monkeypatch.setattr(sf.subprocess, "run", fake_run)
    monkeypatch.setattr(sf.time, "sleep", lambda s: None)
    ok, detail = sf._lark_cli_send_chat('{"text":"hi"}', "text", "oc_x")
    assert ok is False and calls["n"] == 2


# ── b1（CMP-265→CMP-271，2026-12-03 批）：deny 放弃 + 登记域校验 ─────


def test_hub_policy_deny_classification():
    # 闸门策略性 deny（hub 200 + ok:false 决策）→ True
    assert sf._hub_policy_deny("silent window") is True
    assert sf._hub_policy_deny("quota block: plan=free sent=40 quota=40") is True
    assert sf._hub_policy_deny("hub deny") is True
    assert sf._hub_policy_deny("missing content/receive_id") is True
    # 鉴权/传输失败（hub 前缀族）→ False，兜底保留
    assert sf._hub_policy_deny("hub authorization not configured") is False
    assert sf._hub_policy_deny("hub authorization denied") is False
    assert sf._hub_policy_deny("hub HTTP 503") is False
    assert sf._hub_policy_deny("hub unavailable or invalid response") is False
    assert sf._hub_policy_deny("") is False
    assert sf._hub_policy_deny(None) is False


def test_send_content_deny_skips_personal_fallback(monkeypatch, capsys):
    state = {"run": 0, "flow": 0}

    monkeypatch.setattr(
        sf, "_send_openapi", lambda *a, **kw: (False, "silent window")
    )
    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")

    def _run(*a, **kw):
        state["run"] += 1
        return _Run(stdout=_OK_OUT)

    monkeypatch.setattr(sf.subprocess, "run", _run)
    monkeypatch.setattr(sf, "_flow_record", lambda ok, target: state.__setitem__("flow", state["flow"] + 1))
    ok = sf.send_content('{"text":"hi"}', "text")
    out = capsys.readouterr().out
    assert ok is False
    assert state["run"] == 0, "策略性 deny 后不得发起 lark-cli"
    assert state["flow"] == 0, "未发起 lark-cli 不得补 lark-cli 失败埋点"
    assert "SEND_FAIL" in out and "hub-deny" in out


def test_send_content_transport_failure_keeps_fallback(monkeypatch, capsys):
    state = {"run": 0}

    monkeypatch.setattr(
        sf, "_send_openapi", lambda *a, **kw: (False, "hub unavailable or invalid response")
    )
    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")
    monkeypatch.setattr(sf, "_lark_cli_app", lambda exe: None)
    monkeypatch.setattr(sf, "_target_registered_app", lambda uid: None)

    def _run(*a, **kw):
        state["run"] += 1
        return _Run(stdout="boom")

    monkeypatch.setattr(sf.subprocess, "run", _run)
    monkeypatch.setattr(sf.time, "sleep", lambda s: None)
    monkeypatch.setattr(sf, "_flow_record", lambda ok, target: None)
    ok = sf.send_content('{"text":"hi"}', "text")
    assert ok is False and state["run"] >= 1, "传输类失败保留兜底"


def test_send_content_domain_guard_skips_cross_app_hop(monkeypatch, capsys):
    state = {"hops": []}

    monkeypatch.setattr(
        sf, "_send_openapi", lambda *a, **kw: (False, "hub HTTP 503")
    )
    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")
    monkeypatch.setattr(sf, "_lark_cli_app", lambda exe: "cli_other")
    monkeypatch.setattr(
        sf,
        "_target_registered_app",
        lambda uid: "cli_canonical" if uid == sf.USER_ID else None,
    )

    def _run(args, *a, **kw):
        state["hops"].append(args[args.index("--user-id") + 1])
        return _Run(stdout="")

    monkeypatch.setattr(sf.subprocess, "run", _run)
    monkeypatch.setattr(sf.time, "sleep", lambda s: None)
    monkeypatch.setattr(sf, "_flow_record", lambda ok, target: None)
    ok = sf.send_content('{"text":"hi"}', "text")
    out = capsys.readouterr().out
    assert ok is False
    # 第一跳（登记 canonical ≠ lark-cli 域）被拦，仅第二跳（未登记）真实发起
    assert state["hops"] == [sf.USER_ID_LARK]
    assert "SEND_FAIL" in out


def test_send_content_domain_guard_blocks_all_no_cli_call(monkeypatch, capsys):
    state = {"run": 0, "flow": 0}

    monkeypatch.setattr(
        sf, "_send_openapi", lambda *a, **kw: (False, "hub HTTP 503")
    )
    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")
    monkeypatch.setattr(sf, "_lark_cli_app", lambda exe: "cli_other")
    monkeypatch.setattr(sf, "_target_registered_app", lambda uid: "cli_canonical")

    def _run(*a, **kw):
        state["run"] += 1
        return _Run(stdout=_OK_OUT)

    monkeypatch.setattr(sf.subprocess, "run", _run)
    monkeypatch.setattr(sf, "_flow_record", lambda ok, target: state.__setitem__("flow", state["flow"] + 1))
    ok = sf.send_content('{"text":"hi"}', "text")
    out = capsys.readouterr().out
    assert ok is False
    assert state["run"] == 0 and state["flow"] == 0
    assert "domain-guarded" in out


def test_lark_cli_app_parses_profile_json(monkeypatch):
    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")
    out = (
        "notice line\n{\n  \"profile\": \"cli_aa74f6de54badccd\",\n"
        "  \"appId\": \"cli_aa74f6de54badccd\"\n}"
    )
    monkeypatch.setattr(sf.subprocess, "run", lambda *a, **kw: _Run(stdout=out))
    sf._LARK_CLI_APP_CACHE.clear()
    assert sf._lark_cli_app(r"C:\fake\lark-cli.exe") == "cli_aa74f6de54badccd"


def test_lark_cli_app_unknown_on_failure(monkeypatch):
    monkeypatch.setattr(sf, "find_lark_cli", lambda: r"C:\fake\lark-cli.exe")

    def _boom(*a, **kw):
        raise OSError("no exe")

    monkeypatch.setattr(sf.subprocess, "run", _boom)
    sf._LARK_CLI_APP_CACHE.clear()
    assert sf._lark_cli_app(r"C:\fake\lark-cli.exe") is None
