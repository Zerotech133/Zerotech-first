# -*- coding: utf-8 -*-
"""dispatched + ref_task 空 的死状态：查证后补写或真补派（2026-11-30 t26）。

背景：t6 之前 `dispatch --devtask` 建单成功但不写 ref_task → 卡片停在 dispatched，
既不能再 dispatch（要求 approved）、也不能 accept/done（活没干），只能 reject 重开。
修法关键：**不能一律重派** —— 真的建过单的卡再建一次会多一个 worktree（实测 509 MB）
和一条重复任务，所以先用三条只读判据查证（devtask 账本 / .worktrees/<tid> / task/<tid> 分支）。
"""
from __future__ import annotations

import json
import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import dispatch_task as D  # noqa: E402

TID = "D-T26-001"


def make_queue(tmp_path, tid=TID, **card):
    q = tmp_path / "q.jsonl"
    base = {"event": "proposed", "tid": tid, "desc": "死状态卡", "desc_key": tid,
            "project": "general", "assignee": "GUANYU", "dept": "", "level": "L1",
            "approver": "A0", "reasons": [], "ref_task": "",
            "created_at": "2026-11-30T00:00:00+08:00"}
    base.update(card.pop("proposed_extra", {}))
    rows = [base]
    for ev in card.pop("then", []):
        rows.append(dict(ev, tid=tid, at="2026-11-30T00:00:01+08:00"))
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    return q


def events(q):
    return [json.loads(l) for l in q.read_text(encoding="utf-8").splitlines() if l.strip()]


class _Rec:
    returncode = 0
    stdout = "工单 %s 已开" % TID
    stderr = ""


@pytest.fixture()
def devtask_calls(monkeypatch):
    calls = []

    def fake(cmd, **kw):
        calls.append(list(cmd))
        return _Rec()

    monkeypatch.setattr(D.subprocess, "run", fake)
    monkeypatch.setenv("AGENT_NAME", "GUANYU")
    return calls


def set_probe(monkeypatch, ledger=False, worktree=False, branch=False):
    monkeypatch.setattr(D, "_ledger_has_task", lambda tid: ledger)
    monkeypatch.setattr(D, "_worktree_exists", lambda tid: worktree)
    monkeypatch.setattr(D, "_branch_exists", lambda tid: branch)


# ---------------------------------------------------------------- 1 回归
def test_approved_card_dispatches_normally(tmp_path, devtask_calls, monkeypatch, capsys):
    set_probe(monkeypatch)
    q = make_queue(tmp_path, then=[{"event": "approved", "by": "A0", "why": ""}])
    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    capsys.readouterr()
    assert rc == 0 and len(devtask_calls) == 1
    assert events(q)[-1]["event"] == "dispatched"
    assert not str(events(q)[-1]["why"]).startswith("补派")


# ---------------------------------------------------------------- 2/3/4 补写
@pytest.mark.parametrize("which", ["ledger", "worktree", "branch"])
def test_backfill_when_any_trace_exists(tmp_path, devtask_calls, monkeypatch, capsys, which):
    set_probe(monkeypatch, **{which: True})
    q = make_queue(tmp_path, then=[{"event": "dispatched", "by": "x", "ref_task": ""}])
    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    capsys.readouterr()

    assert rc == 0
    assert devtask_calls == [], "已建过单的卡不许再调 devtask（会造重复 worktree）"
    ev = events(q)[-1]
    assert ev["event"] == "dispatched" and ev["ref_task"] == TID
    assert "补写 ref_task" in ev["why"] and "幂等补派" in ev["why"]
    # 状态仍是 dispatched，没有新建单
    assert D.fold(q)[TID]["status"] == "dispatched"


def test_backfill_dry_run_writes_nothing(tmp_path, devtask_calls, monkeypatch, capsys):
    set_probe(monkeypatch, ledger=True)
    q = make_queue(tmp_path, then=[{"event": "dispatched", "by": "x", "ref_task": ""}])
    before = events(q)
    rc = D.main(["--dispatch", TID, "--devtask", "--queue", str(q)])   # 不加 --apply
    out = capsys.readouterr().out
    assert rc == 0 and events(q) == before
    assert "[dry] 未写盘" in out and "只补 ref_task" in out


# ---------------------------------------------------------------- 5 真补派
def test_redispatch_when_no_trace(tmp_path, devtask_calls, monkeypatch, capsys):
    set_probe(monkeypatch)              # 三者皆假
    q = make_queue(tmp_path, then=[{"event": "dispatched", "by": "x", "ref_task": ""}])
    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    capsys.readouterr()
    assert rc == 0 and len(devtask_calls) == 1
    ev = events(q)[-1]
    assert ev["event"] == "dispatched" and ev["ref_task"] == TID
    assert "补派：原 dispatched 缺 ref_task" in ev["why"]


# ---------------------------------------------------------------- 6/7 拒绝
def test_dispatched_with_ref_task_refused(tmp_path, devtask_calls, monkeypatch, capsys):
    set_probe(monkeypatch, ledger=True)
    q = make_queue(tmp_path, then=[{"event": "dispatched", "by": "x",
                                    "ref_task": "SOMETHING-ELSE"}])
    before = events(q)
    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    out = capsys.readouterr().out
    assert rc == 3 and devtask_calls == [] and events(q) == before
    assert "已有 ref_task" in out


def test_proposed_card_still_refused(tmp_path, devtask_calls, monkeypatch, capsys):
    set_probe(monkeypatch)
    q = make_queue(tmp_path)
    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    out = capsys.readouterr().out
    assert rc == 3 and devtask_calls == []
    assert "只有 approved 的单能建单" in out


# ---------------------------------------------------------------- 9 幂等
def test_second_backfill_refused(tmp_path, devtask_calls, monkeypatch, capsys):
    set_probe(monkeypatch, ledger=True)
    q = make_queue(tmp_path, then=[{"event": "dispatched", "by": "x", "ref_task": ""}])
    assert D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)]) == 0
    capsys.readouterr()
    rc2 = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    out = capsys.readouterr().out
    assert rc2 == 3
    assert "已有 ref_task" in out
    assert len([e for e in events(q) if e["event"] == "dispatched"]) == 2, "第二次不许再写事件"


# ---------------------------------------------------------------- 8 审计
REAL_QUEUE = D.REPO / "work" / "p1" / "dispatch_queue.jsonl"


def test_audit_redispatch_real_queue(capsys, monkeypatch):
    """真实队列只读审计：应列出 3 张死状态卡并给出判定（不写盘）。"""
    monkeypatch.setattr(D, "QUEUE", REAL_QUEUE)   # 前面的用例改过全局 QUEUE，这里显式指回生产队列
    before = D.QUEUE.read_text(encoding="utf-8")
    rc = D.main(["--audit-redispatch"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "dispatched 且 ref_task 为空：3 张" in out
    for tid in ("D-20261127-001", "D-20261129-002", "D-20261129-006"):
        assert tid in out
    assert "needs_backfill" in out or "needs_dispatch" in out
    assert D.QUEUE.read_text(encoding="utf-8") == before, "审计必须只读"


def test_audit_redispatch_json(capsys, monkeypatch):
    monkeypatch.setattr(D, "QUEUE", REAL_QUEUE)
    rc = D.main(["--audit-redispatch", "--json"])
    out = capsys.readouterr().out
    assert rc == 0
    data = json.loads(out)
    assert data["total"] == 3
    assert {r["tid"] for r in data["rows"]} == {"D-20261127-001", "D-20261129-002",
                                                "D-20261129-006"}
    assert all(r["verdict"] in ("needs_backfill", "needs_dispatch") for r in data["rows"])
