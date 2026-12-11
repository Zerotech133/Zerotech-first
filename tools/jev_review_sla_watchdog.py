# -*- coding: utf-8 -*-
"""tools/jev_review_sla_watchdog.py —— JEV 人工复核队列 SLA 看门狗（INTEL0-PR-20261211-01 WP1）。

职责（立项单 §WP1）：
  只读扫描 news_collector/news.db 的 jev_review_queue（status='pending'），
  按queued_at 计龄：
    - D+5（>=5 整天未处理）→ 预警：军团邮箱投 INTEL0（队列责任席）；
    - D+7（>=7 整天未处理）→ 升级：zb_notify 旁路推 A0（不阻塞主流程）。
  每日一次（state 文件幂等），可 --dry 预演、--force 强制重跑。

纪律：
  - 只读不写库（URI mode=ro）；不改 status/decision/note —— SLA 判定不污染队列。
  - fail-visible：任何异常打到 stderr 并 exit 1，绝不静默吞错。
  - 队列根不硬编码：Path(__file__).resolve().parents[1]，JEV_DB 环境变量可强制覆盖。
  - 通知复用既有通道：inbox_gateway.submit（schema hq/internal_notify/v1）+
    tools/zb_notify.send（A0 飞书旁路，与 tools/mailbox_digest.py 同款）。

计划任务：JevReviewSlaWatchdog（每日 09:30，pythonw，同 LegionMailboxSync15 模式）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

_PLATFORM = Path(__file__).resolve().parents[1]
_AP = _PLATFORM / "agent_platform"
for _p in (str(_PLATFORM), str(_AP)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from gateway import inbox_gateway  # noqa: E402

REPO = _PLATFORM
DB_DEFAULT = REPO / "news_collector" / "news.db"
STATE = _AP / "data" / "jev_review_sla_state.json"

WARN_DAYS = 5    # D+5 预警
ESCALATE_DAYS = 7  # D+7 升级 A0
QUEUE_OWNER = "INTEL0"  # 队列责任席（马超），预警投递对象
ESCALATION_TARGET = "A0"  # 升级对象（老田），走 zb_notify 飞书旁路

# legacy_manual_queue 由 WP3 隔离预分类消费中：SLA 计龄照常如实报告（不豁免），
# 但在通知正文中注明处置通道，避免 A0 误判为无人认领。
CHANNEL_NOTE = {
    "legacy_manual_queue": "（WP3 预分类消费中：20261211 立项单 INTEL0-PR-20261211-01）",
}


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _db_path() -> Path:
    env = os.environ.get("JEV_DB", "").strip()
    return Path(env) if env else DB_DEFAULT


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


def scan_pending(db_path: Path) -> dict:
    """只读扫描 pending 队列并按 SLA 分档。返回 {by_type, warn, escalate, total}。

    计龄口径：age_days = (now - queued_at) 的整天数（floor）。queued_at 缺失/畸形
    的行单独计入 unparseable，fail-visible 不混入正常分档。
    """
    conn = sqlite3.connect("file:%s?mode=ro" % db_path.as_posix(), uri=True)
    try:
        rows = conn.execute(
            "SELECT id, review_type, queued_at, note FROM jev_review_queue "
            "WHERE status='pending' ORDER BY queued_at"
        ).fetchall()
    finally:
        conn.close()
    now = time.time()
    by_type: dict = {}
    warn, escalate = [], []
    unparseable = []
    for rid, rtype, queued_at, note in rows:
        rtype = str(rtype or "unknown")
        t = by_type.setdefault(rtype, {"total": 0, "warn": 0, "escalate": 0,
                                       "oldest_queued_at": None, "oldest_age_days": None})
        t["total"] += 1
        try:
            q = datetime.strptime(str(queued_at).strip()[:19], "%Y-%m-%d %H:%M:%S")
            age_days = int((now - q.timestamp()) // 86400)
        except Exception:  # noqa: BLE001
            unparseable.append({"id": rid, "queued_at": queued_at})
            continue
        if t["oldest_queued_at"] is None or str(queued_at) < t["oldest_queued_at"]:
            t["oldest_queued_at"] = str(queued_at)
            t["oldest_age_days"] = age_days
        item = {"id": rid, "review_type": rtype, "queued_at": str(queued_at),
                "age_days": age_days, "note": (note or "")[:80]}
        if age_days >= ESCALATE_DAYS:
            escalate.append(item)
            t["escalate"] += 1
        elif age_days >= WARN_DAYS:
            warn.append(item)
            t["warn"] += 1
    return {"by_type": by_type, "warn": warn, "escalate": escalate,
            "unparseable": unparseable,
            "total_pending": len(rows)}


def _notify_owner(scan: dict, dry: bool) -> dict:
    """D+5 预警 → 军团邮箱投 INTEL0。零预警时不投（不制造空信）。"""
    warn = scan["warn"]
    if not warn:
        return {"ok": True, "skipped": "no_warn_items"}
    ids = [w["id"] for w in warn]
    body_lines = ["%d 条 pending 超 D+%d 未处理（前 20 条）：" % (len(ids), WARN_DAYS)]
    for w in warn[:20]:
        body_lines.append("- %s | %s | 入队 %s | 已 %d 天" % (
            w["id"], w["review_type"], w["queued_at"], w["age_days"]))
    if len(ids) > 20:
        body_lines.append("……其余 %d 条详见基线报告与队列。" % (len(ids) - 20))
    payload = {
        "schema": "hq/internal_notify/v1",
        "target": QUEUE_OWNER,
        "title": "[SLA预警] 复核队列 %d 条超 D+%d（%s）" % (len(ids), WARN_DAYS, _today()),
        "body": "\n".join(body_lines),
        "origin_kind": "jev_review_sla_warn",
        "sla_warn_ids": ids,
    }
    if dry:
        return {"ok": True, "dry": True, "would_notify": QUEUE_OWNER, "count": len(ids)}
    env = inbox_gateway.submit(
        payload=payload,
        source="jev-sla/remind",
        kind="question",
        idempotency_key="jevsla-%s-%s" % (QUEUE_OWNER, _today()),
    )
    return {"ok": bool(env.get("ok")),
            "msg_id": (env.get("data") or {}).get("id") or "",
            "count": len(ids)}


def _escalate_a0(scan: dict, dry: bool) -> dict:
    """D+7 升级 → zb_notify 飞书旁路推 A0。零升级时不发。"""
    esc = scan["escalate"]
    if not esc:
        return {"ok": True, "skipped": "no_escalate_items"}
    by_type: dict = {}
    for e in esc:
        by_type.setdefault(e["review_type"], []).append(e)
    lines = []
    for rtype, items in sorted(by_type.items(), key=lambda kv: -len(kv[1])):
        channel = CHANNEL_NOTE.get(rtype, "")
        lines.append("%s：%d 条超 D+%d（最早入队 %s，最长 %d 天）%s" % (
            rtype, len(items), ESCALATE_DAYS,
            min(i["queued_at"] for i in items),
            max(i["age_days"] for i in items), channel))
    title = "[复核队列SLA超期] %s：%d 条超 D+%d" % (_today(), len(esc), ESCALATE_DAYS)
    body = "\n".join(lines) + "\n——按 INTEL0-PR-20261211-01 SLA 口径升级 A0。"
    if dry:
        return {"ok": True, "dry": True, "would_escalate": len(esc)}
    sys.path.insert(0, str(_PLATFORM))
    from tools import zb_notify  # noqa: WPS433
    zb = zb_notify.send(title, body)
    return {"ok": bool(zb.get("ok")), "mode": zb.get("mode"), "count": len(esc)}


def run(dry: bool = False, force: bool = False) -> dict:
    if _already_ran_today() and not dry and not force:
        return {"ok": True, "skipped": "already_ran_today", "date": _today()}
    db_path = _db_path()
    if not db_path.exists():
        raise FileNotFoundError("queue db not found: %s" % db_path)
    scan = scan_pending(db_path)
    owner_res = _notify_owner(scan, dry=dry)
    esc_res = _escalate_a0(scan, dry=dry)
    summary = {
        "date": _today(),
        "db": str(db_path),
        "total_pending": scan["total_pending"],
        "by_type": scan["by_type"],
        "warn_count": len(scan["warn"]),
        "escalate_count": len(scan["escalate"]),
        "unparseable_count": len(scan["unparseable"]),
        "owner_notify": owner_res,
        "a0_escalation": esc_res,
        "sla_policy": {"warn_days": WARN_DAYS, "escalate_days": ESCALATE_DAYS,
                       "owner": QUEUE_OWNER, "escalation_target": ESCALATION_TARGET},
    }
    if not dry:
        _mark_ran(summary)
    return summary


def main(argv=None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    dry = "--dry" in args
    force = "--force" in args
    try:
        out = run(dry=dry, force=force)
    except Exception:
        traceback.print_exc()
        print("jev_review_sla_watchdog: FAILED (fail-visible)", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
