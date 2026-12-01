# -*- coding: utf-8 -*-
"""FLOW-LEDGER merge gate（2026-12-01 t41，落实 D-20261130-002 的遗留判据）。

D1 三阶段 dry-run 一次跑完 / D2 rc≠0 阻断（不许降级成 warning）/ D3 merge 入口强制检查点
/ D4 dry-run 无副作用（不带 --apply）/ D5 每次执行落证据文件。
网络类（lark 不可达/超时）→ fail-open 但必须留痕；业务类 → fail-closed 阻断。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import merge_preflight as M  # noqa: E402

FLOW_FILE = "agent_platform/tools/flow_upsert.py"
OTHER = "tools/unrelated.py"


def run_gate(monkeypatch, files, rc=0, out="", err="", timeout_exc=False, ev=None):
    calls = []

    def runner(cmd, to):
        calls.append((cmd, to))
        if timeout_exc:
            raise subprocess.TimeoutExpired(cmd, to)
        return rc, out, err

    verdict, detail = M.flow_ledger_gate(files, runner=runner, evidence_dir=ev)
    return verdict, detail, calls


# ---------------------------------------------------------------- 1 不触发
def test_non_flow_change_does_not_run(monkeypatch, tmp_path):
    verdict, detail, calls = run_gate(monkeypatch, [OTHER, "docs/a.md"], ev=tmp_path)
    assert verdict == "skip" and detail == ""
    assert calls == [], "不命中台账路径时不许起子进程"
    assert list(tmp_path.glob("*.log")) == [], "不触发也不该写证据"


# ---------------------------------------------------------------- 2 通过
def test_pass_writes_evidence(tmp_path):
    verdict, detail, calls = run_gate(None, [FLOW_FILE], rc=0, out="库内现有: 1 行",
                                      ev=tmp_path)
    assert verdict == "pass"
    assert len(calls) == 1
    cmd = calls[0][0]
    assert any(str(x).endswith("flow_upsert.py") for x in cmd), cmd
    assert "--records" in cmd
    assert "--apply" not in cmd, "dry-run 必须不带 --apply（D4 无副作用）"
    evs = list(tmp_path.glob("*.log"))
    assert len(evs) == 1
    body = evs[0].read_text(encoding="utf-8")
    for k in ("time_utc:", "trigger_paths:", "command:", "rc: 0", "verdict: pass",
              "reason:", "duration_s:", "stdout[:400]"):
        assert k in body, (k, body)


# ---------------------------------------------------------------- 3 网络类 fail-open
@pytest.mark.parametrize("err", [
    "WinError 10060 connection refused",
    "requests.exceptions.ConnectTimeout: timed out",
    "getaddrinfo failed",
    "ETIMEDOUT",
    "Network is unreachable",
])
def test_network_error_is_fail_open_with_warning(tmp_path, err):
    verdict, detail, _ = run_gate(None, [FLOW_FILE], rc=1, err=err, ev=tmp_path)
    assert verdict == "fail-open", detail
    assert "fail-open" in detail
    body = list(tmp_path.glob("*.log"))[0].read_text(encoding="utf-8")
    assert "verdict: fail-open" in body
    assert "rc: 1" in body


# ---------------------------------------------------------------- 4 业务类 fail-closed
@pytest.mark.parametrize("err", [
    "json.decoder.JSONDecodeError: Expecting value",
    "字段缺失: 流水号",
    "permission denied: table",
    "AuthError: No usable credentials found for provider 'lark'",
])
def test_business_error_is_fail_closed(tmp_path, err):
    verdict, detail, _ = run_gate(None, [FLOW_FILE], rc=1, err=err, ev=tmp_path)
    assert verdict == "fail-closed", detail
    body = list(tmp_path.glob("*.log"))[0].read_text(encoding="utf-8")
    assert "verdict: fail-closed" in body


# ---------------------------------------------------------------- 5 超时 fail-open
def test_timeout_is_fail_open(tmp_path):
    verdict, detail, _ = run_gate(None, [FLOW_FILE], timeout_exc=True, ev=tmp_path)
    assert verdict == "fail-open"
    assert "lark 超时" in detail
    body = list(tmp_path.glob("*.log"))[0].read_text(encoding="utf-8")
    assert "lark 超时" in body


# ---------------------------------------------------------------- 6 触发集
@pytest.mark.parametrize("f,hit", [
    ("agent_platform/tools/flow_upsert.py", True),
    ("agent_platform/tools/flow_ledger/helper.py", True),
    ("tools/flow_ledger_payload.json", True),
    ("agent_platform/tools/flow_upsert_v2.py", False),  # 精确路径/目录前缀，不做模糊匹配
    ("tools/dispatch_task.py", False),
    ("agent_platform/tools/other.py", False),
])
def test_trigger_set(f, hit):
    assert bool(M.flow_ledger_trigger([f])) is hit


# ---------------------------------------------------------------- 8 证据文件名含短 hash
def test_evidence_name_has_short_hash(tmp_path):
    run_gate(None, [FLOW_FILE], rc=0, ev=tmp_path)
    name = list(tmp_path.glob("*.log"))[0].name
    assert name.endswith(".log") and "_" in name and len(name.split("_")[-1]) >= 8


# ---------------------------------------------------------------- fixture 能独立跑通（真实）
def test_fixture_payload_valid():
    p = Path(_TOOLS) / "flow_ledger_payload.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    recs = data["records"] if isinstance(data, dict) else data
    assert recs and isinstance(recs[0], dict) and recs[0].get("流水号")


# ---------------------------------------------------------------- 7 main 集成：fail-closed 阻断
def test_main_blocks_on_business_failure(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(M, "changed_files", lambda: [FLOW_FILE])
    monkeypatch.setattr(M, "merge_train_preflight", lambda files: (True, "ok"))
    monkeypatch.setattr(M, "composition_kernel_preflight", lambda files: (True, "ok"))
    monkeypatch.setattr(M, "merge_head_sha", lambda: "")
    monkeypatch.setattr(M, "consume_preflight_token", lambda sha, **kw: (False, "no token"))
    monkeypatch.setattr(M, "flow_ledger_gate",
                        lambda files, **kw: ("fail-closed", "rc=1 业务类｜触发=x"))
    monkeypatch.setattr(M, "dep_age_hint", lambda files: None)
    rc = M.main()
    out = capsys.readouterr().out
    assert rc == 1, out
    assert "FLOW-LEDGER dry-run 未过" in out


def test_main_passes_with_warning_on_network(monkeypatch, capsys):
    monkeypatch.setattr(M, "changed_files", lambda: [FLOW_FILE])
    monkeypatch.setattr(M, "merge_train_preflight", lambda files: (True, "ok"))
    monkeypatch.setattr(M, "composition_kernel_preflight", lambda files: (True, "ok"))
    monkeypatch.setattr(M, "merge_head_sha", lambda: "")
    monkeypatch.setattr(M, "consume_preflight_token", lambda sha, **kw: (False, "no token"))
    monkeypatch.setattr(M, "flow_ledger_gate",
                        lambda files, **kw: ("fail-open", "lark 超时（>120s）｜证据=/tmp/x.log"))
    called = {"gate": 0}

    def fake_run(cmd, **kw):
        called["gate"] += 1
        class R:
            returncode = 0
        return R()

    monkeypatch.setattr(M.subprocess, "run", fake_run)
    rc = M.main()
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "[flow-ledger][WARN] 本次合并未经 dry-run 验证" in out
    assert "留痕" in out


def test_main_skips_gate_when_not_triggered(monkeypatch, capsys):
    monkeypatch.setattr(M, "changed_files", lambda: [OTHER])
    monkeypatch.setattr(M, "merge_train_preflight", lambda files: (True, "ok"))
    monkeypatch.setattr(M, "composition_kernel_preflight", lambda files: (True, "ok"))
    monkeypatch.setattr(M, "merge_head_sha", lambda: "")
    monkeypatch.setattr(M, "consume_preflight_token", lambda sha, **kw: (False, "no token"))
    monkeypatch.setattr(M, "dep_age_hint", lambda files: None)
    seen = []
    monkeypatch.setattr(M, "flow_ledger_gate", lambda files, **kw: seen.append(files) or ("skip", ""))
    monkeypatch.setattr(M.subprocess, "run", lambda cmd, **kw: type("R", (), {"returncode": 0})())
    M.main()
    out = capsys.readouterr().out
    assert seen, "门函数仍会被调用（内部判 skip）"
    assert "[flow-ledger]" not in out
