# -*- coding: utf-8 -*-
"""verify_analyst1_feishu 的单元用例：tmp_path 构造假 hermes home，绝不碰真实 ~/.hermes。

核心目标：把「残缺 .env / 平台未连接 / MCP 未验证」一律判为 NOT_BOUND，
防止验收脚本自身成为汇报失真源。编号类断言用 len() 派生。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

_spec = importlib.util.spec_from_file_location(
    "verify_analyst1_feishu_under_test",
    str(REPO / "agent_platform/tools/verify_analyst1_feishu.py"))
assert _spec is not None and _spec.loader is not None
verify = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verify)

REF_VALUES = {
    "FEISHU_APP_ID": "ref-app-id",
    "FEISHU_APP_SECRET": "ref-app-secret",
    "FEISHU_BOT_OPEN_ID": "ref-bot-id",
    "FEISHU_DOMAIN": "ref-domain",
    "FEISHU_CONNECTION_MODE": "ref-mode",
    "FEISHU_ALLOWED_USERS": "ref-users",
    "FEISHU_GROUP_POLICY": "ref-policy",
}
OWN_VALUES = {k: "analyst1-" + k.lower() for k in verify.DEDICATED}
SHARED = ("FEISHU_DOMAIN", "FEISHU_CONNECTION_MODE",
          "FEISHU_ALLOWED_USERS", "FEISHU_GROUP_POLICY")


def _make_home(tmp_path, *, env_kind="none", platform="none", registered=True):
    home = tmp_path / "hermes"
    (home / "profiles" / "acad1").mkdir(parents=True)
    (home / "profiles" / "analyst1").mkdir(parents=True)
    (home / "profiles" / "acad1" / ".env").write_text(
        "\n".join("%s=%s" % (k, v) for k, v in REF_VALUES.items()) + "\n",
        encoding="utf-8")

    env_path = home / "profiles" / "analyst1" / ".env"
    if env_kind != "none":
        lines = ["# Per-profile secrets - ANALYST1",
                 "HERMES_PROFILE_ID=ANALYST1",
                 "HERMES_PROFILE_SEAT=ANALYST1"]
        dedicated = {}
        if env_kind == "full":
            dedicated = OWN_VALUES
        elif env_kind == "reused":
            dedicated = {k: REF_VALUES[k] for k in verify.DEDICATED}
        lines += ["%s=%s" % (k, dedicated[k]) for k in verify.DEDICATED
                  if k in dedicated]
        lines += ["%s=%s" % (k, REF_VALUES[k]) for k in SHARED]
        env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    cfg = "mcp_servers:\n  analyst1:\n    command: python\n    args: []\n" if registered \
        else "mcp_servers: {}\n"
    (home / "profiles" / "analyst1" / "config.yaml").write_text(cfg, encoding="utf-8")

    platforms = {}
    if platform == "connected":
        platforms[verify.PLATFORM_KEY] = {
            "state": "connected", "error_code": None, "needs_attention": False,
        }
    elif platform == "error":
        platforms[verify.PLATFORM_KEY] = {
            "state": "error", "error_code": "upstream_failure",
            "needs_attention": True,
        }
    (home / "gateway_state.json").write_text(
        json.dumps({"gateway_state": "running", "platforms": platforms}),
        encoding="utf-8")
    return home


def _fake_probe(home, repo, timeout=None):
    return {
        "spawned": True, "tools": sorted(verify.EXPECTED_TOOLS),
        "tools_ok": True, "activity_state": "停摆/待领单",
        "protocol_version": verify.PROTOCOL_VERSION, "error": None,
    }


def test_incomplete_env_reports_not_bound(tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "probe_mcp", _fake_probe)
    report = verify.evaluate(_make_home(tmp_path, env_kind="incomplete"))
    assert report["overall"] == "NOT_BOUND"
    assert "env_missing_dedicated_keys" in report["blocking"]
    assert "platform_not_connected" in report["blocking"]
    assert report["env"]["exists"] is True
    assert report["env"]["complete"] is False
    assert report["session_question_verified"] is False
    assert report["mcp"]["activity_state"] == "停摆/待领单"


def test_connected_platform_alone_never_reports_bound(tmp_path, monkeypatch):
    """只看平台 state 就报成功 = 汇报失真，必须被拦下。"""
    monkeypatch.setattr(verify, "probe_mcp", _fake_probe)
    home = _make_home(tmp_path, env_kind="incomplete", platform="connected")
    report = verify.evaluate(home)
    assert report["platform"]["connected"] is True
    assert report["overall"] == "NOT_BOUND"
    assert "env_missing_dedicated_keys" in report["blocking"]


def test_full_env_connected_platform_and_tools_reports_bound(tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "probe_mcp", _fake_probe)
    home = _make_home(tmp_path, env_kind="full", platform="connected")
    report = verify.evaluate(home)
    assert report["overall"] == "BOUND"
    assert report["blocking"] == []
    assert report["env"]["complete"] is True
    assert report["platform"]["state"] == "connected"
    assert report["profile_mcp"]["registered"] is True
    # 会话侧问句仍未被脚本代验，绝不因 BOUND 而自动置真
    assert report["session_question_verified"] is False


def test_reused_bot_env_blocks_bound(tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "probe_mcp", _fake_probe)
    home = _make_home(tmp_path, env_kind="reused", platform="connected")
    report = verify.evaluate(home)
    assert report["overall"] == "NOT_BOUND"
    assert "env_reuses_other_bot" in report["blocking"]


def test_no_mcp_never_reports_bound(tmp_path):
    """不可测 != 通过：跳过 MCP 探测必须阻止 BOUND 判定。"""
    home = _make_home(tmp_path, env_kind="full", platform="connected")
    report = verify.evaluate(home, with_mcp=False)
    assert report["overall"] == "NOT_BOUND"
    assert "mcp_tools_not_verified" in report["blocking"]
    assert report["mcp"]["activity_state"] is None


def test_platform_error_state_is_not_connected(tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "probe_mcp", _fake_probe)
    home = _make_home(tmp_path, env_kind="full", platform="error")
    plat = verify.check_platform(home)
    assert plat["present"] is True
    assert plat["connected"] is False
    assert verify.evaluate(home)["overall"] == "NOT_BOUND"


def test_missing_profile_mcp_registration_blocks_bound(tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "probe_mcp", _fake_probe)
    home = _make_home(tmp_path, env_kind="full", platform="connected",
                      registered=False)
    report = verify.evaluate(home)
    assert report["overall"] == "NOT_BOUND"
    assert "profile_mcp_not_registered" in report["blocking"]
