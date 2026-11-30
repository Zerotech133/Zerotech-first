# -*- coding: utf-8 -*-
"""devtask 交付物类型判定单测（2026-11-30 t21）。

锁住三件事：
  ① `--kind` 缺省 = report（→ legion_worker=true，不置 code_worker）
  ② `--kind code` 带 --allowed-paths → code_worker=true，不置 legion_worker
  ③ `--kind code` 不带白名单 → **建单阶段** SystemExit，且不建 worktree
"""
from __future__ import annotations

import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import devtask as D  # noqa: E402


# ---------------------------------------------------------------- 纯函数
def test_kind_default_is_report():
    kind, paths = D.resolve_deliverable(None)
    assert kind == "report" and paths == []


def test_kind_report_explicit():
    assert D.resolve_deliverable("REPORT")[0] == "report"


def test_kind_code_with_paths():
    kind, paths = D.resolve_deliverable("code", "tools/x.py, tools/y/")
    assert kind == "code" and paths == ["tools/x.py", "tools/y/"]


def test_kind_code_falls_back_to_write_scope():
    kind, paths = D.resolve_deliverable("code", None, "runs/R1/")
    assert kind == "code" and paths == ["runs/R1/"]


def test_kind_code_without_paths_is_rejected():
    with pytest.raises(SystemExit) as ei:
        D.resolve_deliverable("code", None)
    assert "--allowed-paths" in str(ei.value)


def test_kind_unknown_is_rejected():
    with pytest.raises(SystemExit) as ei:
        D.resolve_deliverable("patch")
    assert "只接受 code / report" in str(ei.value)


def test_kind_report_does_not_need_paths():
    assert D.resolve_deliverable("report", None) == ("report", [])


# ---------------------------------------------------------------- 建单端到端
class FakeGit:
    def __init__(self):
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append(args)
        return None


@pytest.fixture()
def stub_new(monkeypatch, tmp_path):
    """把 cmd_new 的副作用全部截断：不建 worktree、不写账本、不发事件。"""
    git = FakeGit()
    monkeypatch.setattr(D, "_git", git)
    monkeypatch.setattr(D, "_tasks", lambda: {})
    saved = {}
    monkeypatch.setattr(D, "_save", lambda tasks, **kw: saved.update(tasks))
    monkeypatch.setattr(D, "_ckpt", lambda *a, **k: None)
    monkeypatch.setattr(D, "_seed_worktree_data", lambda *a, **k: None)
    monkeypatch.setattr(D, "_enforce_worktree_cap", lambda *a, **k: None)
    monkeypatch.setattr(D, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(D, "_ev_precheck", lambda *a, **k: [])
    monkeypatch.setattr(D, "_ears_lint", lambda *a, **k: [])
    monkeypatch.setattr(D, "_owner_check", lambda owner: (True, {}, 1))
    monkeypatch.setattr(D, "WT_DIR", str(tmp_path / ".worktrees"))
    monkeypatch.setattr(D, "_role_gate_check", lambda *a, **k: ([], False, []), raising=False)
    return git, saved


def _new(*argv):
    return D.cmd_new(*argv)


def test_cmd_new_default_kind_is_report(stub_new):
    git, saved = stub_new
    _new("T21-REPORT-001", "写一份周报", "--project", "quant")
    rec = saved["T21-REPORT-001"]
    assert rec["deliverable_kind"] == "report"
    assert rec.get("legion_worker") is True
    assert "code_worker" not in rec
    assert "allowed_paths" not in rec


def test_cmd_new_kind_code_sets_code_worker(stub_new):
    git, saved = stub_new
    _new("T21-CODE-001", "改一行", "--project", "quant",
         "--kind", "code", "--allowed-paths", "tools/x.py")
    rec = saved["T21-CODE-001"]
    assert rec["deliverable_kind"] == "code"
    assert rec.get("code_worker") is True
    assert "legion_worker" not in rec
    assert rec["allowed_paths"] == ["tools/x.py"]
    assert any(c[:2] == ("worktree", "add") for c in git.calls), "正常路径应建 worktree"


def test_cmd_new_kind_code_without_paths_creates_no_worktree(stub_new):
    git, saved = stub_new
    with pytest.raises(SystemExit) as ei:
        _new("T21-CODE-002", "改一行", "--project", "quant", "--kind", "code")
    assert "--allowed-paths" in str(ei.value)
    assert not any(c[:2] == ("worktree", "add") for c in git.calls), "被拒时不许建 worktree"
    assert "T21-CODE-002" not in saved, "被拒时不许落账"
