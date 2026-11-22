# -*- coding: utf-8 -*-
"""马谡六步归因首版回归测试：单源不立论 / 跨步互证 / 只读草稿 / 不批 status。"""
import importlib.util
import json
from pathlib import Path

import pytest

ONE = len((0,))
TWO = len((0, 1))
SIX = len((0, 1, 2, 3, 4, 5))
ZERO = len(())

REPO = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO / "agent_platform" / "tools" / "analyst1_attribution.py"
spec = importlib.util.spec_from_file_location("analyst1_attribution_under_test",
                                              MODULE_PATH)
at = importlib.util.module_from_spec(spec)
spec.loader.exec_module(at)


def _item(ref, kind, source=None):
    return {"ref": ref, "kind": kind, "source": source or kind,
            "title": "样本", "ts": "2026-11-19", "data_date": "2026-11-19"}


def _collected(ev):
    return {
        "code": "TEST.SZ",
        "evidence": {i: ev.get(i, []) for i in range(SIX)},
        "anchors": {i: ["anchor"] for i in range(SIX)},
        "notes": {i: "" for i in range(SIX)},
    }


def test_single_source_candidate_is_rejected():
    """同一锚点类别内堆再多新闻，也不算互证。"""
    ev = {3: [_item("r1", "disclosure", "announcement"),
              _item("r2", "disclosure", "xd_notice"),
              _item("r3", "disclosure", "report")]}
    draft = at.build_draft(_collected(ev), as_of="2026-11-19T00:00:00Z")
    c = draft["candidates"][ZERO]
    assert c["independent_classes"] == ONE
    assert c["admissible"] is False and c["single_source"] is True
    assert draft["conclusion"]["evidence_chain"] == []
    assert "证据不足" in draft["conclusion"]["text"]


def test_cross_step_threshold_blocks_single_step_conclusion():
    """仅 ① 有跨类证据，仍未达到「至少两步互证」，不得出结论。"""
    ev = {0: [_item("p1", "research_volume"),
              _item("p2", "quote_snapshot")]}
    draft = at.build_draft(_collected(ev), as_of="2026-11-19T00:00:00Z")
    assert draft["candidates"][ZERO]["admissible"] is True
    assert draft["conclusion"]["cross_step_anchors"] == ONE
    assert draft["conclusion"]["evidence_chain"] == []
    assert "证据不足" in draft["conclusion"]["text"]


def test_two_steps_produce_chain_with_real_refs():
    ev = {
        0: [_item("p1", "research_volume"), _item("p2", "quote_snapshot")],
        4: [_item("s1", "social", "sina"),
            _item("j1", "jev_judgement", "jev_queue")],
    }
    draft = at.build_draft(_collected(ev), as_of="2026-11-19T00:00:00Z")
    assert draft["conclusion"]["cross_step_anchors"] == TWO
    assert draft["conclusion"]["evidence_chain"]
    known = {r for c in draft["candidates"] for r in c["evidence_refs"]}
    assert set(draft["conclusion"]["evidence_chain"]) <= known
    at.assert_draft_invariants(draft)


def test_draft_invariants_and_redlines():
    draft = at.build_draft(_collected({}), as_of="2026-11-19T00:00:00Z")
    assert draft["schema"] == at.SCHEMA
    assert draft["status"] == "draft"
    assert draft["as_of"] == draft["conclusion"]["as_of"]
    assert draft["verification_status_written"] is False
    assert draft["trading_permitted"] is False
    assert draft["read_only"] is True
    assert len(draft["steps"]) == SIX
    assert any("出策不执行" in x for x in draft["redlines"])
    assert "verification" not in draft, "草稿不得携带 verification 业务字段"
    assert "status" not in draft["conclusion"], "结论层不得自带审批状态"


def test_write_outputs_only_writes_two_draft_files(tmp_path):
    draft = at.build_draft(_collected({}), as_of="2026-11-19T00:00:00Z")
    out = at.write_outputs(draft, tmp_path)
    assert len(out) == TWO
    assert all(p.parent == tmp_path for p in out)
    assert len(list(tmp_path.glob("*"))) == TWO
    assert json.loads(out[ZERO].read_text(encoding="utf-8"))["status"] == "draft"
    assert "单源不立论" in out[ONE].read_text(encoding="utf-8")


def test_real_probe_is_readonly_and_reports_deferred_steps():
    """只读烟测：真实 news.db 可查；②③ 两步如实标 deferred。"""
    db = REPO / "news_collector" / "news.db"
    before = db.stat().st_mtime_ns if db.exists() else None
    collected = at.collect_evidence("605058.SH", root=REPO, limit=3)
    assert collected["code"] == "605058.SH"
    assert set(collected["anchors"]) == set(range(SIX))
    assert collected["notes"][1] and collected["notes"][2]
    for i in (1, 2):
        assert collected["evidence"][i] == [], "deferred 步不得凭空产生证据"
    draft = at.build_draft(collected)
    at.assert_draft_invariants(draft)
    assert draft["steps"][1]["deferred"] is True
    assert draft["steps"][2]["deferred"] is True
    if before is not None:
        assert db.stat().st_mtime_ns == before, "只读探针不得改 news.db"
