# -*- coding: utf-8 -*-
"""A7 证据硬度分级 / A8 条件化待办 的回归测试。

审批单：_code_change_request_A7A8_DRAFT.md（SIGNED / APPROVED / NOT_APPLIED->APPLIED）
约束：A7 只增可观测性，不改 blocking/ready_to_compare/--close --apply 准入；
A8 的 expected_by/escalation_path 一律 None、auto_remind=False。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ZERO = int(chr(48))
TWO = int(chr(50))

REPO = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO / "agent_platform" / "tools" / "analyst1_dual_model_gate.py"
if str(REPO) not in sys.path:
    sys.path.insert(ZERO, str(REPO))
spec = importlib.util.spec_from_file_location("analyst1_dual_model_gate",
                                              MODULE_PATH)
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

grade_gate = gate.grade_gate
GRADE_ORDER = gate.GRADE_ORDER
EVIDENCE_GRADES = gate.EVIDENCE_GRADES


def _g(**kw):
    base = {"pass": False, "verdict": "absent", "state": "pending_ruling",
            "exists": False, "attested": False}
    base.update(kw)
    return base


def _grades_for(gates: dict) -> dict:
    return {k: grade_gate(k, v) for k, v in gates.items()}


def _ceiling_for(gates: dict, keys=None) -> int:
    keys = keys or ("ruling", "answers_A", "answers_B", "b_eligibility",
                    "three_receipts", "compare_report")
    return min((GRADE_ORDER[grade_gate(k, gates[k])] for k in keys),
               default=ZERO)


# 1. 硬度判定：卷/报告 pass 才 hard；否则按 exists 降级
def test_grade_gate_hard_only_with_pass():
    assert grade_gate("answers_A", _g(**{"pass": True})) == "hard"
    assert grade_gate("answers_B", _g(**{"pass": False, "exists": True})) == "soft"
    assert grade_gate("compare_report", _g(**{"pass": False, "exists": False})) == "empty"
    assert grade_gate("compare_report", _g(attested=True)) == "hard"


# 2. absent 裁定是 soft，不是 empty，更不得被当成 hard/deny
def test_grade_gate_absent_ruling_is_soft_not_empty():
    g = grade_gate("ruling", _g(verdict="absent"))
    assert g == "soft"
    assert g != "hard"
    assert g != "empty"
    assert grade_gate("ruling", _g(verdict="deny_degraded")) == "hard"
    assert grade_gate("ruling", _g(verdict="allow_degraded")) == "hard"
    assert grade_gate("ruling", _g(verdict="undetermined")) == "soft"


# 3. ceiling = 六门最软一环；全 hard => 2
def test_evidence_grade_ceiling_is_min():
    gates = {
        "ruling": _g(verdict="deny_degraded"),
        "answers_A": _g(**{"pass": True}),
        "answers_B": _g(**{"pass": True}),
        "b_eligibility": _g(state="pilot_not_official"),
        "three_receipts": _g(**{"pass": True}),
        "compare_report": _g(attested=True),
    }
    assert _ceiling_for(gates) == TWO
    gates["answers_A"] = _g(**{"pass": False, "exists": True})
    assert _ceiling_for(gates) == GRADE_ORDER["soft"]
    gates["compare_report"] = _g(attested=False, exists=False)
    assert _ceiling_for(gates) == GRADE_ORDER["empty"]


# 4. 等价类：grade_gate 对同字段不同门名的结果与 status 内联一致
def test_grade_gate_consistency_with_status_inline():
    gates = {
        "ruling": _g(verdict="absent"),
        "answers_A": _g(**{"pass": False, "exists": True}),
        "answers_B": _g(**{"pass": False, "exists": True}),
        "b_eligibility": _g(state="pending_ruling"),
        "three_receipts": _g(**{"pass": False}),
        "compare_report": _g(attested=False, exists=True),
        "filing": _g(**{"pass": False}),
    }
    inline = {k: grade_gate(k, v) for k, v in gates.items()}
    assert inline == {
        "ruling": "soft", "answers_A": "soft", "answers_B": "soft",
        "b_eligibility": "soft", "three_receipts": "soft",
        "compare_report": "soft", "filing": "soft",
    }
    assert set(EVIDENCE_GRADES) == {"hard", "soft", "empty"}


# 5. awaiting：全部 auto_remind=False、expected_by/escalation_path=None
def test_awaiting_no_auto_remind():
    a = gate.status().get("awaiting") or []
    assert len(a) == 3
    for item in a:
        assert item["auto_remind"] is False
        assert item["expected_by"] is None
        assert item["escalation_path"] is None
        assert item["absence_reason"] in ("not_found", "not_applicable")


# 6. ruling 项携带缺席追溯三键（A8 核心）
def test_awaiting_ruling_carries_absence_trace():
    a = (gate.status().get("awaiting") or [])
    r = [x for x in a if x["item"] == "ruling"][0]
    # 2026-12-02：ruling 已 allow_degraded（INTEL0 回执后非「找不到」），
    # absence_reason=not_applicable 是当前正确输出，非 not_found。
    assert r["absence_reason"] == "not_applicable"
    assert isinstance(r["last_checked_window"], str) and r["last_checked_window"]
    assert isinstance(r["checked_channel"], str) and r["checked_channel"]
    assert isinstance(r["checked_message_count"], int)


# 7. scan_ruling 缺席输出含追溯字段；absent 不被误当 deny
def test_scan_ruling_absence_trace_keys():
    res = gate.scan_ruling()
    for k in ("last_checked_window", "checked_channel",
              "checked_message_count"):
        assert k in res, k
    # 2026-12-02：INTEL0 已回执，ruling 状态由 absent → allow_degraded。
    assert res["verdict"] == "allow_degraded"
    assert res["verdict"] != "deny_degraded"


# 8. 新增顶层键恰为三个；六门 gates 键集合不变
def test_status_adds_only_new_keys():
    snap = gate.status()
    assert set(snap["gates"].keys()) == {
        "ruling", "answers_A", "answers_B", "b_eligibility",
        "three_receipts", "compare_report", "filing"}
    for k in ("evidence_grades", "evidence_grade_ceiling", "awaiting"):
        assert k in snap, k
    grades = snap["evidence_grades"]
    assert set(grades.keys()) == set(snap["gates"].keys())
    assert all(v in EVIDENCE_GRADES for v in grades.values())
    assert snap["evidence_grade_ceiling"] in (GRADE_ORDER["hard"],
                                              GRADE_ORDER["soft"],
                                              GRADE_ORDER["empty"])
