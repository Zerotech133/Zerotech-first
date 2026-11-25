# -*- coding: utf-8 -*-
"""test_console_server_close.py — S1-1（2026-11-25）结案请求校验用例。

背景：`POST /api/close` 自 2026-11-24 上线起**从未调通** —— handler 组装 CLI 命令时
漏传 `--outcome`，而 `zhuge_challenge.py close` 把 `--outcome` 定为必填，于是每次
请求都是 argparse exit=2（2026-11-25 11:47 实测：HTTP 400 + usage 文本）。
路由在、命令在，就是接不上。

本用例锁住「缺 outcome 必须显式拒绝 + 三个合法结论 + 留痕必填」。
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import console_server as S  # noqa: E402


def _body(**kw):
    base = {"card_id": "ZQ-20261124-01", "by": "田丰",
            "note": "已补证据链", "outcome": "accepted"}
    base.update(kw)
    return base


def test_accepts_three_outcomes():
    """三个合法结论都要能过，且 norm 原样带回 outcome。"""
    for oc in S.CLOSE_OUTCOMES:
        ok, err, norm = S.validate_close_body(_body(outcome=oc))
        assert ok is True and err is None
        assert norm["outcome"] == oc
        assert norm["card_id"] == "ZQ-20261124-01"
        assert norm["by"] == "田丰"


def test_missing_outcome_rejected():
    """缺 outcome 必须拒 —— 这正是原 bug 的形态（CLI 必填却没人传）。"""
    ok, err, norm = S.validate_close_body(_body(outcome=""))
    assert ok is False and norm is None
    assert err["error"] == "outcome_required"
    assert err["allowed"] == ["accepted", "rejected", "superseded"]


def test_illegal_outcome_rejected():
    """乱填结论不得落账。"""
    ok, err, _ = S.validate_close_body(_body(outcome="done"))
    assert ok is False and err["error"] == "outcome_required"


def test_note_required():
    """结案留痕必填（CLI 同样强制），空 note 不得过。"""
    ok, err, _ = S.validate_close_body(_body(note="   "))
    assert ok is False and err["error"] == "note_required"


def test_by_required():
    """谁结的案必须写清楚，不许静默。"""
    ok, err, _ = S.validate_close_body(_body(by=""))
    assert ok is False and err["error"] == "by_required"


def test_card_id_required():
    ok, err, _ = S.validate_close_body(_body(card_id="  "))
    assert ok is False and err["error"] == "bad_card_id"


def test_long_fields_truncated():
    """by 截 40 / note 截 4000，防超长写入账本。"""
    ok, _, norm = S.validate_close_body(_body(by="人" * 60, note="证" * 5000))
    assert ok is True
    assert len(norm["by"]) == 40 and len(norm["note"]) == 4000

# ---------------- 从台面下指令派单（2026-11-25） ----------------
def test_propose_requires_desc_and_assignee():
    import grade_approvals as G
    seats, _heads = G.build_matrix(G.load_org())
    ok, err, _ = S.validate_propose_body({"assignee": "KGMAP1"}, seats)
    assert ok is False and err["error"] == "desc_required"
    ok, err, _ = S.validate_propose_body({"desc": "干活"}, seats)
    assert ok is False and err["error"] == "assignee_required"


def test_propose_rejects_off_roster_assignee():
    """指令必须落到在册席位：DSH-Lead 这类会话身份不能当承接人。"""
    import grade_approvals as G
    seats, _heads = G.build_matrix(G.load_org())
    ok, err, _ = S.validate_propose_body({"desc": "干活", "assignee": "DSH-Lead"}, seats)
    assert ok is False and err["error"] == "not_a_seat"


def test_propose_accepts_valid_body():
    import grade_approvals as G
    seats, _heads = G.build_matrix(G.load_org())
    ok, err, norm = S.validate_propose_body(
        {"desc": "核对数据锚 stale", "assignee": "KGMAP1", "project": "quant"}, seats)
    assert ok is True and err is None
    assert norm == {"desc": "核对数据锚 stale", "assignee": "KGMAP1", "project": "quant"}
