# -*- coding: utf-8 -*-
"""wb-guard 第三档 scoped 的行为锁（2026-11-30 t35）。

背景：把 worktree 守卫从两档（audit/enforce）扩到三档（+scoped 按路径前缀分级），
原因是全局 enforce 会一次封停所有人（实测最近 7 天 master 430 次提交 ≈60 次/天，
含大量计划任务的仓内提交）。scoped 让人可以先把「最容易互相踩」的目录上闸。

本文件 9 组判据（对应任务单）：
  1) scoped + 前缀 tools/ + 暂存 tools/x.py          → 阻断，输出含命中文件名
  2) scoped + 前缀 tools/ + 暂存 portal/x.py         → 放行
  3) scoped + 混合                                    → 阻断，日志 scope=mixed
  4) scoped + 前缀表不存在/为空                       → 等同 audit，全放行
  5) scoped + WB_ALLOW_MAIN_WT=1                      → 放行并留痕（scope=exempt）
  6) enforce 档行为不变（回归）
  7) audit 档行为不变（回归）
  8) 链接 worktree 里一律放行（现有判据不变）
  9) 日志行含 scope= 字段

外加载荷（install_guard.py）：--mode scoped --scoped-paths 写入前缀表、幂等重装。

全部在 tmp_path 里建临时 git 仓跑真钩子（sh），不碰生产仓、不写生产标记文件。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "tools" / "git-hooks" / "pre-commit-worktree-guard.sh"
INSTALLER = ROOT / "tools" / "git-hooks" / "install_guard.py"
SRC_GUARDS = ["pre-commit-worktree-guard.sh", "pre-commit-eol-guard.sh",
              "pre-commit-id-guard.sh", "pre-commit-entry-guard.sh"]


def _sh() -> str:
    for cand in (shutil.which("sh"),
                 r"C:\Program Files\Git\bin\sh.exe",
                 r"C:\Program Files\Git\usr\bin\sh.exe",
                 "/bin/sh"):
        if cand and Path(cand).is_file():
            return str(cand)
    pytest.skip("找不到 sh（Git for Windows 未安装？）")


def _git(repo: Path, *args):
    # 必须用干净 env：在 pre-commit 里跑本文件时，外层 git 会注入 GIT_DIR/GIT_INDEX_FILE，
    # 不剥掉的话 `git -C <临时仓> add ...` 会作用到**外层仓**的索引上（2026-11-30 实测：
    # 临时仓暂存为空 → 钩子读到 files=0 → 4 条用例假红）。
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                          env=_clean_env())


def _repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init")
    _git(r, "config", "user.name", "t")
    _git(r, "config", "user.email", "t@local")
    (r / "a.txt").write_text("a\n", encoding="utf-8")
    _git(r, "add", "a.txt")
    _git(r, "commit", "-m", "init")
    return r


# 这些是 git 在跑 hook 时会注入的环境变量。若不清掉，子进程里 `git rev-parse`
# 会跑到**外层仓**去（GIT_DIR 优先于 cwd），临时仓用例就会污染生产留痕日志 —— 
# 2026-11-30 实测：在 pre-commit 里跑本文件时 4 条用例失败，且往真仓日志写了行。
GIT_LEAK = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
            "GIT_PREFIX", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
            "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES", "GIT_INTERNAL_INDEX_FILE")


def _clean_env(**extra) -> dict:
    """剥掉宿主里的 WB_* 与 GIT_* 注入变量，保证用例只作用于临时仓。"""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("WB_") and k not in GIT_LEAK}
    env.update({k: str(v) for k, v in extra.items()})
    return env


def _stage(repo: Path, *rels: str):
    for rel in rels:
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x\n", encoding="utf-8")
        _git(repo, "add", rel)


def _run_hook(repo: Path, **env) -> subprocess.CompletedProcess:
    return subprocess.run([_sh(), str(HOOK)], cwd=str(repo), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                          env=_clean_env(**env), timeout=120)


def _last_log(repo: Path) -> str:
    log = repo / ".git" / "wb-main-wt-commits.log"
    lines = [l for l in log.read_text(encoding="utf-8").splitlines() if l.strip()]
    return lines[-1] if lines else ""


def _set_scoped(repo: Path, paths: str = None):
    """打开 scoped 档，并按需写前缀表（None = 不建前缀文件）。"""
    (repo / ".git" / "WB_GUARD_SCOPED").write_text("", encoding="utf-8")
    if paths is not None:
        (repo / ".git" / "WB_GUARD_SCOPED_PATHS").write_text(paths + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 1) 命中即阻断
def test_scoped_blocks_managed_prefix(tmp_path):
    repo = _repo(tmp_path)
    _set_scoped(repo, "tools/")
    _stage(repo, "tools/x.py")
    r = _run_hook(repo)
    assert r.returncode == 1, r.stderr
    assert "主工作区直提被拦" in r.stderr
    assert "tools/x.py" in r.stderr
    assert "受管前缀" in r.stderr
    assert "WB_ALLOW_MAIN_WT=1 git commit" in r.stderr      # 阻断输出必须可操作
    assert _last_log(repo).count("scope=blocked") == 1


# ---------------------------------------------------------------- 2) 不命中放行
def test_scoped_allows_unmanaged_prefix(tmp_path):
    repo = _repo(tmp_path)
    _set_scoped(repo, "tools/")
    _stage(repo, "portal/x.py")
    r = _run_hook(repo)
    assert r.returncode == 0, r.stderr
    assert "均不在受管前缀内" in r.stderr
    assert "scope=allowed" in _last_log(repo)


# ---------------------------------------------------------------- 3) 混合 → mixed
def test_scoped_mixed_logs_mixed(tmp_path):
    repo = _repo(tmp_path)
    _set_scoped(repo, "tools/")
    _stage(repo, "tools/x.py", "portal/y.py")
    r = _run_hook(repo)
    assert r.returncode == 1
    log = _last_log(repo)
    assert "scope=mixed" in log
    assert "tools/x.py" in r.stderr and "portal/y.py" not in r.stdout + r.stderr.split("受管前缀")[0]


# --------------------------------------------------- 4) 前缀表空/缺失 = 等同 audit
@pytest.mark.parametrize("mode", ["missing", "empty", "comments_only"])
def test_scoped_without_prefixes_equals_audit(tmp_path, mode):
    repo = _repo(tmp_path)
    _stage(repo, "tools/x.py")
    (repo / ".git" / "WB_GUARD_SCOPED").write_text("", encoding="utf-8")
    if mode == "empty":
        (repo / ".git" / "WB_GUARD_SCOPED_PATHS").write_text("\n\n", encoding="utf-8")
    elif mode == "comments_only":
        (repo / ".git" / "WB_GUARD_SCOPED_PATHS").write_text("# 还没决定加哪些\n", encoding="utf-8")
    r = _run_hook(repo)
    assert r.returncode == 0, r.stderr
    assert "scope=allowed" in _last_log(repo)


# ---------------------------------------------------------------- 5) 单次放行
def test_scoped_allow_env_passes_and_logs(tmp_path):
    repo = _repo(tmp_path)
    _set_scoped(repo, "tools/")
    _stage(repo, "tools/x.py")
    r = _run_hook(repo, WB_ALLOW_MAIN_WT="1")
    assert r.returncode == 0
    assert "WB_ALLOW_MAIN_WT=1" in r.stderr
    log = _last_log(repo)
    assert "scope=exempt" in log and "EXEMPT:WB_ALLOW_MAIN_WT=1" in log


# ---------------------------------------------------------- 6) enforce 行为不变
def test_enforce_still_blocks(tmp_path):
    repo = _repo(tmp_path)
    (repo / ".git" / "WB_GUARD_ENFORCE").write_text("", encoding="utf-8")
    _stage(repo, "portal/x.py")
    r = _run_hook(repo)
    assert r.returncode == 1
    assert "提交被拒绝：这里是共享主工作区" in r.stderr
    assert "scope=audit" in _last_log(repo)      # enforce 档不改写 scope 语义


def test_enforce_wins_over_scoped_flag(tmp_path):
    """两个标记同时存在时 enforce 优先（优先级与任务单一致）。"""
    repo = _repo(tmp_path)
    (repo / ".git" / "WB_GUARD_ENFORCE").write_text("", encoding="utf-8")
    _set_scoped(repo, "tools/")
    _stage(repo, "portal/x.py")
    r = _run_hook(repo)
    assert r.returncode == 1 and "共享主工作区" in r.stderr


# ------------------------------------------------------------ 7) audit 行为不变
def test_audit_allows_and_warns(tmp_path):
    repo = _repo(tmp_path)
    _stage(repo, "tools/x.py")
    r = _run_hook(repo)
    assert r.returncode == 0
    assert "audit 模式" in r.stderr
    assert "scope=audit" in _last_log(repo)


def test_audit_from_env_mode(tmp_path):
    repo = _repo(tmp_path)
    _stage(repo, "tools/x.py")
    assert _run_hook(repo, WB_GUARD_MODE="audit").returncode == 0


# ------------------------------------------------------- 8) 链接 worktree 放行
def test_linked_worktree_always_allowed(tmp_path):
    repo = _repo(tmp_path)
    (repo / ".git" / "WB_GUARD_ENFORCE").write_text("", encoding="utf-8")
    _set_scoped(repo, "tools/")
    wt = tmp_path / "linked"
    r = _git(repo, "worktree", "add", str(wt), "-b", "task/t1")
    assert r.returncode == 0, r.stderr
    (wt / "tools").mkdir()
    (wt / "tools" / "x.py").write_text("x\n", encoding="utf-8")
    _git(wt, "add", "tools/x.py")
    out = _run_hook(wt)
    assert out.returncode == 0, out.stderr
    assert "wb-guard" not in out.stderr          # 连提示都不该有


# ------------------------------------------------------------- 9) 日志字段格式
@pytest.mark.parametrize("setup,scope", [
    (lambda p: _set_scoped(p, "tools/"), "blocked"),
    (lambda p: _set_scoped(p, "agent_platform/"), "allowed"),
])
def test_log_line_has_scope_field(tmp_path, setup, scope):
    repo = _repo(tmp_path)
    setup(repo)
    _stage(repo, "tools/x.py")
    _run_hook(repo)
    line = _last_log(repo)
    fields = line.split("\t")
    assert len(fields) >= 4, line
    assert fields[1].startswith("branch=")
    assert fields[2].startswith("files=")
    assert fields[3] == "scope=%s" % scope, line


# ------------------------------------------------- install_guard.py：scoped 安装
@pytest.fixture
def installer_repo(tmp_path):
    """临时仓 + 把 4 个守卫源文件复制进去，让 install_guard.py 能在里面幂等安装。"""
    r = _repo(tmp_path)
    d = r / "tools" / "git-hooks"
    d.mkdir(parents=True)
    for name in SRC_GUARDS:
        shutil.copyfile(ROOT / "tools" / "git-hooks" / name, d / name)
    return r


def _install(repo: Path, *args):
    # 同 _git：必须剥掉外层 hook 注入的 GIT_*，否则 install_guard 会解析到**外层仓**
    # 并把测试前缀写进生产 .git/WB_GUARD_SCOPED_PATHS（2026-11-30 实测踩到一次，已清理）。
    return subprocess.run([sys.executable, "-X", "utf8", str(INSTALLER), *args],
                          cwd=str(repo), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL, env=_clean_env(),
                          timeout=180)


def test_installer_sets_scoped_mode_and_paths(installer_repo):
    r = _install(installer_repo, "--mode", "scoped", "--scoped-paths", "tools/,agent_platform/")
    assert r.returncode == 0, r.stdout + r.stderr
    git = installer_repo / ".git"
    assert (git / "WB_GUARD_SCOPED").is_file()
    assert not (git / "WB_GUARD_ENFORCE").exists()
    paths = (git / "WB_GUARD_SCOPED_PATHS").read_text(encoding="utf-8")
    assert "tools/" in paths and "agent_platform/" in paths
    hook = (git / "hooks" / "pre-commit").read_text(encoding="utf-8", errors="replace")
    assert "模式 scoped" in hook
    assert hook.count("# >>> [WB-GUARD]") == 1


def test_installer_scoped_is_idempotent(installer_repo):
    a = _install(installer_repo, "--mode", "scoped", "--scoped-paths", "tools/,agent_platform/")
    assert a.returncode == 0
    git = installer_repo / ".git"
    p1 = (git / "WB_GUARD_SCOPED_PATHS").read_bytes()
    h1 = (git / "hooks" / "pre-commit").read_bytes()
    b = _install(installer_repo, "--mode", "scoped", "--scoped-paths", "tools/,agent_platform/")
    assert b.returncode == 0
    assert (git / "WB_GUARD_SCOPED_PATHS").read_bytes() == p1
    assert (git / "hooks" / "pre-commit").read_bytes() == h1      # 不叠加第二份块


def test_installer_scoped_without_paths_keeps_existing(installer_repo):
    _install(installer_repo, "--mode", "scoped", "--scoped-paths", "tools/")
    r = _install(installer_repo, "--mode", "scoped")
    assert r.returncode == 0
    assert "保留现有前缀 1 个" in r.stdout


def _status_line(out: str, label: str) -> str:
    for ln in out.splitlines():
        if ln.strip().startswith(label):
            return ln
    return ""


def test_installer_audit_clears_both_flags(installer_repo):
    _install(installer_repo, "--mode", "scoped", "--scoped-paths", "tools/")
    r = _install(installer_repo, "--mode", "audit")
    assert r.returncode == 0
    git = installer_repo / ".git"
    assert not (git / "WB_GUARD_SCOPED").exists()
    assert not (git / "WB_GUARD_ENFORCE").exists()
    line = _status_line(r.stdout, "worktree 档位")
    assert line.endswith(": audit"), line


def test_installer_status_shows_scoped_paths(installer_repo):
    _install(installer_repo, "--mode", "scoped", "--scoped-paths", "tools/,portal/")
    r = _install(installer_repo, "--status")
    line = _status_line(r.stdout, "worktree 档位")
    assert line.endswith(": scoped"), line
    assert "2 个前缀" in r.stdout
