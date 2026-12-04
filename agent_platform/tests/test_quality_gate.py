"""quality_gate 测试（WO-SEAT-REAL-B2D）。"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

_WT = Path(__file__).resolve().parents[2]
_TOOL = _WT / "agent_platform" / "tools" / "quality_gate.py"
_spec = importlib.util.spec_from_file_location("quality_gate", str(_TOOL))
QG = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(QG)


class _P:
    def __init__(self, rc, out=""):
        self.returncode = rc
        self.stdout = out
        self.stderr = ""


def test_run_checks_all_ok(monkeypatch):
    monkeypatch.setattr(
        QG, "_run", lambda argv, timeout=QG.TIMEOUT, env=None: {"ok": True, "rc": 0}
    )
    res = QG.run_checks()
    assert res["ok"] is True and set(res["checks"]) == {
        "compileall",
        "ports",
        "secrets",
        "names",
        "capabilities",
        "evals",
        "tests",
    }


def test_run_checks_one_fail(monkeypatch):
    calls = {"n": 0}

    def fake(argv, timeout=QG.TIMEOUT, env=None):
        calls["n"] += 1
        return {"ok": calls["n"] != 2, "rc": 0 if calls["n"] != 2 else 1}

    monkeypatch.setattr(QG, "_run", fake)
    res = QG.run_checks()
    assert res["ok"] is False
    assert res["checks"]["ports"]["ok"] is False


def test_main_emits_per_seat_and_records(tmp_path, monkeypatch):
    monkeypatch.setattr(
        QG, "run_checks", lambda *a, **k: {"ok": True, "checks": {}, "generated_at": "x"}
    )
    calls = []
    monkeypatch.setattr(QG, "emit_audit", lambda s, r: calls.append(s) or {"ok": True})
    monkeypatch.delenv(QG.KILL_ENV, raising=False)
    rc = QG.main(["--seats", "QA1,SEC1", "--status-dir", str(tmp_path), "--quiet"])
    assert rc == 0
    assert calls == ["QA1", "SEC1"]
    assert (tmp_path / "status.json").is_file()
    assert (tmp_path / "QA1" / "status.json").is_file()


def test_kill_switch(tmp_path, monkeypatch):
    monkeypatch.setenv(QG.KILL_ENV, "off")
    rc = QG.main(["--seats", "QA1", "--status-dir", str(tmp_path / "st"), "--quiet"])
    assert rc == 0 and not (tmp_path / "st").exists()


def test_run_timeout(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="x", timeout=1)

    monkeypatch.setattr(QG.subprocess, "run", boom)
    out = QG._run(["x"])
    assert out["ok"] is False and out["error"] == "timeout"


def test_env_with_git_adds_git_path():
    import os

    env = QG._env_with_git()
    git_dirs = [
        d
        for d in (
            r"C:\Program Files\Git\cmd",
            r"C:\Program Files\Git\bin",
            r"C:\Program Files (x86)\Git\cmd",
        )
        if os.path.isdir(d)
    ]
    if not git_dirs:
        import pytest

        pytest.skip("本机无 Git 安装目录")
    assert any(d in env["PATH"] for d in git_dirs)


def test_secrets_uses_explicit_paths(monkeypatch):
    """S4U 任务下 git 可能不可用 → secrets 检查必须显式扫目录（不依赖 git）。"""
    seen = []

    def fake(argv, timeout=QG.TIMEOUT, env=None):
        seen.append(argv)
        return {"ok": True, "rc": 0}

    monkeypatch.setattr(QG, "_run", fake)
    res = QG.run_checks()
    assert res["ok"] is True
    secrets = [a for a in seen if any("scan_secrets" in str(x) for x in a)]
    assert secrets and "--paths" in secrets[0]
    assert "agent_platform" in secrets[0] and "docs" in secrets[0]


# ---- CMP-152 方案A：tests 检查解释器可配置（显式参数 > 环境变量 > 默认） ----


def test_resolve_tests_python_default_unchanged(monkeypatch):
    """未配置时用默认解释器，行为不变、无告警。"""
    monkeypatch.delenv(QG.TESTS_PYTHON_ENV, raising=False)
    exe, warn = QG._resolve_tests_python("pyDefault")
    assert exe == "pyDefault" and warn is None


def test_resolve_tests_python_env_override(monkeypatch):
    """环境变量指向真实存在的解释器 → tests 检查用之（当前载体 PATH python 缺 pytest）。"""
    monkeypatch.setenv(QG.TESTS_PYTHON_ENV, sys.executable)
    exe, warn = QG._resolve_tests_python("pyDefault")
    assert exe == sys.executable and warn is None


def test_resolve_tests_python_explicit_beats_env(monkeypatch):
    """显式参数优先级高于环境变量。"""
    monkeypatch.setenv(QG.TESTS_PYTHON_ENV, "pyFromEnv")
    exe, warn = QG._resolve_tests_python("pyDefault", sys.executable)
    assert exe == sys.executable and warn is None


def test_resolve_tests_python_missing_falls_back_with_warning(monkeypatch):
    """配置的解释器不存在 → 回退默认 + 告警（不硬编码路径、默认行为不变）。"""
    monkeypatch.delenv(QG.TESTS_PYTHON_ENV, raising=False)
    missing = r"C:\__no_such_python_3f7a1c92__\python.exe"
    exe, warn = QG._resolve_tests_python("pyDefault", missing)
    assert exe == "pyDefault"
    assert warn and "回退" in warn and missing in warn


def test_run_checks_tests_argv_uses_configured_interpreter(monkeypatch):
    """tests 项用配置解释器跑 pytest；其余检查仍用默认解释器。"""
    seen = []

    def fake(argv, timeout=QG.TIMEOUT, env=None):
        seen.append(list(argv))
        return {"ok": True, "rc": 0}

    monkeypatch.setattr(QG, "_run", fake)
    res = QG.run_checks(py="pyDefault", tests_py=sys.executable)
    tests_argv = next(a for a in seen if a[1:3] == ["-m", "pytest"])
    other = [a for a in seen if a is not tests_argv]
    assert tests_argv[0] == sys.executable
    assert other and all(a[0] == "pyDefault" for a in other)
    assert res["ok"] is True and "warnings" not in res


def test_run_checks_warns_when_tests_python_missing(monkeypatch):
    """配置解释器缺失 → 回退默认且结果带 warnings（status.json 可见）。"""
    monkeypatch.setattr(
        QG, "_run", lambda argv, timeout=QG.TIMEOUT, env=None: {"ok": True, "rc": 0}
    )
    res = QG.run_checks(py="pyDefault", tests_py=r"C:\__no_such__\python.exe")
    assert res["ok"] is True
    assert res.get("warnings") and "回退" in res["warnings"][0]


def test_resolve_tests_python_env_missing_falls_back(monkeypatch):
    """环境变量配置的解释器不存在 → 同样回退默认并告警（CMP-152 方案A 补回归）。"""
    missing = r"C:\__no_such_env_3f7a1c92__\python.exe"
    monkeypatch.setenv(QG.TESTS_PYTHON_ENV, missing)
    exe, warn = QG._resolve_tests_python("pyDefault")
    assert exe == "pyDefault"
    assert warn and "回退" in warn and missing in warn


def test_run_checks_tests_argv_uses_env_interpreter(monkeypatch):
    """仅环境变量配置时 tests 项同样用之（run_checks 集成路径回归，CMP-152 方案A）。"""
    seen = []

    def fake(argv, timeout=QG.TIMEOUT, env=None):
        seen.append(list(argv))
        return {"ok": True, "rc": 0}

    monkeypatch.setattr(QG, "_run", fake)
    monkeypatch.setenv(QG.TESTS_PYTHON_ENV, sys.executable)
    res = QG.run_checks(py="pyDefault")
    tests_argv = next(a for a in seen if a[1:3] == ["-m", "pytest"])
    other = [a for a in seen if a is not tests_argv]
    assert tests_argv[0] == sys.executable
    assert other and all(a[0] == "pyDefault" for a in other)
    assert res["ok"] is True and "warnings" not in res


def test_resolve_tests_python_blank_env_uses_default(monkeypatch):
    """环境变量为空白串视同未配置 → 默认解释器、无告警（CMP-152 方案A 边界回归）。"""
    monkeypatch.setenv(QG.TESTS_PYTHON_ENV, "   ")
    exe, warn = QG._resolve_tests_python("pyDefault")
    assert exe == "pyDefault" and warn is None


def test_resolve_tests_python_empty_explicit_defers_to_env(monkeypatch):
    """显式参数为空串时不视为显式配置 → 让位环境变量（优先级链边界回归）。"""
    monkeypatch.setenv(QG.TESTS_PYTHON_ENV, sys.executable)
    exe, warn = QG._resolve_tests_python("pyDefault", "")
    assert exe == sys.executable and warn is None

