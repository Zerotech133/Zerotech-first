# -*- coding: utf-8 -*-
"""executor 新建文件能力（2026-11-30 t33）。

「新建」比「改已有」危险一档：新路径没有既有内容兜底，配合 acceptance 的 `python <脚本>`
白名单，等于「模型造一个脚本，系统立刻执行它」。所以：逐单显式开关 + 8 条硬闸 + 不自动 mkdir。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import legion_worker as L  # noqa: E402

TID = "T-CREATE-1"


def git(wt, *a):
    return subprocess.run(["git"] + list(a), cwd=str(wt), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                          env=L._git_env())


@pytest.fixture()
def wt(tmp_path, monkeypatch):
    """带一个已存在文件与一个已存在目录（tools/）的最小仓。"""
    monkeypatch.setattr(L, "WORKTREES", tmp_path / ".worktrees")
    monkeypatch.setattr(L, "OUT", tmp_path / "out")
    repo = tmp_path / ".worktrees" / TID
    (repo / "tools").mkdir(parents=True)
    (repo / "calc.py").write_bytes(b"def add(a, b):\n    return a + b\n")
    (repo / "tools" / "exist.py").write_bytes(b"x = 1\n")
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@x.invalid")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    return repo


def task(**kw):
    base = {"tid": TID, "desc": "写个取证脚本", "owner": "DEV1", "deliverable_kind": "code",
            "code_worker": True, "allowed_paths": ["tools/", "calc.py"]}
    base.update(kw)
    return base


def create_patch(path, content, **extra):
    p = {"create": True, "file": path, "new": content}
    p.update(extra)
    return p


def set_model(monkeypatch, patches, summary="test"):
    body = json.dumps({"patches": patches, "summary": summary}, ensure_ascii=False)
    monkeypatch.setattr(L, "_model_call", lambda a, l, p: (body, "fake"))


# ---------------------------------------------------------------- 1 正向
def test_create_new_file_commits(wt, monkeypatch, capsys):
    set_model(monkeypatch, [create_patch("tools/probe.py", "print('ok')\n")])
    res = L.execute_code_one(TID, task(allow_new_files=True))
    capsys.readouterr()
    assert res["created"] == ["tools/probe.py"] and res["commit"]
    assert (wt / "tools" / "probe.py").read_text(encoding="utf-8") == "print('ok')\n"
    assert git(wt, "show", "--stat", "HEAD").stdout.count("probe.py") >= 1


def test_create_logs_bytes(wt, monkeypatch, capsys):
    set_model(monkeypatch, [create_patch("tools/p2.py", "x = 1\n")])
    L.execute_code_one(TID, task(allow_new_files=True))
    out = capsys.readouterr().out
    assert "[create] tools/p2.py (+6 B)" in out


# ---------------------------------------------------------------- 2 未开白
def test_create_not_allowed(wt, monkeypatch):
    set_model(monkeypatch, [create_patch("tools/probe.py", "x\n")])
    before = git(wt, "status", "--porcelain").stdout
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task())          # 没开 allow_new_files
    assert ei.value.code == "create_not_allowed"
    assert not (wt / "tools" / "probe.py").exists()
    assert git(wt, "status", "--porcelain").stdout == before


# ---------------------------------------------------------------- 3~10 硬闸
def test_create_existing_file_rejected(wt, monkeypatch):
    set_model(monkeypatch, [create_patch("tools/exist.py", "x\n")])
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allow_new_files=True))
    assert ei.value.code == "file_exists"


def test_create_out_of_scope(wt, monkeypatch):
    set_model(monkeypatch, [create_patch("other/evil.py", "x\n")])
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allow_new_files=True))
    assert ei.value.code == "out_of_scope"


def test_create_path_escape(wt, monkeypatch):
    set_model(monkeypatch, [create_patch("../escape.py", "x\n")])
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allow_new_files=True))
    assert ei.value.code == "path_escape"


def test_create_into_git_dir(wt, monkeypatch):
    set_model(monkeypatch, [create_patch(".git/hook.py", "x\n")])
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allow_new_files=True))
    assert ei.value.code == "deny_path"


def test_create_with_nul_rejected(wt, monkeypatch):
    set_model(monkeypatch, [create_patch("tools/blob.py", "a\x00b")])
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allow_new_files=True))
    assert ei.value.code == "bad_content"


def test_create_too_large(wt, monkeypatch):
    big = "x" * (65 * 1024)
    set_model(monkeypatch, [create_patch("tools/big.py", big)])
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allow_new_files=True))
    assert ei.value.code == "create_too_large"


@pytest.mark.parametrize("name", ["evil.exe", "evil.bat", "evil.dll", "evil.vbs", "evil.lnk"])
def test_create_executable_ext_rejected(wt, monkeypatch, name):
    set_model(monkeypatch, [create_patch("tools/" + name, "x\n")])
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allow_new_files=True))
    assert ei.value.code == "ext_not_allowed"


def test_create_missing_parent_rejected(wt, monkeypatch):
    set_model(monkeypatch, [create_patch("tools/deep/dir/x.py", "x\n")])
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allow_new_files=True))
    assert ei.value.code == "parent_missing"
    assert not (wt / "tools" / "deep").exists(), "不许自动 mkdir"


def test_create_and_old_both_rejected(wt):
    body = json.dumps({"patches": [{"create": True, "file": "tools/a.py",
                                    "old": "x", "new": "y"}]}, ensure_ascii=False)
    with pytest.raises(L.CodeExecError) as ei:
        L.parse_patch_json(body)
    assert ei.value.code == "bad_patch"


# ---------------------------------------------------------------- 11 混用
def test_mixed_patch_edit_and_create(wt, monkeypatch):
    set_model(monkeypatch, [
        {"file": "calc.py", "old": "return a + b", "new": "return (a + b)"},
        create_patch("tools/probe.py", "print('probe')\n"),
    ])
    res = L.execute_code_one(TID, task(allow_new_files=True))
    assert res["created"] == ["tools/probe.py"]
    assert "return (a + b)" in (wt / "calc.py").read_text(encoding="utf-8")
    assert (wt / "tools" / "probe.py").is_file()


# ---------------------------------------------------------------- 12 回滚
def test_rollback_removes_created_file(wt, monkeypatch):
    """改一条 + 建一条，让 commit 失败 → 改的复原、建的消失。"""
    hook = wt / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho blocked\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    set_model(monkeypatch, [
        {"file": "calc.py", "old": "return a + b", "new": "return (a + b)"},
        create_patch("tools/probe.py", "print('probe')\n"),
    ])
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allow_new_files=True))
    assert ei.value.code == "commit_failed"
    assert git(wt, "status", "--porcelain").stdout.strip() == "", "回滚后工作区必须干净"
    assert not (wt / "tools" / "probe.py").exists(), "clean -fdq 必须吃掉新建文件"
    assert "return a + b\n" in (wt / "calc.py").read_text(encoding="utf-8")


# ---------------------------------------------------------------- prompt 提示
def test_prompt_mentions_create_only_when_allowed(wt):
    on = L.code_prompt(TID, task(allow_new_files=True), wt, ["tools/", "calc.py"])
    off = L.code_prompt(TID, task(), wt, ["tools/", "calc.py"])
    assert "允许新建" in on and '"create":true' in on
    assert "不得新建" in off and '"create":true' not in off
