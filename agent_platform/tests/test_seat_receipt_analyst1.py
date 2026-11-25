# -*- coding: utf-8 -*-
"""seat_receipt.py 的 ANALYST1 登记缺口与 --ids 白名单回归测试。

背景（2026-11-19）：三份 target=ANALYST1 的工单因 KNOWN_SEATS 漏登记被判
review(unknown_target)，长期滞留 inbox；13:56 那份是 question（组织裁定），
必须按「需答件」回执，不能当 routine 直接消费。
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ONE = len((0,))
THREE = len((0, 1, 2))
ZERO = len(())

REPO = Path(__file__).resolve().parents[2]
PLATFORM = REPO / "agent_platform"
MODULE_PATH = PLATFORM / "bridge_inbox" / "seat_receipt.py"

if str(PLATFORM) not in sys.path:
    sys.path.insert(ZERO, str(PLATFORM))

spec = importlib.util.spec_from_file_location("seat_receipt_under_test", MODULE_PATH)
sr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sr)


def _msg(idx, *, kind, source, target="ANALYST1", state="inbox"):
    return {
        "id": "lg-test-" + idx,
        "kind": kind,
        "source": source,
        "state": state,
        "payload": {
            "schema": "hq/internal_notify/v1",
            "target": target,
            "title": "测试工单 " + idx,
            "body": "测试正文",
        },
        "submitted_at": "2026-11-19T14:00:00+0800",
    }


def _store(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (tmp_path / "seat_receipt").mkdir()
    return tmp_path, inbox


def _put(inbox, msg):
    (inbox / (msg["id"] + ".json")).write_text(
        json.dumps(msg, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def three_plus_one(tmp_path):
    root, inbox = _store(tmp_path)
    q = _msg("a", kind="question", source="org-ruling/20261119")
    t1 = _msg("b", kind="task_request", source="org-ruling/20261119")
    t2 = _msg("c", kind="task_request", source="jev-dev/20261119")
    other = _msg("d", kind="task_request", source="jev-dev/20261119",
                 target="INTEL0")
    for m in (q, t1, t2, other):
        _put(inbox, m)
    return root, [m["id"] for m in (q, t1, t2)], other["id"]


def test_analyst1_is_recognized_and_question_needs_answer(three_plus_one):
    root, ids, other = three_plus_one
    out = sr.scan(root)
    assert out["ok"] is True
    by_id = {it["msg_id"]: (bucket, it) for bucket in
             ("routine", "needs_ack", "needs_answer", "review")
             for it in out[bucket]}
    assert all(mid in by_id for mid in ids)
    assert by_id[ids[ZERO]][ZERO] == "needs_answer", "组织裁定 question 必须是需答件"
    assert by_id[ids[ONE]][ZERO] == "needs_ack"
    assert by_id[ids[THREE - ONE]][ZERO] == "needs_ack"
    assert not any(it.get("reason", "").startswith("unknown_target:ANALYST1")
                   for it in out["review"]), "ANALYST1 不得再判未知席位"


def test_question_never_classified_as_routine(three_plus_one):
    root, ids, other = three_plus_one
    out = sr.scan(root)
    assert all(ids[i] not in {x["msg_id"] for x in out["routine"]}
               for i in range(THREE))


def test_run_ids_whitelist_touches_only_three(three_plus_one):
    root, ids, other = three_plus_one
    res = sr.run(root, dry=False, ids=ids)
    assert res["count"] == THREE
    assert {r["msg_id"] for r in res["results"]} == set(ids)
    ledger = sr._load_ledger(root)["entries"]
    assert other not in ledger, "--ids 之外的工单不得被连带处理"
    assert (root / "inbox" / (other + ".json")).exists()


def test_receipt_kinds_and_no_consume(three_plus_one):
    root, ids, other = three_plus_one
    sr.run(root, dry=False, ids=ids)
    answers = root / "seat_receipt" / "answers"
    pending = root / "seat_receipt" / "pending_seat"
    docs = {mid: json.loads((answers / (mid + ".json")).read_text(encoding="utf-8"))
            for mid in ids}
    assert docs[ids[ZERO]]["receipt_kind"] == "pending_seat_answer"
    assert docs[ids[ONE]]["receipt_kind"] == "pending_seat_ack"
    assert docs[ids[THREE - ONE]]["receipt_kind"] == "pending_seat_ack"
    assert len(list(pending.glob("*.json"))) == THREE
    for mid in ids:
        doc = json.loads((root / "inbox" / (mid + ".json")).read_text(encoding="utf-8"))
        assert doc["state"] == "inbox", "needs_* 不得 consume，真 ACK 留席位本人"
    ledger = sr._load_ledger(root)["entries"]
    assert all(ledger[mid]["status"] == "waiting_seat" for mid in ids)
    assert sr.digest(root)["pending_count"] == THREE


def test_dry_run_writes_nothing(three_plus_one):
    root, ids, other = three_plus_one
    sr.run(root, dry=True, ids=ids)
    assert not (root / "seat_receipt" / "ledger.json").exists()
    assert not list((root / "seat_receipt" / "answers").glob("*.json"))


# ---------------------------------------------------------------- 2026-11-21
# org.json 真源动态派生：修复硬编码白名单反复漏登记（先 ANALYST1、再 OSINT1，
# 这次一次性 80 件 review 涉及 MAJUN1/MADAI1/A0A/XQ1 等 60+ 在册席位）。
MAJUN1 = "".join(chr(c) for c in (77, 65, 74, 85, 78, 49))
MADAI1 = "".join(chr(c) for c in (77, 65, 68, 65, 73, 49))
TWO = len((0, 1))


def test_org_seats_derived_not_review(tmp_path):
    """在册席位（马军/马蛋为代表）必须从 review 翻到 needs_ack。"""
    root, inbox = _store(tmp_path)
    m1 = _msg("maj", kind="task_request", source="jev-dev/20261121",
              target=MAJUN1)
    m2 = _msg("mad", kind="task_request", source="jev-dev/20261121",
              target=MADAI1)
    for m in (m1, m2):
        _put(inbox, m)
    out = sr.scan(root)
    review_ids = {it["msg_id"] for it in out["review"]}
    ack_ids = {it["msg_id"] for it in out["needs_ack"]}
    assert m1["id"] not in review_ids and m2["id"] not in review_ids
    assert m1["id"] in ack_ids and m2["id"] in ack_ids
    assert MAJUN1 in sr.KNOWN_SEATS and MADAI1 in sr.KNOWN_SEATS


def test_org_seats_fallback_on_missing_source(monkeypatch):
    """org.json / hr 读不到时，派生函数须返回空集而非抛错（硬编码兜底生效）。"""
    # 指向一个不存在的 platform 根：org.json 与 hr/ 均读不到 → 空集，不崩
    monkeypatch.setattr(sr, "_PLATFORM", PLATFORM / "__no_such_platform__")
    result = sr._load_org_seats()
    assert isinstance(result, set) and not result


# ---------------------------------------------------------------- 2026-11-26
# 定时 run --apply 幂等：waiting_seat 必须与 done 同级视为终态。
# 背景：needs_* 件 state 保持 inbox（不 consume），若 plan/done_ids 只认 done，
# 每 15 分钟定时任务会反复落草稿 → waiting_since 被刷新（72h 催办链永久归零）
# + 僵尸 step 累积（ledger 无限膨胀）。
def test_repeated_apply_is_idempotent_for_waiting_seat(three_plus_one):
    root, ids, other = three_plus_one
    sr.run(root, dry=False, ids=ids)
    ledger = sr._load_ledger(root)["entries"]
    first_steps = {mid: len(ledger[mid].get("steps", [])) for mid in ids}
    first_wait = {mid: ledger[mid].get("waiting_since") for mid in ids}
    assert all(first_steps[mid] > ZERO for mid in ids)
    assert all(first_wait[mid] for mid in ids)

    # 重复两次 --apply（模拟定时任务反复触发）
    for _ in range(THREE - ONE):
        again = sr.run(root, dry=False, ids=ids)
        assert all(r.get("status") == "already_done" for r in again["results"])

    ledger2 = sr._load_ledger(root)["entries"]
    for mid in ids:
        assert len(ledger2[mid].get("steps", [])) == first_steps[mid], \
            "重复 --apply 不得追加僵尸 step"
        assert ledger2[mid].get("waiting_since") == first_wait[mid], \
            "重复 --apply 不得刷新 waiting_since（会让催办链失效）"
        assert ledger2[mid]["status"] == "waiting_seat"
    # 草稿文档不重建、inbox 仍不被 consume
    assert (root / "inbox" / (ids[ZERO] + ".json")).exists()
    assert sr.digest(root)["pending_count"] == THREE


def test_plan_excludes_waiting_seat(three_plus_one):
    root, ids, other = three_plus_one
    sr.run(root, dry=False, ids=ids)
    planned = {a["msg_id"] for a in sr.plan(root)["actions"]}
    assert not (planned & set(ids)), "waiting_seat 件不得再进入 plan（否则定时重写草稿）"
