# -*- coding: utf-8 -*-
"""EOL 收口两个工具的用例测试（临时 git 仓，不碰主仓）。

覆盖 2026-11-21 审计出的缺陷：
  1. eol_renormalize_worktree 曾把 `eol=crlf` 例外文件（如 portal/nginx.conf）当普通漂移写 LF
     → 结构校验 2 个用例红。现在必须走 git filters 保持 CRLF。
  2. dry-run 必须不写盘（防止"看一眼"就改文件 / 改索引）。
  3. refresh_index_stat 要能识别"status 报 M / diff 为空"的假 M，--apply 后清干净且暂存区为空。

复现要点（实测）：假 M 只在「无 eol 属性 + core.autocrlf=true + 工作区已与 blob 同内容但索引 stat 过期」时出现。
构建顺序：写 CRLF → git add（索引记 CRLF 尺寸，blob 归一为 LF）→ 再把工作区改回 LF。
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def git(repo: Path, *args, data: bytes | None = None):
    # 传 data 走管道；否则 DEVNULL（pytest 捕获期继承失效 stdin 会 WinError 6）
    kwargs = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, **kwargs)


def _init_repo(tmp_path: Path, attrs: str | None = None) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@local")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "core.autocrlf", "true")   # 出事现场：diff 侧会归一化
    if attrs:
        (repo / ".gitattributes").write_bytes(attrs.encode("utf-8"))
    return repo


def _commit(repo: Path, msg: str = "init"):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", msg)


def _load_tool(name: str):
    sys.path.insert(0, str(HERE))
    spec = importlib.util.spec_from_file_location("tool_" + name.replace(".py", ""), HERE / name)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _to_crlf(repo: Path, rel: str):
    p = repo / rel
    p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))


def _make_false_m(repo: Path, rel: str):
    """构造假 M：CRLF 工作区先 git add（索引记大尺寸），再改回 LF（与 blob 同内容）。"""
    _to_crlf(repo, rel)
    git(repo, "add", "--", rel)
    p = repo / rel
    p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))


def test_eol_renormalize_keeps_forced_crlf_exception(tmp_path, capsys):
    repo = _init_repo(tmp_path, attrs="*.conf text eol=crlf\n")
    (repo / "doc.md").write_bytes(b"a\nb\nc\n")
    (repo / "nginx.conf").write_bytes(b"server {\n  listen 80;\n}\n")
    _commit(repo)

    _to_crlf(repo, "doc.md")
    _to_crlf(repo, "nginx.conf")
    assert (repo / "doc.md").read_bytes().count(b"\r\n") == 3
    assert (repo / "nginx.conf").read_bytes().count(b"\r\n") == 3

    mod = _load_tool("eol_renormalize_worktree.py")
    rc = mod.main(["--repo", str(repo), "--apply"])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "eol=crlf 例外=1" in out

    # 普通文本按 blob 写回 LF
    assert (repo / "doc.md").read_bytes() == b"a\nb\nc\n"
    # 例外保持 CRLF，且等于 git filters 生成结果
    conf = (repo / "nginx.conf").read_bytes()
    want = git(repo, "cat-file", "--filters", "--path=nginx.conf", "HEAD:nginx.conf").stdout
    assert conf == want and conf.count(b"\r\n") == 3
    # 工作区干净
    assert git(repo, "status", "--porcelain").stdout.strip() == b""


def test_eol_renormalize_dry_run_writes_nothing(tmp_path, capsys):
    repo = _init_repo(tmp_path)
    (repo / "a.md").write_bytes(b"x\ny\n")
    _commit(repo)
    _to_crlf(repo, "a.md")
    before = (repo / "a.md").read_bytes()

    mod = _load_tool("eol_renormalize_worktree.py")
    rc = mod.main(["--repo", str(repo)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "DRY-RUN" in out and "待重写" in out
    assert (repo / "a.md").read_bytes() == before, "dry-run 不得写盘"


def test_refresh_index_stat_clears_false_modified(tmp_path, capsys):
    repo = _init_repo(tmp_path)
    (repo / "b.md").write_bytes(b"p\nq\nr\n")
    _commit(repo)
    _make_false_m(repo, "b.md")

    st = git(repo, "status", "--porcelain").stdout
    df = git(repo, "diff", "--name-only").stdout
    assert b"b.md" in st and df.strip() == b"", "前置条件：必须是「status 报 M / diff 为空」"

    mod = _load_tool("refresh_index_stat.py")
    rc = mod.main(["--repo", str(repo), "--apply"])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "假 M=1" in out
    assert git(repo, "status", "--porcelain").stdout.strip() == b""
    assert git(repo, "diff", "--cached", "--name-only").stdout.strip() == b""


def test_refresh_index_stat_dry_run_reports_without_writing(tmp_path, capsys):
    repo = _init_repo(tmp_path)
    (repo / "c.md").write_bytes(b"1\n2\n")
    _commit(repo)
    _make_false_m(repo, "c.md")
    idx_before = (repo / ".git" / "index").read_bytes()

    mod = _load_tool("refresh_index_stat.py")
    rc = mod.main(["--repo", str(repo)])
    out = capsys.readouterr().out
    assert rc == 0 and "DRY-RUN" in out and "假 M=1" in out
    assert (repo / ".git" / "index").read_bytes() == idx_before, "dry-run 不得改索引"
