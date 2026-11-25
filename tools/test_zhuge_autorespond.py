# -*- coding: utf-8 -*-
"""test_zhuge_autorespond.py — AI 答复生成器的判据与解析用例（不调模型）。

锁住三件容易悄悄坏掉的东西：
1) 「这张卡还需不需要答」的判定（全部收尾 → superseded，不能硬答）；
2) 模型输出的三段式解析（缺块要补空，不能错位）；
3) 答复署名必须带 AI: 前缀（账本上要能区分 AI 自答与人答）。
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import zhuge_autorespond as A  # noqa: E402


def _card(*tids):
    return {"card_id": "ZQ-20260101-01",
            "ref_questions": [{"target_task": t} for t in tids]}


def _ans(did, where="见证据", dissent="无"):
    return {"did": did, "where": where, "dissent": dissent}


# ---------------- 判据 ----------------
def test_all_tasks_closed_suggests_superseded():
    """目标任务全收尾 → 不该硬答，建议作废。"""
    out, why = A.suggest_outcome(_card("T1", "T2"),
                                 [_ans("已做"), _ans("已做")],
                                 {"T1": {"status": "done"}, "T2": {"status": "aborted"}})
    assert out == "superseded" and "收尾" in why


def test_all_aborted_says_not_need_answer():
    out, why = A.suggest_outcome(_card("T1"), [_ans("未取得")],
                                 {"T1": {"status": "aborted"}})
    assert out == "superseded" and "不需要再答" in why


def test_doing_with_unknown_needs_fix():
    out, why = A.suggest_outcome(_card("T1", "T2"),
                                 [_ans("已做"), _ans("未取得")],
                                 {"T1": {"status": "done"}, "T2": {"status": "doing"}})
    assert out == "fix" and "未取得" in why


def test_all_done_with_open_task_is_accepted_candidate():
    out, why = A.suggest_outcome(_card("T1", "T2"),
                                 [_ans("已做"), _ans("已做")],
                                 {"T1": {"status": "done"}, "T2": {"status": "doing"}})
    assert out == "accepted" and "仍需人核" in why


def test_empty_answers_is_fix():
    out, _why = A.suggest_outcome(_card("T1"), [], {"T1": {"status": "doing"}})
    assert out == "fix"


# ---------------- 署名 ----------------
def test_resolve_by_multi_takes_first_seat():
    assert A.resolve_by({"owner": "MULTI:DEV2,DEV3,DOC1"}, "auto") == "AI:DEV2"


def test_resolve_by_unowned_is_unassigned():
    assert A.resolve_by({"owner": "UNOWNED"}, "auto") == "AI:UNASSIGNED"
    assert A.resolve_by({"owner": ""}, "auto") == "AI:UNASSIGNED"


def test_resolve_by_explicit_kept():
    assert A.resolve_by({"owner": "MULTI:A,B"}, "AI:人工核过") == "AI:人工核过"


# ---------------- 解析 ----------------
def test_parse_three_line_blocks():
    text = ("问题1\n做了没有：已做\n做到哪：提交了 3 个 commit [E1]\n不同意见：无\n\n"
            "问题2\n做了没有：部分\n做到哪：只做了规则评估 [E3]\n不同意见：预算不够\n")
    ans = A.parse_answers(text, 2)
    assert ans[0]["did"] == "已做" and "E1" in ans[0]["where"]
    assert ans[1]["did"] == "部分" and ans[1]["dissent"] == "预算不够"


def test_parse_missing_block_padded():
    """模型少答一问时，必须补空块而不是错位。"""
    text = "问题2\n做了没有：未做\n做到哪：未取得\n不同意见：无\n"
    ans = A.parse_answers(text, 2)
    assert len(ans) == 2
    assert ans[0]["did"] == "" and ans[1]["did"] == "未做"


def test_normalize_did_unknown_falls_back():
    assert A.normalize_did("已做，另有遗留") == "已做"
    assert A.normalize_did("部分完成") == "部分"
    assert A.normalize_did("我觉得挺好") == "未取得"
    assert A.normalize_did("") == "未取得"


# ---------------- 取证与 prompt ----------------
def test_collect_evidence_covers_task_and_card(tmp_path):
    tasks = {"T1": {"status": "review", "owner": "DEV2", "reviewer": "DEV1",
                    "created": "2026-11-04 02:48:46", "due": "2026-11-09",
                    "desc": "批量监控引擎", "worktree": str(tmp_path / "nope")}}
    card = _card("T1")
    card.update({"created_at": "2026-11-07T09:10:48+08:00", "severity": "medium"})
    ev = A.collect_evidence(card, tasks)
    kinds = [e["kind"] for e in ev]
    assert "task" in kinds and "card" in kinds
    assert any("status=review" in e["text"] for e in ev)
    assert any("worktree 目录不存在" in e["text"] for e in ev)
    # 证据编号连续且唯一
    assert [e["id"] for e in ev] == ["E%d" % (i + 1) for i in range(len(ev))]


def test_prompt_contains_evidence_ids_and_questions():
    ev = [{"id": "E1", "kind": "task", "ref": "T1", "text": "任务 T1 status=done"}]
    card = _card("T1")
    card["ref_questions"][0]["question"] = "完成判据是什么？"
    prompt = A.build_user_prompt(card, ev, card["ref_questions"])
    assert "[E1]" in prompt and "完成判据是什么" in prompt
    assert "做了没有" in prompt and "不同意见" in prompt
    assert "未取得" in prompt
