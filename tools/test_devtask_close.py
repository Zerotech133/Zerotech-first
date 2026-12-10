# -*- coding: utf-8 -*-
"""CMP-990: devtask close/archive 非删除收口回归（沙箱）。

覆盖：
  * close 把 doing→closed，archive 把 review→archived；
  * 回执含变更前后状态 + 时间戳，登记仅追加字段；
  * worktree / 分支 / 产物文件零变动（字段与文件字节都不动）；
  * 防呆：查无此单、已是终态、重复收口均明确报错；
  * audit-worktrees 的 _worktree_violations 跳过 closed/archived（不再当 active）。
"""
import json
import sys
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


def test_close_transitions_and_preserves_evidence(tmp_path, monkeypatch):
    prod = tmp_path / "artifact.txt"
    prod.write_text("keep-me", encoding="utf-8")
    before_bytes = prod.read_bytes()
    wt_dir = str(tmp_path / "wt")
    tasks = {"D-1": {"status": "doing", "owner": "x",
                     "worktree": wt_dir, "branch": "task/D-1"}}
    tp = _setup(tmp_path, monkeypatch, tasks)
    monkeypatch.setenv("AGENT_NAME", "ZHAOYUN")

    assert devtask.cmd_close("D-1", "--reason", "沙箱验证") == 0

    rec = _read(tp)["D-1"]
    assert rec["status"] == "closed"
    assert rec["status_before"] == "doing"
    assert rec["status_after"] == "closed"
    assert rec["closed_by"] == "ZHAOYUN"
    assert rec["close_reason"] == "沙箱验证"
    assert rec["closed_at"]
    assert rec["worktree"] == wt_dir
    assert rec["branch"] == "task/D-1"
    assert prod.read_bytes() == before_bytes


def test_archive_terminal_state(tmp_path, monkeypatch):
    tasks = {"D-2": {"status": "review"}}
    tp = _setup(tmp_path, monkeypatch, tasks)
    assert devtask.cmd_archive("D-2") == 0
    rec = _read(tp)["D-2"]
    assert rec["status"] == "archived"
    assert rec["status_before"] == "review"


def test_missing_tid_errors(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, {})
    with pytest.raises(SystemExit) as ei:
        devtask.cmd_close("NOPE")
    assert "无此工单" in str(ei.value)


@pytest.mark.parametrize("status", ["done", "aborted", "closed", "archived"])
def test_already_terminal_errors(tmp_path, monkeypatch, status):
    _setup(tmp_path, monkeypatch, {"D-3": {"status": status}})
    with pytest.raises(SystemExit) as ei:
        devtask.cmd_close("D-3")
    assert "已是终态" in str(ei.value)


def test_close_twice_errors(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, {"D-4": {"status": "doing"}})
    assert devtask.cmd_close("D-4") == 0
    with pytest.raises(SystemExit) as ei:
        devtask.cmd_close("D-4")
    assert "已是终态" in str(ei.value)


def test_unknown_flag_errors(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, {"D-5": {"status": "doing"}})
    with pytest.raises(SystemExit) as ei:
        devtask.cmd_close("D-5", "--force")
    assert "未知参数" in str(ei.value)


def test_audit_skips_closed_and_archived(tmp_path):
    tasks = {
        "D-6": {"status": "closed", "worktree": "x", "branch": "y"},
        "D-7": {"status": "archived", "worktree": "x2", "branch": "y2"},
        "D-8": {"status": "doing", "worktree": "gone", "branch": "z"},
    }
    viol = devtask._worktree_violations(
        tasks, str(tmp_path / ".worktrees"), set(), set())
    tids = {v["tid"] for v in viol}
    assert "D-6" not in tids
    assert "D-7" not in tids
    assert "D-8" in tids
