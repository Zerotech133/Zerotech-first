# -*- coding: utf-8 -*-
"""CMP-992 P1 修复回归（沙箱 rev2-p1fix）。

覆盖关羽两项 P1：
  P1-① _close_one 锁外读校验后写 → 并发 stale-read 覆盖：
       同 TID 并发收口必须恰好一胜；并发写其他单不得丢字段。
  P1-② doing/review + dirty/untracked worktree 绕过 audit-worktrees 活跃检查：
       活跃状态 + 脏 worktree 禁止直接 close/archive；干净/无绑定/非活跃不受影响。
"""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import devtask  # noqa: E402


def _setup(tmp_path, monkeypatch, tasks):
    wt = tmp_path / ".worktrees"
    wt.mkdir()
    tasks_path = wt / "tasks.json"
    tasks_path.write_text(json.dumps(tasks, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(devtask, "WT_DIR", str(wt))
    monkeypatch.setattr(devtask, "TASKS", str(tasks_path))
    monkeypatch.setattr(devtask, "REPO", str(tmp_path))
    return tasks_path


def _read(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _git_repo(tmp_path):
    """建一个干净的最小 git 仓库当绑定 worktree（真实 git status 判脏）。

    沙箱内 python spawn git 每次 ~14s：压到 3 次 spawn（init/add/commit），
    user.name/email 走 GIT_* 环境变量不单独 spawn。
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {"GIT_AUTHOR_NAME": "sandbox", "GIT_AUTHOR_EMAIL": "sandbox@example.com",
           "GIT_COMMITTER_NAME": "sandbox", "GIT_COMMITTER_EMAIL": "sandbox@example.com",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
           "PATH": os.environ.get("PATH", "")}
    for cmd in (["git", "init", "-q"],
                ["git", "add", "."],
                ["git", "commit", "-qm", "init"]):
        subprocess.run(cmd, cwd=str(repo), check=True, capture_output=True, env=env)
    return repo


def _bind_repo(tmp_path, monkeypatch, which):
    """取预建仓库（沙箱环境经 DEVTASK_P1FIX_REPO_<WHICH> 传入，Bash 预建绕开
    pytest 捕获句柄与 git spawn 的 WinError6 冲突）；无 env 时现场 build 兜底
    （真实环境直接可用）。返回仓库路径字符串。"""
    pre = os.environ.get("DEVTASK_P1FIX_REPO_" + which)
    if pre and os.path.isdir(pre):
        return pre
    return str(_git_repo(tmp_path))


def _make_dirty(repo):
    p = Path(repo) / "untracked.txt"
    p.write_text("dirty", encoding="utf-8")
    return p


# ---------------------------------------------------------------- P1-① 并发

def test_close_same_tid_concurrent_single_winner(tmp_path, monkeypatch):
    """8 线程并发 close 同一 TID：恰好一个 rc=0，其余报已是终态，账面只收口一次。"""
    tp = _setup(tmp_path, monkeypatch,
                {"D-1": {"status": "doing", "owner": "x"}})
    monkeypatch.setenv("AGENT_NAME", "ZHAOYUN")
    n = 8
    barrier = threading.Barrier(n)
    results = []

    def worker():
        barrier.wait(timeout=10)
        try:
            rc = devtask.cmd_close("D-1")
            results.append(("ok", rc))
        except SystemExit as e:
            results.append(("exit", str(e)))

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert len(results) == n
    winners = [r for r in results if r[0] == "ok"]
    losers = [r for r in results if r[0] == "exit"]
    assert len(winners) == 1, "并发收口必须恰好一胜，实测胜者=%d" % len(winners)
    assert all("已是终态" in msg for _, msg in losers), losers
    rec = _read(tp)["D-1"]
    assert rec["status"] == "closed"
    assert rec["status_before"] == "doing"


def test_close_concurrent_distinct_tids_plus_writer_no_loss(tmp_path, monkeypatch):
    """8 个 TID 并发收口 + 并发写手持续追加其他单：全部收口成功且写手字段零丢失。"""
    tasks = {"D-%d" % i: {"status": "doing", "owner": "x%d" % i}
             for i in range(1, 9)}
    tp = _setup(tmp_path, monkeypatch, tasks)
    monkeypatch.setenv("AGENT_NAME", "ZHAOYUN")
    stop = threading.Event()
    writer_errors = []

    def writer():
        i = 0
        while not stop.is_set():
            i += 1
            try:
                devtask._save({"X-%d" % i: {"status": "todo", "note": "w%d" % i}},
                              changed=("X-%d" % i,))
            except Exception as e:  # 写手失败即失败
                writer_errors.append(repr(e))
                break

    w = threading.Thread(target=writer)
    w.start()
    errs = []

    def closer(tid):
        try:
            devtask.cmd_close(tid)
        except SystemExit as e:
            errs.append("%s: %s" % (tid, e))

    threads = [threading.Thread(target=closer, args=("D-%d" % i,)) for i in range(1, 9)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    stop.set()
    w.join(timeout=10)

    assert not errs, errs
    assert not writer_errors, writer_errors
    final = _read(tp)
    for i in range(1, 9):
        rec = final["D-%d" % i]
        assert rec["status"] == "closed", rec
        assert rec["owner"] == "x%d" % i, "收口不得覆盖并发字段"
    assert any(k.startswith("X-") for k in final), "并发写手的登记不得丢失"


# ---------------------------------------------------------------- P1-② 脏 worktree

def test_close_doing_dirty_worktree_refused(tmp_path, monkeypatch):
    """doing + 绑定 worktree 有未跟踪文件：禁止直接 close，状态不被改写。"""
    repo = _bind_repo(tmp_path, monkeypatch, "DIRTY")
    f = _make_dirty(repo)
    try:
        tp = _setup(tmp_path, monkeypatch,
                    {"D-9": {"status": "doing", "worktree": repo,
                             "branch": "task/D-9"}})
        monkeypatch.setenv("AGENT_NAME", "ZHAOYUN")

        with pytest.raises(SystemExit) as ei:
            devtask.cmd_close("D-9")
        msg = str(ei.value)
        assert "禁止直接" in msg and "audit-worktrees" in msg
        rec = _read(tp)["D-9"]
        assert rec["status"] == "doing", "被拒收口不得改写状态"
        assert "closed_at" not in rec
    finally:
        f.unlink(missing_ok=True)


def test_archive_review_dirty_worktree_refused(tmp_path, monkeypatch):
    """review + 脏 worktree：archive 同样被拒。"""
    repo = _bind_repo(tmp_path, monkeypatch, "DIRTY")
    f = _make_dirty(repo)
    try:
        _setup(tmp_path, monkeypatch,
               {"A-1": {"status": "review", "worktree": repo,
                        "branch": "task/A-1"}})
        monkeypatch.setenv("AGENT_NAME", "ZHAOYUN")

        with pytest.raises(SystemExit) as ei:
            devtask.cmd_archive("A-1")
        assert "禁止直接" in str(ei.value)
    finally:
        f.unlink(missing_ok=True)


def test_close_doing_clean_worktree_allowed(tmp_path, monkeypatch):
    """doing + 干净 worktree：正常收口 rc=0。"""
    repo = _bind_repo(tmp_path, monkeypatch, "CLEAN")
    tp = _setup(tmp_path, monkeypatch,
                {"D-10": {"status": "doing", "worktree": repo,
                          "branch": "task/D-10"}})
    monkeypatch.setenv("AGENT_NAME", "ZHAOYUN")

    assert devtask.cmd_close("D-10") == 0
    assert _read(tp)["D-10"]["status"] == "closed"


def test_close_missing_worktree_allowed(tmp_path, monkeypatch):
    """doing + 绑定 worktree 目录已删除：放行（dir-missing 归 audit-worktrees 口径）。"""
    tp = _setup(tmp_path, monkeypatch,
                {"D-11": {"status": "doing", "worktree": str(tmp_path / "gone"),
                          "branch": "task/D-11"}})
    monkeypatch.setenv("AGENT_NAME", "ZHAOYUN")

    assert devtask.cmd_close("D-11") == 0
    assert _read(tp)["D-11"]["status"] == "closed"


def test_close_untracked_only_counts_as_dirty(tmp_path, monkeypatch):
    """仅 untracked（?? 前缀）也算脏——v1 沙箱证据正是 ?? artifact.txt 被放过。"""
    repo = _bind_repo(tmp_path, monkeypatch, "DIRTY")
    f = _make_dirty(repo)
    try:
        _setup(tmp_path, monkeypatch,
               {"D-12": {"status": "doing", "worktree": repo,
                         "branch": "task/D-12"}})
        monkeypatch.setenv("AGENT_NAME", "ZHAOYUN")

        with pytest.raises(SystemExit) as ei:
            devtask.cmd_close("D-12")
        assert "untracked.txt" in str(ei.value)
    finally:
        f.unlink(missing_ok=True)


def test_close_non_active_state_dirty_allowed(tmp_path, monkeypatch):
    """非活跃状态（todo）+ 脏 worktree：不受新守卫影响，照常收口（守卫范围仅 doing/review）。"""
    repo = _bind_repo(tmp_path, monkeypatch, "DIRTY")
    f = _make_dirty(repo)
    try:
        tp = _setup(tmp_path, monkeypatch,
                    {"T-1": {"status": "todo", "worktree": repo}})
        monkeypatch.setenv("AGENT_NAME", "ZHAOYUN")

        assert devtask.cmd_close("T-1") == 0
        assert _read(tp)["T-1"]["status"] == "closed"
    finally:
        f.unlink(missing_ok=True)


def test_worktree_dirty_helper_none_cases(tmp_path):
    """_worktree_dirty 边界：未绑定/目录缺失 → None（不误伤）。"""
    assert devtask._worktree_dirty("") is None
    assert devtask._worktree_dirty(None) is None
    assert devtask._worktree_dirty(str(tmp_path / "nope")) is None
