# -*- coding: utf-8 -*-
"""test_build_console_data.py — 导出器的卡片计数口径（2026-11-25 t19 回归网）。

为什么要这个文件：主公台「质询卡未闭环」长期显示 open=total（35/35），因为
build_payload() 只读 created 事件、不应用 answered/closed。这个缺陷存活了很久，
原因是**导出器零测试覆盖**。本文件钉三件事：
  1. 折叠后按状态计数，total - open - answered - closed == 0；
  2. 出现第 4 种状态（如 rejected）时不得被静默算进 open；
  3. 本文件兜底折叠与 zhuge_challenge.load_ledger（真源）口径一致 —— 防止两套折叠漂移。
"""
from __future__ import annotations

import json
import os
import sys

import pytest

TOOLS = os.path.dirname(os.path.abspath(__file__))
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

import build_console_data as B  # noqa: E402

LEDGER = os.path.join(B.REPO, "work", "zhuge_challenge", "cards.jsonl")


def _card(cid, status="open"):
    return {"card_id": cid, "status": status, "severity": "medium",
            "created_at": "2026-11-20T00:00:00+08:00", "ref_questions": [],
            "sla": {"owner": "A0"}}


def test_cards_block_counts_by_status():
    cards = [_card("C1"), _card("C2", "answered"), _card("C3", "closed")]
    blk = B._cards_block(cards)
    assert blk["total"] == 3
    assert blk["open"] == 1 and blk["answered"] == 1 and blk["closed"] == 1
    assert blk["total"] - blk["open"] - blk["answered"] - blk["closed"] == 0


def test_cards_block_does_not_swallow_unknown_status():
    """第 4 种状态（如 rejected）必须出现在 by_status，不能算进 open。"""
    cards = [_card("C1"), _card("C2", "rejected")]
    blk = B._cards_block(cards)
    assert blk["open"] == 1
    assert blk["by_status"].get("rejected") == 1
    assert sum(blk["by_status"].values()) == blk["total"]


def test_fold_local_applies_answered_and_closed():
    events = [
        {"event": "created", "card_id": "C1", "card": _card("C1")},
        {"event": "created", "card_id": "C2", "card": _card("C2")},
        {"event": "answered", "card_id": "C1", "by": "A0", "note": "答辩",
         "at": "2026-11-21T00:00:00+08:00"},
        {"event": "rejected", "card_id": "C2", "op": "close", "reason": "未答不可结案"},
        {"event": "closed", "card_id": "C1", "outcome": "accepted", "by": "t",
         "note": "验收", "at": "2026-11-22T00:00:00+08:00"},
    ]
    folded = {c["card_id"]: c for c in B._fold_cards_local(events)}
    assert folded["C1"]["status"] == "closed" and folded["C1"]["outcome"] == "accepted"
    assert folded["C2"]["status"] == "open", "rejected 只留痕不改状态（与真源一致）"


@pytest.mark.skipif(not os.path.isfile(LEDGER), reason="账本不存在")
def test_fold_matches_ledger_truth():
    """主路径折叠 == 兜底折叠 == zhuge_challenge.load_ledger（三方一致）。"""
    import zhuge_challenge as Z
    truth, _ev = Z.load_ledger(LEDGER)
    primary = {c["card_id"]: c.get("status") for c in B.load_cards_folded()}
    fallback = {c["card_id"]: c.get("status")
                for c in B._fold_cards_local(B.read_jsonl(LEDGER))}
    assert primary == {cid: c.get("status") for cid, c in truth.items()}
    assert fallback == primary, "兜底折叠与真源口径漂移了（改一处要改两处）"


@pytest.mark.skipif(not os.path.isfile(LEDGER), reason="账本不存在")
def test_payload_cards_total_equals_status_sum():
    payload = B.build_payload()
    blk = payload["cards"]
    assert blk["total"] == len(blk["items"])
    assert sum(blk["by_status"].values()) == blk["total"]
    assert blk["open"] == blk["by_status"].get("open", 0)
    assert blk["answered"] == blk["by_status"].get("answered", 0)
    assert blk["total"] - blk["open"] - blk["answered"] - blk["closed"] == 0
