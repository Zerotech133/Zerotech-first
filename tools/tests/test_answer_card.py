# -*- coding: utf-8 -*-
"""AnswerCard v1 契约测试（统一研发计划本周 #3 / 答案卡方案 P0）。"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent_platform" / "legion_command"))
import answer_card as ac  # noqa: E402

FULL_TEXTS = {
    "A0": "汇总：建议 A 方案",
    "AI1": "质询：前提成立，反例见 risks",
    "ZHAOYUN": "证据：引用账本 3 处",
    "HUANGZHONG": "验收：跑通 self-test 即生效",
    "GUANYU": "技术债：无新增债务",
}


def _full_card(cid="AC-TEST-1"):
    c = ac.new_card(cid, "部署端口该填哪个", "analysis",
                    model_source_map={"A0": "glm/glm-5.3"})
    for seat, text in FULL_TEXTS.items():
        ac.attach_opinion(c, seat, text=text)
    ac.set_synthesis(c, "部署端口", "8796", "与会议系统端口一致，少改一处 nginx",
                     "high", evidence=["portal/serve.py:12"], verification="curl 8796 返回 200")
    return c


def test_new_card_schema_complete():
    c = ac.new_card("AC-TEST-0", "问题")
    assert c["schema"] == "answer_card/v1" and c["status"] == "DRAFT"
    for k in ("opinions", "dissent", "alternatives", "risks", "model_source_map", "audit"):
        assert k in c


def test_opinion_error_records_failure_not_fake_text():
    c = ac.new_card("AC-TEST-0b", "问题")
    ac.attach_opinion(c, "AI1", error="LLMError:429")
    op = c["opinions"][0]
    assert op["model_call_failed"] is True and "text" not in op and c["degraded"] is True


def test_empty_opinion_rejected():
    c = ac.new_card("AC-TEST-0c", "问题")
    with pytest.raises(ac.AnswerCardError):
        ac.attach_opinion(c, "A0", text="  ")


def test_propose_blocked_until_5_of_5():
    c = ac.new_card("AC-TEST-0d", "问题")
    for seat, text in list(FULL_TEXTS.items())[:4]:  # 只登记 4 席
        ac.attach_opinion(c, seat, text=text)
    ac.set_synthesis(c, "字段", "值", "理由", "high")
    with pytest.raises(ac.AnswerCardError, match="五角色不齐"):
        ac.propose(c)


def test_propose_success_and_audit():
    c = _full_card()
    ac.propose(c)
    assert c["status"] == "PROPOSED" and c["audit"]["proposed_at"]


def test_dissent_recorded_not_forged_consensus():
    c = _full_card()
    ac.attach_dissent(c, "AI1", "主答案未考虑端口冲突")
    ac.propose(c)
    assert len(c["dissent"]) == 1 and c["dissent"][0]["seat"] == "AI1"


def test_low_confidence_requires_expert_ack():
    c = ac.new_card("AC-TEST-2", "问题")
    for seat, text in FULL_TEXTS.items():
        ac.attach_opinion(c, seat, text=text)
    ac.set_synthesis(c, "字段", "值", "理由", "low")
    assert c["needs_expert_review"] is True
    ac.propose(c)
    with pytest.raises(ac.AnswerCardError, match="expert_ack"):
        ac.human_action(c, {"type": "confirm"})
    ac.human_action(c, {"type": "confirm", "expert_ack": True}, actor="expert1")
    assert c["status"] == "CONFIRMED" and c["audit"]["confirmed_by"] == "expert1"


def test_human_action_three_types_only():
    c = _full_card()
    ac.propose(c)
    with pytest.raises(ac.AnswerCardError):
        ac.human_action(c, {"type": "auto_execute"})
    with pytest.raises(ac.AnswerCardError):
        ac.human_action(c, {"type": "switch", "alt_id": "nope"})
    assert c["status"] == "PROPOSED" and c["human_action"] is None  # 无效动作不落任何痕迹


def test_switch_and_edit_update_answer():
    c = _full_card()
    ac.set_synthesis(c, "部署端口", "8796", "理由", "high",
                     alternatives=[{"alt_id": "alt1", "value": "8797",
                                    "why": "备用端口", "when_to_choose": "8796 被占"}])
    ac.propose(c)
    ac.human_action(c, {"type": "switch", "alt_id": "alt1"})
    assert c["status"] == "CONFIRMED" and c["answer"]["value"] == "8797"

    c2 = _full_card("AC-TEST-3")
    ac.propose(c2)
    ac.human_action(c2, {"type": "edit", "value": "8798"})
    assert c2["answer"]["value"] == "8798"


def test_model_gate_rejects_drift():
    with pytest.raises(ac.ModelDriftError):
        ac.model_gate("glm/glm-5.3", "deepseek-v4-flash")
    ac.model_gate("glm/glm-5.3", "glm/glm-5.3")  # 一致则放行


def test_confirmed_is_terminal():
    c = _full_card()
    ac.propose(c)
    ac.human_action(c, {"type": "confirm"})
    with pytest.raises(ac.AnswerCardError):
        ac.human_action(c, {"type": "confirm"})


def test_save_load_roundtrip(tmp_path):
    c = _full_card("AC-TEST-4")
    ac.attach_dissent(c, "ZHAOYUN", "证据链少一条")
    ac.propose(c)
    p = ac.save(c, base=str(tmp_path))
    c2 = ac.load("AC-TEST-4", base=str(tmp_path))
    assert p.is_file() and c2["dissent"][0]["objection"] == "证据链少一条"
    assert c2["status"] == "PROPOSED"
