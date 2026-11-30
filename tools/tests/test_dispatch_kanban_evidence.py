# -*- coding: utf-8 -*-
"""第 4 条判据：kanban 命中即 needs_backfill（2026-11-30 t27）。

事实：t26 审计判成 needs_dispatch 的 3 张卡，在 kanban 里**全是 done**（活早干完了，
只是从没把结果写回派单账本）。只查 devtask 三处会在已完成的活上再造三个并行任务
+ 3 个 worktree（约 1.5 GB），还可能被模型重做一遍。

本文件锁住：
  ① kanban 命中 → needs_backfill，ref_task 预填 kanban 卡号（t_ 前缀）
  ② kanban 库不存在 / 表结构不同（缺 title）→ 不崩，退回三判据
  ③ ref_task=t_xxx → 查 kanban 状态
  ④ ref_task=t_xxx 且 kanban 查不到 → 不触发 escalated（否则每张 done 卡都被误升级）
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import dispatch_task as D  # noqa: E402

TID = "D-T27-001"


def make_kb(tmp_path, rows=(("t_abc123", "%s 某工单" % TID, "done"),), cols="id, title, status"):
    """造一个最小 kanban.db（只读用）。"""
    kb = tmp_path / "kanban.db"
    con = sqlite3.connect(str(kb))
    try:
        con.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT)")
        for r in rows:
            con.execute("INSERT INTO tasks (id, title, status) VALUES (?,?,?)", r)
        con.commit()
    finally:
        con.close()
    return kb


def make_queue(tmp_path, **card):
    q = tmp_path / "q.jsonl"
    rows = [
        {"event": "proposed", "tid": TID, "desc": "死状态卡", "desc_key": TID,
         "project": "general", "assignee": "GUANYU", "dept": "", "level": "L1",
         "approver": "A0", "reasons": [], "ref_task": "",
         "created_at": "2026-11-30T00:00:00+08:00"},
        {"event": "dispatched", "tid": TID, "by": "x", "why": "",
         "at": "2026-11-30T00:00:01+08:00"},
    ]
    rows[1].update(card)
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
    monkeypatch.setattr(D, "_ledger_has_task", lambda tid: False)
    monkeypatch.setattr(D, "_worktree_exists", lambda tid: False)
    monkeypatch.setattr(D, "_branch_exists", lambda tid: False)
    return calls


# ---------------------------------------------------------------- ① kanban 命中
def test_kanban_hit_marks_backfill(tmp_path, devtask_calls, monkeypatch, capsys):
    monkeypatch.setattr(D, "KANBAN_DB", make_kb(tmp_path))
    q = make_queue(tmp_path)
    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    out = capsys.readouterr().out

    assert rc == 0
    assert devtask_calls == [], "kanban 已建过的卡不许再调 devtask"
    ev = events(q)[-1]
    assert ev["ref_task"] == "t_abc123", "ref_task 要写 kanban 卡号，不是 tid"
    assert "kanban=t_abc123" in ev["why"] and "幂等补派" in ev["why"]
    assert "evidence=kanban" in out


def test_probe_exposes_evidence_and_ref(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "KANBAN_DB", make_kb(tmp_path))
    pr = D.probe_built(TID)
    assert pr["built"] is True and pr["evidence"] == ["kanban"]
    assert pr["ref"] == "t_abc123" and pr["kanban"] == "t_abc123"


# ---------------------------------------------------------------- ② 退化
def test_missing_kanban_db_falls_back(tmp_path, devtask_calls, monkeypatch, capsys):
    monkeypatch.setattr(D, "KANBAN_DB", tmp_path / "nope.db")
    q = make_queue(tmp_path)
    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    capsys.readouterr()
    assert rc == 0 and len(devtask_calls) == 1, "查不到 kanban 时退回三判据 → 真补派"
    assert events(q)[-1]["ref_task"] == TID
    assert "补派：原 dispatched 缺 ref_task" in events(q)[-1]["why"]


def test_kanban_without_title_column_falls_back(tmp_path, devtask_calls, monkeypatch, capsys):
    kb = tmp_path / "kanban.db"
    con = sqlite3.connect(str(kb))
    con.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, status TEXT)")   # 没有 title 列
    con.execute("INSERT INTO tasks (id, status) VALUES ('t_x', 'done')")
    con.commit()
    con.close()
    monkeypatch.setattr(D, "KANBAN_DB", kb)
    assert D.kanban_task_for_tid(TID) is None, "缺 title 列要安全退化为查不到"
    q = make_queue(tmp_path)
    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    capsys.readouterr()
    assert rc == 0 and len(devtask_calls) == 1


# ---------------------------------------------------------------- ③ _devtask_status
def test_devtask_status_reads_kanban_for_t_ref(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "KANBAN_DB", make_kb(tmp_path))
    assert D._devtask_status("t_abc123") == "done"


def test_devtask_status_unknown_t_ref_is_none(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "KANBAN_DB", make_kb(tmp_path))
    assert D._devtask_status("t_nope") is None


# ---------------------------------------------------------------- ④ 不误升级
def test_unknown_t_ref_does_not_escalate(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(D, "KANBAN_DB", make_kb(tmp_path))
    monkeypatch.setenv("AGENT_NAME", "AI1")
    q = make_queue(tmp_path, ref_task="t_nope")
    rc = D.main(["--done", TID, "--by", "AI1", "--why", "账本追平", "--queue", str(q)])
    capsys.readouterr()
    assert rc == 0
    names = [e["event"] for e in events(q)]
    assert "done" in names
    assert "escalated" not in names, "kanban 查不到状态 ≠ 未闭环，不许升级"


def test_kanban_done_ref_does_not_escalate(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(D, "KANBAN_DB", make_kb(tmp_path))
    q = make_queue(tmp_path, ref_task="t_abc123")
    rc = D.main(["--done", TID, "--by", "AI1", "--why", "账本追平", "--queue", str(q)])
    capsys.readouterr()
    assert rc == 0 and "escalated" not in [e["event"] for e in events(q)]


def test_devtask_doing_ref_still_escalates(tmp_path, monkeypatch, capsys):
    """对照：devtask 侧「未闭环」仍要升级（原判据不能被削弱）。"""
    monkeypatch.setattr(D, "_devtask_status", lambda ref: "doing")
    q = tmp_path / "q.jsonl"
    rows = [{"event": "proposed", "tid": TID, "desc": "x", "desc_key": "k", "project": "general",
             "assignee": "GUANYU", "dept": "", "level": "L1", "approver": "A0", "reasons": [],
             "ref_task": "D-OLD-1", "created_at": "2026-11-30T00:00:00+08:00"},
            {"event": "dispatched", "tid": TID, "by": "x", "ref_task": "D-OLD-1",
             "at": "2026-11-30T00:00:01+08:00"}]
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    D.main(["--done", TID, "--by", "AI1", "--why", "x", "--queue", str(q)])
    capsys.readouterr()
    assert "escalated" in [e["event"] for e in events(q)]


# ---------------------------------------------------------------- 真实队列审计
REAL_QUEUE = D.REPO / "work" / "p1" / "dispatch_queue.jsonl"


def test_real_audit_all_needs_backfill_via_kanban(capsys, monkeypatch):
    """真实队列审计：凡列出的卡都必须由 kanban 判据命中、ref 预填 t_ 卡号。

    不断言固定张数：2026-11-30 12:36 这里还有 3 张（全部 kanban=done），之后被人工
    补写 ref_task，数字会随账本变化。所以分两段证：① 审计结构与只读；② 判据本身
    （kanban 反查）与账本状态无关，直接验。
    """
    monkeypatch.setattr(D, "QUEUE", REAL_QUEUE)
    rc = D.main(["--audit-redispatch", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0 and data["total"] == len(data["rows"])
    for r in data["rows"]:
        assert r["verdict"] == "needs_backfill", r
        assert "kanban" in r["evidence"], r
        assert r["ref_prefill"].startswith("t_"), r
    # 判据独立验证：这几张卡在 kanban 里的卡号形状（t_ 前缀）与账本是否已补写无关
    for tid in ("D-20261127-001", "D-20261129-002", "D-20261129-006"):
        kid = D.kanban_task_for_tid(tid)
        assert kid and kid.startswith("t_"), (tid, kid)
        assert D.kanban_status(kid) in ("done", "review", "doing", "ready"), (tid, kid)
