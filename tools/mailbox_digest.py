# -*- coding: utf-8 -*-
"""tools/mailbox_digest.py —— 军团邮箱每日催办 digest（AGENT-MAILBOX v1 配套）。

由 LegionScheduler 经 legion_scheduler.py 的 @local: 分支每日 09:00 调起；
也可手动：python tools/mailbox_digest.py

幂等设计（不依赖外部状态清单）：
  - last_run_date 记于 agent_platform/data/mailbox_digest_state.json，当日已跑即退出；
  - 催办去重从真源派生：扫 inbox/processed 中全部 source=seat-receipt/remind
    （含 remind-*）件的 remind_msg_ids 并集——已催过的 msg_id 永不再催；
  - 催办对象：seat_receipt/pending_seat/ 中 waiting 且未被催过的件，
    按席位聚合，一席一单（SOP §七.2-3：提醒一次留痕，再不回执上行 A0，
    不自动结算、不默认接受）。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

_PLATFORM = Path(__file__).resolve().parents[1]
_AP = _PLATFORM / "agent_platform"
for p in (str(_PLATFORM), str(_AP)):
    if p not in sys.path:
        sys.path.insert(0, p)

from gateway import inbox_gateway  # noqa: E402

STORE = _AP / "bridge_inbox"
STATE = _AP / "data" / "mailbox_digest_state.json"
REMIND_SOURCES = ("seat-receipt/remind", "seat-receipt/remind-once")


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _already_ran_today() -> bool:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))["last_run_date"] == _today()
    except Exception:  # noqa: BLE001
        return False


def _mark_ran(summary: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps({
        "last_run_date": _today(),
        "last_summary": summary,
    }, ensure_ascii=False, indent=1), encoding="utf-8")


def _reminded_ids() -> set:
    """真源派生：全部催办件（含待处理与已处理）记过的 msg_id 并集。"""
    ids: set = set()
    for sub in ("inbox", "processed"):
        d = STORE / sub
        if not d.is_dir():
            continue
        for path in d.glob("*.json"):
            try:
                rec = json.loads(path.read_bytes())
            except Exception:  # noqa: BLE001
                continue
            if str(rec.get("source") or "") in REMIND_SOURCES:
                pl = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
                for mid in pl.get("remind_msg_ids") or []:
                    ids.add(str(mid))
    return ids


def _pending_by_seat() -> dict:
    """seat_receipt/pending_seat/ 中 state 仍为 inbox 的待回执件（按席位聚合）。

    只催仍在 inbox 的件（已被席位 ACK/处理的件状态翻转后不再催）。
    """
    pend = STORE / "seat_receipt" / "pending_seat"
    inbox_ids = {p.stem for p in (STORE / "inbox").glob("*.json")} \
        if (STORE / "inbox").is_dir() else set()
    by: dict = {}
    if not pend.is_dir():
        return by
    for path in sorted(pend.glob("*.json")):
        try:
            doc = json.loads(path.read_bytes())
        except Exception:  # noqa: BLE001
            continue
        mid = str(doc.get("msg_id") or path.stem)
        if mid not in inbox_ids:
            continue  # 已处理/已消失，不再催
        seat = str(doc.get("target") or "")
        if not seat:
            continue
        by.setdefault(seat, []).append({
            "msg_id": mid,
            "title": str(doc.get("title") or "")[:60],
            "mtime": path.stat().st_mtime,
        })
    return by


def run(dry: bool = False) -> dict:
    if _already_ran_today() and not dry:
        return {"ok": True, "skipped": "already_ran_today", "date": _today()}
    inbox_gateway.set_store(STORE)
    done = _reminded_ids()
    by_seat = _pending_by_seat()
    fired, results = [], []
    for seat, items in sorted(by_seat.items()):
        fresh = [i for i in items if i["msg_id"] not in done]
        if not fresh:
            continue
        payload = {
            "schema": "hq/internal_notify/v1",
            "target": seat,
            "title": "[每日催办] %s：%d 件待回执（digest %s）" % (
                seat, len(fresh), _today()),
            "body": (
                "每日 digest：你有 %d 件 bridge 通知待回执（此前未催或新增）。"
                "请到军团邮箱（/agent-mailbox）或按 SOP §七.1 逐件显式 ACK。"
                "每件仅催一次并留痕；持续未回执将逐案上行 A0（§七.3），"
                "不自动结算、不默认接受。" % len(fresh)
            ),
            "origin_kind": "receipt_reminder",
            "remind_count": len(fresh),
            "remind_msg_ids": [i["msg_id"] for i in fresh],
        }
        if dry:
            results.append({"seat": seat, "would_remind": len(fresh)})
            continue
        # ── 24h 超时升级判定（SNP 汇报链第一层，2026-11-21）──
        # 工单年龄=now - inbox mtime；超 24h 且未回执 → 标记 escalate，
        # digest 汇总后单独推 A0 飞书（zb_notify 旁路，不阻塞主流程）。
        now = time.time()
        overdue = [i for i in fresh if now - i.get("mtime", now) > 86400]
        env = inbox_gateway.submit(
            payload=payload,
            source="seat-receipt/remind",
            kind="question",
            idempotency_key="digest-%s-%s" % (seat, _today()),
        )
        ok = bool(env.get("ok"))
        mid = (env.get("data") or {}).get("id") or ""
        results.append({"seat": seat, "reminded": len(fresh),
                        "submit_ok": ok, "msg_id": mid,
                        "overdue_24h": len(overdue)})
        if ok:
            fired.append(seat)
    summary = {
        "date": _today(), "seats_reminded": fired,
        "results": results,
        "pending_seats_seen": sorted(by_seat.keys()),
    }
    if not dry:
        _mark_ran(summary)
        # ── 24h 超时升级 → A0 飞书（第一层纪律的执行面，2026-11-21）──
        escal = [(r["seat"], r["overdue_24h"]) for r in results
                 if r.get("overdue_24h")]
        if escal:
            try:
                sys.path.insert(0, str(_PLATFORM))
                from tools import zb_notify  # noqa: WPS433
                lines = ["%s 席 %d 件超 24h 未回执" % (s, n) for s, n in escal]
                zb2 = zb_notify.send(
                    "[汇报链超时] %s" % _today(),
                    "\\n".join(lines)
                    + "\\n——超时件将计入席位响应台账；连续两日超时建议 A0 约谈该席。")
                summary["escalation_notify"] = {
                    k: zb2.get(k) for k in ("ok", "mode")}
            except Exception as exc:  # noqa: BLE001
                summary["escalation_notify"] = {"ok": False,
                                                "detail": str(exc)[:100]}
        # 跨地通知（路径 A 旁路）：有席位被催才发；失败不阻塞
        if fired:
            try:
                sys.path.insert(0, str(_PLATFORM))
                from tools import zb_notify  # noqa: WPS433
                zb = zb_notify.send(
                    "[军团邮箱 digest] %s" % _today(),
                    "待回执催办已投：%s（共 %d 席位）。详见 /agent-mailbox"
                    % ("、".join(fired), len(fired)))
                summary["cross_site_notify"] = {
                    k: zb.get(k) for k in ("ok", "skipped", "mode", "detail")}
            except Exception as exc:  # noqa: BLE001
                summary["cross_site_notify"] = {"ok": False,
                                                "detail": str(exc)[:100]}
    return {"ok": True, **summary}


def main(argv=None) -> int:
    dry = "--dry" in (argv or sys.argv[1:])
    print(json.dumps(run(dry=dry), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
