# -*- coding: utf-8 -*-
"""派单账本对账（2026-11-30 t28）：kanban / devtask 的结果自动回流到派单账本。

三本账互不回流，今天实测三种断流：
  ① kanban 干完 → 派单账本仍 dispatched 且 ref_task 空（D-20261127-001 / -002 / -006）
  ② devtask 建单 → ref_task 不写（t6 已修，但存量卡还有）
  ③ 派单 accepted → 没人推 done（D-20261125-001/007、D-20261127-003）

**边界（老田定的规矩，照做）**：
  · 自动 = 只补写 ref_task（加一个引用，幂等可重复，不改业务状态）；
  · 不自动 = 把卡改成 done/rejected —— 那要人判（例：D-20261129-002 kanban=done 但黄忠
    验收 REJECT，自动关单会把质量问题藏起来）；
  · 所以本脚本只产出「可关单 / 可能卡住 / 孤儿」三类清单 + 一条飞书汇总，人看了再关。

用法：
    python tools/reconcile_dispatch_ledgers.py                 # dry-run（默认）
    python tools/reconcile_dispatch_ledgers.py --apply         # 真补写 ref_task
    python tools/reconcile_dispatch_ledgers.py --json --no-notify
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import dispatch_task as D  # noqa: E402  复用 fold / probe_built / _devtask_status / append

WORK = REPO / "work" / "p1"
DEFAULT_LOG = Path(r"C:\Temp\reconcile_dispatch_ledgers.log")
CLOSE_STATUSES = ("done", "merged", "completed")     # 上游「已经干完」的状态值
STALLED_HOURS = 24.0


def log(msg: str, log_path: Path | None = None) -> None:
    """写运行日志（文件 + **stderr**）。

    2026-12-01 t40：原来 `print(line)` 打到 stdout —— 与 t39 修 dispatch_task 的同一类坑：
    `--json` 模式下 stdout 只允许 JSON，而 main 里这条「对账完成 …」会在 JSON 之后追加一行，
    导致 `json.loads(stdout)` 报 Extra data。诊断行一律走 stderr。
    """
    line = "[%s] %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, file=sys.stderr)
    path = Path(log_path) if log_path else DEFAULT_LOG
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:  # noqa: BLE001  日志写不了不许影响对账
        pass


def read_events(queue: Path) -> list:
    evs = []
    try:
        for line in Path(queue).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                evs.append(json.loads(line))
            except ValueError:
                continue
    except FileNotFoundError:
        return []
    return evs


def _parse_at(text) -> datetime | None:
    """解析事件时间并**统一成 naive 本地时间**（队列里的 at 带 +08:00，now 是 naive）。"""
    try:
        dt = datetime.fromisoformat(str(text))
    except (TypeError, ValueError):
        return None
    return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt


SIDE_EVENTS = ("urged", "escalated", "reported")   # 旁注事件：不推进状态


def _last_progress_at(evs: list, tid: str) -> datetime | None:
    """最后一次**推进状态**的事件时间（排除 urged/escalated/reported）。

    为什么不用「最后一条事件」：卡住的卡会被催办/升级反复刷新时间戳
    （实测 D-20261125-001 今天 12:00 还有一条 urged），拿它算「多久没动」永远算不出卡住。
    """
    for ev in reversed(evs):
        if str(ev.get("tid") or "") != tid:
            continue
        if str(ev.get("event") or "") in SIDE_EVENTS:
            continue
        at = _parse_at(ev.get("at"))
        if at:
            return at
    return None


def _within(ev_or_at, since_days, now: datetime) -> bool:
    if not since_days:
        return True
    at = ev_or_at if isinstance(ev_or_at, datetime) else _parse_at(ev_or_at)
    if at is None:
        return True
    return at >= now - timedelta(days=float(since_days))


def _intent_of(card: dict) -> tuple:
    """→ (intent, reason, evidence)。卡上有标记就用标记；老卡（t31 之前建的）现场算，只读不写。

    现场算的意义：风险清单要现在就能看见 D-20261130-004 这类「desc 里有改字但其实是决策单」
    的卡，而不是等它们重建成新卡才出现。

    2026-12-01 t40：多返回 **reason**（modify_verb / mixed_verbs / inspect_only / …）。
    原来只返回 (intent, evidence)，清单里只有「命中了哪个词」，读的人看不出是「只命中修改
    动词」还是「调查+修改都命中」—— 那正是判断要不要当实现任务看的关键。
    卡上只有标记（新卡）时 reason 推不出来，**写空串，不编**。
    """
    mark = str(card.get("intent") or "").strip()
    if mark:
        return mark, "", str(card.get("intent_evidence") or "")
    try:
        from meeting_to_dispatch import classify_intent  # noqa: WPS433
        verdict, reason, ev = classify_intent(card.get("desc") or "")
        return ("modify" if verdict == "code"
                else ("inspect" if reason == "inspect_only" else "none")), reason, ev
    except Exception:  # noqa: BLE001
        return "", "", ""


def analyze(queue: Path = None, since_days: float = 0, stalled_hours: float = STALLED_HOURS,
            now: datetime = None) -> dict:
    """只读分析。返回 {refills, closeable, stalled, orphans, counts}。

    refills = 该补 ref_task 的（dry-run 时只是「将要补」）；orphans = 真没建过单的，
    只报告不补派；closeable / stalled 只报告，永不改状态。
    """
    queue = Path(queue) if queue else D.QUEUE
    now = now or datetime.now()
    state = D.fold(queue)
    evs = read_events(queue)

    refills, closeable, stalled, orphans, needs_evidence = [], [], [], [], []
    intent_risk = []
    for tid, cur in sorted(state.items()):
        status = str(cur.get("status") or "")
        # t31：带修改动词却落成 report 的卡（可能是「实现任务被当文档交付」）—— 不拒绝，
        # 但进风险清单让人看一眼（D-20261130-004 这种决策单 desc 里也有「改」字）。
        _intent, _intent_reason, _intent_ev = _intent_of(cur)
        if (_intent == "modify"
                and str(cur.get("deliverable_kind") or "report").lower() != "code"
                and status not in ("done", "rejected", "aborted", "cancelled")):
            intent_risk.append({"tid": tid, "status": status,
                                # 结论字段（t40）：没有它们，清单只说「有风险」，
                                # 说不出是哪一类风险
                                "intent": _intent,
                                "intent_reason": _intent_reason,
                                "intent_evidence": _intent_ev,
                                "deliverable_kind": str(cur.get("deliverable_kind")
                                                        or "report").lower(),
                                "assignee": cur.get("assignee") or "",
                                "desc": str(cur.get("desc") or "")[:60]})
        if status not in ("dispatched", "accepted"):
            continue
        created = cur.get("created_at") or ""
        if not _within(created, since_days, now):
            continue
        desc = str(cur.get("desc") or "")[:60]
        ref = str(cur.get("ref_task") or "").strip()
        evidence, probed = [], None
        if not ref:
            probed = D.probe_built(tid)
            evidence = probed.get("evidence") or []
            if probed.get("built"):
                ref = str(probed.get("ref") or tid)
                refills.append({"tid": tid, "status": status, "assignee": cur.get("assignee") or "",
                                "ref": ref, "evidence": evidence,
                                "kanban": probed.get("kanban") or "",
                                "ledger": probed.get("ledger"), "worktree": probed.get("worktree"),
                                "branch": probed.get("branch"), "desc": desc})
            else:
                # 孤儿只定义在 dispatched 上（「派了但压根没建单」）。
                # accepted 的卡即使探测不到 ref，也要继续走 stalled 判定 —— 它是「活干完了
                # 没人推 done」，属于另一类断流，不能因为没 ref 就被吞掉。
                if status == "dispatched":
                    orphans.append({"tid": tid, "status": status,
                                    "assignee": cur.get("assignee") or "", "desc": desc,
                                    "evidence": evidence,
                                    "why": "四判据（kanban/ledger/worktree/branch）全无命中：真没建过单"})
                    continue

        ref_status = D._devtask_status(ref) if ref else None
        if str(ref_status or "").lower() in CLOSE_STATUSES:
            closeable.append({"tid": tid, "status": status, "ref": ref,
                              "ref_status": ref_status,
                              "deliverable": D.deliverable_of(ref),
                              "assignee": cur.get("assignee") or "", "desc": desc})
        # t30：report 卡产出停在 needs_evidence 的（四词写满但无硬证据）单列一类
        rec = D._devtask_record(ref) if ref else {}
        if rec and (str(rec.get("execution_status") or "") == "needs_evidence"
                    or str(rec.get("produced") or "") == "md-only-unverified"):
            needs_evidence.append({"tid": tid, "status": status, "ref": ref,
                                   "produced": rec.get("produced") or "",
                                   "findings": rec.get("findings") or [],
                                   "assignee": cur.get("assignee") or "", "desc": desc})
        if status == "accepted":
            last = _last_progress_at(evs, tid) or _parse_at(cur.get("created_at"))
            if last and (now - last) >= timedelta(hours=float(stalled_hours)):
                stalled.append({"tid": tid, "status": status, "ref": ref,
                                "ref_status": ref_status,
                                "hours_since_last": round((now - last).total_seconds() / 3600.0, 1),
                                "assignee": cur.get("assignee") or "", "desc": desc})

    counts = {"refills": len(refills), "closeable": len(closeable),
              "stalled": len(stalled), "orphans": len(orphans),
              "needs_evidence": len(needs_evidence), "intent_risk": len(intent_risk)}
    return {"generated_at": now.isoformat(timespec="seconds"), "queue": str(queue),
            "since_days": float(since_days or 0), "stalled_hours": float(stalled_hours),
            "refills": refills, "closeable": closeable, "stalled": stalled,
            "orphans": orphans, "needs_evidence": needs_evidence,
            "intent_risk": intent_risk, "counts": counts}


def build_message(result: dict, applied: bool) -> str:
    c = result["counts"]
    head = "[账本对账 %s]%s" % (result["generated_at"][:16].replace("T", " "),
                               "" if applied else "（dry-run，未写盘）")
    lines = [head, "补写 ref_task: %d 张" % c["refills"]]
    if result["refills"]:
        lines.append("  " + "、".join("%s→%s" % (r["tid"], r["ref"]) for r in result["refills"][:6]))
    lines.append("可关单（待你确认）: %d 张%s"
                 % (c["closeable"],
                    (" — " + "、".join(r["tid"] for r in result["closeable"][:6]))
                    if c["closeable"] else ""))
    md_only = [r for r in result["closeable"] if (r.get("deliverable") or "") == "md-only"]
    if md_only:
        lines.append("其中 %d 张是 md-only（只写了文档、未改代码）：%s —— 关单前请确认是否接受"
                     "文档交付" % (len(md_only), "、".join(r["tid"] for r in md_only[:6])))
    if c.get("needs_evidence"):
        lines.append("产出无证据: %d 张 report 卡（四词写满但无硬证据），需人工核 —— %s"
                     % (c["needs_evidence"],
                        "、".join(r["tid"] for r in result["needs_evidence"][:6])))
    if c.get("intent_risk"):
        lines.append("含修改动词却落成 report: %d 张 — %s（确认是否其实是实现任务）"
                     % (c["intent_risk"],
                        "、".join(r["tid"] for r in result["intent_risk"][:6])))
    lines.append("可能卡住: %d 张%s"
                 % (c["stalled"] + c["orphans"],
                    (" — " + "、".join(r["tid"] for r in (result["stalled"] + result["orphans"])[:6]))
                    if (c["stalled"] or c["orphans"]) else ""))
    return "\n".join(lines)


def send_summary(text: str, send_fn=None) -> tuple:
    """复用 run_meeting_dispatch_daily 的飞书通道（不新写一套）。绝不抛异常。"""
    try:
        import run_meeting_dispatch_daily as daily  # noqa: WPS433
        fn = send_fn or daily._send_feishu
        return fn(text)
    except Exception as e:  # noqa: BLE001
        return False, "%s: %s" % (type(e).__name__, e)


def write_report(result: dict, out_dir: Path = None) -> Path:
    out_dir = Path(out_dir) if out_dir else WORK
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    path = out_dir / ("reconcile_%s.json" % stamp)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def print_table(result: dict) -> None:
    c = result["counts"]
    print("─" * 78)
    print("待补 ref_task：%d 张" % c["refills"])
    for r in result["refills"]:
        print("  %-16s %-6s → %-12s evidence=%s"
              % (r["tid"], r["status"], r["ref"], ",".join(r["evidence"]) or "-"))
    print("可关单（只报告，不改状态）：%d 张" % c["closeable"])
    for r in result["closeable"]:
        dlv = r.get("deliverable") or "unknown"
        mark = "[!] " if dlv == "md-only" else "    "
        print("  %s%-16s %-6s ref=%-12s ref_status=%-6s produced=%-9s %s"
              % (mark, r["tid"], r["status"], r["ref"], r["ref_status"], dlv, r["desc"]))
    print("产出无证据（needs_evidence，待人核）：%d 张" % c["needs_evidence"])
    for r in result["needs_evidence"]:
        print("  [证据] %-16s %-6s produced=%-18s %s"
              % (r["tid"], r["status"], r["produced"] or "-", r["desc"]))
    if c.get("intent_risk"):
        print("风险：含修改动词却落成 report（intent=modify）%d 张" % c["intent_risk"])
        for r in result["intent_risk"]:
            print("  [风险] %-16s %-11s intent=%-7s reason=%-13s 命中=%-8s %-8s %s"
                  % (r["tid"], r["status"], r.get("intent") or "-",
                     r.get("intent_reason") or "-", r.get("intent_evidence") or "-",
                     r.get("assignee") or "-", str(r.get("desc") or "")[:40]))
    print("可能卡住：stalled %d 张 / orphan %d 张" % (c["stalled"], c["orphans"]))
    for r in result["stalled"]:
        print("  %-16s accepted %.1fh 未推进 ref=%s" % (r["tid"], r["hours_since_last"], r["ref"]))
    for r in result["orphans"]:
        print("  %-16s %-10s 四判据皆无（真没建过单，不自动补派）" % (r["tid"], r["status"]))
    print("─" * 78)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="派单账本对账：自动补 ref_task，状态改动只报告")
    ap.add_argument("--apply", action="store_true", help="真写队列（默认 dry-run）")
    ap.add_argument("--json", action="store_true", help="输出结构化 JSON")
    ap.add_argument("--notify", dest="notify", action="store_true", default=True)
    ap.add_argument("--no-notify", dest="notify", action="store_false")
    ap.add_argument("--since-days", type=float, default=0, help="只看最近 N 天（0=全部）")
    ap.add_argument("--stalled-hours", type=float, default=STALLED_HOURS)
    ap.add_argument("--queue", default="")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--log", default="")
    args = ap.parse_args(argv)

    queue = Path(args.queue) if args.queue else D.QUEUE
    log_path = Path(args.log) if args.log else DEFAULT_LOG
    result = analyze(queue, args.since_days, args.stalled_hours)

    applied_tids = []
    if args.apply:
        for r in result["refills"]:
            ev = {"event": "dispatched", "tid": r["tid"], "by": "reconcile/reflow",
                  "ref_task": r["ref"],
                  "why": "对账补写 ref_task（幂等回流，未新建单、未改状态）｜evidence=%s"
                         " kanban=%s ledger=%s worktree=%s branch=%s"
                         % (",".join(r["evidence"]) or "-", r["kanban"] or "-",
                            r["ledger"], r["worktree"], r["branch"]),
                  "at": datetime.now().astimezone().isoformat(timespec="seconds")}
            D.append(ev, queue)
            applied_tids.append(r["tid"])
    result["applied"] = bool(args.apply)
    result["applied_tids"] = applied_tids

    report = write_report(result, Path(args.out_dir) if args.out_dir else None)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print_table(result)
    log("对账完成 apply=%s 补写=%d 可关单=%d 卡住=%d 孤儿=%d 报告=%s"
        % (args.apply, len(applied_tids), result["counts"]["closeable"],
           result["counts"]["stalled"], result["counts"]["orphans"], report), log_path)

    findings = sum(result["counts"].values())   # counts 已含 intent_risk
    if args.notify and findings:
        ok, why = send_summary(build_message(result, args.apply))
        # 通知失败不许拖垮主流程：rc 仍 0，只在日志留痕
        log("[notify] %s: %s" % ("成功" if ok else "失败", why), log_path)
    elif args.notify:
        log("[notify] 跳过（无任何发现，避免天天推一条『无变化』）", log_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
