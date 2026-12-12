# -*- coding: utf-8 -*-
"""zhuge_challenge_dispose.py — 质询卡 open 卡逐张处置（重派 / 作废 / 升级）（2026-12-12 L1-2）。

## 为什么需要它

`work/zhuge_challenge/cards.jsonl` 里 58 张卡：owner 本人答复 0 张、他人代答 39、
从未答复 19。老田的闭环定义是「owner 本人答复」，代答与作废都不算 —— 所以这 19 张
不能靠 `emit` 的 SYSTEM:TTL 批量 supersede 了事（那是静默作废，没有逐张理由），
必须逐张给出三选一处置，并把处置作为**新事件追加**进账本（历史行一行不改）。

## 判据（本文件只用这两条，不臆测）

1) **源任务状态**（决定能不能作废）—— 只读取证：
   - `.worktrees/tasks.json` 里有原始键且状态在用 → 源在场；
   - 只有 `<KEY>-aborted-<hhmmss>` 变体 → 源已离场（作废有据，理由里写 abort_reason 原文）；
   - `~/.hermes/kanban.db` 的 tasks 里有该 id 且 done/archived → 源已完成（问题无对象）。
2) **停滞判据**（决定要不要升级，等价替代尚未产出的 t4 `stalled[]`）：
   (a) 卡的 open 天数 ≥ 7；
   (b) 该卡 owner 最近 7 天在 kanban `task_runs` 里没有任何 run。
   两条同时满足 = 停止工作（stalled）。注意：停滞**不作废卡**，只用于判断「该重派还是该升级」。

处置规则（按序，第一个命中即用）：
   R1 源已离场/已完成/已关闭          → void      （作废，理由写明源任务离场证据）
   R2 源在场，但卡面 owner ≠ 源账本 owner（含会议伪责任人）→ reassign（重派给源真 owner）
   R3 源在场且 owner 一致、本人未答       → escalate（交给该卡的 escalate_to / 主管）

## 纪律

- 账本**只 append**：本脚本只调 `zhuge_challenge.append_events`，不读改写、不删行。
- 幂等：同一张卡若已有带 `disposition_action` 的事件 → 跳过（可重复跑）。
- 默认 dry-run；`--apply` 才写。写前后各记行数 + sha256，行数减少直接报错退出。
- 不代签答复：本脚本从不写 `answered` 事件。

用法：
  python -X utf8 tools/zhuge_challenge_dispose.py --dry-run
  python -X utf8 tools/zhuge_challenge_dispose.py --apply --report C:\\...\\dispose.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import zhuge_challenge as Z  # noqa: E402

BEIJING = timezone(timedelta(hours=8))
LEDGER = REPO / "work" / "zhuge_challenge" / "cards.jsonl"
TASKS = REPO / ".worktrees" / "tasks.json"
KANBAN = Path(os.path.expanduser("~")) / ".hermes" / "kanban.db"
BY = "ZHAOYUN"                      # 处置人：治理官（本席）
STALL_AGE_DAYS = 7.0                # (a) open ≥7 天
STALL_IDLE_DAYS = 7.0               # (b) owner 7 天无 kanban 活动
MIN_REASON = 8                      # 沿用 reply_quality 的 thin 判据
REASSIGN_DUE = "2026-12-15T09:00:00+08:00"   # 重派后的答复时点（硬判据④：等谁在什么时点）
TERMINAL_STATUS = {"closed", "done", "aborted", "cancelled", "archived"}


# ---------------------------------------------------------------------------
# 取证（只读）
# ---------------------------------------------------------------------------
def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _line_count(path: Path) -> int:
    with open(path, "rb") as fh:
        return sum(1 for ln in fh if ln.strip())


def load_ledger_tasks() -> dict:
    try:
        data = json.loads(TASKS.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def kanban_state(task_id: str) -> dict:
    """kanban 里该任务的状态（只读；读不到返回 {}）。"""
    if not task_id or not KANBAN.is_file():
        return {}
    try:
        con = sqlite3.connect("file:" + str(KANBAN).replace("\\", "/") + "?mode=ro",
                              uri=True, timeout=2.0)
        try:
            cur = con.cursor()
            cur.execute("select id,assignee,status,started_at,completed_at "
                        "from tasks where id=?", (task_id,))
            row = cur.fetchone()
            if not row:
                return {}
            kid, assignee, status, started, done = row
            return {"id": kid, "assignee": assignee, "status": status,
                    "completed_at": (datetime.fromtimestamp(done, BEIJING).isoformat()
                                     if done else None)}
        finally:
            con.close()
    except Exception:  # noqa: BLE001 —— 取证失败不能拖垮处置
        return {}


def owner_last_run(owner: str) -> dict:
    """owner 在 kanban task_runs 里最后一次 run（判 (b)）。profile 名按归一核匹配。"""
    core = Z._who_core(owner).split("-")[0].lower()
    out = {"profile": core or None, "last_started_at": None, "idle_days": None}
    if not core or not KANBAN.is_file():
        return out
    try:
        con = sqlite3.connect("file:" + str(KANBAN).replace("\\", "/") + "?mode=ro",
                              uri=True, timeout=2.0)
        try:
            cur = con.cursor()
            cur.execute("select max(started_at) from task_runs where lower(profile)=?", (core,))
            mx = cur.fetchone()[0]
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        return out
    if not mx:
        out["idle_days"] = None      # 从无 run = 最极端的无活动
        out["never_ran"] = True
        return out
    now = datetime.now(BEIJING).timestamp()
    out["last_started_at"] = datetime.fromtimestamp(mx, BEIJING).isoformat()
    out["idle_days"] = round((now - mx) / 86400.0, 2)
    return out


def resolve_source(task_id: str, ledger_tasks: dict) -> dict:
    """源任务状态：live / finished / aborted / missing。

    注意 `live` 只表示「账本里还有这个键」；键在但 status 已经是收口态
    （closed/done/aborted/cancelled/archived）时必须归 finished —— 否则会对着一张
    已关闭的任务卡去「升级催办」，那是拿死单催活人（2026-12-12 首跑即踩到：
    legion-12xx 三张源任务 status=closed 却被判成 escalate）。
    """
    rec = ledger_tasks.get(task_id)
    if isinstance(rec, dict):
        st = str(rec.get("status") or "").strip().lower()
        kind = "finished" if st in TERMINAL_STATUS else "live"
        return {"kind": kind, "key": task_id, "owner": rec.get("owner"),
                "status": rec.get("status"), "created": rec.get("created")}
    # 原始键不在 → 找 <KEY>-aborted-* 变体（账本对离场任务改键留痕）
    variants = [k for k in ledger_tasks if k.startswith(task_id + "-aborted-")]
    if variants:
        # 取第一条**有 abort_reason** 的变体（旧变体常是 "(未填)"，拿它当证据等于没证据）
        variants.sort(key=lambda k: 0 if str(ledger_tasks[k].get("abort_reason") or "").strip()
                      not in ("", "(未填)") else 1)
        v = ledger_tasks[variants[0]]
        return {"kind": "aborted", "key": variants[0], "owner": v.get("owner"),
                "status": v.get("status"), "abort_reason": v.get("abort_reason") or "",
                "variants": variants}
    kb = kanban_state(task_id)
    if kb:
        return {"kind": "kanban", "key": task_id, "assignee": kb.get("assignee"),
                "status": kb.get("status"), "completed_at": kb.get("completed_at")}
    return {"kind": "missing", "key": None}


# ---------------------------------------------------------------------------
# 逐张判定
# ---------------------------------------------------------------------------
def _clip(s, n=120) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def _age_days(card, now) -> float | None:
    created = Z._parse_iso(card.get("created_at"))
    if not created:
        return None
    return round((now - created).total_seconds() / 86400.0, 2)


def _decide_core(card, ledger_tasks) -> dict:
    """一张 open 卡 → 处置（action/owner/reason/evidence），无「待定」分支。

    """
    cid = card.get("card_id")
    task = card.get("target_task") or next(
        (q.get("target_task") for q in (card.get("ref_questions") or []) if q.get("target_task")), "")
    card_owner = str(card.get("owner") or Z.UNOWNED)
    now = datetime.now(BEIJING)
    age = _age_days(card, now)
    sla_days = Z.sla_days_for(card.get("severity"))
    overdue = round(age - sla_days, 2) if age is not None else None
    idle = owner_last_run(card_owner)
    stall = {
        "age_ge_7d": bool(age is not None and age >= STALL_AGE_DAYS),
        "owner_idle_7d": bool(idle.get("never_ran") or
                             (idle.get("idle_days") is not None and idle["idle_days"] >= STALL_IDLE_DAYS)),
        "card_open_days": age,
        "sla_days": sla_days,
        "owner_last_run": idle.get("last_started_at"),
        "owner_idle_days": idle.get("idle_days"),
    }
    stall["stalled"] = stall["age_ge_7d"] and stall["owner_idle_7d"]
    src = resolve_source(task, ledger_tasks)
    base = {"card_id": cid, "target_task": task, "card_owner": card_owner,
            "severity": card.get("severity"), "date": card.get("date"),
            "open_days": age, "sla_days": sla_days, "overdue_days": overdue,
            "stall": stall, "source": src}

    if src["kind"] in ("finished", "kanban") and (
            src["kind"] == "finished"
            or str(src.get("status") or "").lower() in TERMINAL_STATUS):
        kb = kanban_state(task) if src["kind"] == "finished" else {}
        reason = ("源任务已收口：%s 账本 status=%s（owner=%s）%s；任务已结束，本卡所问"
                  "完成判据/失败信号/预算已随任务收口 → 作废，不计入真闭环（outcome=superseded）。"
                  "卡面 owner=%s，open %s 天（超 SLA %s 天）。"
                  % (task, src.get("status"), src.get("owner") or src.get("assignee"),
                     ("｜kanban：%s status=%s" % (kb.get("id"), kb.get("status"))) if kb else "",
                     card_owner, age, overdue))
        return dict(base, action="void", reason=reason,
                    **{"void_class": "source_closed", "by": BY})
    if src["kind"] == "aborted":
        reason = ("源任务已离场：%s 在 .worktrees/tasks.json 只剩 %s（status=%s，owner=%s），"
                  "abort_reason=「%s」；本卡所问完成判据/失败信号/预算已无对象可答 → 作废，"
                  "不计入真闭环（outcome=superseded）。卡面 owner=%s，open %s 天（超 SLA %s 天）。"
                  % (task, src["key"], src.get("status"), src.get("owner"),
                     _clip(src.get("abort_reason"), 90), card_owner, age, overdue))
        return dict(base, action="void", reason=reason,
                    **{"void_class": "source_aborted", "by": BY})
    if src["kind"] == "kanban":
        # 源任务只存在于 kanban 且未收口 → 当「在场」处理，owner 取 assignee
        src = dict(src, owner=src.get("assignee"), kind="live")
        base["source"] = src
    if src["kind"] == "live":
        real_owner = str(src.get("owner") or "").strip()
        if real_owner and Z._who_core(real_owner) not in Z._owner_cores(card_owner):
            # R2：卡面 owner 是会议伪责任身份（A0-田丰·晨会 之类），源任务早已转派真席位
            reason = ("源任务在场（%s status=%s）但卡面 owner=%s 与账本 owner=%s 不同源："
                      "前者是晨会伪责任身份、不是可答复席位，卡从未重派 → 重派给真 owner %s，"
                      "答复时点 %s；通知=飞书推送主公（AI 席位无 open_id，段首标注转达）+ 本卡落 owner_assigned。"
                      "open %s 天（超 SLA %s 天），owner 最近一次 kanban run=%s。"
                      % (task, src.get("status"), card_owner, real_owner, real_owner,
                         REASSIGN_DUE, age, overdue,
                         stall.get("owner_last_run") or "无记录"))
            return dict(base, action="reassign", assign_to=real_owner, reason=reason,
                        due_at=REASSIGN_DUE, by=BY,
                        notify="feishu:push_challenge_cards→主公(段首标 owner 请转达) + cards.jsonl owner_assigned")
        esc = str(card.get("escalate_to") or Z.ESCALATE_TO)
        reason = ("源任务在场、卡面 owner 与账本一致（%s）但本人始终未答，open %s 天（超 SLA %s 天）；"
                  "停滞判据：open≥7天=%s／owner 7 天无 kanban 活动=%s → 升级给 %s 处置，答复时点 %s。"
                  % (card_owner, age, overdue, stall["age_ge_7d"], stall["owner_idle_7d"],
                     esc, REASSIGN_DUE))
        return dict(base, action="escalate", assign_to=esc, reason=reason,
                    due_at=REASSIGN_DUE, by=BY,
                    notify="feishu:push_challenge_cards→主公 + cards.jsonl owner_assigned(escalated)")
    reason = ("源任务在账本与 kanban 均查无此键（%s）：无法证明源在场或离场，按「无对象可答」作废并留证；"
              "建议核查该任务是否从未落账本。卡面 owner=%s，open %s 天。" % (task, card_owner, age))
    return dict(base, action="void", reason=reason,
                **{"void_class": "source_missing", "by": BY})


def decide(card, ledger_tasks, peers=None) -> dict:
    """逐张处置入口：底表来自 _decide_core，再补「重复开卡」证据。

    peers：{target_task: [card_id...]}（本批 open 卡里指向同一任务的卡号）。
    同一任务连开两张卡时，逐张理由都必须提到它 —— 否则看起来像两张各自独立的卡
    被重复作废，读账的人会以为是批量刷作废。
    """
    out = _decide_core(card, ledger_tasks)
    peers = peers or {}
    cid, task = out["card_id"], out["target_task"]
    siblings = [x for x in peers.get(task, []) if x != cid]
    if siblings:
        out["reason"] = out["reason"] + (
            "〔重复开卡〕同一目标本批还有 %d 张 open 卡（%s），一并处置。"
            % (len(siblings), "、".join(siblings)))
        out["duplicate_of"] = siblings
    return out


def build_events(decisions, at: str) -> list:
    """处置 → 账本事件。只 append，不碰历史行。"""
    events = []
    for d in decisions:
        common = {"card_id": d["card_id"], "at": at, "by": d["by"],
                  "action": d["action"], "reason": d["reason"],
                  "disposition_action": d["action"],
                  "disposition_source": d["source"]["kind"],
                  "disposition_evidence": {
                      "target_task": d["target_task"],
                      "card_owner": d["card_owner"],
                      "open_days": d["open_days"],
                      "overdue_days": d["overdue_days"],
                      "stall": d["stall"],
                      "source_key": d["source"].get("key"),
                      "source_owner": d["source"].get("owner") or d["source"].get("assignee"),
                      "source_status": d["source"].get("status"),
                  }}
        if d["action"] == "void":
            events.append(dict({"event": "closed", "outcome": "superseded",
                                "note": d["reason"],
                                "void_class": d.get("void_class")}, **common))
        else:
            target = d["assign_to"]
            events.append(dict({"event": "owner_assigned", "owner": target,
                                "owners_all": [target],
                                "basis": "L1-2 逐张处置（%s）：源任务账本 owner 为准" % d["action"],
                                "notify": d.get("notify"), "due_at": d.get("due_at")}, **common))
    return events


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------
def self_check(ledger: Path, before_lines: int, before_sha: str, applied: bool) -> dict:
    cards, events = Z.load_ledger(ledger)
    after_lines = _line_count(ledger)
    opens = [c["card_id"] for c in cards.values() if c.get("status") == "open"]
    disposed = {ev.get("card_id") for ev in events if ev.get("disposition_action")}
    no_disposition = [cid for cid, c in cards.items() if c.get("status") == "open"
                      and cid not in disposed]
    reasons = [ev for ev in events if ev.get("disposition_action")]
    thin = [ev["card_id"] for ev in reasons
            if len(str(ev.get("reason") or "").strip()) < MIN_REASON]
    out = {
        "ledger": str(ledger),
        "lines_before": before_lines, "lines_after": after_lines,
        "lines_delta": after_lines - before_lines,
        "sha_before": before_sha[:12], "sha_after": _sha(ledger)[:12],
        "open_after": len(opens), "open_cards": opens,
        "disposed_cards": len(disposed),
        "open_without_disposition": no_disposition,
        "reasons_below_min_len": thin,
        "append_only_ok": after_lines >= before_lines,
        "by_status": {},
        "applied": applied,
    }
    for c in cards.values():
        k = str(c.get("status"))
        out["by_status"][k] = out["by_status"].get(k, 0) + 1
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="质询卡 open 卡逐张处置（L1-2）")
    ap.add_argument("--ledger", default=str(LEDGER))
    ap.add_argument("--report", default="", help="处置表 JSON 落盘路径（审计用）")
    ap.add_argument("--apply", action="store_true", help="真写账本（默认 dry-run）")
    ap.add_argument("--now", default="", help="用固定时点（便于复跑/取证）")
    args = ap.parse_args(argv)

    ledger = Path(args.ledger)
    if not ledger.is_file():
        print("账本不存在：%s" % ledger, file=sys.stderr)
        return 2
    before_lines, before_sha = _line_count(ledger), _sha(ledger)
    cards, events = Z.load_ledger(ledger)
    at = (Z._parse_iso(args.now).isoformat(timespec="seconds") if args.now
          else datetime.now(BEIJING).isoformat(timespec="seconds"))
    ledger_tasks = load_ledger_tasks()
    already = {ev.get("card_id") for ev in events if ev.get("disposition_action")}

    opens = [c for c in cards.values() if c.get("status") == "open"]
    opens.sort(key=lambda c: str(c.get("created_at")))
    peers = {}
    for card in opens:
        peers.setdefault(str(card.get("target_task") or ""), []).append(card.get("card_id"))
    decisions, skipped = [], []
    for card in opens:
        cid = card.get("card_id")
        if cid in already:
            skipped.append({"card_id": cid, "why": "已处置（幂等跳过）"})
            continue
        d = decide(card, ledger_tasks, peers)
        if len(str(d.get("reason") or "").strip()) < MIN_REASON:
            print("拒绝写入：%s 的 reason 少于 %d 字（thin）" % (cid, MIN_REASON), file=sys.stderr)
            return 3
        decisions.append(d)

    for d in decisions:
        print("%-16s %-9s %-28s owner=%-12s → %s"
              % (d["card_id"], d["action"], (d["target_task"] or "")[:28],
                 d["card_owner"], d.get("assign_to") or d.get("void_class") or ""))
        print("      %s" % _clip(d["reason"], 300))
    print("\n待处置 %d 张（open=%d，已处置跳过 %d）  时点 %s"
          % (len(decisions), len(opens), len(skipped), at))
    counts = {}
    for d in decisions:
        counts[d["action"]] = counts.get(d["action"], 0) + 1
    print("处置分布：%s" % counts)

    if not args.apply:
        print("[dry-run] 未写账本；加 --apply 落盘。")
        result = {"applied": False, "at": at, "counts": counts,
                  "decisions": decisions, "skipped": skipped,
                  "check": self_check(ledger, before_lines, before_sha, False)}
    else:
        out_events = build_events(decisions, at)
        Z.append_events(ledger, out_events)
        result = {"applied": True, "at": at, "counts": counts, "written": len(out_events),
                  "decisions": decisions, "skipped": skipped,
                  "check": self_check(ledger, before_lines, before_sha, True)}
        chk = result["check"]
        print("已追加事件 %d 行：%d → %d 行（append-only=%s）"
              % (len(out_events), chk["lines_before"], chk["lines_after"], chk["append_only_ok"]))
        print("open 剩余 %d 张；无处置的 open=%s" % (chk["open_after"], chk["open_without_disposition"]))
        if not chk["append_only_ok"]:
            print("!! 行数减少，账本被改写，立即停止", file=sys.stderr)
            return 4
        if chk["open_without_disposition"]:
            print("!! 仍有 open 卡缺处置", file=sys.stderr)
            return 5

    if args.report:
        Path(args.report).write_text(
            json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        print("处置表已落盘：%s" % args.report)
    print(json.dumps({"ok": True, "applied": result["applied"], "counts": counts,
                      "check": result["check"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
