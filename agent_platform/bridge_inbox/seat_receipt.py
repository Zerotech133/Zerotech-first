# -*- coding: utf-8 -*-
"""bridge_inbox/seat_receipt.py —— 按席位路由的回执闭环工具（SOP §七 落地）。

与 osleg_consumer.py（离线合成自检骨架，answered_by=A0，只吃 synthetic）不同，
本工具面向真实回执闭环：
  scan    : 只读分诊（target/kind/source/账龄/回执策略）
  plan    : 生成消费计划（哪些件、哪个席位、什么动作），可审计
  run     : 执行——例行件落 processed+回执摘要；需答件落「待席位确认」草稿
  digest  : 消费台账视图（已回执/待确认/失败/超时催办候选）

纪律：
  received ≠ ack ≠ decided——本工具落 processed 只代表「该席位已受理回执」，
  不代表同意内容；answer 摘要如实标注 receipt_kind。
  失败关闭：任何断言失败即停，不凑绿。
  数据只搬不删：inbox→processed 移动是 gateway 既有语义，无删除。
"""
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

_PLATFORM = Path(__file__).resolve().parents[1]
if str(_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_PLATFORM))

from gateway import inbox_gateway  # noqa: E402

__all__ = ["scan", "plan", "run", "digest", "main"]

# ---------------------------------------------------------------- 常量
CONSUMER_DIRNAME = "seat_receipt"
LEDGER_SCHEMA = "seat-receipt-ledger/v1"
ANSWER_SCHEMA = "seat-receipt-answer/v1"
PLAN_SCHEMA = "seat-receipt-plan/v1"
RUN_SCHEMA = "seat-receipt-run/v1"
DIGEST_SCHEMA = "seat-receipt-digest/v1"
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# 生命周期例行源（处理制，不做正式 ACK 要求）
#
# 2026-12-02 AI1：新增 seat-receipt/remind 与 seat-receipt/remind-once。
#
# 背景（递归死锁）：tools/mailbox_digest.py 每日 09:00 给「有待回执件」的席位
# 生成一件催办工单，submit 时的 source 就是 "seat-receipt/remind"、
# kind="question"。而本函数原来的判定是：
#     L214  source in ROUTINE_SOURCES  → routine
#     L219  kind=="question" 且 source in ANSWER_SOURCES → needs_answer
#     L223  兜底 → needs_ack          ← 催办工单落到这里
# 于是催办工单自己进了 seat_receipt/pending_seat，"待回执件"里多出一件；
# 次日 digest 又看到它（它不在 payload.remind_msg_ids 里，因为那是「被催的原件」），
# 再生一件新的 → 每天 +1，永不清除。
#
# 实测 2026-12-02：pending_seat 共 722 件，其中 227 件（31.4%）是催办工单自己；
# 每个席位欠 7-9 件；AI1 有 4 条连续 4 天的催办链（11-26 / 11-30 / 12-01 / 12-02）。
#
# 判据：催办是「通知」，不是「提问」——按本文件 L41 原本的注释定义，
# 这类「不做正式 ACK 要求」的源就该归 routine。改 kind 没用（L223 是兜底）。
ROUTINE_SOURCES = (
    "preopen/daily_check",
    "preopen/daily_check_rescue",
    "hq-daily",
    "seat-receipt/remind",
    "seat-receipt/remind-once",
)
# 需要席位本人作答的问题件来源（正式 ACK/作答）
ANSWER_SOURCES = ("notify.outbox", "warroom")
STALE_HOURS = 72.0
KNOWN_SEATS = {
    "A0", "QA1", "DATA1", "ARCH1", "ACAD1", "D1", "INTEL0", "DEV1",
    "DSH_Lead", "DSH-Lead",
    # 2026-11-19：ANALYST1（马谡）已是 org.json 正式编制席位，此前漏登记导致
    # 其全部工单被判 review(unknown_target)，永远进不了回执闭环（三单滞留 inbox）。
    # 本轮只补本席；OSINT1 / A0A 同样漏登记，不在本轮授权范围，另行报备。
    "ANALYST1",
    # 2026-11-21: OSINT1 (Ma Liang) same-class omission as ANALYST1 above.
    # His two VID1 onboarding handoff cards were classified review(unknown_target)
    # and stuck in inbox forever, never reaching the receipt loop. A0A is still
    # out of scope this round; only OSINT1 is registered here.
    "OSINT1",
}


def _load_org_seats() -> set:
    """从 org.json 真源动态派生正式编制席位 id（2026-11-21）。

    背景：KNOWN_SEATS 硬编码白名单反复漏登记——先漏 ANALYST1、再漏 OSINT1，
    2026-11-21 一次性发现 80 件 review 涉及 60+ 个 org.json 在册席位
    （MAJUN1 马军 / MADAI1 马蛋 / A0A / XQ1 ... 全在内）。逐个补席位=打地鼠，
    故改为从编制真源派生；硬编码集合保留为 org.json 读不到时的兜底。

    失败关闭在此处取「保守不扩大」语义：org.json 缺失/损坏时返回空集，
    KNOWN_SEATS 退化为原硬编码兜底，绝不因真源故障把全部件判 review。
    """
    org_path = _PLATFORM / "registry" / "org.json"
    try:
        org = json.loads(org_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return set()
    found = set()

    def _walk(node):
        if isinstance(node, dict):
            for key, val in node.items():
                if key in ("agent_id", "seat") and isinstance(val, str):
                    if val and ID_RE.match(val):
                        found.add(val)
                _walk(val)
        elif isinstance(node, list):
            for val in node:
                _walk(val)

    _walk(org)
    # 与 mailbox_api._known_seats() 口径对齐：hr/<SEAT> 目录同样是编制真源；
    # 大小写归一（org 里可能登记 ZHAOYUN，件里写 zhaoyun）。
    hr_dir = _PLATFORM / "hr"
    try:
        for p in hr_dir.iterdir():
            if p.is_dir() and ID_RE.match(p.name):
                found.add(p.name)
                found.add(p.name.upper())
    except OSError:
        pass
    return found


# 编制真源派生的席位 ∪ 历史硬编码兜底（org.json 不可用时仍有兜底）
KNOWN_SEATS = KNOWN_SEATS | _load_org_seats()


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _payload_digest(payload: object) -> str:
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 路径
def _consumer_dir(root: Path) -> Path:
    return root / CONSUMER_DIRNAME


def _ledger_path(root: Path) -> Path:
    return _consumer_dir(root) / "ledger.json"


def _answers_dir(root: Path) -> Path:
    return _consumer_dir(root) / "answers"


def _pending_dir(root: Path) -> Path:
    return _consumer_dir(root) / "pending_seat"


def _require_store_root(store_root) -> Path:
    root = Path(store_root)
    if not root.exists() or not root.is_dir():
        raise ValueError("store root 不存在：%s" % root)
    return root.resolve()


def _read_json(path: Path):
    try:
        return json.loads(path.read_bytes()), None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)[:120]


def _atomic_write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def _load_ledger(root: Path) -> dict:
    path = _ledger_path(root)
    if not path.exists():
        return {"schema": LEDGER_SCHEMA, "entries": {}}
    data, err = _read_json(path)
    if err or not isinstance(data, dict) or "entries" not in data:
        raise ValueError("台账不可信（损坏）： %s" % err)
    return data


def _save_ledger(root: Path, ledger: dict) -> None:
    _atomic_write(_ledger_path(root), ledger)


def _append_step(entry: dict, name: str, **extra) -> None:
    step = {"at": _now_iso(), "step": name}
    step.update(extra)
    entry.setdefault("steps", []).append(step)


def _has_step(entry: dict, name: str) -> bool:
    return any(s.get("step") == name for s in entry.get("steps", []))


# ---------------------------------------------------------------- 分类
def _classify(path: Path, now_ts: float):
    """返回 (policy, item)。policy ∈ routine/needs_answer/needs_ack/review/protected/malformed"""
    rec, err = _read_json(path)
    if err or not isinstance(rec, dict):
        return "malformed", {"file": path.name, "reason": err or "not_object"}
    msg_id = str(rec.get("id") or "")
    pl = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
    target = str(pl.get("target") or rec.get("target") or "")
    kind = str(rec.get("kind") or pl.get("kind") or "")
    source = str(rec.get("source") or "")
    schema = str(pl.get("schema") or "")
    if not msg_id or not ID_RE.match(msg_id):
        return "malformed", {"file": path.name, "reason": "bad_id"}
    if str(rec.get("state") or "inbox") != "inbox":
        return "protected", {"file": path.name, "msg_id": msg_id,
                             "reason": "state_not_inbox"}
    if target not in KNOWN_SEATS:
        return "review", {"file": path.name, "msg_id": msg_id,
                          "reason": "unknown_target:%s" % target, "target": target}
    age_h = max(0.0, (now_ts - path.stat().st_mtime) / 3600.0)
    item = {
        "file": path.name,
        "msg_id": msg_id,
        "target": target,
        "kind": kind,
        "source": source,
        "schema": schema,
        "age_h": round(age_h, 1),
        "stale": age_h > STALE_HOURS,
        "title": str(pl.get("title") or "")[:80],
        "payload_digest": _payload_digest(pl),
    }
    if source.startswith(ROUTINE_SOURCES):
        item["policy"] = "routine"
        return "routine", item
    # 2026-11-19：组织裁定类 question 同样要求席位本人作答，不能降成普通
    # needs_ack（更不能当 routine 直接消费）。received ≠ ack ≠ decided 不变。
    if kind == "question" and (source in ANSWER_SOURCES
                               or source.startswith("org-ruling/")):
        item["policy"] = "needs_answer"
        return "needs_answer", item
    return "needs_ack", item


def scan(store_root) -> dict:
    root = _require_store_root(store_root)
    now_ts = time.time()
    out = {"schema": PLAN_SCHEMA, "mode": "scan", "ok": True,
           "read_only": True, "store_root": str(root),
           "generated_at": _now_iso(), "total": 0,
           "routine": [], "needs_answer": [], "needs_ack": [],
           "review": [], "protected": [], "malformed": []}
    inbox = root / "inbox"
    if not inbox.is_dir():
        out["ok"] = False
        out["error"] = "no inbox dir"
        return out
    for path in sorted(inbox.glob("*.json")):
        policy, item = _classify(path, now_ts)
        out["total"] += 1
        out[policy].append(item)
    return out


def plan(store_root) -> dict:
    s = scan(store_root)
    ledger = _load_ledger(_require_store_root(store_root))
    # 2026-11-26：waiting_seat 也是终态——needs_* 草稿只需落一次，
    # 之后由席位本人 ACK 或催办链处理。定时 run 反复 plan 出来会刷新
    # waiting_since（催办链 age_h 永久归零）+ 追加僵尸 step（ledger 膨胀）。
    done_ids = {mid for mid, e in ledger["entries"].items()
                if e.get("status") in ("done", "waiting_seat")}
    p = {"schema": PLAN_SCHEMA, "mode": "plan", "ok": s["ok"],
         "store_root": s["store_root"], "generated_at": _now_iso(),
         "actions": []}
    for policy in ("routine", "needs_ack", "needs_answer"):
        for item in s[policy]:
            if item["msg_id"] in done_ids:
                continue
            p["actions"].append({
                "msg_id": item["msg_id"], "target": item["target"],
                "policy": policy, "action": (
                    "process+receipt" if policy == "routine"
                    else "draft_pending_seat_ack"),
                "stale": item.get("stale", False),
                "age_h": item.get("age_h"),
                "title": item.get("title", ""),
                "kind": item.get("kind", ""),
                "source": item.get("source", ""),
                "schema": item.get("schema", ""),
                "payload_digest": item.get("payload_digest", ""),
            })
    p["count"] = len(p["actions"])
    return p


# ---------------------------------------------------------------- 执行
def _receipt_kind(policy: str) -> str:
    return {"routine": "processed_no_ack_required",
            "needs_ack": "pending_seat_ack",
            "needs_answer": "pending_seat_answer"}[policy]


def _ensure_answer_doc(root: Path, item: dict, policy: str) -> str:
    """落回执摘要：例行=已处理；needs_* = 待席位确认草稿（不冒充同意）。"""
    answers = _answers_dir(root)
    path = answers / ("%s.json" % item["msg_id"])
    rk = _receipt_kind(policy)
    if path.exists():
        doc, err = _read_json(path)
        if err or doc.get("msg_id") != item["msg_id"]:
            raise ValueError("answer 绑定冲突：%s" % item["msg_id"])
        return str(doc.get("answer_ref") or "")
    answer_ref = "seat_receipt:%s:%s" % (item["msg_id"], rk)
    doc = {
        "schema": ANSWER_SCHEMA, "msg_id": item["msg_id"],
        "kind": item["kind"], "source": item["source"],
        "target_seat": item["target"], "title": item.get("title", ""),
        "payload_digest": item["payload_digest"],
        "receipt_kind": rk,
        "answered_by": item["target"],          # 回执主体=目标席位，非 A0
        "synthetic": False,
        "sent": False,
        "note": ("例行运维通知：已按处理制受理，无需正式 ACK"
                 if policy == "routine"
                 else "草稿：待席位本人确认/作答；received ≠ ack ≠ decided"),
        "created_at": _now_iso(),
    }
    _atomic_write(path, doc)
    return answer_ref


def _pending_doc(root: Path, item: dict, answer_ref: str) -> Path:
    """needs_* 件：在 pending_seat/ 落待确认清单（不 state 翻转）。"""
    pdir = _pending_dir(root)
    path = pdir / ("%s.json" % item["msg_id"])
    if path.exists():
        return path
    doc = dict(item)
    doc.update({
        "schema": "seat-receipt-pending/v1",
        "answer_ref": answer_ref,
        "waiting_since": _now_iso(),
        "stale_over_72h": bool(item.get("stale")),
        "note": "待席位本人 ACK/作答；超时进催办链（SOP §七.2-3）",
    })
    _atomic_write(path, doc)
    return path


def _consume_one(root: Path, item: dict, ledger: dict, dry: bool) -> dict:
    msg_id = item["msg_id"]
    entry = ledger["entries"].get(msg_id)
    # 2026-11-26：done 与 waiting_seat 均为终态。重复 --apply 不得重建草稿
    # 或刷新 waiting_since（后者会让 digest 的 72h 催办链永久失效）。
    if entry and entry.get("status") in ("done", "waiting_seat"):
        return {"msg_id": msg_id, "status": "already_done"}
    policy = item["policy"]
    action = "process+receipt" if policy == "routine" else "draft_pending_seat"
    result = {"msg_id": msg_id, "target": item["target"], "policy": policy,
              "action": action, "dry_run": dry}
    if dry:
        return result
    if entry is None:
        entry = {"msg_id": msg_id, "target": item["target"], "kind": item["kind"],
                 "source": item["source"], "policy": policy,
                 "payload_digest": item["payload_digest"],
                 "status": "claimed", "claimed_at": _now_iso(), "steps": []}
        ledger["entries"][msg_id] = entry
        _append_step(entry, "claimed")
        _save_ledger(root, ledger)
    # 回执摘要先行（answer_ref 指向真实证据文件）
    answer_ref = _ensure_answer_doc(root, item, policy)
    _append_step(entry, "answer_prepared", answer_ref=answer_ref,
                 receipt_kind=_receipt_kind(policy))
    _save_ledger(root, ledger)
    # routine：直接 consume+deliver（gateway 语义：inbox→processed 移动）
    # needs_*：不打 processed（待席位本人），只落 pending 草稿
    if policy == "routine":
        inbox_gateway.set_store(root)
        env = inbox_gateway.consume(
            msg_id, answered_by=item["target"], answer_ref=answer_ref)
        if not env.get("ok") or (env.get("data") or {}).get("state") != "processed":
            entry["status"] = "failed"
            entry["last_error"] = "consume_failed:%s" % json.dumps(
                env.get("error") or env.get("data"), ensure_ascii=False)[:160]
            _append_step(entry, "failed", error=entry["last_error"])
            _save_ledger(root, ledger)
            return {"msg_id": msg_id, "status": "failed",
                    "error": entry["last_error"]}
        _append_step(entry, "answered", answered_by=item["target"])
        env = inbox_gateway.deliver(
            msg_id, channel="seat_receipt", delivered_ref=answer_ref)
        if not env.get("ok"):
            entry["status"] = "failed"
            entry["last_error"] = "deliver_failed"
            _append_step(entry, "failed", error=entry["last_error"])
            _save_ledger(root, ledger)
            return {"msg_id": msg_id, "status": "failed",
                    "error": entry["last_error"]}
        _append_step(entry, "delivered", channel="seat_receipt")
        entry["status"] = "done"
        entry["done_at"] = _now_iso()
        _save_ledger(root, ledger)
        result["status"] = "done_receipt"
        return result
    # needs_*：草稿 + pending，state 保持 inbox（真回执留给席位本人）
    _pending_doc(root, item, answer_ref)
    _append_step(entry, "pending_seat_doc_dropped", answer_ref=answer_ref)
    entry["status"] = "waiting_seat"
    entry["waiting_since"] = _now_iso()
    _save_ledger(root, ledger)
    result["status"] = "waiting_seat"
    return result


def run(store_root, limit=None, dry=True, policies=None, ids=None) -> dict:
    """ids 为 msg_id 白名单；给定时只回执这些件，避免连带处理同 inbox 其它单。"""
    root = _require_store_root(store_root)
    p = plan(root)
    ledger = _load_ledger(root)
    allowed = set(policies or ("routine", "needs_ack", "needs_answer"))
    wanted = set(ids) if ids else None
    out = {"schema": RUN_SCHEMA, "mode": "dry_run" if dry else "run",
           "ok": True, "store_root": str(root),
           "started_at": _now_iso(), "results": [], "skipped": 0}
    n = 0
    for act in p["actions"]:
        pol = act["policy"]
        if pol not in allowed or (wanted is not None
                                  and act["msg_id"] not in wanted):
            out["skipped"] += 1
            continue
        if limit is not None and n >= limit:
            break
        item = {"msg_id": act["msg_id"], "target": act["target"],
                "policy": pol, "kind": act.get("kind", ""),
                "source": act.get("source", ""),
                "payload_digest": act.get("payload_digest", ""),
                "stale": act.get("stale", False),
                "title": act.get("title", ""), "age_h": act.get("age_h")}
        out["results"].append(_consume_one(root, item, ledger, dry))
        n += 1
    # 2026-11-19：dry-run 必须真只读；此前无条件 _save_ledger 会凭空建空台账。
    if not dry:
        _save_ledger(root, ledger)
    out["count"] = len(out["results"])
    return out


# ---------------------------------------------------------------- 催办与视图
def digest(store_root) -> dict:
    root = _require_store_root(store_root)
    ledger = _load_ledger(root)
    pend = _pending_dir(root)
    pending = []
    if pend.is_dir():
        for path in sorted(pend.glob("*.json")):
            doc, err = _read_json(path)
            if err:
                continue
            doc["_file"] = path.name
            pending.append(doc)
    now_ts = time.time()
    by_status = {}
    for e in ledger["entries"].values():
        by_status[e.get("status", "?")] = by_status.get(e.get("status", "?"), 0) + 1
    remind = []
    for doc in pending:
        ws = doc.get("waiting_since") or ""
        age_h = 0.0
        if ws:
            try:
                dt = datetime.strptime(ws, "%Y-%m-%dT%H:%M:%SZ").replace(
                    tzinfo=timezone.utc)
                age_h = (now_ts - dt.timestamp()) / 3600.0
            except ValueError:
                pass
        if age_h > STALE_HOURS or doc.get("stale_over_72h"):
            remind.append({"msg_id": doc.get("msg_id"), "target": doc.get("target"),
                           "title": doc.get("title", ""), "waiting_since": ws,
                           "age_h": round(age_h, 1),
                           "action": "remind_once_then_escalate_A0"})
    return {"schema": DIGEST_SCHEMA, "ok": True,
            "store_root": str(root), "generated_at": _now_iso(),
            "ledger_status": by_status, "pending_count": len(pending),
            "remind_list": remind,
            "note": "催办链：先提醒一次留痕；仍未回执逐案上行 A0（SOP §七.2-3）"}


# ---------------------------------------------------------------- CLI
def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="按席位路由的回执闭环工具")
    ap.add_argument("--root", default=str(_PLATFORM / "bridge_inbox"))
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--digest", action="store_true")
    ap.add_argument("--dry", action="store_true", default=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--policy", default=None,
                    help="逗号分隔：routine,needs_ack,needs_answer")
    ap.add_argument("--ids", default=None,
                    help="逗号分隔的 msg_id 白名单，只回执这些件")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    policies = args.policy.split(",") if args.policy else None
    ids = args.ids.split(",") if args.ids else None
    if args.scan:
        res = scan(args.root)
    elif args.plan:
        res = plan(args.root)
    elif args.run:
        res = run(args.root, limit=args.limit, dry=not args.apply,
                  policies=policies, ids=ids)
    elif args.digest:
        res = digest(args.root)
    else:
        print("须指定 --scan/--plan/--run/--digest 之一", file=sys.stderr)
        return 2
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print("WROTE %s" % args.out)
    else:
        print(text)
    return 0 if res.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
