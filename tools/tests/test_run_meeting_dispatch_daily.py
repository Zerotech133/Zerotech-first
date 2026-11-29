# -*- coding: utf-8 -*-
"""tools/run_meeting_dispatch_daily.py 单测（2026-11-30，MeetingToDispatch-1750 配套）。

锁住四类判据（都是会静默把生产线弄坏的地方）：

  1. 当天复盘不存在 → 记「当天复盘不存在→跳过」并 exit 0（计划任务不该天天报红）
  2. 归因闸：AGENT_NAME/DEVTOOL_AGENT 都空时包装器必须自己补 A0；
     devtask 缺它 rc=2，而 dispatch_task 收到 rc≠0 会把卡写成 rejected（append-only 拉不回）
  3. 「补建单」步骤：只对 project 为 general/空 的已批卡补 dispatch --devtask --apply，
     且 AGENT_NAME 按承接席码给（TIANFENG 不是合法 owner → A0）
  4. 非 general 的卡不许补（否则绕过 meeting_to_dispatch 的项目线闸，直接写成 rejected）

全部 monkeypatch 掉子进程入口，不写生产队列、不建真单。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import run_meeting_dispatch_daily as R  # noqa: E402


class _CP:
    def __init__(self, rc=0, out="", err=""):
        self.returncode = rc
        self.stdout = out
        self.stderr = err


def _mt_payload(rows):
    return json.dumps({"meeting_id": "REVIEW-20261130", "apply": True,
                       "made": rows, "skipped": []}, ensure_ascii=False, indent=1)


# ------------------------------------------------------------------ 1) 跳过路径
def test_skip_when_review_missing(tmp_path):
    log = tmp_path / "run.log"
    rc = R.main(["--date", "19990101", "--log", str(log)])
    assert rc == 0
    text = log.read_text(encoding="utf-8")
    assert "当天复盘不存在→跳过" in text


def test_bad_date_rejected(tmp_path):
    log = tmp_path / "run.log"
    assert R.main(["--date", "2026-11-30", "--log", str(log)]) == 2
    assert R.main(["--date", "20260231", "--log", str(log)]) == 2
    assert "参数错误" in log.read_text(encoding="utf-8")


def test_review_path_naming():
    p = R.review_path_for("20261130")
    assert p.name == "review_20261130.md"
    assert p.parent.name == "council"


# ------------------------------------------------------------ 2) 归因闸兜底
def test_ensure_agent_env_fills_A0(monkeypatch):
    monkeypatch.delenv("AGENT_NAME", raising=False)
    monkeypatch.delenv("DEVTOOL_AGENT", raising=False)
    note = R.ensure_agent_env()
    assert os.environ["AGENT_NAME"] == "A0"
    assert "补" in note


def test_ensure_agent_env_inherits(monkeypatch):
    monkeypatch.setenv("AGENT_NAME", "GUANYU")
    note = R.ensure_agent_env()
    assert os.environ["AGENT_NAME"] == "GUANYU"
    assert "继承" in note


@pytest.mark.parametrize("assignee,agent", [
    ("TIANFENG", "A0"), ("guanyu", "GUANYU"), ("", "A0"), ("ARCH1", "ARCH1"),
])
def test_dispatch_agent(assignee, agent):
    assert R.dispatch_agent(assignee) == agent


def test_ensure_agent_env_uses_devtool_alias(monkeypatch):
    """DEVTOOL_AGENT 也算已给（devtask 两者取其一即可）。"""
    monkeypatch.delenv("AGENT_NAME", raising=False)
    monkeypatch.setenv("DEVTOOL_AGENT", "A0")
    assert "继承" in R.ensure_agent_env()
    assert "AGENT_NAME" not in os.environ


# ------------------------------------------------------- 3) 补建单（happy path）
def _wire(monkeypatch, made_rows, card_rows, dispatch_rc=0,
          dispatch_out="D-X 已派到 kanban：K-1"):
    calls = []

    def fake_run(cmd, env_extra=None, timeout=900):
        calls.append({"cmd": list(cmd), "env": dict(env_extra or {})})
        if any("meeting_to_dispatch.py" in str(c) for c in cmd):
            return _CP(0, "完成 1 条：已批 1 ｜ 已建单 0 ｜ 跳过 0\n" + _mt_payload(made_rows))
        if "--list" in cmd:
            return _CP(0, json.dumps(card_rows, ensure_ascii=False))
        if "--dispatch" in cmd:
            return _CP(dispatch_rc, dispatch_out)
        return _CP(0, "")

    monkeypatch.setattr(R, "_run", fake_run)
    return calls


def _review_file(tmp_path):
    f = tmp_path / "review_20261130.md"
    f.write_text("# 复盘\n", encoding="utf-8")
    return f


def test_supplement_dispatch_uses_assignee_agent(tmp_path, monkeypatch):
    log = tmp_path / "run.log"
    calls = _wire(monkeypatch,
                  [{"idx": 1, "tid": "D-T-001", "level": "L1", "approver": "A0",
                    "approve": True, "dispatch": False, "dispatch_why": "项目线闸"}],
                  [{"tid": "D-T-001", "assignee": "guanyu", "project": "general"}])
    rc = R.main(["--review", str(_review_file(tmp_path)), "--log", str(log)])
    assert rc == 0

    disp = [c for c in calls if "--dispatch" in c["cmd"]]
    assert len(disp) == 1, calls
    cmd = disp[0]["cmd"]
    assert "D-T-001" in cmd and "--devtask" in cmd and "--apply" in cmd
    assert disp[0]["env"].get("AGENT_NAME") == "GUANYU"     # 承接席码，不是空
    text = log.read_text(encoding="utf-8")
    assert "建单成功" in text and "AGENT_NAME=GUANYU" in text


def test_supplement_dispatch_failure_returns_1(tmp_path, monkeypatch):
    """建单失败必须让任务变红（LastTaskResult=1），不能装作成功。"""
    log = tmp_path / "run.log"
    _wire(monkeypatch,
          [{"idx": 1, "tid": "D-T-002", "level": "L1", "approver": "A0",
            "approve": True, "dispatch": False}],
          [{"tid": "D-T-002", "assignee": "A0", "project": "general"}],
          dispatch_rc=2, dispatch_out="[attribution] 拒绝建单：请先设置 AGENT_NAME")
    rc = R.main(["--review", str(_review_file(tmp_path)), "--log", str(log)])
    assert rc == 1
    assert "建单失败" in log.read_text(encoding="utf-8")


def test_supplement_idempotent_when_already_dispatched(tmp_path, monkeypatch):
    """已 dispatched 的卡 dispatch_task 返回 rc=3 —— 按跳过处理，不算失败。"""
    log = tmp_path / "run.log"
    _wire(monkeypatch,
          [{"idx": 1, "tid": "D-T-003", "level": "L1", "approver": "A0",
            "approve": True, "dispatch": False}],
          [{"tid": "D-T-003", "assignee": "A0", "project": "general"}],
          dispatch_rc=3, dispatch_out="只有 approved 的单能建单；当前 dispatched")
    assert R.main(["--review", str(_review_file(tmp_path)), "--log", str(log)]) == 0
    assert "已不在 approved" in log.read_text(encoding="utf-8")


# --------------------------------------------- 4) 非 general 不许补（会写 rejected）
def test_supplement_skips_non_general_project(tmp_path, monkeypatch):
    log = tmp_path / "run.log"
    calls = _wire(monkeypatch,
                  [{"idx": 1, "tid": "D-T-004", "level": "L1", "approver": "A0",
                    "approve": True, "dispatch": False}],
                  [{"tid": "D-T-004", "assignee": "A0", "project": "portal"}])
    assert R.main(["--review", str(_review_file(tmp_path)), "--log", str(log)]) == 0
    assert not [c for c in calls if "--dispatch" in c["cmd"]], calls
    assert "跳过补建单" in log.read_text(encoding="utf-8")


# ------------------------------------------------------------- 5) dry-run 不补单
def test_dry_run_never_supplements(tmp_path, monkeypatch):
    log = tmp_path / "run.log"
    calls = _wire(monkeypatch,
                  [{"idx": 1, "tid": "D-T-005", "level": "L1", "approver": "A0",
                    "approve": True, "dispatch": False}],
                  [{"tid": "D-T-005", "assignee": "A0", "project": "general"}])
    assert R.main(["--review", str(_review_file(tmp_path)), "--dry", "--log", str(log)]) == 0
    assert not [c for c in calls if "--dispatch" in c["cmd"]]
    mt = [c for c in calls if any("meeting_to_dispatch.py" in str(x) for x in c["cmd"])]
    assert mt and "--apply" not in mt[0]["cmd"], "dry 不许带 --apply"
