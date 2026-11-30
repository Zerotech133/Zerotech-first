# -*- coding: utf-8 -*-
"""Legion Worker 认领判据单测（2026-11-30 t21）。

背景：t16 让代码单带 `code_worker=true` 但不置 `legion_worker`，而 `_claim_one` 只认
`legion_worker` → 代码单永远不会被领；同时 `--kind` 缺省是 code，把报告任务误标成代码单。
本文件锁住修好后的判据：

  ① 报告单（legion_worker / kind=report）→ 可领
  ② 代码单（kind=code + code_worker + allowed_paths）→ 可领
  ③ code_worker 但无 allowed_paths → 不可领（防白跑 3 次尝试）
  ④ 同时带两个标记但 kind=code 且无 allowed_paths（账本里真实存在的 3 张误标单）→ 不可领
  ⑤ audit_kinds 能只读列出 ③④ 两类
  ⑥ run_once 对两类分别走 execute_code_one / 文本路径，且误标单会产生 warn 行
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import legion_worker as L  # noqa: E402

NOW = datetime(2026, 11, 30, 12, 0, 0)


def T(**kw):
    base = {"desc": "x", "status": "doing", "execution_status": "queued"}
    base.update(kw)
    return base


# ---------------------------------------------------------------- 判据
def test_report_task_claimable():
    assert L.is_claimable(T(legion_worker=True, deliverable_kind="report")) is True
    assert L.is_claimable(T(legion_worker=True)) is True          # 历史无 kind 字段


def test_code_task_with_paths_claimable():
    assert L.is_claimable(T(code_worker=True, deliverable_kind="code",
                            allowed_paths=["tools/x.py"])) is True


def test_code_worker_without_paths_not_claimable():
    assert L.is_claimable(T(code_worker=True, deliverable_kind="code")) is False
    assert L.is_claimable(T(code_worker=True, deliverable_kind="code",
                            allowed_paths=[])) is False


def test_mislabelled_both_flags_no_paths_not_claimable():
    """账本真实形态：legion_worker+code_worker+kind=code+allowed_paths=None。"""
    t = T(legion_worker=True, code_worker=True, deliverable_kind="code")
    assert L.is_claimable(t) is False


def test_claim_one_picks_report_then_code():
    tasks = {
        "A-REPORT": T(legion_worker=True, deliverable_kind="report"),
        "B-CODE": T(code_worker=True, deliverable_kind="code", allowed_paths=["x.py"]),
        "C-BAD": T(code_worker=True, deliverable_kind="code"),
        "D-BOTH": T(legion_worker=True, code_worker=True, deliverable_kind="code"),
    }
    tid, task = L._claim_one(tasks, now=NOW)
    assert tid == "A-REPORT" and task["execution_status"] == "claimed"
    # 再领一次：报告单已被 claimed，应轮到代码单
    tid2, _ = L._claim_one(tasks, now=NOW)
    assert tid2 == "B-CODE"


def test_claim_one_skips_only_bad_cards():
    tasks = {"C-BAD": T(code_worker=True, deliverable_kind="code"),
             "D-BOTH": T(legion_worker=True, code_worker=True, deliverable_kind="code")}
    assert L._claim_one(tasks, now=NOW) == (None, None)


# ---------------------------------------------------------------- 体检
def test_audit_kinds_lists_mislabelled():
    tasks = {
        "OK-REPORT": T(legion_worker=True, deliverable_kind="report"),
        "OK-CODE": T(code_worker=True, deliverable_kind="code", allowed_paths=["a.py"]),
        "BAD-1": T(code_worker=True, deliverable_kind="code"),
        "BAD-2": T(legion_worker=True, code_worker=True, deliverable_kind="code"),
    }
    a = L.audit_kinds(tasks)
    assert a["code_worker_without_allowed_paths"] == ["BAD-1", "BAD-2"]
    assert a["code_worker_and_legion_worker"] == ["BAD-2"]
    assert a["total"] == 4


# ---------------------------------------------------------------- run_once 分流
def _patch_run(monkeypatch, tasks, tmp_path):
    calls = {"code": [], "report": [], "saved": None}

    monkeypatch.setattr(L, "load_tasks", lambda: dict(tasks))
    monkeypatch.setattr(L, "save_tasks", lambda t: calls.update(saved=t))
    monkeypatch.setattr(L, "heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(L, "validate_output", lambda task, result: (True, []))
    monkeypatch.setattr(L, "OUT", tmp_path / "out")
    monkeypatch.setattr(L, "_model_call",
                        lambda agent, label, prompt: ("执行结论 证据 风险 后续" + "详" * 200, "fake"))

    def fake_code(tid, task, dry_run=False):
        calls["code"].append(tid)
        return {"ok": True, "kind": "code", "worktree": str(tmp_path / "wt")}

    monkeypatch.setattr(L, "execute_code_one", fake_code)
    return calls


def test_run_once_routes_code_task(monkeypatch, tmp_path, capsys):
    tasks = {"T-CODE": T(code_worker=True, deliverable_kind="code", allowed_paths=["x.py"])}
    calls = _patch_run(monkeypatch, tasks, tmp_path)
    res = L.run_once()
    assert calls["code"] == ["T-CODE"], "代码单必须走 execute_code_one"
    assert res["tid"] == "T-CODE"


def test_run_once_routes_report_task(monkeypatch, tmp_path):
    tasks = {"T-REPORT": T(legion_worker=True, deliverable_kind="report")}
    calls = _patch_run(monkeypatch, tasks, tmp_path)
    res = L.run_once()
    assert calls["code"] == [], "报告单不该走代码路径"
    assert res["tid"] == "T-REPORT"
    assert (tmp_path / "out").is_dir() and list((tmp_path / "out").glob("*.md"))


def test_run_once_warns_about_mislabelled(monkeypatch, tmp_path, capsys):
    tasks = {"BAD": T(code_worker=True, deliverable_kind="code"),
             "T-REPORT": T(legion_worker=True, deliverable_kind="report")}
    _patch_run(monkeypatch, tasks, tmp_path)
    L.run_once()
    out = capsys.readouterr().out
    assert "[warn]" in out and "allowed_paths" in out and "BAD" in out
