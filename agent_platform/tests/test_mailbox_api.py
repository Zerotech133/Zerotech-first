# -*- coding: utf-8 -*-
"""tests/test_mailbox_api.py —— AGENT-MAILBOX v1 回归锁。
锁定历史 bug：路由解析（/api/mailbox/charts 曾被当席位名 404）、
plan() 字段透传（kind/source/payload_digest 曾空串）、inbound 幂等、
ack 校验。使用 tmp 隔离 store，不碰真实 bridge_inbox。
"""
import json
import sys
import tempfile
from pathlib import Path

_PLATFORM = Path(__file__).resolve().parents[1]
if str(_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_PLATFORM))

import pytest

from gateway import inbox_gateway  # noqa: E402
from legion_command import mailbox_api  # noqa: E402
from bridge_inbox import seat_receipt  # noqa: E402


@pytest.fixture()
def store(tmp_path, monkeypatch):
    """隔离 bridge store：submit 一封 routine + 一封 needs_ack。"""
    (tmp_path / "inbox").mkdir()
    (tmp_path / "processed").mkdir()
    monkeypatch.setattr(mailbox_api, "STORE", tmp_path)
    monkeypatch.setattr(seat_receipt, "ROUTINE_SOURCES",
                        ("preopen/", "hq-daily"))
    inbox_gateway.set_store(tmp_path)
    inbox_gateway.submit("task_request",
                         {"schema": "hq/internal_notify/v1", "target": "QA1",
                          "title": "例行巡检", "body": "x"},
                         source="preopen/daily_check",
                         idempotency_key="t-routine-1")
    inbox_gateway.submit("question",
                         {"schema": "hq/internal_notify/v1", "target": "QA1",
                          "title": "会签请求", "body": "y"},
                         source="notify.outbox",
                         idempotency_key="t-ack-1")
    yield tmp_path


def _handle(method, path, body=b""):
    out = []
    mailbox_api.handle(method, path, body,
                       lambda d, s=200, out=out: out.append((s, d)))
    return out[0]


# ---------------------------------------------------------------- 路由
def test_route_charts_not_seat(store):
    s, d = _handle("GET", "/api/mailbox/charts")
    assert s == 200 and d["ok"] and "totals" in d


def test_route_root_is_charts(store):
    s, d = _handle("GET", "/api/mailbox")
    assert s == 200 and "totals" in d


def test_route_unknown_seat(store):
    s, d = _handle("GET", "/api/mailbox/NOPE")
    assert s == 404 and d["error"] == "unknown_seat"


def test_route_seat_view(store):
    s, d = _handle("GET", "/api/mailbox/QA1")
    assert s == 200 and d["seat"] == "QA1"
    assert d["stats"]["inbox_total"] == 2


# ---------------------------------------------------------------- ack
def test_ack_not_your_mail(store):
    s, d = _handle("POST", "/api/mailbox/A0/ack",
                   json.dumps({"id": _first_inbox_id(store)}).encode())
    assert d["ok"] is False and d["error"] == "not_your_mail"


def test_ack_roundtrip(store):
    mid = _first_inbox_id(store, source="preopen/")
    s, d = _handle("POST", "/api/mailbox/QA1/ack",
                   json.dumps({"id": mid}).encode())
    assert d["ok"] and d["state"] == "processed"
    s2, d2 = _handle("POST", "/api/mailbox/QA1/ack",
                     json.dumps({"id": mid}).encode())
    assert d2["ok"] and d2.get("replayed") is True


# ---------------------------------------------------------------- inbound
def test_inbound_idempotent(store):
    env = {"mail_id": "m-1", "from": "a@b.c", "subject": "s", "body": "b",
           "received_at": "2026-11-19T02:00:00+08:00"}
    s1, d1 = _handle("POST", "/api/mailbox/inbound", json.dumps(env).encode())
    assert d1["ok"] and d1["bridge_msg_id"]
    s2, d2 = _handle("POST", "/api/mailbox/inbound", json.dumps(env).encode())
    assert d2["ok"] and d2["replayed"] is True
    assert d2["bridge_msg_id"] == d1["bridge_msg_id"]


def test_inbound_bad_id(store):
    s, d = _handle("POST", "/api/mailbox/inbound", json.dumps({"mail_id": ""}).encode())
    assert d["ok"] is False and d["error"] == "bad_mail_id"


# ---------------------------------------------------------------- B1/B2 字段透传
def test_plan_carries_kind_source_digest(store):
    p = seat_receipt.plan(store)
    acts = {a["msg_id"]: a for a in p["actions"]}
    routine = [a for a in acts.values() if a["policy"] == "routine"]
    assert routine, "应有 routine 动作"
    a = routine[0]
    assert a["kind"], "plan 丢弃 kind（B1 回归）"
    assert a["source"], "plan 丢弃 source（B1 回归）"
    assert a["payload_digest"], "plan 丢弃 payload_digest（B2 回归）"


def test_run_ledger_fields_filled(store):
    seat_receipt.run(store, dry=False, policies=("routine",))
    led = json.loads((store / "seat_receipt" / "ledger.json").read_text(encoding="utf-8"))
    done = [e for e in led["entries"].values() if e["status"] == "done"]
    assert done
    e = done[0]
    assert e["kind"] and e["source"] and e["payload_digest"]


def test_answer_doc_digest_filled(store):
    seat_receipt.run(store, dry=False, policies=("routine",))
    ans = list((store / "seat_receipt" / "answers").glob("*.json"))
    assert ans
    doc = json.loads(ans[0].read_bytes())
    assert doc["payload_digest"], "answer 摘要 digest 空（B2 回归）"
    assert doc["kind"] and doc["source"]


# ---------------------------------------------------------------- cache
def test_cache_invalidation_on_new_mail(store):
    mailbox_api._cache.update({"key": None, "at": 0.0, "seats": None})
    c1 = mailbox_api.charts()
    inbox_gateway.submit("question",
                         {"schema": "hq/internal_notify/v1", "target": "QA1",
                          "title": "新到", "body": "z"},
                         source="notify.outbox",
                         idempotency_key="t-cache-1")
    c2 = mailbox_api.charts()
    assert c2["totals"]["pending_seat"] == c1["totals"]["pending_seat"] + 1


def _first_inbox_id(store, source=None):
    for p in sorted((store / "inbox").glob("*.json")):
        o = json.loads(p.read_bytes())
        if source is None or str(o.get("source", "")).startswith(source):
            return o["id"]
    raise AssertionError("inbox 空")


# ------------------------------------------------- 2026-11-26 代码审查回归锁
# BUG-1: mailbox_autoanswer 调 ack(..., answer=) 但真实签名无 answer →
#        --run 真路径 TypeError 崩溃（旧测试用宽松 mock 替身掩盖）。
# BUG-2: ack 不写 answer_text → already_answered() 永远 False → 同件重复作答。
def test_ack_accepts_answer_kwarg_real_signature(store):
    """真签名必须收 answer，不能用 *a/**kw 替身掩盖（BUG-1 回归）。"""
    import inspect
    sig = inspect.signature(mailbox_api.ack)
    assert "answer" in sig.parameters, "ack 必须接受 answer 关键字参数"
    mid = _first_inbox_id(store, source="notify.outbox")
    # 真实调用，不 mock —— 旧版此处抛 TypeError
    d = mailbox_api.ack("QA1", mid, note="autoanswer",
                        answer="[AI 代答·待复核] 建议按 B 方案执行")
    assert d["ok"] is True and d["state"] == "processed"
    assert d.get("answer_recorded") is True


def test_ack_writes_answer_text_for_already_answered(store):
    """ack 带 answer 必须落 answer_text+sent=True，供已答判定识别（BUG-2）。"""
    mid = _first_inbox_id(store, source="notify.outbox")
    mailbox_api.ack("QA1", mid, answer="[AI 代答·待复核] 结论：同意")
    ans = store / "seat_receipt" / "answers" / ("%s.json" % mid)
    assert ans.exists(), "答案文档必须落盘"
    doc = json.loads(ans.read_bytes())
    assert doc.get("sent") is True
    assert doc.get("answer_text") == "[AI 代答·待复核] 结论：同意"
    assert doc.get("answered_by") == "QA1" and doc.get("answered_at")


def test_ack_answer_first_wins_on_replay(store):
    """重复 ack 带不同 answer 不改正文（首次获胜，幂等）。"""
    mid = _first_inbox_id(store, source="notify.outbox")
    mailbox_api.ack("QA1", mid, answer="第一版答复")
    d2 = mailbox_api.ack("QA1", mid, answer="第二版答复")
    assert d2["ok"] is True and d2.get("replayed") is True
    doc = json.loads((store / "seat_receipt" / "answers" / ("%s.json" % mid)).read_bytes())
    assert doc["answer_text"] == "第一版答复", "首次获胜：重放不得改写正文"


def test_ack_without_answer_keeps_legacy_behavior(store):
    """不传 answer 的三参数调用行为与旧版一致（向后兼容）。"""
    mid = _first_inbox_id(store, source="notify.outbox")
    d = mailbox_api.ack("QA1", mid, note="manual")
    assert d["ok"] is True and d["state"] == "processed"
    assert d.get("answer_recorded") is False
    ans = store / "seat_receipt" / "answers" / ("%s.json" % mid)
    if ans.exists():
        doc = json.loads(ans.read_bytes())
        assert not str(doc.get("answer_text") or "").strip()
