# -*- coding: utf-8 -*-
"""账本对账：自动补 ref_task，状态只报告（2026-11-30 t28）。

边界（老田定的规矩）：补引用可以自动，改状态（done/rejected）必须人判 ——
例 D-20261129-002 kanban=done 但黄忠验收 REJECT，自动关单会把质量问题藏起来。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if str(TOOLS := _TOOLS) not in sys.path:
    sys.path.insert(0, _TOOLS)

import reconcile_dispatch_ledgers as R  # noqa: E402
import dispatch_task as D  # noqa: E402

NOW = datetime(2026, 11, 30, 13, 0, 0)
TID = "D-T28-001"


def at(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).astimezone().isoformat(timespec="seconds")


def make_queue(tmp_path, tid=TID, status="dispatched", ref="", hours_ago=30.0, extra_events=()):
    q = tmp_path / "q.jsonl"
    rows = [
        {"event": "proposed", "tid": tid, "desc": "某工单", "desc_key": tid,
         "project": "general", "assignee": "GUANYU", "dept": "", "level": "L1",
         "approver": "A0", "reasons": [], "ref_task": "",
         "created_at": at(hours_ago)},
        {"event": "approved", "tid": tid, "by": "A0", "why": "", "at": at(hours_ago - 0.1)},
        {"event": "dispatched", "tid": tid, "by": "x", "ref_task": ref, "why": "",
         "at": at(hours_ago - 0.2)},
    ]
    if status == "accepted":
        rows.append({"event": "accepted", "tid": tid, "by": "GUANYU", "why": "",
                     "at": at(hours_ago - 0.3)})
    rows.extend(extra_events)
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    return q


def events(q):
    return [json.loads(l) for l in q.read_text(encoding="utf-8").splitlines() if l.strip()]


def set_probe(monkeypatch, built=False, ref="", evidence=(), kanban=""):
    monkeypatch.setattr(D, "probe_built", lambda tid: {
        "tid": tid, "ledger": "ledger" in evidence, "worktree": "worktree" in evidence,
        "branch": "branch" in evidence, "kanban": kanban or ("t_kb1" if "kanban" in evidence else ""),
        "evidence": list(evidence), "ref": ref or (tid if built else ""), "built": built})
    monkeypatch.setattr(D, "_devtask_status", lambda ref: None)


def run(argv):
    return R.main(argv)


# ---------------------------------------------------------------- 1 已有 ref 跳过
def test_existing_ref_skipped(tmp_path, monkeypatch, capsys):
    set_probe(monkeypatch)
    q = make_queue(tmp_path, ref="t_existing")
    before = events(q)
    rc = run(["--queue", str(q), "--out-dir", str(tmp_path), "--no-notify",
              "--log", str(tmp_path / "l.log")])
    capsys.readouterr()
    assert rc == 0 and events(q) == before, "已有 ref_task 的卡不许写任何事件"


# ---------------------------------------------------------------- 2 补写 + 幂等
def test_reflow_writes_once_then_idempotent(tmp_path, monkeypatch, capsys):
    set_probe(monkeypatch, built=True, ref="t_kb1", evidence=["kanban"], kanban="t_kb1")
    q = make_queue(tmp_path)
    rc = run(["--queue", str(q), "--apply", "--out-dir", str(tmp_path), "--no-notify",
              "--log", str(tmp_path / "l.log")])
    capsys.readouterr()
    assert rc == 0
    written = [e for e in events(q) if e.get("by") == "reconcile/reflow"]
    assert len(written) == 1
    assert written[0]["ref_task"] == "t_kb1" and written[0]["event"] == "dispatched"
    assert "幂等回流" in written[0]["why"] and "evidence=kanban" in written[0]["why"]

    n = len(events(q))
    rc2 = run(["--queue", str(q), "--apply", "--out-dir", str(tmp_path), "--no-notify",
               "--log", str(tmp_path / "l.log")])
    capsys.readouterr()
    assert rc2 == 0 and len(events(q)) == n, "第二次跑必须零新增事件（幂等）"


# ---------------------------------------------------------------- 3 孤儿不补派
def test_orphan_reported_not_dispatched(tmp_path, monkeypatch, capsys):
    set_probe(monkeypatch, built=False)
    q = make_queue(tmp_path)
    before = events(q)
    rc = run(["--queue", str(q), "--apply", "--out-dir", str(tmp_path), "--no-notify",
              "--log", str(tmp_path / "l.log")])
    out = capsys.readouterr().out
    assert rc == 0 and events(q) == before, "孤儿卡不许写事件、更不许补派"
    assert "真没建过单" in out


# ---------------------------------------------------------------- 4 可关单但不写 done
def test_closeable_reported_but_no_done_event(tmp_path, monkeypatch, capsys):
    set_probe(monkeypatch, built=True, ref="t_kb1", evidence=["kanban"], kanban="t_kb1")
    monkeypatch.setattr(D, "_devtask_status", lambda ref: "done")
    q = make_queue(tmp_path, ref="t_kb1")
    rc = run(["--queue", str(q), "--apply", "--out-dir", str(tmp_path), "--no-notify",
              "--log", str(tmp_path / "l.log")])
    out = capsys.readouterr().out
    assert rc == 0
    assert "可关单" in out
    assert "done" not in [e["event"] for e in events(q)], "绝不自动改状态"


# ---------------------------------------------------------------- 5 stalled
def test_accepted_stalled_after_24h(tmp_path, monkeypatch, capsys):
    set_probe(monkeypatch, built=True, ref="D-X", evidence=["ledger"])
    q = make_queue(tmp_path, status="accepted", ref="D-X", hours_ago=30.0)
    res = R.analyze(q, now=NOW)
    assert [r["tid"] for r in res["stalled"]] == [TID]
    assert res["stalled"][0]["hours_since_last"] >= 24


def test_accepted_recent_not_stalled(tmp_path, monkeypatch):
    set_probe(monkeypatch, built=True, ref="D-X", evidence=["ledger"])
    q = make_queue(tmp_path, status="accepted", ref="D-X", hours_ago=2.0)
    assert R.analyze(q, now=NOW)["stalled"] == []


def test_side_events_do_not_reset_idle_clock(tmp_path, monkeypatch):
    """urged/escalated 是旁注，不该把「多久没动」刷回 24h 内。"""
    set_probe(monkeypatch, built=True, ref="D-X", evidence=["ledger"])
    q = make_queue(tmp_path, status="accepted", ref="D-X", hours_ago=72.0,
                   extra_events=[{"event": "urged", "tid": TID, "why": "催",
                                  "at": at(0.5)}])
    assert R.analyze(q, now=NOW)["stalled"], "今天催过也算卡住"


# ---------------------------------------------------------------- 6 kanban 库缺失
def test_missing_kanban_db_degrades(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(D, "KANBAN_DB", tmp_path / "nokb.db")
    monkeypatch.setattr(D, "_ledger_has_task", lambda tid: False)
    monkeypatch.setattr(D, "_worktree_exists", lambda tid: False)
    monkeypatch.setattr(D, "_branch_exists", lambda tid: False)
    monkeypatch.setattr(D, "_devtask_status", lambda ref: None)
    q = make_queue(tmp_path)
    rc = run(["--queue", str(q), "--out-dir", str(tmp_path), "--no-notify",
              "--log", str(tmp_path / "l.log")])
    capsys.readouterr()
    assert rc == 0, "kanban 库不存在不许崩"


# ---------------------------------------------------------------- 7 通知失败不拖垮
def test_notify_failure_keeps_rc_zero(tmp_path, monkeypatch, capsys):
    set_probe(monkeypatch, built=True, ref="t_kb1", evidence=["kanban"], kanban="t_kb1")
    monkeypatch.setattr(R, "send_summary", lambda text, send_fn=None: (False, "boom"))
    q = make_queue(tmp_path)
    logp = tmp_path / "l.log"
    rc = run(["--queue", str(q), "--apply", "--out-dir", str(tmp_path), "--log", str(logp)])
    capsys.readouterr()
    assert rc == 0, "通知失败不许让主流程失败"
    assert "[notify] 失败: boom" in logp.read_text(encoding="utf-8")


# ---------------------------------------------------------------- 8 无发现不推送
def test_no_findings_skips_notify(tmp_path, monkeypatch, capsys):
    set_probe(monkeypatch, built=True, ref="t_kb1", evidence=["kanban"], kanban="t_kb1")
    monkeypatch.setattr(D, "_devtask_status", lambda ref: "doing")   # 不在 closeable
    called = []
    monkeypatch.setattr(R, "send_summary", lambda text, send_fn=None: called.append(text) or (True, "ok"))
    q = make_queue(tmp_path, ref="t_kb1")          # 已有 ref，且非 accepted → 无发现
    logp = tmp_path / "l.log"
    rc = run(["--queue", str(q), "--out-dir", str(tmp_path), "--log", str(logp)])
    capsys.readouterr()
    assert rc == 0 and called == [], "无发现时不许推送"
    assert "无任何发现" in logp.read_text(encoding="utf-8")


def test_findings_do_notify(tmp_path, monkeypatch, capsys):
    set_probe(monkeypatch, built=True, ref="t_kb1", evidence=["kanban"], kanban="t_kb1")
    monkeypatch.setattr(D, "_devtask_status", lambda ref: "done")
    sent = []
    monkeypatch.setattr(R, "send_summary",
                        lambda text, send_fn=None: sent.append(text) or (True, "ok"))
    q = make_queue(tmp_path, ref="t_kb1")
    rc = run(["--queue", str(q), "--out-dir", str(tmp_path), "--log", str(tmp_path / "l.log")])
    capsys.readouterr()
    assert rc == 0 and len(sent) == 1
    assert "可关单" in sent[0]


# ---------------------------------------------------------------- 9 dry-run 不写盘
def test_dry_run_does_not_write(tmp_path, monkeypatch, capsys):
    set_probe(monkeypatch, built=True, ref="t_kb1", evidence=["kanban"], kanban="t_kb1")
    q = make_queue(tmp_path)
    raw = q.read_bytes()
    rc = run(["--queue", str(q), "--out-dir", str(tmp_path), "--no-notify",
              "--log", str(tmp_path / "l.log")])
    capsys.readouterr()
    assert rc == 0 and q.read_bytes() == raw


# ---------------------------------------------------------------- 报告文件
def test_report_json_written(tmp_path, monkeypatch, capsys):
    set_probe(monkeypatch, built=True, ref="t_kb1", evidence=["kanban"], kanban="t_kb1")
    q = make_queue(tmp_path)
    out = tmp_path / "out"
    rc = run(["--queue", str(q), "--out-dir", str(out), "--no-notify", "--json",
              "--log", str(tmp_path / "l.log")])
    capsys.readouterr()
    assert rc == 0
    files = list(out.glob("reconcile_*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    for key in ("refills", "closeable", "stalled", "orphans", "counts"):
        assert key in data
