# -*- coding: utf-8 -*-
"""AnswerCard v1 —— 五角色四模型答案卡契约（deliverables/2026-12-07_五角色四模型答案卡最优方案_v1.md §三）。

北极星：小白提问 -> 五角色会诊 -> 田丰综合成卡（唯一建议值+备选+风险）->
人类只做 confirm / switch / edit 三种动作 -> 落台账（卡只产不派，CONFIRMED 后由田丰编排 devtask/delegation）。

契约纪律（沿用 Case 硬门，不放宽）：
1. 五角色意见 5/5 齐全才允许 DRAFT -> PROPOSED；缺席/失败显式记录，不伪造意见；
2. 模型失败记 model_call_failed，卡标 degraded；
3. confidence=low 的卡必须 expert_ack 后才可 confirm（不入小白默认流）；
4. 分歧写 dissent，不写全票通过；
5. human_action 只收 confirm / switch / edit 三种，其余拒绝；
6. 卡是记录不是执行：本模块不派单、不改生产。

产卡前模型口径门禁：model_gate(declared, effective) 不一致即拒产（漂移告警）。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CARD_DIR = ROOT / "portal" / "data" / "answer_cards"

SEATS = ("A0", "AI1", "ZHAOYUN", "HUANGZHONG", "GUANYU")
STATES = ("DRAFT", "PROPOSED", "CONFIRMED", "REJECTED", "STALE")
KINDS = ("research", "mining", "analysis", "commercial")
CONFIDENCE = ("high", "mid", "low")
ACTION_TYPES = ("confirm", "switch", "edit")


class AnswerCardError(Exception):
    """契约违规（门禁拒绝）。"""


class ModelDriftError(AnswerCardError):
    """effective != declared：拒产卡。"""


def _now() -> str:
    import datetime
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def model_gate(declared: str, effective: str) -> None:
    """产卡前口径校验：声明模型必须等于生效模型，漂移即拒产。"""
    if str(declared or "").strip() != str(effective or "").strip():
        raise ModelDriftError(
            "模型口径漂移：declared=%r effective=%r —— 拒产卡，先修口径再出卡" % (declared, effective))


def new_card(card_id: str, question: str, topic_kind: str = "analysis",
             model_source_map: dict | None = None) -> dict:
    if topic_kind not in KINDS:
        raise AnswerCardError("topic_kind 必须是 %s，收到 %r" % ("/".join(KINDS), topic_kind))
    if not str(question or "").strip():
        raise AnswerCardError("question 不能为空")
    return {
        "id": card_id,
        "schema": "answer_card/v1",
        "question": str(question).strip(),
        "topic_kind": topic_kind,
        "status": "DRAFT",
        "opinions": [],          # {seat, name, text} 或 {seat, name, model_call_failed}
        "dissent": [],           # {seat, objection} —— 显式分歧，禁伪造全票
        "answer": None,          # {field, value, why, confidence, evidence}
        "alternatives": [],      # {alt_id, value, why, when_to_choose}
        "risks": [],
        "verification": "",
        "degraded": False,
        "needs_expert_review": False,
        "human_action": None,
        "model_source_map": model_source_map or {},
        "audit": {"created_at": _now(), "proposed_at": None,
                  "confirmed_at": None, "confirmed_by": None},
    }


def attach_opinion(card: dict, seat: str, text: str | None = None,
                   error: str | None = None) -> dict:
    """登记角色意见。模型失败必须传 error（记 model_call_failed），禁止伪造 text。"""
    if seat not in SEATS:
        raise AnswerCardError("未知席位 %r（可选 %s）" % (seat, "/".join(SEATS)))
    if card["status"] != "DRAFT":
        raise AnswerCardError("仅 DRAFT 可登记意见，当前 %s" % card["status"])
    existing = next((o for o in card["opinions"] if o["seat"] == seat), None)
    if existing:
        raise AnswerCardError("席位 %s 已有意见，不覆盖" % seat)
    if error:
        op = {"seat": seat, "model_call_failed": True, "error": str(error)[:160]}
        card["degraded"] = True
    else:
        if not str(text or "").strip():
            raise AnswerCardError("text 为空且未传 error —— 禁止空意见（不伪造）")
        op = {"seat": seat, "text": str(text).strip()}
    card["opinions"].append(op)
    card["opinions"].sort(key=lambda o: SEATS.index(o["seat"]))
    return card


def attach_dissent(card: dict, seat: str, objection: str) -> dict:
    """显式记录分歧。有分歧不影响出卡，但必须留痕（汇报失真零容忍）。"""
    if seat not in SEATS:
        raise AnswerCardError("未知席位 %r" % seat)
    if not str(objection or "").strip():
        raise AnswerCardError("objection 不能为空")
    card["dissent"].append({"seat": seat, "objection": str(objection).strip(), "at": _now()})
    return card


def set_synthesis(card: dict, field: str, value: str, why: str, confidence: str,
                  evidence: list | None = None, alternatives: list | None = None,
                  risks: list | None = None, verification: str = "") -> dict:
    """田丰综合：产出主答案与备选。confidence 评级必须随卡。"""
    if card["status"] != "DRAFT":
        raise AnswerCardError("仅 DRAFT 可综合，当前 %s" % card["status"])
    if confidence not in CONFIDENCE:
        raise AnswerCardError("confidence 必须是 %s" % "/".join(CONFIDENCE))
    if not str(value or "").strip() or not str(why or "").strip():
        raise AnswerCardError("value/why 不能为空")
    card["answer"] = {"field": str(field or "").strip(), "value": str(value).strip(),
                      "why": str(why).strip(), "confidence": confidence,
                      "evidence": list(evidence or [])}
    for alt in (alternatives or []):
        if not all(str(alt.get(k, "")).strip() for k in ("alt_id", "value", "why", "when_to_choose")):
            raise AnswerCardError("alternatives 每项须含 alt_id/value/why/when_to_choose")
        card["alternatives"].append({k: str(alt[k]).strip() for k in
                                     ("alt_id", "value", "why", "when_to_choose")})
    card["risks"] = [str(r) for r in (risks or [])]
    card["verification"] = str(verification or "").strip()
    if confidence == "low":
        card["needs_expert_review"] = True
    return card


def propose(card: dict) -> dict:
    """DRAFT -> PROPOSED。硬门：五角色意见 5/5（text 齐全，失败席补齐后才行）。"""
    if card["status"] != "DRAFT":
        raise AnswerCardError("仅 DRAFT 可 propose，当前 %s" % card["status"])
    got = {o["seat"] for o in card["opinions"] if o.get("text")}
    missing = [s for s in SEATS if s not in got]
    if missing:
        raise AnswerCardError("五角色不齐（缺 %s），不得出卡 —— 硬门不放宽" % "/".join(missing))
    if not card.get("answer"):
        raise AnswerCardError("未综合（set_synthesis），不得出卡")
    card["status"] = "PROPOSED"
    card["audit"]["proposed_at"] = _now()
    return card


def human_action(card: dict, action: dict, actor: str = "laotian") -> dict:
    """人类动作三态：confirm / switch(alt_id) / edit(value)。low 置信卡须 expert_ack。"""
    if card["status"] != "PROPOSED":
        raise AnswerCardError("仅 PROPOSED 可接受人类动作，当前 %s" % card["status"])
    a_type = str((action or {}).get("type", ""))
    if a_type not in ACTION_TYPES:
        raise AnswerCardError("human_action 仅支持 %s，收到 %r" % ("/".join(ACTION_TYPES), a_type))
    if card.get("needs_expert_review") and not action.get("expert_ack"):
        raise AnswerCardError("confidence=low 卡须 expert_ack 后才可执行人类动作（不入小白默认流）")
    alt = None
    if a_type == "switch":
        alt_id = str(action.get("alt_id", ""))
        alt = next((a for a in card["alternatives"] if a["alt_id"] == alt_id), None)
        if not alt:
            raise AnswerCardError("alt_id %r 不存在" % alt_id)
    elif a_type == "edit":
        if not str(action.get("value", "")).strip():
            raise AnswerCardError("edit 必须带新 value")
    card["human_action"] = dict(action)  # 校验全过才写入（原子性）
    if a_type == "confirm":
        card["status"] = "CONFIRMED"
    elif a_type == "switch":
        card["answer"]["value"] = alt["value"]
        card["answer"]["why"] = alt["why"] + "（人类改选备选 %s）" % alt["alt_id"]
        card["status"] = "CONFIRMED"
    else:  # edit
        card["answer"]["value"] = str(action["value"]).strip()
        card["status"] = "CONFIRMED"
    if card["status"] == "CONFIRMED":
        card["audit"]["confirmed_at"] = _now()
        card["audit"]["confirmed_by"] = str(actor)
    return card


def reject(card: dict, reason: str) -> dict:
    if card["status"] != "PROPOSED":
        raise AnswerCardError("仅 PROPOSED 可 reject，当前 %s" % card["status"])
    card["status"] = "REJECTED"
    card["human_action"] = {"type": "reject", "reason": str(reason or "")[:200]}
    card["audit"]["confirmed_at"] = _now()
    return card


def mark_stale(card: dict) -> dict:
    card["status"] = "STALE"
    return card


def card_path(card_id: str, base: str | None = None) -> Path:
    d = Path(base) if base else CARD_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d / ("%s.json" % card_id.replace("/", "_"))


def save(card: dict, base: str | None = None) -> Path:
    p = card_path(card["id"], base)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(card, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp, p)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return p


def load(card_id: str, base: str | None = None) -> dict:
    p = card_path(card_id, base)
    if not p.is_file():
        raise AnswerCardError("卡不存在：%s" % p)
    return json.loads(p.read_text(encoding="utf-8-sig"))
