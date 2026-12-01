# -*- coding: utf-8 -*-
"""intent_risk 必须带结论字段（2026-12-01 t40）。

原来条目只有 `intent_evidence`（命中的词），读的人看不出这是「只命中修改动词」还是
「调查+修改都命中」—— 那正是判断「要不要当实现任务看」的关键。现在每条带
`intent` / `intent_reason` / `intent_evidence` / `deliverable_kind`。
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
import reconcile_dispatch_ledgers as R  # noqa: E402


def make_queue(tmp_path, cards):
    q = tmp_path / "q.jsonl"
    rows = []
    for tid, desc, status in cards:
        rows.append({"event": "proposed", "tid": tid, "desc": desc, "desc_key": tid,
                     "project": "general", "assignee": "DEV1", "dept": "", "level": "L1",
                     "approver": "A0", "reasons": [], "ref_task": "",
                     "created_at": "2026-12-01T00:00:00+08:00"})
        rows.append({"event": "approved", "tid": tid, "by": "A0", "why": "",
                     "at": "2026-12-01T00:00:01+08:00"})
        rows.append({"event": status, "tid": tid, "by": "x", "ref_task": "",
                     "at": "2026-12-01T00:00:02+08:00"})
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    return q


@pytest.fixture(autouse=True)
def _no_probe(monkeypatch):
    monkeypatch.setattr(D, "probe_built",
                        lambda tid: {"built": True, "ref": "r-" + tid, "evidence": ["ledger"],
                                     "kanban": "", "ledger": True, "worktree": False,
                                     "branch": False})
    monkeypatch.setattr(D, "_devtask_status", lambda ref: None)
    monkeypatch.setattr(D, "_devtask_record", lambda ref: {})


# ---------------------------------------------------------------- 1 老卡现场算
def test_old_card_gets_intent_and_reason(tmp_path):
    q = make_queue(tmp_path, [("D-OLD-1", "补全实体消歧判据并出反例集", "dispatched")])
    res = R.analyze(q)
    assert len(res["intent_risk"]) == 1, res["intent_risk"]
    row = res["intent_risk"][0]
    assert row["intent"] == "modify"
    assert row["intent_reason"] == "modify_verb"
    assert row["intent_evidence"], "证据词不能空"
    assert row["deliverable_kind"] == "report"


def test_mixed_verbs_reason_recorded(tmp_path):
    q = make_queue(tmp_path, [("D-OLD-2", "查并修 UI 门禁聚合器", "dispatched")])
    row = R.analyze(q)["intent_risk"][0]
    assert row["intent"] == "modify" and row["intent_reason"] == "mixed_verbs"


# ---------------------------------------------------------------- 2 新卡用标记，reason 不编
def test_marked_card_uses_mark_and_empty_reason(tmp_path):
    q = tmp_path / "q.jsonl"
    rows = [{"event": "proposed", "tid": "D-NEW-1", "desc": "随便写的说明", "desc_key": "k",
             "project": "general", "assignee": "DEV1", "dept": "", "level": "L1",
             "approver": "A0", "reasons": [], "ref_task": "",
             "created_at": "2026-12-01T00:00:00+08:00",
             "deliverable_kind": "report", "intent": "modify", "intent_evidence": "修"},
            {"event": "approved", "tid": "D-NEW-1", "by": "A0", "why": "",
             "at": "2026-12-01T00:00:01+08:00"},
            {"event": "dispatched", "tid": "D-NEW-1", "by": "x", "ref_task": "",
             "at": "2026-12-01T00:00:02+08:00"}]
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    row = R.analyze(q)["intent_risk"][0]
    assert row["intent"] == "modify"
    assert row["intent_reason"] == "", "标记里没有 reason，不许编"
    assert row["intent_evidence"] == "修"


# ---------------------------------------------------------------- 3 人读表格有结论列
def test_table_shows_intent_columns(tmp_path, monkeypatch, capsys):
    q = make_queue(tmp_path, [("D-OLD-1", "补全实体消歧判据", "dispatched")])
    monkeypatch.setattr(R, "send_summary", lambda text, send_fn=None: (True, "ok"))
    rc = R.main(["--queue", str(q), "--out-dir", str(tmp_path), "--no-notify",
                 "--log", str(tmp_path / "l.log")])
    out = capsys.readouterr().out
    assert rc == 0
    assert "[风险]" in out
    assert "intent=modify" in out and "reason=modify_verb" in out and "命中=" in out


# ---------------------------------------------------------------- 4 JSON 也有这些字段
def test_json_has_fields(tmp_path, monkeypatch, capsys):
    q = make_queue(tmp_path, [("D-OLD-1", "补全实体消歧判据", "dispatched")])
    monkeypatch.setattr(R, "send_summary", lambda text, send_fn=None: (True, "ok"))
    rc = R.main(["--queue", str(q), "--out-dir", str(tmp_path), "--json", "--no-notify",
                 "--log", str(tmp_path / "l.log")])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0
    row = data["intent_risk"][0]
    for k in ("intent", "intent_reason", "intent_evidence", "deliverable_kind"):
        assert k in row, (k, row)


# ---------------------------------------------------------------- 真实队列 dry-run
REAL = D.REPO / "work" / "p1" / "dispatch_queue.jsonl"


def test_real_queue_rows_have_conclusion(tmp_path):
    res = R.analyze(REAL)
    for row in res["intent_risk"]:
        assert row["intent"] == "modify"
        assert "intent_reason" in row and "intent_evidence" in row
        assert row["deliverable_kind"] == "report", "清单只收按 report 办的卡"
