# -*- coding: utf-8 -*-
"""report 产出硬证据闸（2026-11-30 t30）。

原来只查「执行结论/证据/风险/后续」四个词 —— D-20261130-002 要求落门禁代码，
实际产出 7161B 设计稿、四词齐全、worktree 零改动，卡片照样 done。
现在 report 卡还必须命中至少一类**可核验证据**，否则停在 needs_evidence（不是 done，也不是 failed）。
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

import dispatch_task as D  # noqa: E402
import legion_worker as L  # noqa: E402
import reconcile_dispatch_ledgers as R  # noqa: E402

BT = "`"
TID = "T-EVID-1"
FOUR_WORDS = "执行结论：已完成。证据：如上。风险：无。后续：观察。" + "细节" * 80
REAL_MD = Path(r"C:\项目\老田的AI助手\agent_platform\data\worker_outputs"
               r"\D-20261130-002.md")


def write_md(tmp_path, body):
    p = tmp_path / "out" / ("%s.md" % TID)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")
    return p


def report_task(**kw):
    t = {"tid": TID, "desc": "写份说明", "owner": "DOC1", "legion_worker": True,
         "deliverable_kind": "report"}
    t.update(kw)
    return t


def validate(tmp_path, body):
    p = write_md(tmp_path, body)
    res = {"ok": True, "kind": "report", "produced": "md-only", "output": str(p)}
    return L.validate_output(report_task(), res), res


# ---------------------------------------------------------------- 1~4 硬证据四类
def test_file_line_passes(tmp_path):
    ok, findings = validate(tmp_path, "见 tools/dispatch_task.py:947 的校验。" + FOUR_WORDS)[0]
    assert ok, findings


def test_repo_output_path_passes(tmp_path):
    """引用**本卡自己的产出文件**算证据（类 1）。"""
    body = "产出 " + BT + "agent_platform/data/worker_outputs/D-20261130-002.md" + BT + "。" + FOUR_WORDS
    p = write_md(tmp_path, body)
    res = {"ok": True, "kind": "report", "produced": "md-only", "output": str(p)}
    task = report_task(tid="D-20261130-002")
    ok, findings = L.validate_output(task, res)
    assert ok, findings


@pytest.mark.parametrize("snippet", ["实测返回 rc=3。", "61 条消息全部失败。", "晨会 5 件 0/5 全达。"])
def test_exec_and_quantity_pass(tmp_path, snippet):
    ok, findings = validate(tmp_path, snippet + FOUR_WORDS)[0]
    assert ok, findings


def test_commit_hash_passes(tmp_path):
    ok, findings = validate(tmp_path, "修复提交 49d87d5c4。" + FOUR_WORDS)[0]
    assert ok, findings


# ---------------------------------------------------------------- 5 无证据 → needs_evidence
def test_no_evidence_blocks(tmp_path):
    (ok, findings), res = validate(tmp_path, FOUR_WORDS)
    assert ok is False
    assert findings and findings[0].startswith("needs_evidence:")
    assert "无硬证据" in findings[0]


def test_run_once_marks_needs_evidence_not_done(tmp_path, monkeypatch):
    """端到端：状态必须是 needs_evidence / review / produced=md-only-unverified。"""
    saved = {}
    task = report_task()
    monkeypatch.setattr(L, "OUT", tmp_path / "out")
    monkeypatch.setattr(L, "heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(L, "load_tasks", lambda: {TID: dict(task, status="doing",
                                                             execution_status="queued")})
    monkeypatch.setattr(L, "save_tasks", lambda t: saved.update(t))
    monkeypatch.setattr(L, "_model_call", lambda agent, label, prompt: (FOUR_WORDS, "fake"))

    out = L.run_once()
    rec = saved[TID]
    assert out["status"] == "needs_evidence", out
    assert rec["execution_status"] == "needs_evidence"
    assert rec["status"] == "review", "既不许 done，也不许 failed"
    assert rec["produced"] == "md-only-unverified"
    assert rec["findings"] and "无硬证据" in rec["findings"][0]
    assert Path(rec["output"]).is_file(), "md 照常落盘留档"


# ---------------------------------------------------------------- 6 今天那份真实 md
@pytest.mark.skipif(not REAL_MD.is_file(), reason="真实产出文件不在")
def test_real_fake_closure_md_is_blocked():
    """今天那份 7161B 设计稿：只命中一个「参考过」的文件路径（非本卡产出），必须被拦。"""
    text = REAL_MD.read_text(encoding="utf-8")
    hits = L.report_evidence_hits(text, str(REAL_MD), "D-20261130-002")
    strong = [h for h in hits if h[2]]
    assert hits == [("repo_file", "tools/adr.py", False)], hits
    assert strong == [], "纯引用一个真实文件路径不算证据"


def test_real_md_via_validate_is_not_passed():
    if not REAL_MD.is_file():
        pytest.skip("真实产出文件不在")
    res = {"ok": True, "kind": "report", "produced": "md-only", "output": str(REAL_MD)}
    ok, findings = L.validate_output(report_task(tid="D-20261130-002"), res)
    assert ok is False and findings[0].startswith("needs_evidence:")


# ---------------------------------------------------------------- 7 开关
def test_switch_off_restores_old_behavior(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LEGION_REPORT_EVIDENCE", "0")
    (ok, findings), _ = validate(tmp_path, FOUR_WORDS)
    assert ok is True, findings
    assert "[warn]" in capsys.readouterr().out


def test_switch_default_on(tmp_path, monkeypatch):
    monkeypatch.delenv("LEGION_REPORT_EVIDENCE", raising=False)
    assert L.report_evidence_enabled() is True


# ---------------------------------------------------------------- 8 code 路径不受影响
def test_code_path_unaffected(tmp_path):
    res = {"ok": True, "kind": "code", "worktree": str(tmp_path), "output": ""}
    ok, findings = L.validate_output({"tid": TID, "deliverable_kind": "code",
                                      "code_worker": True, "allowed_paths": ["x.py"]}, res)
    assert ok is False
    assert any("没有任何文件改动" in str(f) for f in findings), findings
    assert not any(str(f).startswith("needs_evidence:") for f in findings), \
        "code 卡不许走 report 的证据闸"


# ---------------------------------------------------------------- 9 reconcile 清单 + 飞书
def test_reconcile_lists_needs_evidence(tmp_path, monkeypatch, capsys):
    q = tmp_path / "q.jsonl"
    rows = [{"event": "proposed", "tid": TID, "desc": "写份说明", "desc_key": TID,
             "project": "general", "assignee": "DOC1", "dept": "", "level": "L1",
             "approver": "A0", "reasons": [], "ref_task": "",
             "created_at": "2026-11-30T00:00:00+08:00"},
            {"event": "approved", "tid": TID, "by": "A0", "why": "",
             "at": "2026-11-30T00:00:01+08:00"},
            {"event": "dispatched", "tid": TID, "by": "x", "ref_task": "D-REF-1",
             "at": "2026-11-30T00:00:02+08:00"}]
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    monkeypatch.setattr(D, "_devtask_record",
                        lambda ref: {"execution_status": "needs_evidence",
                                     "produced": "md-only-unverified",
                                     "findings": ["report 产出无硬证据"]})
    monkeypatch.setattr(D, "_devtask_status", lambda ref: "review")
    sent = []
    monkeypatch.setattr(R, "send_summary",
                        lambda text, send_fn=None: sent.append(text) or (True, "ok"))
    rc = R.main(["--queue", str(q), "--out-dir", str(tmp_path), "--log", str(tmp_path / "l.log")])
    out = capsys.readouterr().out
    assert rc == 0
    assert "产出无证据" in out and "[证据]" in out
    assert sent and "产出无证据" in sent[0] and "需人工核" in sent[0]


# ---------------------------------------------------------------- 10 判据细节
@pytest.mark.parametrize("text,expect_hit", [
    ("rc = 0 允许合入", False),          # 规范句不算执行痕迹
    ("工单 D-20261130-002", False),      # 纯日期冒充不了 hash
    ("实测 rc=0", True),
])
def test_regex_tightening(text, expect_hit):
    assert bool(L.report_evidence_hits(text)) is expect_hit
