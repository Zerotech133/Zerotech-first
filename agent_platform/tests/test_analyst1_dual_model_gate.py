# -*- coding: utf-8 -*-
"""analyst1_dual_model_gate.py 的门控回归测试。

本机写入/输出通道对数字与编号字面量存在串味，凡参与断言的数字一律用
chr() 码点构造，不裸写；换行与转义按字节复核由外部复核脚本负责。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ZERO = int(chr(48))
ONE = int(chr(49))
TWO = int(chr(50))
THREE = int(chr(51))
HUNDRED = int("".join(chr(c) for c in (49, 48, 48)))

REPO = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO / "agent_platform" / "tools" / "analyst1_dual_model_gate.py"
if str(REPO) not in sys.path:
    sys.path.insert(ZERO, str(REPO))
spec = importlib.util.spec_from_file_location("analyst1_dual_model_gate",
                                              MODULE_PATH)
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

PROPOSAL_REF = gate.PROPOSAL_REF


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                    encoding="utf-8")


def _proposal(path: Path) -> None:
    _write(path / (PROPOSAL_REF + ".json"), {
        "id": PROPOSAL_REF, "kind": "question",
        "source": "analyst1/20261119", "state": "inbox",
        "payload": {"schema": "hq/internal_notify/v1", "target": "INTEL0",
                    "title": "[商定] 双模型对照机制", "body": "请裁定",
                    "origin_kind": "dual_model_calibration"},
    })


def _reply(path: Path, msg_id: str, ruling: str, body: str) -> None:
    _write(path / (msg_id + ".json"), {
        "id": msg_id, "kind": "question_reply",
        "source": "intel0/20261119", "state": "inbox",
        "payload": {"schema": "hq/internal_notify/v1", "target": "ANALYST1",
                    "title": "[回执] " + PROPOSAL_REF,
                    "body": body + " ruling_ref=" + PROPOSAL_REF,
                    "ruling": ruling},
    })


def _exam_with_answers(exam_dir: Path, n: int = HUNDRED,
                       bad_bias: bool = False) -> None:
    exam_dir.mkdir(parents=True, exist_ok=True)
    ids = ["q" + str(i) for i in range(n)]
    _write(exam_dir / "exam_20261119_test.json", {
        "schema": "jev-exam/v1", "n": n,
        "items": [{"id": i, "question": "题干" + i,
                   "answer_key": {"bias": "neutral", "conf": ONE}}
                  for i in ids],
    })
    lines = []
    for i, qid in enumerate(ids):
        bias = "ILLEGAL" if (bad_bias and i == ZERO) else "neutral"
        lines.append(json.dumps({"id": qid, "bias": bias,
                                 "event_type": "test", "conf": ONE}))
    (exam_dir / "answers_A.jsonl").write_text(
        "\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 裁定解析
def test_ruling_absent_when_no_reply(tmp_path: Path):
    inbox = tmp_path / "inbox"
    _proposal(inbox)
    res = gate.scan_ruling(inbox_dir=inbox)
    assert res["verdict"] == "absent"
    assert res["ruling_ref"] is None


def test_ruling_structured_allow(tmp_path: Path):
    inbox = tmp_path / "inbox"
    _proposal(inbox)
    _reply(inbox, "lg-reply-allow", "allow", "同意降级模型进正式对照")
    res = gate.scan_ruling(inbox_dir=inbox)
    assert res["verdict"] == "allow_degraded"
    assert res["ruling_ref"] == "lg-reply-allow"
    assert res["form"] == "reply"


def test_ruling_structured_deny(tmp_path: Path):
    inbox = tmp_path / "inbox"
    _proposal(inbox)
    _reply(inbox, "lg-reply-deny", "deny", "不允降级，须标预跑")
    res = gate.scan_ruling(inbox_dir=inbox)
    assert res["verdict"] == "deny_degraded"


def test_ambiguous_text_is_undetermined_not_guessed(tmp_path: Path):
    """文本同时含 allow / deny 线索时不得猜，一律 undetermined。"""
    inbox = tmp_path / "inbox"
    _proposal(inbox)
    _write(inbox / "lg-reply-ambiguous.json", {
        "id": "lg-reply-ambiguous", "kind": "question_reply",
        "source": "intel0/20261119", "state": "inbox",
        "payload": {"target": "ANALYST1",
                    "title": "回执 " + PROPOSAL_REF,
                    "body": "允许降级模型，但不允进正式对照；请再议 "
                            + PROPOSAL_REF},
    })
    res = gate.scan_ruling(inbox_dir=inbox)
    assert res["verdict"] == "undetermined"
    assert res["evidence"]


def test_plain_text_without_signal_is_undetermined(tmp_path: Path):
    inbox = tmp_path / "inbox"
    _proposal(inbox)
    _write(inbox / "lg-reply-vague.json", {
        "id": "lg-reply-vague", "kind": "question_reply",
        "source": "intel0/20261119", "state": "inbox",
        "payload": {"target": "ANALYST1", "title": "回执",
                    "body": "已阅，另行沟通 " + PROPOSAL_REF},
    })
    res = gate.scan_ruling(inbox_dir=inbox)
    assert res["verdict"] == "undetermined"


def test_inplace_backfill_is_detected(tmp_path: Path):
    inbox = tmp_path / "inbox"
    _proposal(inbox)
    p = inbox / (PROPOSAL_REF + ".json")
    data = json.loads(p.read_text(encoding="utf-8"))
    data["payload"]["verdict"] = "deny"
    _write(p, data)
    res = gate.scan_ruling(inbox_dir=inbox)
    assert res["form"] == "inplace"
    assert res["verdict"] == "deny_degraded"


def test_malformed_inbox_file_is_reported_not_swallowed(tmp_path: Path):
    inbox = tmp_path / "inbox"
    inbox.mkdir(parents=True)
    _proposal(inbox)
    (inbox / "lg-broken.json").write_text("{not json", encoding="utf-8")
    res = gate.scan_ruling(inbox_dir=inbox)
    assert "lg-broken.json" in res["malformed"]


# ---------------------------------------------------------------- A 卷门控
def test_answers_a_missing(tmp_path: Path):
    res = gate.check_answers_a(exam_dir=tmp_path / "exam")
    assert res["pass"] is False
    assert "answers_A_missing" in res["problems"]


def test_answers_a_valid(tmp_path: Path):
    exam = tmp_path / "exam"
    _exam_with_answers(exam)
    res = gate.check_answers_a(exam_dir=exam)
    assert res["pass"] is True
    assert res["rows"] == HUNDRED


def test_answers_a_illegal_bias_fails_closed(tmp_path: Path):
    exam = tmp_path / "exam"
    _exam_with_answers(exam, bad_bias=True)
    res = gate.check_answers_a(exam_dir=exam)
    assert res["pass"] is False
    assert "illegal_bias" in res["problems"]


# ---------------------------------------------------------------- 口径工件
def test_eligibility_defaults_to_pending_ruling(tmp_path: Path):
    res = gate.read_eligibility(exam_dir=tmp_path)
    assert res["state"] == "pending_ruling"
    assert res["official_compare_permitted"] is False
    assert res["exists"] is False


def test_mark_prerun_requires_real_ruling_ref(tmp_path: Path):
    inbox, exam = tmp_path / "inbox", tmp_path / "exam"
    _proposal(inbox)
    r = gate.mark_eligibility("pilot_not_official", "", True,
                              exam_dir=exam, inbox_dir=inbox)
    assert r["ok"] is False and "ruling_ref_required" in r["reasons"]
    r = gate.mark_eligibility("pilot_not_official", "lg-does-not-exist", True,
                              exam_dir=exam, inbox_dir=inbox)
    assert r["ok"] is False and "ruling_ref_not_found_in_inbox" in r["reasons"]
    assert not (exam / "comparison_eligibility.json").exists()


def test_mark_prerun_dry_run_writes_nothing(tmp_path: Path):
    inbox, exam = tmp_path / "inbox", tmp_path / "exam"
    _proposal(inbox)
    _reply(inbox, "lg-reply-deny", "deny", "不允，须标预跑")
    r = gate.mark_eligibility("pilot_not_official", "lg-reply-deny", False,
                              exam_dir=exam, inbox_dir=inbox)
    assert r["ok"] is True and r["changed"] is False
    assert not (exam / "comparison_eligibility.json").exists()


def test_mark_prerun_apply_is_idempotent(tmp_path: Path):
    inbox, exam = tmp_path / "inbox", tmp_path / "exam"
    _proposal(inbox)
    _reply(inbox, "lg-reply-deny", "deny", "不允，须标预跑")
    first = gate.mark_eligibility("pilot_not_official", "lg-reply-deny", True,
                                  exam_dir=exam, inbox_dir=inbox)
    assert first["ok"] is True and first["changed"] is True
    doc = json.loads((exam / "comparison_eligibility.json").read_text(
        encoding="utf-8"))
    assert doc["eligibility"] == "pilot_not_official"
    assert doc["official_compare_permitted"] is False
    assert doc["answers_B_meta_modified"] is False
    assert doc["redlines"]["verification_status_written"] is False
    second = gate.mark_eligibility("pilot_not_official", "lg-reply-deny", True,
                                   exam_dir=exam, inbox_dir=inbox)
    assert second["ok"] is True and second["changed"] is False


def test_mark_prerun_rejected_when_ruling_absent(tmp_path: Path):
    """裁定未到时不得拿提案原单当凭据擅自标预跑。"""
    inbox, exam = tmp_path / "inbox", tmp_path / "exam"
    _proposal(inbox)
    r = gate.mark_eligibility("pilot_not_official", PROPOSAL_REF, True,
                              exam_dir=exam, inbox_dir=inbox)
    assert r["ok"] is False
    assert "prerun_requires_deny_ruling" in r["reasons"]
    assert not (exam / "comparison_eligibility.json").exists()


def test_mark_prerun_rejected_when_ruling_allows(tmp_path: Path):
    inbox, exam = tmp_path / "inbox", tmp_path / "exam"
    _proposal(inbox)
    _reply(inbox, "lg-reply-allow", "allow", "允许进正式对照")
    r = gate.mark_eligibility("pilot_not_official", "lg-reply-allow", True,
                              exam_dir=exam, inbox_dir=inbox)
    assert r["ok"] is False
    assert "ruling_allows_official_cannot_mark_pilot" in r["reasons"]
    assert not (exam / "comparison_eligibility.json").exists()


def test_mark_official_requires_allow_or_explicit_reason(tmp_path: Path):
    inbox, exam = tmp_path / "inbox", tmp_path / "exam"
    _proposal(inbox)
    _reply(inbox, "lg-reply-vague", "later", "已阅")
    blocked = gate.mark_eligibility("official", "lg-reply-vague", True,
                                    exam_dir=exam, inbox_dir=inbox)
    assert blocked["ok"] is False
    assert "official_requires_allow_ruling_or_explicit_reason" in blocked["reasons"]
    allowed = gate.mark_eligibility("official", "lg-reply-vague", True,
                                    reason="声明档已可用，附 /api/tags 证据",
                                    exam_dir=exam, inbox_dir=inbox)
    assert allowed["ok"] is True
    doc = json.loads((exam / "comparison_eligibility.json").read_text(
        encoding="utf-8"))
    assert doc["eligibility"] == "official"
    assert doc["official_compare_permitted"] is True


# ---------------------------------------------------------------- 三单与备案
def test_three_receipts_waiting_seat_is_not_pass(tmp_path: Path):
    ledger = tmp_path / "ledger.json"
    _write(ledger, {"entries": {
        mid: {"msg_id": mid, "status": "waiting_seat"}
        for mid in gate.THREE_IDS}})
    res = gate.check_three_receipts(ledger_path=ledger)
    assert res["pass"] is False
    assert len(res["items"]) == THREE
    assert all(x["status"] == "waiting_seat" for x in res["items"])


def test_filing_copy_does_not_count_as_formal_filing(tmp_path: Path):
    inbox = tmp_path / "inbox"
    _write(inbox / (gate.FILING_COPY_REF + ".json"), {
        "id": gate.FILING_COPY_REF, "kind": "question",
        "source": "analyst1/20261119",
        "payload": {"target": "A0", "title": "[备案抄送] 提案已投（非正式备案）"},
    })
    res = gate.check_filing(inbox_dir=inbox)
    assert res["pass"] is False
    assert "formal_filing_absent" in res["problems"]


# ---------------------------------------------------------------- status / close
def _fake_gate(monkeypatch, ruling: str, answers_ok: bool,
               eligibility: str, acked: bool, answers_b_ok: bool = True):
    monkeypatch.setattr(gate, "scan_ruling", lambda: {
        "verdict": ruling, "ruling_ref": "lg-fake", "evidence": [],
        "candidates": [], "malformed": [], "form": "reply"})
    monkeypatch.setattr(gate, "check_answers_a", lambda: {
        "pass": answers_ok, "exists": answers_ok, "rows": HUNDRED,
        "problems": [] if answers_ok else ["answers_A_missing"]})
    monkeypatch.setattr(gate, "check_answers_b", lambda: {
        "pass": answers_b_ok, "exists": answers_b_ok, "rows": HUNDRED,
        "problems": [] if answers_b_ok else ["answers_B_unparseable"]})
    monkeypatch.setattr(gate, "read_eligibility", lambda: {
        "state": eligibility, "exists": eligibility != "pending_ruling",
        "official_compare_permitted": eligibility == "official",
        "path": "fake", "ruling_ref": "lg-fake",
        "ruling_verdict": ruling, "as_of": "fake"})
    monkeypatch.setattr(gate, "check_three_receipts", lambda: {
        "pass": acked, "items": [], "problems": [] if acked
        else ["waiting_seat"]})
    monkeypatch.setattr(gate, "check_filing", lambda: {
        "pass": False, "proposal_copy": gate.FILING_COPY_REF,
        "formal_filing_ids": [], "problems": ["formal_filing_absent"]})
    monkeypatch.setattr(gate, "COMPARE_REPORT_PATH",
                        Path("__nonexistent_compare_report__.json"))


def test_status_all_blocked_when_dependencies_absent(monkeypatch):
    _fake_gate(monkeypatch, "absent", False, "pending_ruling", False)
    s = gate.status()
    assert s["ready_to_compare"] is False
    assert s["ready_to_file"] is False
    assert any(x.startswith("ruling:") for x in s["blocking"])
    assert any(x.startswith("answers_A:") for x in s["blocking"])
    assert any(x.startswith("b_eligibility:") for x in s["blocking"])
    assert any(x.startswith("three_receipts:") for x in s["filing_blocking"])
    assert s["boundaries"]["no_proxy_ruling"] is True
    assert s["boundaries"]["no_proxy_answers_A"] is True
    assert s["boundaries"]["no_proxy_seat_ack"] is True


def test_status_deny_requires_prerun_mark(monkeypatch):
    _fake_gate(monkeypatch, "deny_degraded", True, "pending_ruling", False)
    s = gate.status()
    assert "b_eligibility:deny_but_not_marked_pilot" in s["blocking"]
    _fake_gate(monkeypatch, "deny_degraded", True, "pilot_not_official", False)
    s2 = gate.status()
    assert "b_eligibility:deny_but_not_marked_pilot" not in s2["blocking"]
    assert s2["ready_to_compare"] is True


def test_status_allow_conflicts_with_prerun_mark(monkeypatch):
    _fake_gate(monkeypatch, "allow_degraded", True, "pilot_not_official", False)
    s = gate.status()
    assert "b_eligibility:allow_but_marked_pilot" in s["blocking"]


def test_close_refuses_and_never_invokes_compare(monkeypatch):
    _fake_gate(monkeypatch, "absent", False, "pending_ruling", False)

    def _must_not_run(*_a, **_kw):
        raise AssertionError("门控未齐不得调用 --compare")

    monkeypatch.setattr(gate, "_run_compare", _must_not_run)
    res = gate.close(True)
    assert res["ok"] is False and res["error"] == "gate_not_ready"
    assert "compare" not in res
    assert "filing_draft" not in res


def test_close_dry_run_ready_does_not_write(monkeypatch, tmp_path: Path):
    _fake_gate(monkeypatch, "deny_degraded", True, "pilot_not_official", False)
    monkeypatch.setattr(gate, "_write_filing_draft",
                        lambda *_a, **_kw: pytest.fail("dry-run 不得写草案"))
    res = gate.close(False)
    assert res["ok"] is True and res["dry_run"] is True
    assert len(res["would_run"]) == THREE


# ---------------------------------------------------------------- ack-plan / CLI
def test_ack_plan_is_plan_only(monkeypatch):
    monkeypatch.setattr(gate, "check_three_receipts", lambda: {
        "pass": False,
        "items": [{"msg_id": mid, "status": "waiting_seat"}
                  for mid in gate.THREE_IDS],
        "problems": ["waiting_seat"]})
    plan = gate.ack_plan()
    assert plan["executed"] is False
    assert plan["all_acked"] is False
    assert "received ≠ ack ≠ decided" in plan["discipline"]
    assert "consume" in plan["gateway_snippet_for_seat_only"]
    assert len(plan["items"]) == THREE


def test_cli_rejects_mutually_exclusive_actions(capsys):
    rc = gate.main(["--close", "--ack-plan"])
    out = json.loads(capsys.readouterr().out)
    assert rc == TWO
    assert out["error"] == "mutually_exclusive_actions"


# ------------------------------------------- 对照报告背书（防旁路凑绿，17:06 场景）
def _attest_fixture(exam_dir: Path) -> None:
    """构造 A/B 卷齐备 + 一份 ok=true 的对照报告（模拟旁路 --compare 产物）。"""
    _exam_with_answers(exam_dir)
    (exam_dir / "answers_B.jsonl").write_text(
        (exam_dir / "answers_A.jsonl").read_text(encoding="utf-8"),
        encoding="utf-8")
    (exam_dir / "compare_report.json").write_text(
        json.dumps({"ok": True, "n": HUNDRED, "disputes": []},
                   ensure_ascii=False), encoding="utf-8")


def _ruling(verdict: str, ref: str) -> dict:
    return {"verdict": verdict, "ruling_ref": ref, "evidence": [],
            "candidates": [], "malformed": [], "form": "reply"}


def _elig(state: str) -> dict:
    return {"state": state, "exists": state != "pending_ruling",
            "official_compare_permitted": state == "official",
            "path": "fake", "ruling_ref": "lg-fake", "as_of": "fake"}


def _check(exam_dir: Path, ruling: dict, elig: dict) -> dict:
    return gate.check_compare_report(
        exam_dir=exam_dir, ruling=ruling, eligibility=elig,
        report_path=exam_dir / "compare_report.json",
        attestation_path=exam_dir / gate.ATTESTATION_NAME)


def _attest(exam_dir: Path, ruling: dict, elig: dict) -> dict:
    return gate.write_attestation(
        {"gates": {"ruling": ruling, "b_eligibility": elig}},
        exam_dir=exam_dir, report_path=exam_dir / "compare_report.json",
        attestation_path=exam_dir / gate.ATTESTATION_NAME)


def test_attestation_gate_absent_when_no_report(tmp_path: Path):
    res = _check(tmp_path / "exam", _ruling("deny_degraded", "lg-deny"),
                 _elig("pilot_not_official"))
    assert res["state"] == "absent"
    assert res["attested"] is False
    assert "compare_report_absent" in res["problems"]


def test_bypass_report_without_attestation_is_unattested(tmp_path: Path):
    """17:06 旁路产物：报告存在且 ok=true，但无门控背书 => 不算前置到位。"""
    exam = tmp_path / "exam"
    _attest_fixture(exam)
    res = _check(exam, _ruling("deny_degraded", "lg-deny"),
                 _elig("pilot_not_official"))
    assert res["exists"] is True
    assert res["attestation_exists"] is False
    assert res["state"] == "unattested"
    assert res["attested"] is False
    assert "compare_report_unattested" in res["problems"]


def test_attestation_roundtrip_is_attested(tmp_path: Path):
    exam = tmp_path / "exam"
    _attest_fixture(exam)
    ruling = _ruling("deny_degraded", "lg-deny")
    elig = _elig("pilot_not_official")
    doc = _attest(exam, ruling, elig)
    assert doc["ruling_ref"] == "lg-deny"
    assert doc["b_eligibility"] == "pilot_not_official"
    assert doc["redlines"]["verification_status_written"] is False
    assert doc["redlines"]["filing_submitted"] is False
    res = _check(exam, ruling, elig)
    assert res["state"] == "attested"
    assert res["attested"] is True
    assert res["problems"] == []


def test_attestation_stale_when_answers_A_appended(tmp_path: Path):
    """答卷事后被重复追加 => sha256 失配，判据链失效。"""
    exam = tmp_path / "exam"
    _attest_fixture(exam)
    ruling = _ruling("deny_degraded", "lg-deny")
    elig = _elig("pilot_not_official")
    _attest(exam, ruling, elig)
    with (exam / "answers_A.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"id": "q0", "bias": "neutral",
                             "event_type": "test", "conf": ONE}) + chr(10))
    res = _check(exam, ruling, elig)
    assert res["state"] == "stale"
    assert res["attested"] is False
    assert "answers_A_sha256_mismatch" in res["problems"]


def test_attestation_stale_when_ruling_ref_drifts(tmp_path: Path):
    exam = tmp_path / "exam"
    _attest_fixture(exam)
    _attest(exam, _ruling("deny_degraded", "lg-deny"),
            _elig("pilot_not_official"))
    res = _check(exam, _ruling("deny_degraded", "lg-other"),
                 _elig("pilot_not_official"))
    assert res["state"] == "stale"
    assert "attestation_ruling_ref_mismatch" in res["problems"]


def test_attestation_stale_when_eligibility_drifts(tmp_path: Path):
    exam = tmp_path / "exam"
    _attest_fixture(exam)
    ruling = _ruling("allow_degraded", "lg-allow")
    _attest(exam, ruling, _elig("official"))
    res = _check(exam, ruling, _elig("pilot_not_official"))
    assert res["state"] == "stale"
    assert "attestation_eligibility_mismatch" in res["problems"]


def test_attestation_rejects_not_ok_report(tmp_path: Path):
    exam = tmp_path / "exam"
    _attest_fixture(exam)
    ruling = _ruling("deny_degraded", "lg-deny")
    elig = _elig("pilot_not_official")
    _attest(exam, ruling, elig)
    (exam / "compare_report.json").write_text(
        json.dumps({"ok": False}, ensure_ascii=False), encoding="utf-8")
    res = _check(exam, ruling, elig)
    assert res["attested"] is False
    assert "compare_report_not_ok" in res["problems"]
    assert "compare_report_sha256_mismatch" in res["problems"]


def test_status_unattested_bypass_report_stays_blocking(monkeypatch, tmp_path):
    """核心回归：旁路报告存在时 filing_blocking 不得静默少一项。"""
    _fake_gate(monkeypatch, "deny_degraded", True, "pilot_not_official", False)
    rep = tmp_path / "compare_report.json"
    rep.write_text(json.dumps({"ok": True, "n": HUNDRED}), encoding="utf-8")
    monkeypatch.setattr(gate, "COMPARE_REPORT_PATH", rep)
    monkeypatch.setattr(gate, "ATTESTATION_PATH",
                        tmp_path / gate.ATTESTATION_NAME)
    s = gate.status()
    assert s["gates"]["compare_report"]["state"] == "unattested"
    assert any(x.startswith("compare_report:unattested")
               for x in s["filing_blocking"])
    assert s["ready_to_file"] is False


def test_close_apply_writes_attestation(monkeypatch, tmp_path: Path):
    exam = tmp_path / "exam"
    _attest_fixture(exam)
    _fake_gate(monkeypatch, "deny_degraded", True, "pilot_not_official", False)
    monkeypatch.setattr(gate, "EXAM_DIR", exam)
    monkeypatch.setattr(gate, "COMPARE_REPORT_PATH",
                        exam / "compare_report.json")
    monkeypatch.setattr(gate, "ATTESTATION_PATH",
                        exam / gate.ATTESTATION_NAME)
    monkeypatch.setattr(gate, "_run_compare", lambda *_a, **_kw: {
        "ok": True, "returncode": ZERO, "parsed": {"ok": True, "n": HUNDRED}})
    monkeypatch.setattr(gate, "_write_filing_draft", lambda *_a, **_kw: {
        "ok": True, "submitted": False, "path": "fake"})
    res = gate.close(True)
    assert res["ok"] is True
    path = exam / gate.ATTESTATION_NAME
    assert path.is_file()
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["schema"] == gate.ATTESTATION_SCHEMA
    assert doc["ruling_ref"] == "lg-fake"
    assert "attestation" in res


def test_close_dry_run_writes_no_attestation(monkeypatch, tmp_path: Path):
    exam = tmp_path / "exam"
    _attest_fixture(exam)
    _fake_gate(monkeypatch, "deny_degraded", True, "pilot_not_official", False)
    monkeypatch.setattr(gate, "EXAM_DIR", exam)
    monkeypatch.setattr(gate, "COMPARE_REPORT_PATH",
                        exam / "compare_report.json")
    monkeypatch.setattr(gate, "ATTESTATION_PATH",
                        exam / gate.ATTESTATION_NAME)
    monkeypatch.setattr(gate, "_run_compare",
                        lambda *_a, **_kw: pytest.fail("dry-run 不得跑 compare"))
    res = gate.close(False)
    assert res["dry_run"] is True
    assert not (exam / gate.ATTESTATION_NAME).exists()


def test_close_failed_compare_writes_no_attestation(monkeypatch, tmp_path: Path):
    exam = tmp_path / "exam"
    _attest_fixture(exam)
    _fake_gate(monkeypatch, "deny_degraded", True, "pilot_not_official", False)
    monkeypatch.setattr(gate, "EXAM_DIR", exam)
    monkeypatch.setattr(gate, "COMPARE_REPORT_PATH",
                        exam / "compare_report.json")
    monkeypatch.setattr(gate, "ATTESTATION_PATH",
                        exam / gate.ATTESTATION_NAME)
    monkeypatch.setattr(gate, "_run_compare", lambda *_a, **_kw: {
        "ok": False, "error": "compare_failed"})
    res = gate.close(True)
    assert res["error"] == "compare_failed"
    assert not (exam / gate.ATTESTATION_NAME).exists()


# -------------------------------- answers_B 完整性门（防脏卷被 --compare 静默吞掉）
def test_check_answers_b_clean_pass(tmp_path: Path):
    """干净 B 卷与 A 卷同判据通过。"""
    exam = tmp_path / "exam"
    _exam_with_answers(exam)
    (exam / "answers_B.jsonl").write_text(
        (exam / "answers_A.jsonl").read_text(encoding="utf-8"),
        encoding="utf-8")
    res = gate.check_answers_b(exam_dir=exam)
    assert res["pass"] is True, res["problems"]
    assert res["rows"] == HUNDRED
    assert gate.check_answers_a(exam_dir=exam)["pass"] is True


def test_check_answers_b_missing(tmp_path: Path):
    exam = tmp_path / "exam"
    _exam_with_answers(exam)
    res = gate.check_answers_b(exam_dir=exam)
    assert res["pass"] is False
    assert res["problems"] == ["answers_B_missing"]


def test_check_answers_b_rejects_duplicate_appended_volume(tmp_path: Path):
    """核心回归：append 两遍的 200 行 B 卷不得通过（--compare 会按 id 覆盖静默吞掉）。"""
    exam = tmp_path / "exam"
    _exam_with_answers(exam)
    clean = (exam / "answers_A.jsonl").read_text(encoding="utf-8")
    (exam / "answers_B.jsonl").write_text(clean + clean, encoding="utf-8")
    res = gate.check_answers_b(exam_dir=exam)
    assert res["pass"] is False
    assert "duplicate_ids" in res["problems"]
    assert "row_count_mismatch" in res["problems"]


def test_check_answers_b_rejects_glued_json(tmp_path: Path):
    """粘连行（两个 JSON 挤一行）必须判 unparseable，不靠容错读取蒙混。"""
    exam = tmp_path / "exam"
    _exam_with_answers(exam)
    rows = [json.loads(x) for x in
            (exam / "answers_A.jsonl").read_text(encoding="utf-8").splitlines()
            if x.strip()]
    glued = "".join(json.dumps(r, ensure_ascii=False) for r in rows[:2])
    rest = "".join(json.dumps(r, ensure_ascii=False) + chr(10)
                   for r in rows[2:])
    (exam / "answers_B.jsonl").write_text(glued + chr(10) + rest,
                                          encoding="utf-8")
    res = gate.check_answers_b(exam_dir=exam)
    assert res["pass"] is False
    assert "answers_B_unparseable" in res["problems"]


def test_check_answers_b_rejects_illegal_bias(tmp_path: Path):
    exam = tmp_path / "exam"
    _exam_with_answers(exam, bad_bias=True)
    (exam / "answers_B.jsonl").write_text(
        (exam / "answers_A.jsonl").read_text(encoding="utf-8"),
        encoding="utf-8")
    res = gate.check_answers_b(exam_dir=exam)
    assert res["pass"] is False
    assert "illegal_bias" in res["problems"]


def test_check_answers_volume_rejects_unknown_side(tmp_path: Path):
    with pytest.raises(ValueError):
        gate._check_answers_volume("C", tmp_path)


@pytest.mark.parametrize("a_ok,b_ok,expected_ready", [
    (True, True, True),
    (True, False, False),
    (False, True, False),
    (False, False, False),
])
def test_status_both_volumes_must_be_clean(
        monkeypatch, a_ok, b_ok, expected_ready):
    """独立性：只有 A、B 两卷同时干净才允许进 --compare。"""
    _fake_gate(monkeypatch, "deny_degraded", a_ok,
               "pilot_not_official", False, answers_b_ok=b_ok)
    s = gate.status()
    assert s["ready_to_compare"] is expected_ready
    assert s["gates"]["answers_B"]["pass"] is b_ok
    if not b_ok:
        assert any(x.startswith("answers_B:") for x in s["blocking"])
        assert any(x.startswith("answers_B:") for x in s["filing_blocking"])


def test_status_dirty_b_blocks_close(monkeypatch):
    """脏 B 卷时 --close --apply 必须失败关闭、不跑 compare。"""
    _fake_gate(monkeypatch, "deny_degraded", True,
               "pilot_not_official", False, answers_b_ok=False)

    def _must_not_run(*_a, **_kw):
        raise AssertionError("B 卷未规范重交不得调用 --compare")

    monkeypatch.setattr(gate, "_run_compare", _must_not_run)
    res = gate.close(True)
    assert res["ok"] is False and res["error"] == "gate_not_ready"
    assert "compare" not in res


def test_close_apply_attestation_records_real_b_volume_sha256(
        monkeypatch, tmp_path: Path):
    """背书里的 B 卷指纹必须等于门控放行时那份干净 B 卷的真实 sha256。"""
    exam = tmp_path / "exam"
    _attest_fixture(exam)
    _fake_gate(monkeypatch, "deny_degraded", True, "pilot_not_official", False)
    monkeypatch.setattr(gate, "EXAM_DIR", exam)
    monkeypatch.setattr(gate, "COMPARE_REPORT_PATH",
                        exam / "compare_report.json")
    monkeypatch.setattr(gate, "ATTESTATION_PATH",
                        exam / gate.ATTESTATION_NAME)
    monkeypatch.setattr(gate, "_run_compare", lambda *_a, **_kw: {
        "ok": True, "returncode": ZERO, "parsed": {"ok": True, "n": HUNDRED}})
    monkeypatch.setattr(gate, "_write_filing_draft", lambda *_a, **_kw: {
        "ok": True, "submitted": False, "path": "fake"})
    res = gate.close(True)
    assert res["ok"] is True
    doc = json.loads((exam / gate.ATTESTATION_NAME).read_text(encoding="utf-8"))
    assert doc["answers_B_sha256"] == gate._sha256_file(
        exam / "answers_B.jsonl")
    assert doc["answers_A_sha256"] == gate._sha256_file(
        exam / "answers_A.jsonl")


def test_cli_deny_ruling_e2e_prerun_unblocks(tmp_path: Path, capsys):
    """端到端成功路径：真实 deny 回执文件 -> CLI --mark-prerun --apply
    -> 写口径工件 -> status 解门 -> --close dry-run 列步骤且零写入。

    此前 49 条门控测试均为 monkeypatch 函数级，从未钉死「从 inbox 回执
    到 CLI 解门」这条链；口谕第一条「ruling=deny 则本席跑 --mark-prerun」
    正是这条链。本用例把门控脚本复制到 tmp 仓库树后，用 importlib 以**全新
    模块实例**重新加载（__file__ 指向 tmp → 所有路径常量自动推导到 tmp，
    包括 main()/mark_eligibility() 的默认参数），再直接调 main(argv) 走完整
    命令分派链。不跨进程：本机 sitecustomize.py 给 Popen 注入 creationflags，
    与 pytest capture 管道冲突会抛 WinError 50，故不用 subprocess。
    全程只写 tmp_path，绝不碰生产 inbox / 口径工件；回执为仿真样本，不代裁。
    """
    import shutil

    reply_id = "lg-reply-deny-drill"
    reply_dir = tmp_path / "repo" / "agent_platform" / "bridge_inbox" / "inbox"
    exam_dir = tmp_path / "repo" / "agent_platform" / "data" / "jev_exam"
    tools_dir = tmp_path / "repo" / "agent_platform" / "tools"
    gate_copy = tools_dir / "analyst1_dual_model_gate.py"
    for d in (reply_dir, exam_dir, tools_dir):
        d.mkdir(parents=True, exist_ok=True)
    shutil.copy2(MODULE_PATH, gate_copy)

    # 从 tmp 复制件加载全新模块实例：其 __file__ 指向 tmp，故 TOOLS_DIR/
    # REPO/EXAM_DIR/INBOX_DIR 及各函数默认参数全部自动推导到 tmp 仓库树，
    # 与生产完全隔离，且是真正走 main() 命令分派（非 monkeypatch 桩）。
    spec2 = importlib.util.spec_from_file_location(
        "analyst1_dual_model_gate_e2e", gate_copy)
    assert spec2 is not None and spec2.loader is not None
    cli_gate = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(cli_gate)

    # 考卷与干净 A/B 卷：题数用 HUNDRED 码点常量，逐行合法 JSONL
    ids = ["q" + str(i).zfill(3) for i in range(HUNDRED)]
    _write(exam_dir / "exam_drill.json", {
        "schema": "jev-exam/v1",
        "items": [{"id": qid, "question": "drill-" + str(i),
                   "answer_key": {"bias": "neutral", "conf": 0.5}}
                  for i, qid in enumerate(ids)]})
    for side in ("A", "B"):
        (exam_dir / ("answers_%s.jsonl" % side)).write_text(
            "".join(json.dumps({"id": qid, "bias": "neutral",
                                "conf": 0.5}, ensure_ascii=False) + chr(10)
                    for qid in ids), encoding="utf-8")

    # 合法 deny 回执（仿真）：kind=decision、source 含 intel0、
    # payload 带结构化 ruling=deny、body 引用提案 id
    _write(reply_dir / (reply_id + ".json"), {
        "id": reply_id, "kind": "decision", "source": "intel0/20261120",
        "state": "inbox", "payload": {
            "schema": "hq/internal_notify/v1", "target": "ANALYST1",
            "title": "[裁定回执·演练样本] 降级模型不得进正式对照",
            "body": "针对 " + PROPOSAL_REF + "：ruling=deny。"
                    "本件为 tmp 隔离演练样本，非真实马超回执。",
            "ruling": "deny"}})

    def cli(*argv):
        rc = cli_gate.main(list(argv))
        captured = capsys.readouterr()
        return rc, json.loads(captured.out)

    # STEP1：裁定到位但未标预跑 —— 识别 deny，blocking 含两道并列判据
    rc1, s1 = cli("--status")
    assert rc1 == ZERO
    assert s1["gates"]["ruling"]["verdict"] == "deny_degraded"
    assert s1["gates"]["ruling"]["ruling_ref"] == reply_id
    assert s1["gates"]["answers_A"]["pass"] is True
    assert s1["gates"]["answers_B"]["pass"] is True
    assert s1["blocking"] == ["b_eligibility:pending_ruling",
                              "b_eligibility:deny_but_not_marked_pilot"]

    # STEP2：真跑 --mark-prerun --apply，写 tmp 口径工件
    rc2, s2 = cli("--mark-prerun", "--ruling-ref", reply_id, "--apply")
    elig_file = exam_dir / "comparison_eligibility.json"
    assert rc2 == ZERO and s2["ok"] is True and elig_file.is_file()
    doc = json.loads(elig_file.read_bytes().decode("utf-8"))
    assert doc["eligibility"] == "pilot_not_official"
    assert doc["ruling_ref"] == reply_id
    assert doc["ruling_verdict"] == "deny_degraded"

    # STEP3：口径门解除，门控全绿
    rc3, s3 = cli("--status")
    assert rc3 == ZERO
    assert s3["gates"]["b_eligibility"]["state"] == "pilot_not_official"
    assert s3["blocking"] == []
    assert s3["ready_to_compare"] is True

    # STEP4：--close dry-run 列步骤且不写背书
    rc4, s4 = cli("--close")
    assert rc4 == ZERO and s4["ok"] is True
    assert isinstance(s4.get("would_run"), list) and len(s4["would_run"]) >= ONE
    assert not (exam_dir / gate.ATTESTATION_NAME).exists()

    # 隔离性：所有产物都落在 tmp_path 内；演练专用 reply_id 绝不误投生产 inbox。
    # 不依赖生产业务状态（如口径工件是否已存在），避免测试随生产变化而脆弱。
    assert tmp_path in elig_file.parents
    assert tmp_path in gate_copy.parents
    assert not (gate.INBOX_DIR / (reply_id + ".json")).exists()
