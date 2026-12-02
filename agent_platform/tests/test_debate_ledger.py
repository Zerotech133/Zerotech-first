# -*- coding: utf-8 -*-
"""M3 台账闭环单测（CMP-171 plan §5：append-only+幂等键 / 回写 / 派单演练 / 统计）。"""

import json
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLATFORM))

from debate_pipeline.ledger import (  # noqa: E402
    ADOPTED_STATUSES,
    append_debate,
    debate_to_entry,
    dispatch_verdict,
    ledger_stats,
    load_ledger,
    writeback_issue,
)


# ---------------------------------------------------------------- 台账行


def _record(**over):
    base = {
        "debate_id": "DB-abc123def456",
        "topic_id": "TP-ISS-001",
        "source_entry_id": "ISS-001",
        "topic": "governance_scan 条目 ISS-001 提出的《补退出码落盘》是否成立",
        "red": {"seat": "adversarial-review", "role": "red",
                "binding": "deepseek/deepseek-chat", "final": "看多：证据充分"},
        "blue": {"seat": "AI1", "role": "blue",
                 "binding": "qwen/qwen3.5-9b", "final": "看空：证据不足"},
        "rounds": 2,
        "score": {
            "score": 61, "grade": "C",
            "dimensions": {"evidence": 0.7, "balance": 0.5, "specificity": 0.4,
                           "dissent": 0.6},
            "schema": "d1_debate_quality/v1",
        },
        "verdict": "round_limit",
        "similarity": 0.42,
        "collapsed": False,
    }
    base.update(over)
    return base


# ---------------------------------------------------------------- append-only + 幂等


def test_append_and_load_roundtrip(tmp_path):
    path = tmp_path / "debates.jsonl"
    entry = debate_to_entry(_record())
    res = append_debate(path, entry)
    assert res["ok"] is True and res["reason"] == "appended"
    rows = load_ledger(path)
    assert len(rows) == 1
    # plan §4.4 逐字字段
    for field in ("debate_id", "topic", "red", "blue", "rounds", "scores",
                  "verdict", "writeback_status", "dispatch_ref"):
        assert field in rows[0], field
    assert rows[0]["writeback_status"] == "pending"
    assert rows[0]["not_a_verdict"] is True


def test_idempotency_same_debate_id_skipped(tmp_path):
    """同 debate_id 重复 append → skip（append-only 不重写，幂等重试安全）。"""
    path = tmp_path / "debates.jsonl"
    entry = debate_to_entry(_record())
    assert append_debate(path, entry)["ok"] is True
    res = append_debate(path, entry)
    assert res["ok"] is False and res["reason"] == "duplicate_debate_id"
    assert len(load_ledger(path)) == 1


def test_append_preserves_existing_lines(tmp_path):
    """幂等拒绝后原行内容逐字节不变（append-only 纪律）。"""
    path = tmp_path / "debates.jsonl"
    e1 = debate_to_entry(_record())
    append_debate(path, e1)
    before = path.read_text(encoding="utf-8")
    e2 = debate_to_entry(_record(debate_id="DB-other", topic_id="TP-2"))
    append_debate(path, e2)
    e3 = debate_to_entry(_record(), writeback_status="written_back")
    res = append_debate(path, e3)  # 同 id 不同内容也拒绝
    assert res["reason"] == "duplicate_debate_id"
    assert path.read_text(encoding="utf-8").startswith(before)


def test_append_missing_required_fields_rejected(tmp_path):
    path = tmp_path / "debates.jsonl"
    res = append_debate(path, {"debate_id": "DB-x"})
    assert res["ok"] is False and res["reason"] == "missing_topic"


def test_append_creates_parent_dirs(tmp_path):
    path = tmp_path / "sub" / "dir" / "debates.jsonl"
    assert append_debate(path, debate_to_entry(_record()))["ok"] is True


# ---------------------------------------------------------------- 回写


def _issues():
    return [
        {"id": "ISS-001", "来源": "governance_scan", "severity": "黄",
         "状态": "open", "建议动作": "补退出码落盘"},
        {"id": "ISS-002", "来源": "governance_scan", "severity": "红",
         "状态": "open", "建议动作": "回滚补丁"},
    ]


def test_writeback_updates_only_target_entry():
    entry = debate_to_entry(_record())
    res = writeback_issue(_issues(), entry, status="written_back",
                          reversed_=True, note="辩论否决原建议")
    assert res["ok"] is True and res["entry_id"] == "ISS-001"
    rows = res["entries"]
    assert rows[0]["status"] == "written_back"
    wb = rows[0]["debate_writeback"]
    assert wb["debate_id"] == "DB-abc123def456"
    assert wb["reversed"] is True and wb["not_a_verdict"] is True
    # 只动目标条目（ISS-002 原样，中文字段「状态」未被触碰）
    assert rows[1]["状态"] == "open" and "debate_writeback" not in rows[1]
    assert "status" not in rows[1]


def test_writeback_entry_not_found():
    entry = debate_to_entry(_record(source_entry_id="ISS-404"))
    res = writeback_issue(_issues(), entry)
    assert res["ok"] is False and res["reason"] == "entry_not_found"


def test_writeback_bad_status_rejected():
    res = writeback_issue(_issues(), debate_to_entry(_record()), status="wat")
    assert res["ok"] is False and res["reason"] == "bad_status"


def test_writeback_roundtrip_with_file(tmp_path):
    """回写结果落回问题台账文件（原文件是真源，不造第二本账）。"""
    issues_path = tmp_path / "issues.json"
    issues_path.write_text(json.dumps(_issues(), ensure_ascii=False),
                           encoding="utf-8")
    entries = json.loads(issues_path.read_text(encoding="utf-8"))
    entry = debate_to_entry(_record())
    res = writeback_issue(entries, entry, status="written_back", reversed_=False)
    assert res["ok"] is True
    issues_path.write_text(json.dumps(res["entries"], ensure_ascii=False),
                           encoding="utf-8")
    reloaded = json.loads(issues_path.read_text(encoding="utf-8"))
    assert reloaded[0]["status"] == "written_back"
    assert reloaded[0]["debate_writeback"]["verdict"] == "round_limit"


# ---------------------------------------------------------------- 派单封装


def test_dispatch_dry_run_default():
    """默认 dry_run：只构造 payload，不触任何传输层。"""
    res = dispatch_verdict(_record())
    assert res["ok"] is True and res["dry_run"] is True
    assert res["task_ref"] is None
    assert res["payload"]["title"].startswith("[演练][not_a_verdict]")
    assert res["payload"]["assignee"] == "AI1"
    body = json.loads(res["payload"]["body"])
    assert body["not_a_verdict"] is True
    assert body["debate_id"] == "DB-abc123def456"


def test_dispatch_with_injected_transport():
    """create_task 注入（ZeroBound 原生主通道演练位）：payload 透传、引用回填。"""
    captured = {}

    def fake_create_task(payload):
        captured.update(payload)
        return {"task_id": "T-TEST-1", "status": "todo"}

    res = dispatch_verdict(_record(), create_task=fake_create_task,
                           dry_run=False)
    assert res["ok"] is True and res["dry_run"] is False
    assert res["task_ref"] == {"task_id": "T-TEST-1", "status": "todo"}
    assert captured["source"].startswith("agent_platform/debate_pipeline")


def test_dispatch_transport_failure_is_caught():
    def boom(payload):
        raise RuntimeError("network down")

    res = dispatch_verdict(_record(), create_task=boom, dry_run=False)
    assert res["ok"] is False
    assert res["reason"].startswith("create_task_failed")


def test_dispatch_no_transport_without_dry_run_rejected():
    """dry_run=False 且无传输层 → 拒绝（防误触真实派单）。"""
    res = dispatch_verdict(_record(), dry_run=False)
    assert res["ok"] is False and res["reason"] == "no_create_task_transport"


# ---------------------------------------------------------------- 统计


def _seed(tmp_path, rows):
    path = tmp_path / "debates.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return path


def test_stats_reversal_and_adoption(tmp_path):
    """翻案率=2/3（3 条已判定）；采纳率=3/4（4 条总）。"""
    mk = debate_to_entry
    rows = [
        mk(_record(debate_id="DB-1"), reversed_=True, writeback_status="written_back"),
        mk(_record(debate_id="DB-2"), reversed_=True, writeback_status="dispatched"),
        mk(_record(debate_id="DB-3"), reversed_=False, writeback_status="written_back"),
        mk(_record(debate_id="DB-4"), reversed_=None, writeback_status="pending"),
    ]
    path = _seed(tmp_path, rows)
    stats = ledger_stats(path)
    assert stats["total"] == 4
    assert stats["reversal_judged"] == 3
    assert stats["reversed_count"] == 2
    assert stats["reversal_rate"] == round(2 / 3, 4)
    assert stats["adopted_count"] == 3
    assert stats["adoption_rate"] == 0.75
    assert set(ADOPTED_STATUSES) == {"written_back", "dispatched"}


def test_stats_empty_ledger(tmp_path):
    stats = ledger_stats(tmp_path / "none.jsonl")
    assert stats["total"] == 0
    assert stats["reversal_rate"] is None and stats["adoption_rate"] is None


def test_stats_by_verdict(tmp_path):
    rows = [
        debate_to_entry(_record(debate_id="DB-a"), reversed_=False,
                        writeback_status="written_back"),
        debate_to_entry(_record(debate_id="DB-b", verdict="collapsed"),
                        reversed_=True, writeback_status="dispatched"),
    ]
    path = _seed(tmp_path, rows)
    stats = ledger_stats(path)
    assert stats["by_verdict"] == {"round_limit": 1, "collapsed": 1}
    assert stats["reversal_rate"] == 0.5
