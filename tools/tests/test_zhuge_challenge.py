# -*- coding: utf-8 -*-
"""zhuge_challenge 单测（2026-11-29 诸葛亮补，v3 计划 B1 第 2 个文件）。

1778 行的质询卡状态机，改一次就可能悄悄破坏闭环率口径。本文件锁住五类判据：

  1. SLA 口径：env 覆盖 > severity 分档 > medium(3)
  2. 去重与死锁：_open_task_index（只算 open）+ _expired_open_cards（超 SLA 解死锁）
  3. 闭环率口径：closed 必须按 outcome 拆 —— superseded（作废）不算闭环
  4. 卡级责任人：单 → 该人；多 → MULTI:o1,o2；全无 → UNOWNED
  5. 白名单四类约束校验

另外覆盖 _parse_iso / next_card_id / path_inside / build_questions /
normalize_items / _apply_event / card_sla / _group_questions_by_task /
_skip_reason_counts。

全部纯函数级，不读写真账本、不联网。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

BEIJING = timezone(timedelta(hours=8))

# pytest.ini 里 addopts = --import-mode=importlib，Path(__file__).parents 不可靠，
# 直接用绝对路径（C:\aios\tools 与主仓 tools 是硬链接同一文件）。
_TOOLS = [
    r"C:\aios\tools",
    os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools"),
]
for _p in _TOOLS:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import zhuge_challenge as Z  # noqa: E402


def iso(days_ago: float) -> str:
    return (datetime.now(BEIJING) - timedelta(days=days_ago)).isoformat(timespec="seconds")


# ------------------------------------------------------------------ sla_days_for
@pytest.mark.parametrize("sev,days", [
    ("critical", 1), ("high", 2), ("medium", 3), ("low", 5), ("info", 7),
    ("CRITICAL", 1),            # 大小写不敏感
    ("不存在的等级", 3),          # 回落 medium
    ("", 3), (None, 3),
])
def test_sla_days_by_severity(sev, days, monkeypatch):
    monkeypatch.delenv(Z.SLA_ENV, raising=False)
    assert Z.sla_days_for(sev) == days


def test_sla_days_env_overrides_all(monkeypatch):
    monkeypatch.setenv(Z.SLA_ENV, "9")
    assert Z.sla_days_for("critical") == 9


def test_sla_days_env_invalid_ignored(monkeypatch):
    for bad in ("abc", "0", "-3", ""):
        monkeypatch.setenv(Z.SLA_ENV, bad)
        assert Z.sla_days_for("high") == 2, "非法 env %r 应被忽略" % bad


# -------------------------------------------------------------------- _parse_iso
@pytest.mark.parametrize("raw", [
    "2026-11-29T10:00:00+08:00",
    "2026-11-29T02:00:00Z",       # Z 结尾
    "2026-11-29T10:00:00",        # 无时区 → 补本地
])
def test_parse_iso_accepts(raw):
    dt = Z._parse_iso(raw)
    assert dt is not None and dt.tzinfo is not None


@pytest.mark.parametrize("raw", ["", None, "not-a-date", "2026/11/29"])
def test_parse_iso_invalid_returns_none(raw):
    assert Z._parse_iso(raw) is None


# ------------------------------------------------------------------ next_card_id
def test_next_card_id_empty():
    assert Z.next_card_id({}, "2026-11-29") == "ZQ-20261129-01"


def test_next_card_id_increments_within_day():
    cards = {"ZQ-20261129-01": {}, "ZQ-20261129-03": {}, "ZQ-20261128-09": {}}
    assert Z.next_card_id(cards, "2026-11-29") == "ZQ-20261129-04"


def test_next_card_id_ignores_other_days():
    cards = {"ZQ-20261128-09": {}}
    assert Z.next_card_id(cards, "2026-11-29") == "ZQ-20261129-01"


# ------------------------------------------------------------------- path_inside
@pytest.mark.parametrize("path,prefix,expect", [
    (r"C:\a\b\c.txt", r"C:\a\b", True),
    (r"C:\a\b", r"C:\a\b", True),                # 等于自身
    (r"C:\a\b2\x.txt", r"C:\a\b", False),        # 前缀字符串相似但不是子目录
    (r"C:\A\B\c.txt", r"C:\a\b", True),          # Windows 大小写不敏感
    (r"C:\x\y", "", False),                      # 空 prefix
])
def test_path_inside(path, prefix, expect):
    assert Z.path_inside(path, prefix) is expect


# ------------------------------------------------------- _open_task_index 去重
def test_open_task_index_only_open():
    """answered / closed 说明问题已被处理 → 不挡新卡。"""
    cards = {
        "ZQ-1": {"card_id": "ZQ-1", "status": "answered", "target_task": "T1"},
        "ZQ-2": {"card_id": "ZQ-2", "status": "closed", "target_task": "T2"},
        "ZQ-3": {"card_id": "ZQ-3", "status": "open", "target_task": "T3"},
    }
    idx = Z._open_task_index(cards)
    assert list(idx) == ["T3"]
    assert idx["T3"] == "ZQ-3"


def test_open_task_index_uses_ref_questions():
    """旧 MULTI 单卡：ref_questions[].target_task 也算覆盖。"""
    cards = {"ZQ-9": {"card_id": "ZQ-9", "status": "open",
                      "ref_questions": [{"target_task": "T1"}, {"target_task": "T2"}]}}
    idx = Z._open_task_index(cards)
    assert set(idx) == {"T1", "T2"}
    assert idx["T1"] == "ZQ-9"


def test_open_task_index_earliest_wins():
    """同一 task 多张 open 卡 → 取最早（dict 顺序即账本顺序）。"""
    cards = {
        "ZQ-A": {"card_id": "ZQ-A", "status": "open", "target_task": "T1"},
        "ZQ-B": {"card_id": "ZQ-B", "status": "open", "target_task": "T1"},
    }
    assert Z._open_task_index(cards)["T1"] == "ZQ-A"


# ------------------------------------------- _expired_open_cards 解死锁
def test_expired_open_cards_flags_overdue(monkeypatch):
    """open 且 age > SLA → 该 task 应能出新的卡（2026-11-28 解 already_open 死锁）。"""
    monkeypatch.delenv(Z.SLA_ENV, raising=False)
    now = datetime.now(BEIJING)
    cards = {"ZQ-1": {"card_id": "ZQ-1", "status": "open", "target_task": "T1",
                      "severity": "medium", "created_at": iso(10)}}  # SLA 3 天，已 10 天
    exp = Z._expired_open_cards(cards, now=now)
    # 返回 {task_id: {card_id, age_days, sla_days}} —— key 是 task_id 不是 card_id
    assert "T1" in exp, "超期 open 卡应被识别（key 是 target_task）"
    assert exp["T1"]["card_id"] == "ZQ-1"
    assert exp["T1"]["sla_days"] == 3
    assert exp["T1"]["age_days"] > 9


def test_expired_open_cards_ignores_fresh(monkeypatch):
    monkeypatch.delenv(Z.SLA_ENV, raising=False)
    now = datetime.now(BEIJING)
    cards = {"ZQ-1": {"card_id": "ZQ-1", "status": "open", "target_task": "T1",
                      "severity": "medium", "created_at": iso(0.5)}}
    assert Z._expired_open_cards(cards, now=now) == {}


def test_expired_open_cards_ignores_closed(monkeypatch):
    monkeypatch.delenv(Z.SLA_ENV, raising=False)
    now = datetime.now(BEIJING)
    cards = {"ZQ-1": {"card_id": "ZQ-1", "status": "closed", "target_task": "T1",
                      "severity": "medium", "created_at": iso(99)}}
    assert Z._expired_open_cards(cards, now=now) == {}


# ------------------------------------------------------------------ _card_owner
@pytest.mark.parametrize("owners_map,expect_display,expect_len", [
    ({"T1": "DEV1"}, "DEV1", 1),
    ({"T1": "DEV1", "T2": "DEV2"}, "MULTI:DEV1,DEV2", 2),
    ({}, Z.UNOWNED, 0),
])
def test_card_owner(owners_map, expect_display, expect_len):
    card = {"ref_questions": [{"target_task": t} for t in ["T1", "T2"]]}
    disp, all_ = Z._card_owner(card, owners_map)
    assert disp == expect_display
    assert len(all_) == expect_len


def test_card_owner_dedups_same_owner():
    card = {"ref_questions": [{"target_task": "T1"}, {"target_task": "T2"}]}
    disp, all_ = Z._card_owner(card, {"T1": "DEV1", "T2": "DEV1"})
    assert disp == "DEV1" and all_ == ["DEV1"]


# --------------------------------------------------------------------- card_sla
def test_card_sla_fresh_not_overdue():
    now = datetime.now(BEIJING)
    card = {"status": "open", "severity": "medium", "created_at": iso(1),
            "ref_questions": [{"target_task": "T1"}]}
    r = Z.card_sla(card, now=now, owners={"T1": "DEV1"})
    assert r["sla_days"] == 3
    assert r["overdue"] is False
    assert r["overdue_days"] is None
    assert r["owner"] == "DEV1"


def test_card_sla_overdue_open_is_unanswered_stage():
    now = datetime.now(BEIJING)
    card = {"status": "open", "severity": "medium", "created_at": iso(10),
            "ref_questions": [{"target_task": "T1"}]}
    r = Z.card_sla(card, now=now, owners={"T1": "DEV1"})
    assert r["overdue"] is True
    assert r["overdue_stage"] == "unanswered"     # open = 没答
    assert r["overdue_days"] > 6


def test_card_sla_overdue_answered_is_unclosed_stage():
    now = datetime.now(BEIJING)
    card = {"status": "answered", "severity": "medium", "created_at": iso(10),
            "ref_questions": [{"target_task": "T1"}]}
    r = Z.card_sla(card, now=now, owners={"T1": "DEV1"})
    assert r["overdue"] is True
    assert r["overdue_stage"] == "unclosed"       # answered 但没关


def test_card_sla_closed_never_overdue():
    """closed 是终态，不管多久都不算超期。"""
    now = datetime.now(BEIJING)
    card = {"status": "closed", "severity": "critical", "created_at": iso(99),
            "ref_questions": [{"target_task": "T1"}]}
    r = Z.card_sla(card, now=now, owners={"T1": "DEV1"})
    assert r["overdue"] is False
    assert r["overdue_stage"] is None


def test_card_sla_unowned_escalates_to_A0():
    now = datetime.now(BEIJING)
    card = {"status": "open", "severity": "medium", "created_at": iso(1),
            "ref_questions": [{"target_task": "T-unknown"}]}
    r = Z.card_sla(card, now=now, owners={})
    assert r["owner"] == Z.UNOWNED
    assert r["escalate_to"] == Z.ESCALATE_TO


# ---------------------------------------------------------------- closure_stats
def test_closure_stats_splits_by_outcome():
    """superseded（作废）不是闭环 —— closure_rate_real 要排除它。"""
    now = datetime.now(BEIJING)
    cards = {
        "A": {"status": "closed", "outcome": "accepted", "created_at": iso(1)},
        "B": {"status": "closed", "outcome": "superseded", "created_at": iso(1)},
        "C": {"status": "closed", "outcome": "superseded", "created_at": iso(1)},
        "D": {"status": "closed", "outcome": "rejected", "created_at": iso(1)},
        "E": {"status": "open", "created_at": iso(1)},
        "F": {"status": "answered", "created_at": iso(1)},
    }
    r = Z.closure_stats(cards, now=now, owners={})
    assert r["by_status"]["closed"] == 4
    assert r["closed_by_outcome"]["accepted"] == 1
    assert r["closed_by_outcome"]["superseded"] == 2
    assert r["closed_by_outcome"]["rejected"] == 1
    # closure_rate 把 4 个 closed 都算进去
    assert abs(r["closure_rate"] - 4 / 6) < 0.01
    # closure_rate_real 只算 accepted（真闭环）
    assert r["closure_rate_real"] != r["closure_rate"]
    assert r["closure_rate_real"] < r["closure_rate"]


def test_closure_stats_empty():
    r = Z.closure_stats({}, now=datetime.now(BEIJING), owners={})
    assert r["by_status"]["open"] == 0
    assert r.get("closure_rate", 0) == 0


# ------------------------------------------------------------- build_questions
def test_build_questions_three_dims_per_task():
    items = [{"task_id": "T1", "title": "任务一"}]
    qs = Z.build_questions(items, 99)
    assert len(qs) == len(Z._QUESTION_TEMPLATES)
    assert {q["dimension"] for q in qs} == {d for d, _ in Z._QUESTION_TEMPLATES}
    assert all(q["target_task"] == "T1" for q in qs)
    assert qs[0]["question"].count("任务一") >= 1   # title 被填进模板


def test_build_questions_respects_cap():
    items = [{"task_id": "T%d" % i, "title": "x"} for i in range(10)]
    qs = Z.build_questions(items, 4)
    assert len(qs) == 4


def test_build_questions_cap_floor_and_ceiling():
    items = [{"task_id": "T%d" % i, "title": "x"} for i in range(50)]
    assert len(Z.build_questions(items, 0)) >= 1
    assert len(Z.build_questions(items, 9999)) <= Z.MAX_QUESTIONS_HARD_CAP


# ------------------------------------------------------------- normalize_items
def test_normalize_items_list():
    items = Z.normalize_items([{"task_id": "T1", "title": "a", "status": "doing"}])
    assert items and items[0]["task_id"] == "T1"


@pytest.mark.parametrize("key", ["tasks", "items", "plan", "doing"])
def test_normalize_items_dict_wrapped(key):
    items = Z.normalize_items({key: [{"task_id": "T1", "title": "a"}]})
    assert items and items[0]["task_id"] == "T1"


def test_normalize_items_dict_flat():
    """{tid: {...}} 形态，key 作 task_id。"""
    items = Z.normalize_items({"T9": {"title": "b", "status": "doing"}})
    assert items and items[0]["task_id"] == "T9"


def test_normalize_items_bad_type_raises():
    with pytest.raises(Exception):
        Z.normalize_items("not-a-list")


# ---------------------------------------------------------- _apply_event 折叠
def test_apply_event_created_then_answered_then_closed():
    cards, events = {}, []
    Z._apply_event(cards, events, {"card_id": "C1", "event": "created",
                                   "card": {"card_id": "C1", "target_task": "T1"}})
    assert cards["C1"]["status"] == "open"
    Z._apply_event(cards, events, {"card_id": "C1", "event": "answered",
                                   "by": "DEV1", "note": "ok"})
    assert cards["C1"]["status"] == "answered"
    assert cards["C1"]["responded_by"] == "DEV1"
    Z._apply_event(cards, events, {"card_id": "C1", "event": "closed",
                                   "outcome": "accepted"})
    assert cards["C1"]["status"] == "closed"
    assert len(events) == 3        # 事件按序追加，不改历史


def test_apply_event_owner_assigned_appends():
    cards = {"C1": {"card_id": "C1", "status": "open"}}
    events = []
    Z._apply_event(cards, events, {"card_id": "C1", "event": "owner_assigned",
                                   "owner": "DEV2", "basis": "target_task owner"})
    assert cards["C1"]["owner"] == "DEV2"
    assert cards["C1"]["owner_basis"] == "target_task owner"


def test_apply_event_unknown_card_ignored():
    cards = {}
    events = []
    Z._apply_event(cards, events, {"card_id": "NOPE", "event": "answered"})
    assert cards == {} and len(events) == 1   # 事件仍追加（留痕）


# ----------------------------------------------------- _group / _skip 辅助
def test_group_questions_keeps_first_seen_order():
    qs = [{"target_task": "B"}, {"target_task": "A"}, {"target_task": "B"},
          {"target_task": ""}]
    grouped = Z._group_questions_by_task(qs)
    assert [t for t, _ in grouped] == ["B", "A", ""]
    assert len(dict(grouped)["B"]) == 2


def test_skip_reason_counts_dict_and_legacy_tuple():
    skipped = [{"reason": "already_open"}, {"reason": "already_open"},
               {"reason": "no_target_task"}, ("old", "tuple")]
    counts = Z._skip_reason_counts(skipped)
    assert counts["already_open"] == 2
    assert counts["no_target_task"] == 1
    assert counts["unknown"] == 1


# ------------------------------------------------------- validate_whitelist
def _wl(**kw):
    allow = [{"name": n} for n in Z.REQUIRED_ALLOW]
    for ent in allow:
        if ent["name"] == "kanban_card_write":
            ent["card_type"] = Z.CARD_TYPE
            ent["board"] = Z.BOARD
    deny = [{"name": n} for n in Z.REQUIRED_DENY]
    d = {"allow": allow, "deny": deny, "sandbox_repo_prefix": r"C:\项目\digital-legion-sandbox"}
    d.update(kw)
    return d


def test_validate_whitelist_ok():
    r = Z.validate_whitelist(_wl())
    assert r["ok"] is True, r.get("problems")


def test_validate_whitelist_missing_required_allow():
    allow = [{"name": n} for n in Z.REQUIRED_ALLOW if n != "file_read"]
    r = Z.validate_whitelist(_wl(allow=allow))
    assert r["ok"] is False
    assert any("file_read" in p for p in r["problems"])


def test_validate_whitelist_missing_required_deny():
    deny = [{"name": n} for n in Z.REQUIRED_DENY if n != "shell_exec"]
    r = Z.validate_whitelist(_wl(deny=deny))
    assert r["ok"] is False
    assert any("shell_exec" in p for p in r["problems"])


def test_validate_whitelist_rejects_intersection():
    """allow/deny 有交集 = 白名单自相矛盾。"""
    deny = [{"name": n} for n in Z.REQUIRED_DENY] + [{"name": "file_read"}]
    r = Z.validate_whitelist(_wl(deny=deny))
    assert r["ok"] is False
    assert any("交集" in p for p in r["problems"])
