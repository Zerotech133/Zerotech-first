# -*- coding: utf-8 -*-
"""三层叠加造出 0 字节脚本（2026-11-30 t36）。

现场：D-20261130-007 的 attempt2 输出里同一个 `new` key 出现两次
（`"new":"<5123 字符>","new":""`）——
  ① json.loads 静默取最后一个 → new=""；
  ② create 不查空 → 写出 0 字节；
  ③ 验收跑空脚本 rc=0 → done。
任何一层挡住都不会假闭环，所以三层都修，并且用真实文件回放。
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import legion_worker as L  # noqa: E402

TID = "T-DUP-1"
REAL = Path(r"C:\项目\老田的AI助手\agent_platform\data\worker_outputs"
            r"\D-20261130-007.attempt2.txt")


def git(wt, *a):
    return subprocess.run(["git"] + list(a), cwd=str(wt), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                          env=L._git_env())


@pytest.fixture()
def wt(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "WORKTREES", tmp_path / ".worktrees")
    monkeypatch.setattr(L, "OUT", tmp_path / "out")
    repo = tmp_path / ".worktrees" / TID
    (repo / "tools").mkdir(parents=True)
    (repo / "calc.py").write_bytes(b"def add(a, b):\n    return a + b\n")
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@x.invalid")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    return repo


def task(**kw):
    base = {"tid": TID, "desc": "写取证脚本", "owner": "DEV1", "deliverable_kind": "code",
            "code_worker": True, "allowed_paths": ["tools/", "calc.py"],
            "allow_new_files": True}
    base.update(kw)
    return base


def set_model(monkeypatch, payload):
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    monkeypatch.setattr(L, "_model_call", lambda a, l, p: (text, "fake"))


# ---------------------------------------------------------------- 1 真实回放
@pytest.mark.skipif(not REAL.is_file(), reason="真实现场文件不在")
def test_real_attempt2_duplicate_key_rejected():
    text = REAL.read_text(encoding="utf-8", errors="replace")
    seg = text[text.find("{"):]
    assert '"new"' in seg and seg.count('"new"') == 2, "现场应有两个 new key"
    with pytest.raises(L.CodeExecError) as ei:
        L.parse_patch_json(seg)
    assert ei.value.code == "ambiguous_output"
    assert "重复 key" in ei.value.detail and "new" in ei.value.detail


def test_duplicate_key_nested_also_rejected():
    body = ('{"patches":[{"create":true,"file":"tools/a.py","new":"x=1\\n",'
            '"meta":{"a":1,"a":2}}]}')
    with pytest.raises(L.CodeExecError) as ei:
        L.parse_patch_json(body)
    assert ei.value.code == "ambiguous_output" and "a" in ei.value.detail


def test_duplicate_key_does_not_write(wt, monkeypatch, capsys):
    body = ('{"patches":[{"create":true,"file":"tools/x.py","new":"print(1)\\n",'
            '"new":""}]}')
    set_model(monkeypatch, body)
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task())
    capsys.readouterr()
    assert ei.value.code == "ambiguous_output"
    assert not (wt / "tools" / "x.py").exists(), "歧义输出不许落盘"


def test_ambiguous_output_is_retryable():
    assert "ambiguous_output" in L.CODE_RETRYABLE


# ---------------------------------------------------------------- 2/3 空内容
def test_create_empty_content_rejected(wt):
    with pytest.raises(L.CodeExecError) as ei:
        L.check_create(wt, "tools/a.py", "", ["tools/"])
    assert ei.value.code == "empty_content"


def test_create_whitespace_content_rejected(wt):
    with pytest.raises(L.CodeExecError) as ei:
        L.check_create(wt, "tools/a.py", "   \n\t ", ["tools/"])
    assert ei.value.code == "empty_content"


# ---------------------------------------------------------------- 4 下限 20 字节
def test_create_too_small(wt):
    with pytest.raises(L.CodeExecError) as ei:
        L.check_create(wt, "tools/a.py", "x" * 19, ["tools/"])
    assert ei.value.code == "create_too_small"


def test_create_exactly_min_bytes_ok(wt):
    plan = L.check_create(wt, "tools/a.py", "x" * 20, ["tools/"])
    assert plan["bytes"] == 20


# ---------------------------------------------------------------- 5/6 删除意图
def test_patch_delete_intent_marked(wt, monkeypatch):
    (wt / "tools" / "gone.py").write_bytes(b"a = 1\nb = 2\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "add gone")
    patches = [{"file": "tools/gone.py", "old": "b = 2\n", "new": ""}]
    applied = L.apply_patches(wt, patches, ["tools/"])
    assert applied[0].get("deleted") is True
    assert (wt / "tools" / "gone.py").read_bytes() == b"a = 1\n"


def test_patch_empty_new_without_old_rejected():
    with pytest.raises(L.CodeExecError) as ei:
        L.parse_patch_json('{"patches":[{"file":"tools/a.py","old":"","new":""}]}')
    assert ei.value.code == "bad_patch"


# ---------------------------------------------------------------- 7/8/9 acceptance 有输出
def _run_with_acceptance(wt, monkeypatch, script_body, acceptance, **extra):
    set_model(monkeypatch, {"patches": [{"create": True,
                                         "file": "tools/probe.py",
                                         "new": script_body}], "summary": "s"})
    res = L.execute_code_one(TID, task(acceptance=acceptance, **extra))
    ok, findings = L.validate_output(task(acceptance=acceptance, **extra), res)
    return res, ok, findings


def test_created_script_without_output_fails(wt, monkeypatch):
    body = "import sys\n\n# 静默脚本：什么都不打印\ndef main():\n    return 0\n"
    # 注意：内容必须 >=20 字节（CREATE_MIN_BYTES），否则会被 create_too_small 先拦
    res, ok, findings = _run_with_acceptance(
        wt, monkeypatch, body, "python -X utf8 tools/probe.py")
    assert res["created"] == ["tools/probe.py"]
    assert ok is False
    assert any("无输出" in f for f in findings), findings


def test_created_script_with_output_passes(wt, monkeypatch):
    body = "print('evidence: 49d87d5c4 ok')\n"
    res, ok, findings = _run_with_acceptance(
        wt, monkeypatch, body, "python -X utf8 tools/probe.py")
    assert ok is True, findings


def test_allow_silent_script_skips_check(wt, monkeypatch):
    body = "import sys\n\n# 静默脚本：什么都不打印\ndef main():\n    return 0\n"
    res, ok, findings = _run_with_acceptance(
        wt, monkeypatch, body, "python -X utf8 tools/probe.py", allow_silent_script=True)
    assert ok is True, findings


def test_silent_script_check_does_not_affect_plain_patch(wt, monkeypatch):
    """没新建文件时，acceptance 无输出不影响通过（不改普通路径）。"""
    set_model(monkeypatch, {"patches": [{"file": "calc.py", "old": "return a + b",
                                         "new": "return (a + b)"}], "summary": "s"})
    t = task(acceptance="python -c \"pass\"") if False else task()
    res = L.execute_code_one(TID, t)
    ok, findings = L.validate_output(t, res)
    assert ok is True, findings
