# -*- coding: utf-8 -*-
"""新建文件的行尾按 .gitattributes 归一（2026-11-30 t34）。

t33 的 create 是 `write_bytes(new.encode())` 原样落盘：模型写 CRLF，而仓里
`.gitattributes` 声明 `*.py text eol=lf` → pre-commit 的 wb-eol 直接拒单。
新建文件没有可参照的主行尾，所以按 .gitattributes 的声明决定，不猜；未声明则默认 LF。
只作用于 create，普通 patch 仍走 t19 的「按目标文件主行尾」。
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

TID = "T-EOL-1"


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
    (repo / "portal").mkdir(parents=True)          # 父目录必须已存在（不自动 mkdir）
    (repo / "portal" / "keep.txt").write_bytes(b"keep\n")
    (repo / "calc.py").write_bytes(b"def add(a, b):\n    return a + b\n")
    (repo / ".gitattributes").write_text(
        "*.py    text eol=lf\n"
        "*.sh    text eol=lf\n"
        "portal/*.html text eol=crlf\n",
        encoding="utf-8", newline="\n")
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@x.invalid")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    return repo


def task(**kw):
    base = {"tid": TID, "desc": "写脚本", "owner": "DEV1", "deliverable_kind": "code",
            "code_worker": True, "allowed_paths": ["tools/", "portal/", "calc.py"],
            "allow_new_files": True}
    base.update(kw)
    return base


def set_model(patches, monkeypatch):
    body = json.dumps({"patches": patches, "summary": "t"}, ensure_ascii=False)
    monkeypatch.setattr(L, "_model_call", lambda a, l, p: (body, "fake"))


def create(path, content):
    return {"create": True, "file": path, "new": content}


# ---------------------------------------------------------------- 1 CRLF → LF
def test_py_crlf_content_normalized_to_lf(wt, monkeypatch, capsys):
    set_model([create("tools/probe.py", "a = 1\r\nb = 2\r\n")], monkeypatch)
    res = L.execute_code_one(TID, task())
    out = capsys.readouterr().out
    raw = (wt / "tools" / "probe.py").read_bytes()
    assert b"\r" not in raw and raw == b"a = 1\nb = 2\n", raw
    assert "行尾归一：CRLF→LF" in out and "*.py" in out
    assert res["commit"], "归一后应能正常 commit"


# ---------------------------------------------------------------- 2 已是 LF
def test_py_lf_content_stays_lf(wt, monkeypatch, capsys):
    set_model([create("tools/probe2.py", "a = 1\nb = 2\n")], monkeypatch)
    L.execute_code_one(TID, task())
    out = capsys.readouterr().out
    raw = (wt / "tools" / "probe2.py").read_bytes()
    assert raw == b"a = 1\nb = 2\n"
    assert "行尾：LF" in out and "行尾归一" not in out


# ---------------------------------------------------------------- 3 eol=crlf 声明
def test_declared_crlf_path_written_as_crlf(wt, monkeypatch, capsys):
    """eol=crlf 声明路径：模型给 LF，落盘必须变成纯 CRLF（真实仓里 portal/*.html 就是这条）。"""
    set_model([create("portal/page.html", "<html>\n<body>hi</body>\n</html>\n")], monkeypatch)
    res = L.execute_code_one(TID, task())
    capsys.readouterr()
    raw = (wt / "portal" / "page.html").read_bytes()
    assert raw == b"<html>\r\n<body>hi</body>\r\n</html>\r\n", raw
    assert b"\n" not in raw.replace(b"\r\n", b""), "不许有裸 LF"
    assert res["commit"]


def test_nginx_conf_still_blocked_by_ext_gate(wt):
    """.conf 不在 t33 的扩展名白名单里 —— 这里固化现状，避免“以为能建 nginx.conf”。"""
    with pytest.raises(L.CodeExecError) as ei:
        L.check_create(wt, "portal/nginx.conf", "server {}\n", ["portal/"])
    assert ei.value.code == "ext_not_allowed"


def test_create_eol_for_reads_attributes(wt):
    assert L.create_eol_for(wt, "tools/x.py")[0] == b"\n"
    assert L.create_eol_for(wt, "portal/page.html")[0] == b"\r\n"


# ---------------------------------------------------------------- 4 无 .gitattributes
def test_missing_gitattributes_defaults_to_lf(wt, monkeypatch, capsys):
    (wt / ".gitattributes").unlink()
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "drop attrs")
    set_model([create("tools/noattr.py", "a = 1\r\n")], monkeypatch)
    L.execute_code_one(TID, task())
    out = capsys.readouterr().out
    assert (wt / "tools" / "noattr.py").read_bytes() == b"a = 1\n"
    assert "默认 LF" in out and "未声明" in out


# ---------------------------------------------------------------- 5 规则不匹配
def test_unmatched_extension_defaults_to_lf(wt, monkeypatch, capsys):
    set_model([create("tools/notes.txt", "x\r\ny\r\n")], monkeypatch)
    L.execute_code_one(TID, task())
    out = capsys.readouterr().out
    assert (wt / "tools" / "notes.txt").read_bytes() == b"x\ny\n"
    assert "默认 LF" in out


# ---------------------------------------------------------------- 6 普通 patch 不变
def test_plain_patch_keeps_target_file_eol(wt, monkeypatch):
    """非 create 的既有文件仍按「目标文件主行尾」——这里造一个 CRLF 文件改一行。"""
    (wt / "tools" / "crlf_file.py").write_bytes(b"a = 1\r\nb = 2\r\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "add crlf file")
    set_model([{"file": "tools/crlf_file.py", "old": "b = 2", "new": "b = 3"}], monkeypatch)
    L.execute_code_one(TID, task())
    raw = (wt / "tools" / "crlf_file.py").read_bytes()
    assert raw == b"a = 1\r\nb = 3\r\n", raw


# ---------------------------------------------------------------- 边界
def test_normalize_helper_handles_lone_cr():
    data, changed = L.normalize_new_content("a\rb\r\nc", b"\n")
    assert data == b"a\nb\nc" and changed is True


def test_size_limit_uses_normalized_bytes(wt):
    """64KB 上限按**归一后**的字节算：CRLF 内容归一成 LF 后变小，不该被误拒。"""
    content = "x = 1\r\n" * 11000              # 原 77KB，归一后 66KB…仍超，改小一档
    content = "x = 1\r\n" * 9000               # 原 63KB，归一后 54KB
    plan = L.check_create(wt, "tools/big.py", content, ["tools/"])
    assert plan["bytes"] < L.CREATE_MAX_BYTES and plan["raw_bytes"] > 0
