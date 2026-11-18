# -*- coding: utf-8 -*-
"""legion_command/mailbox_api.py —— Agent 内部流转邮箱 API（8796 域层）。

每席位一个邮箱（无独立存储——全部从 bridge_inbox 真源派生）：
  GET /api/mailbox/charts        —— 全席位邮箱概览（未读/待办/已处理/滞留）
  GET /api/mailbox/<seat>        —— 单席位邮箱（收件/待办/已发件/统计）
  GET /api/mailbox/<seat>/sent   —— 已发件箱（该席位提交的全部信）
  POST /api/mailbox/<seat>/ack   —— 席位本人 ACK 一封待办信（needs_* → done）

设计纪律：
  - 零新存储：邮箱视图 = inbox + processed + seat_receipt 台账 + pending_seat
    的实时派生；ack 走 gateway.consume（与 seat_receipt 相同语义）；
  - received ≠ ack ≠ decided：processed 只代表「已受理」，ack 摘要如实标注；
  - 只读端点零副作用；ack 端点幂等（已 processed 重放返回 already）。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_PLATFORM = Path(__file__).resolve().parents[1]
if str(_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_PLATFORM))

from gateway import inbox_gateway  # noqa: E402

STORE = _PLATFORM / "bridge_inbox"
KNOWN_SEATS = [
    "A0", "QA1", "DATA1", "ARCH1", "ACAD1", "D1", "INTEL0", "DEV1",
    "DSH_Lead", "DSH-Lead",
]
ROUTINE_SOURCES = ("preopen/daily_check", "preopen/daily_check_rescue", "hq-daily")
MAILBOX_SCHEMA = "agent-mailbox/v1"

# ---------------------------------------------------------------- 缓存
# 读写均经 inbox_gateway（submit/consume/deliver 落盘后目录 mtime 变化），
# 故以 inbox/processed 两目录 mtime + 文件数为缓存键：真源一变即失效。
_CACHE_TTL_S = 10.0
_cache = {"key": None, "at": 0.0, "seats": None}


def _dir_key() -> tuple:
    out = []
    for sub in ("inbox", "processed"):
        d = STORE / sub
        try:
            st = d.stat()
            out.append((st.st_mtime_ns, len(list(d.glob("*.json")))))
        except OSError:
            out.append(None)
    return tuple(out)


def _cached_all_seats() -> dict:
    """全席位视图缓存入口：键=两目录(mtime, count)，10s TTL 或真源变即失效。"""
    import time as _t
    key = _dir_key()
    now = _t.time()
    if (_cache["key"] == key and _cache["seats"] is not None
            and now - _cache["at"] < _CACHE_TTL_S):
        return _cache["seats"]
    seats = {seat: _scan_seat_uncached(seat) for seat in KNOWN_SEATS}
    _cache.update({"key": key, "at": now, "seats": seats})
    return seats


def _store_bind():
    inbox_gateway.set_store(STORE)


def _load_json(path: Path):
    try:
        return json.loads(path.read_bytes()), None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)[:120]


def _seat_of(rec: dict) -> str:
    pl = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
    return str(pl.get("target") or rec.get("target") or "")


def _msg_view(rec: dict, state: str, extra: dict | None = None) -> dict:
    pl = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
    view = {
        "id": str(rec.get("id") or ""),
        "state": state,
        "kind": str(rec.get("kind") or ""),
        "source": str(rec.get("source") or ""),
        "from": str(rec.get("actor") or pl.get("actor") or "system"),
        "title": str(pl.get("title") or "")[:120],
        "body_head": str(pl.get("body") or "")[:160],
        "submitted_at": str(rec.get("submitted_at") or rec.get("created_at") or ""),
        "schema": str(pl.get("schema") or ""),
    }
    if extra:
        view.update(extra)
    return view


def _receipt_kind_of(rec: dict) -> str:
    source = str(rec.get("source") or "")
    kind = str(rec.get("kind") or "")
    if source.startswith(ROUTINE_SOURCES):
        return "routine"
    if kind == "question":
        return "needs_answer"
    return "needs_ack"


def _scan_seat(seat: str, use_cache: bool = False) -> dict:
    """单席位邮箱视图（收件/待办/已处理/已发件）。use_cache=True 走全席缓存。"""
    if use_cache:
        cached = _cached_all_seats().get(seat)
        if cached is not None:
            import copy as _c
            return _c.deepcopy(cached)   # 防调用方就地改污染缓存
    return _scan_seat_uncached(seat)


def _scan_seat_uncached(seat: str) -> dict:
    _store_bind()
    inbox_dir = STORE / "inbox"
    proc_dir = STORE / "processed"
    receipts, errs = [], []
    for path in sorted(inbox_dir.glob("*.json")):
        rec, err = _load_json(path)
        if err or not isinstance(rec, dict):
            errs.append(path.name)
            continue
        if _seat_of(rec) != seat:
            continue
        receipts.append(_msg_view(rec, "inbox",
                                  {"receipt_kind": _receipt_kind_of(rec)}))
    done = []
    for path in sorted(proc_dir.glob("*.json")):
        rec, err = _load_json(path)
        if err or not isinstance(rec, dict):
            continue
        if _seat_of(rec) != seat:
            continue
        rk = _receipt_kind_of(rec)
        done.append(_msg_view(rec, "processed", {
            "receipt_kind": rk,
            "answered_by": str(rec.get("answered_by") or ""),
            "answer_ref": str(rec.get("answer_ref") or ""),
        }))
    # 已发件箱：全 inbox+processed 里 actor=seat 的信
    sent = []
    for d, st in ((inbox_dir, "inbox"), (proc_dir, "processed")):
        for path in sorted(d.glob("*.json")):
            rec, err = _load_json(path)
            if err or not isinstance(rec, dict):
                continue
            pl = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
            actor = str(rec.get("actor") or pl.get("actor") or "")
            if actor != seat:
                continue
            sent.append(_msg_view(rec, st))
    pending = [m for m in receipts if m["receipt_kind"] != "routine"]
    routine = [m for m in receipts if m["receipt_kind"] == "routine"]
    return {
        "schema": MAILBOX_SCHEMA, "ok": True, "seat": seat,
        "stats": {
            "inbox_total": len(receipts),
            "pending_seat": len(pending),
            "routine_unread": len(routine),
            "processed": len(done),
            "sent": len(sent),
        },
        "pending_seat": pending,
        "routine_inbox": routine,
        "processed": done[-50:],
        "sent": sent[-50:],
        "scan_errors": errs,
    }


def charts() -> dict:
    """全席位邮箱概览（走 10s/真源变更双失效缓存）。"""
    all_seats = _cached_all_seats()
    per = {}
    for seat in KNOWN_SEATS:
        box = all_seats[seat]
        per[seat] = dict(box["stats"])
        per[seat]["pending_sample"] = [
            {"id": m["id"], "title": m["title"]}
            for m in box["pending_seat"][:3]]
    total_pending = sum(v["pending_seat"] for v in per.values())
    total_processed = sum(v["processed"] for v in per.values())
    return {
        "schema": MAILBOX_SCHEMA, "ok": True,
        "seats": per,
        "totals": {"pending_seat": total_pending,
                   "processed": total_processed,
                   "seats": len(KNOWN_SEATS)},
    }


def ack(seat: str, msg_id: str, note: str = "") -> dict:
    """席位本人 ACK 一封待办信：走 gateway.consume（inbox→processed）。"""
    _store_bind()
    if not msg_id or not msg_id.replace("-", "").replace("_", "").isalnum():
        return {"ok": False, "error": "bad_msg_id"}
    src = STORE / "inbox" / ("%s.json" % msg_id)
    if not src.exists():
        # 已 processed → 幂等返回
        if (STORE / "processed" / ("%s.json" % msg_id)).exists():
            return {"ok": True, "id": msg_id, "state": "processed",
                    "replayed": True,
                    "note": "already acknowledged"}
        return {"ok": False, "error": "not_found"}
    rec, err = _load_json(src)
    if err or not isinstance(rec, dict):
        return {"ok": False, "error": "unreadable"}
    if _seat_of(rec) != seat:
        return {"ok": False, "error": "not_your_mail",
                "detail": "target=%s" % _seat_of(rec)}
    answer_ref = "mailbox-ack:%s:%s" % (seat, msg_id)
    env = inbox_gateway.consume(msg_id, answered_by=seat,
                                answer_ref=answer_ref)
    if not env.get("ok"):
        return {"ok": False, "error": "consume_failed",
                "detail": json.dumps(env.get("error") or {},
                                     ensure_ascii=False)[:200]}
    env2 = inbox_gateway.deliver(msg_id, channel="mailbox_ack",
                                 delivered_ref=answer_ref)
    ok2 = bool(env2.get("ok"))
    return {
        "ok": True, "id": msg_id, "state": "processed",
        "answered_by": seat, "answer_ref": answer_ref,
        "deliver_ok": ok2,
        "note": note or "ack by seat (received ≠ ack ≠ decided)",
    }


def inbound(ext: dict) -> dict:
    """外部来信入桥（AGENT-MAILBOX v1 整合层，2026-11-18）。

    接收外部邮件信封 {mail_id, from, subject, body, received_at, to?}，
    经 inbox_gateway.submit 落 bridge：target 默认 A0（外部来信一律先归
    指挥席，L2 词命中由 sign-gate/审批链处置），source=external/agent-mail，
    idempotency_key=extmail:<mail_id> 幂等去重。收向整合，不外发。
    """
    _store_bind()
    mail_id = str(ext.get("mail_id") or "").strip()
    if not mail_id:
        return {"ok": False, "error": "bad_mail_id"}
    sender = str(ext.get("from") or "unknown@external")
    subject = str(ext.get("subject") or "")[:160]
    body = str(ext.get("body") or "")[:4000]
    received = str(ext.get("received_at") or "")
    target = str(ext.get("to") or "A0")
    if target not in KNOWN_SEATS:
        target = "A0"
    payload = {
        "schema": "hq/internal_notify/v1",
        "target": target,
        "title": "【外部来信】%s" % (subject or "(无标题)"),
        "body": body or "(空正文)",
        "origin_kind": "external_mail",
        "external_from": sender,
        "external_received_at": received,
        "external_mail_id": mail_id,
    }
    env = inbox_gateway.submit(
        "question",
        payload,
        source="external/agent-mail",
        idempotency_key="extmail-%s" % re.sub(r"[^A-Za-z0-9_-]", "-", mail_id)[:54],
    )
    ok = bool(env.get("ok"))
    data = env.get("data") or {}
    return {
        "ok": ok, "mail_id": mail_id, "bridge_msg_id": data.get("id") or "",
        "state": data.get("state") or "", "replayed": bool(data.get("replayed")),
        "routed_to": target,
        "note": "外部来信已入 bridge（收向整合，不外发）" if ok else "submit_failed",
    }


def handle(method: str, path: str, body: bytes, send_json) -> None:
    """8796 分发入口：send_json(data, status)。

    path 形如 /api/mailbox、/api/mailbox/<seat>、/api/mailbox/<seat>/ack
    （split('/') 后 parts = ['', 'api', 'mailbox', ...]，故索引从 parts[2] 起）。
    """
    parts = [p for p in path.split("/") if p]  # ['api','mailbox',...]
    try:
        if len(parts) < 2 or parts[0] != "api" or parts[1] != "mailbox":
            send_json({"ok": False, "error": "not_mailbox"}, 404)
            return
        rest = parts[2:]
        if rest and rest[0] == "charts" and len(rest) == 1 and method == "GET":
            send_json(charts(), 200)
            return
        if not rest and method == "GET":
            send_json(charts(), 200)
            return
        if len(rest) == 2 and rest[1] == "sent" and method == "GET":
            seat = rest[0]
            if seat not in KNOWN_SEATS:
                send_json({"ok": False, "error": "unknown_seat",
                           "known": KNOWN_SEATS}, 404)
                return
            box = _scan_seat(seat)
            send_json({"ok": True, "seat": seat, "sent": box["sent"]}, 200)
            return
        if len(rest) == 1 and method == "GET":
            seat = rest[0]
            if seat not in KNOWN_SEATS:
                send_json({"ok": False, "error": "unknown_seat",
                           "known": KNOWN_SEATS}, 404)
                return
            send_json(_scan_seat(seat, use_cache=True), 200)
            return
        if len(rest) == 1 and rest[0] == "inbound" and method == "POST":
            # 外部来信入桥（收向整合）：{mail_id, from, subject, body, ...}
            req = {}
            try:
                req = json.loads(body.decode("utf-8")) if body else {}
            except (ValueError, UnicodeDecodeError):
                send_json({"ok": False, "error": "bad_json"}, 400)
                return
            send_json(inbound(req), 200)
            return
        if len(rest) == 2 and rest[1] == "ack" and method == "POST":
            seat = rest[0]
            if seat not in KNOWN_SEATS:
                send_json({"ok": False, "error": "unknown_seat"}, 404)
                return
            req = {}
            try:
                req = json.loads(body.decode("utf-8")) if body else {}
            except (ValueError, UnicodeDecodeError):
                pass
            send_json(ack(seat, str(req.get("id") or ""),
                          str(req.get("note") or "")), 200)
            return
        send_json({"ok": False, "error": "bad_path"}, 404)
    except Exception as exc:  # noqa: BLE001
        send_json({"ok": False, "error": "mailbox_api_failed",
                   "detail": "%s: %s" % (type(exc).__name__,
                                         str(exc)[:200])}, 500)
