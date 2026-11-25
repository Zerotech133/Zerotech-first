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
import os
import re
import sys
import uuid
from datetime import datetime, timezone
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

# ── 2026-11-24 补齐：测试期望的三个席位判定函数 ─────────────────────────
# 背景：agent_platform/tests/test_mailbox_autoanswer.py（11-22 引入）调用了
#   _seat_ok() / _known_seats() / _seat_known()
# 但 mailbox_api.py 从未提供这三个函数（git log -S 查无历史），
# 导致 4+ 个测试全部 AttributeError。测试表达的是合理契约，故补实现而不是删测试。
# 三个函数的分工（测试里有专门断言钉死这条边界）：
#   _seat_ok      只校验【标识符格式】：字母开头、≤32 位、仅 [A-Za-z0-9_.-]
#                 -> 对「格式合法但编制里不存在」的 NOPE 返回 True
#   _known_seats  返回【完整席位表】：静态 KNOWN_SEATS ∪ agent_platform/hr/ ∪ ~/.hermes/profiles/
#   _seat_known   才是真正的【编制闸】：strip 后必须在完整席位表内
_SEAT_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.\-]{0,31}$")
_known_seats_cache: dict = {"key": None, "seats": set()}


def _seat_ok(seat: object) -> bool:
    """标识符格式闸（不是编制闸）。首尾空白先 strip。"""
    if not isinstance(seat, str):
        return False
    return bool(_SEAT_ID_RE.match(seat.strip()))


def _known_seats() -> set:
    """完整席位表：静态 KNOWN_SEATS ∪ hr/ ∪ profiles/（含大小写两种形态）。

    缓存键用 hr/ 与 profiles/ 的目录 mtime+数量，任一变化即失效。
    profiles 目录名是小写（如 zhaoyun），而编制里惯用大写（ZHAOYUN），
    故每个 profile 名同时收录原名与 upper()。
    """
    hr = _PLATFORM / "hr"
    pf = Path.home() / ".hermes" / "profiles"
    key = []
    for d in (hr, pf):
        try:
            st = d.stat()
            key.append((str(d), st.st_mtime_ns, len([x for x in d.iterdir() if x.is_dir()])))
        except OSError:
            key.append((str(d), None, 0))
    key = tuple(key)
    if _known_seats_cache["key"] == key and _known_seats_cache["seats"]:
        return set(_known_seats_cache["seats"])

    seats = set(KNOWN_SEATS)
    for d, upper in ((hr, True), (pf, False)):
        try:
            for p in d.iterdir():
                if not p.is_dir():
                    continue
                seats.add(p.name)
                if not upper:          # profiles 是小写，补大写形态
                    seats.add(p.name.upper())
        except OSError:
            continue
    _known_seats_cache["key"] = key
    _known_seats_cache["seats"] = set(seats)
    return seats


# 2026-11-24 补齐：_origin_seat_of（测试 L242-286 的完整契约）
# 用途：从 rec.payload.actor 解析「原始席位」，回信按这个投递。
# 规则顺序（顺序本身是契约，测试里有回归锁）：
#   1 缺 payload/actor、非字符串、strip 后空          -> ""
#   2 别名 lead/LEAD/Team-Lead/the-lead               -> "DSH_Lead"
#   3 原文命中完整席位表                              -> 原样返回（大小写保留！
#      dev1 与 DEV1 同时在表里时各返各的，不归一，否则回信投不进）
#   4 非原文命中但首段（"-" 前）命中完整席位表         -> 返回首段
#      （zhaoyun-outbox -> zhaoyun；而 houfeng-preopen 本身就在表里，走规则 3 不截断）
#   5 其余                                            -> ""（宁可不投，也不瞎投）
_ALIAS_TO_DSH_LEAD = ("lead",)


def _origin_seat_of(rec: dict) -> str:
    if not isinstance(rec, dict):
        return ""
    payload = rec.get("payload")
    if not isinstance(payload, dict):
        return ""
    actor = payload.get("actor")
    if not isinstance(actor, str):
        return ""
    s = actor.strip()
    if not s:
        return ""
    low = s.lower()
    if low in _ALIAS_TO_DSH_LEAD or low.endswith("-lead"):
        return "DSH_Lead"
    seats = _known_seats()
    if s in seats:
        return s
    head = s.split("-", 1)[0]
    if head and head in seats:
        return head
    return ""


def _seat_known(seat: object) -> bool:
    """编制闸：seat 必须属于完整席位表。与 _seat_ok 的区别见上方注释。"""
    if not isinstance(seat, str):
        return False
    s = seat.strip()
    if not s:
        return False
    return s in _known_seats()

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


def _write_answer_doc(msg_id: str, seat: str, answer: str) -> bool:
    """把 AI 代答正文落进 seat_receipt/answers/<id>.json（幂等，首次获胜）。

    修复背景（2026-11-26 代码审查）：
      tools/mailbox_autoanswer.py 调 ack(..., answer=正文)，但旧 ack 签名无
      answer 参数 → 真 --run 必抛 TypeError；且即便不抛，也不写 answer_text，
      导致 autoanswer.already_answered() 永远判 False、同件重复作答。
    纪律：answer 只是「代答待复核」，不冒充席位本人决定（answered_by 仍记为
    seat 的 ACK 主体，正文自带 [AI 代答·待复核] 前缀由调用方负责）；sent=True
    仅表示「答复已落盘」，须与 answer_text 同时出现才算已答。
    """
    if not isinstance(answer, str) or not answer.strip():
        return False
    path = STORE / "seat_receipt" / "answers" / ("%s.json" % msg_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        doc, err = _load_json(path)
        if err or not isinstance(doc, dict):
            return False  # 草稿损坏 → 失败关闭，不覆盖
        if str(doc.get("answer_text") or "").strip():
            return False  # 已有正文 → 首次获胜，不改写
    else:
        doc = {
            "schema": "seat-receipt-answer/v1",
            "msg_id": msg_id,
            "kind": "question",
            "source": "notify.outbox",
            "target_seat": seat,
            "title": "",
            "payload_digest": "",
            "receipt_kind": "pending_seat_answer",
            "created_at": "",
        }
    doc["answer_text"] = answer[:4000]
    doc["sent"] = True
    doc["answered_by"] = seat
    doc["answered_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp = path.with_name(".%s.tmp-%s" % (path.name, uuid.uuid4().hex[:8]))
    try:
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return True


def ack(seat: str, msg_id: str, note: str = "", answer: str = "") -> dict:
    """席位本人 ACK 一封待办信：走 gateway.consume（inbox→processed）。

    answer 非空时额外把代答正文落进 answers/<id>.json（幂等），供
    mailbox_autoanswer.already_answered() 识别；不传 answer 时行为与旧版一致。
    """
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
    answer_recorded = _write_answer_doc(msg_id, seat, answer)
    return {
        "ok": True, "id": msg_id, "state": "processed",
        "answered_by": seat, "answer_ref": answer_ref,
        "deliver_ok": ok2,
        "answer_recorded": answer_recorded,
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
