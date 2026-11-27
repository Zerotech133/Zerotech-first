# -*- coding: utf-8 -*-
"""dispatch_task.py — 按工作流派单，按部门主官分级批（2026-11-25）。

闭环：
    proposed（拟派 · 已定级）→ approved（主官/参谋长/人已批）→ dispatched（已建单）
    → accepted（承接方已接）→ done ／ rejected（谁驳的、为什么）

分级判据复用 tools/grade_approvals.py（同一套规则，不另写一份）：
    L1 部门内  → 部门主官（情报部=INTEL0 马超）
    L2 跨部门  → 参谋长线 A0
    L3 重特大  → 人（老田）

纪律：
- 默认只写本席自有队列 `work/p1/dispatch_queue.jsonl`（append-only，状态流转靠新事件）。
- **不自动写生产任务账本**：真建单必须显式 `--devtask`（走既有 `tools/devtask.py new`，
  那是共享账本，属跨域写入）。
- 不自动批准：`--approve` 必须带批准人署名，且署名必须是该级的审批人。

用法：
  python -X utf8 tools/dispatch_task.py --desc "补全实体消歧判据" --project quant --assignee KGMAP1
  python -X utf8 tools/dispatch_task.py --from-suggest 5              # 从部门职责建议里取 5 条入队
  python -X utf8 tools/dispatch_task.py --list
  python -X utf8 tools/dispatch_task.py --approve D-20261125-001 --by INTEL0
  python -X utf8 tools/dispatch_task.py --dispatch D-20261125-001 --devtask
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

WORK = REPO / "work" / "p1"
QUEUE = WORK / "dispatch_queue.jsonl"
DUTY = WORK / "department_duty.json"
BEIJING = timezone(__import__("datetime").timedelta(hours=8))

import grade_approvals as G  # noqa: E402
import build_console_data as B  # noqa: E402

STATUS_ORDER = ["proposed", "approved", "dispatched", "accepted", "done", "rejected"]

# 每级允许停留的时长（小时）：超时即报 overdue，供主官/参谋长催办
SLA_HOURS = {"proposed": 24, "approved": 24, "dispatched": 48, "accepted": 72}


def _age_hours(iso: str) -> float:
    try:
        t = datetime.fromisoformat(str(iso))
        if t.tzinfo is None:
            t = t.replace(tzinfo=BEIJING)
        return (datetime.now(BEIJING) - t).total_seconds() / 3600.0
    except (ValueError, TypeError):
        return 0.0


def trace(state: dict, tid: str) -> dict | None:
    """一条单的全生命周期：事件 + 每步停留时长 + 是否超时。"""
    cur = state.get(tid)
    if not cur:
        return None
    evs = cur.get("events") or []
    steps = []
    for i, ev in enumerate(evs):
        at = ev.get("at") or ev.get("created_at") or ""
        nxt = evs[i + 1].get("at") or evs[i + 1].get("created_at") if i + 1 < len(evs) else None
        dur = 0.0
        if at and nxt:
            dur = _age_hours(at) - _age_hours(nxt)
        elif at:
            dur = _age_hours(at)
        step = {"event": ev.get("event"), "at": at, "by": ev.get("by") or "",
                "dwell_h": round(dur, 1),
                "proxy": bool(ev.get("proxy")), "basis": ev.get("basis") or ""}
        sla = SLA_HOURS.get(ev.get("event") or "")
        if sla and sla > 0:
            step["sla_h"] = sla
            step["overdue"] = dur > sla
        steps.append(step)
    # 会议↔任务双向反查的两个锚点：
    #   正向 D单→kanban：取最近带 kanban_id 的事件；兜底直读 kanban 库
    kbid = None
    for ev in reversed(evs):
        if ev.get("kanban_id"):
            kbid = ev["kanban_id"]
            break
    if not kbid and cur.get("status") in ("dispatched", "accepted", "done"):
        kbid = kanban_task_for(tid)
    return {"tid": tid, "status": cur.get("status"), "level": cur.get("level"),
            "approver": cur.get("approver"), "assignee": cur.get("assignee"),
            "desc": cur.get("desc"), "steps": steps,
            "meeting_id": cur.get("meeting_id") or "",
            "kanban_id": kbid,
            "overdue": any(s.get("overdue") for s in steps)}


def overdue_list(state: dict) -> list:
    out = []
    for tid in state:
        t = trace(state, tid)
        if t and t["status"] not in ("done", "rejected") and t["overdue"]:
            last = t["steps"][-1] if t["steps"] else {}
            out.append({"tid": tid, "status": t["status"], "level": t["level"],
                        "approver": t["approver"], "assignee": t["assignee"],
                        "desc": t["desc"], "dwell_h": last.get("dwell_h"),
                        "sla_h": last.get("sla_h")})
    return out


# ---------------- 队列 ----------------
def fold(path: Path = None) -> dict:
    """事件流折叠成 {tid: state}。默认读 QUEUE；用例可传临时路径。

    注意：默认值不能用 QUEUE（定义时就绑定了），否则 monkeypatch 改不动 —— 用例会写进真队列。
    """
    path = Path(path) if path else QUEUE
    state = {}
    if not path.is_file():
        return state
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        tid = ev.get("tid")
        if not tid:
            continue
        cur = state.setdefault(tid, {"tid": tid, "events": []})
        cur["events"].append(ev)
        for k in ("desc", "desc_key", "project", "assignee", "dept", "level",
                  "approver", "reasons", "created_at"):
            if k in ev and k not in cur:
                cur[k] = ev[k]
        if ev.get("event") == "proposed":
            cur["status"] = "proposed"
        elif ev.get("event") in ("approved", "dispatched", "accepted", "done", "rejected"):
            cur["status"] = ev["event"]
            cur.setdefault("approved_by", ev.get("by"))
        cur["last"] = ev
    return state


def append(ev: dict, path: Path = None) -> None:
    path = Path(path) if path else QUEUE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(ev, ensure_ascii=False) + "\n")


def next_tid(state: dict) -> str:
    day = datetime.now(BEIJING).strftime("%Y%m%d")
    n = sum(1 for t in state if t.startswith("D-%s-" % day)) + 1
    return "D-%s-%03d" % (day, n)


def desc_key(desc: str) -> str:
    return hashlib.sha256(desc.encode("utf-8")).hexdigest()[:12]


# ---------------- 派单 ----------------
def propose(desc, project, assignee, seats, heads, state, dry=False, meeting_id=""):
    lv, who, why = G.grade(desc, project, seats, heads, assignee)
    dept = (seats.get(assignee) or {}).get("dept") or ""
    key = desc_key(desc)
    for t in state.values():
        if t.get("desc_key") == key and t.get("status") not in ("rejected", "done"):
            return {"skipped": "重复派单（同描述已在队列）", "tid": t["tid"],
                    "status": t.get("status")}
    tid = next_tid(state)
    ev = {"event": "proposed", "tid": tid, "desc": desc[:300], "desc_key": key,
          "project": project or "general", "assignee": assignee, "dept": dept,
          "level": lv, "approver": who, "reasons": why,
          "meeting_id": (meeting_id or "").strip(),
          "created_at": datetime.now(BEIJING).isoformat(timespec="seconds")}
    if not dry:
        append(ev)
    # dry 也要登记进内存 state：否则连续 dry 每张单都算出同一个单号（2026-11-25 实测）
    state[tid] = {"tid": tid, "status": "proposed", "desc_key": key,
                  "level": lv, "approver": who, "assignee": assignee, "desc": desc[:300],
                  "meeting_id": ev["meeting_id"],
                  "created_at": ev["created_at"], "events": [ev]}
    return {"tid": tid, "level": lv, "approver": who, "reasons": why, "dept": dept}


# ---------------- L1 代批（老田 2026-11-25 明确授权） ----------------
PROXY_MARK = "完成后审计"          # 单内自带可机检验收判据的标志
PROXY_RULE = "L1-proxy/2026-11-25"
PROXY_MAX_PER_RUN = 5              # 单次代批上限：审批权下放必须限量，超出要求分批


KANBAN_CLI = Path(r"C:\Users\t\.hermes\bin\hermes.exe")
KANBAN_HOME = r"C:\Users\t\.hermes"


def _kanban_env() -> dict:
    """kanban CLI 必须显式设 HERMES_HOME，否则会写 %LOCALAPPDATA%\\hermes\\kanban.db
    （与 gateway 用的 ~/.hermes/kanban.db 是两个库，任务永远 ready 不派发）。"""
    env = dict(os.environ)
    env["HERMES_HOME"] = KANBAN_HOME
    return env


KANBAN_DB = Path(KANBAN_HOME) / "kanban.db"


def kanban_task_for(tid: str) -> str | None:
    """按 idempotency_key 反查 kanban 卡号；找不到返回 None。

    这是 A 方案的核心判据：D 单是否 dispatched == kanban 里有没有这张卡。
    """
    if not KANBAN_DB.exists():
        return None
    try:
        import sqlite3
        con = sqlite3.connect("file:%s?mode=ro" % KANBAN_DB.as_posix(), uri=True)
        try:
            r = con.execute("SELECT id FROM tasks WHERE idempotency_key=? LIMIT 1",
                            (tid,)).fetchone()
            return r[0] if r else None
        finally:
            con.close()
    except Exception:
        return None


def dispatch_to_kanban(tid: str, cur: dict, dry: bool = False, max_runtime: int = 3600):
    """把 D 单派成 kanban 卡。返回 (kanban_task_id | None, note)。

    幂等：先按 idempotency_key 反查，已存在就复用，不重复建卡。
    会先做粒度预检：估算轮次 × 内网模型单轮耗时 > max_runtime 就提示拆卡。
    """
    exist = kanban_task_for(tid)
    if exist:
        return exist, "已存在（幂等复用）"

    if not KANBAN_CLI.exists():
        return None, "hermes CLI 不存在：%s" % KANBAN_CLI

    assignee = (cur.get("assignee") or "").strip()
    if not assignee:
        return None, "缺 assignee，无法派单"

    title = "%s %s" % (tid, (cur.get("desc") or "")[:60])
    body_parts = [
        "## 派单来源",
        "派单队列 %s（定级 %s，审批人 %s）" % (tid, cur.get("level") or "-", cur.get("approver") or "-"),
    ]
    if cur.get("meeting_id"):
        body_parts += ["", "## 会议出处", "meeting_id = %s" % cur["meeting_id"]]
    body_parts += [
        "",
        "## 原始描述",
        cur.get("desc") or "(无)",
        "",
        "## 交付要求",
        "按 `agent_platform/prompts/_seat_sop.md` 接单五步执行：",
        "读题面 → 复述判据 → 干活 → 自检 → **带读数交付**（改前/改后数字 + 备份名）。",
        "",
        "## 反查",
        "本卡 idempotency_key = `%s`，可用 `python tools/dispatch_task.py --trace %s` 反查。" % (tid, tid),
    ]
    body = "\n".join(body_parts)

    if dry:
        return None, "将建卡：assignee=%s max_runtime=%s" % (assignee, max_runtime)

    import tempfile
    bf = os.path.join(tempfile.gettempdir(), "z_dispatch_%s.md" % tid.replace("-", "_"))
    with open(bf, "w", encoding="utf-8", newline="\n") as f:
        f.write(body)

    cmd = [str(KANBAN_CLI), "kanban", "create", title,
           "--assignee", assignee,
           "--workspace", "dir:%s" % REPO,
           "--body-file", bf,
           "--max-runtime", str(max_runtime),
           "--idempotency-key", tid]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=180, env=_kanban_env(),
                           stdin=subprocess.DEVNULL)
    except Exception as e:  # noqa: BLE001
        return None, "调用 kanban 异常：%s" % e

    mid = kanban_task_for(tid)   # CLI stdout 不可信，直读库确认
    if mid:
        return mid, "新建成功"
    return None, "create rc=%d %s" % (r.returncode, (r.stdout or r.stderr or "")[:200])


def proxy_eligible(cur):
    """能不能代批。返回 (ok, 原因)。原因同时写进事件流，便于事后追责。"""
    if cur.get("status") != "proposed":
        return False, "只有 proposed 能批；当前 %s" % cur.get("status")
    if cur.get("level") != "L1":
        return False, "只有 L1 可代批；该单 %s" % cur.get("level")
    if not cur.get("approver"):
        return False, "该单没有审批人"
    if PROXY_MARK not in str(cur.get("desc") or ""):
        return False, "缺可机检验收判据（desc 未写明「完成后审计…应为 0」），不具备代批资格"
    return True, "自带可机检验收判据"


def proxy_approve(tid, by, state, dry=False):
    """由该单审批人席位代批。返回 (rc, 说明)。"""
    cur = state.get(tid)
    if not cur:
        return 2, "队列里没有 %s" % tid
    ok, why = proxy_eligible(cur)
    if not ok:
        return 3, "%s：%s" % (tid, why)
    if by != cur.get("approver"):
        return 3, "%s：代批人必须是该单审批人 %s，实际 %s" % (tid, cur.get("approver"), by)
    ev = {"event": "approved", "tid": tid, "by": by, "proxy": True,
          "rule": PROXY_RULE, "basis": why, "why": "AI 代批（老田 2026-11-25 授权）",
          "at": datetime.now(BEIJING).isoformat(timespec="seconds")}
    if not dry:
        append(ev)
        cur["status"] = "approved"
    return 0, "%s 已由 %s 代批（依据：%s）" % (tid, by, why)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="按工作流派单（默认只写本席队列）")
    ap.add_argument("--desc", default="")
    ap.add_argument("--project", default="")
    ap.add_argument("--assignee", default="")
    ap.add_argument("--from-suggest", type=int, default=0, help="从部门职责建议里取 N 条入队")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--approve", default="")
    ap.add_argument("--reject", default="")
    ap.add_argument("--dispatch", default="")
    ap.add_argument("--accept", default="")
    ap.add_argument("--done", default="")
    ap.add_argument("--trace", default="")
    ap.add_argument("--overdue", action="store_true")
    ap.add_argument("--proxy-approve", default="",
                    help="L1 代批：<tid> 或 all（all=代批该审批人名下所有合格单）")
    ap.add_argument("--eligible", action="store_true", help="列出有代批资格的单")
    ap.add_argument("--by", default="")
    ap.add_argument("--why", default="")
    ap.add_argument("--devtask", action="store_true", help="旧路径：真建单写共享任务账本（不推荐，默认走 kanban）")
    ap.add_argument("--max-runtime", type=int, default=3600,
                    help="派到 kanban 时的 max_runtime 秒（默认 3600；内网模型 ~15.7s/轮，复杂任务要放大）")
    ap.add_argument("--meeting", default="",
                    help="会议 id（如 HQ-20261127-01）；派单时写入事件，用于会议↔任务双向反查")
    ap.add_argument("--apply", action="store_true",
                    help="代批真正写盘（--proxy-approve 默认 dry-run，与 --dispatch 一致）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--queue", default="",
                    help="队列文件路径（默认 work/p1/dispatch_queue.jsonl）；验收/多环境隔离用")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.queue:
        global QUEUE
        QUEUE = Path(args.queue)
    org = G.load_org()
    seats, heads = G.build_matrix(org)
    state = fold()

    if args.list:
        rows = sorted(state.values(), key=lambda r: str(r.get("created_at") or ""))
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return 0
        print("队列 %d 条 ｜ %s" % (len(rows), json.dumps(
            {s: sum(1 for r in rows if r.get("status") == s) for s in STATUS_ORDER},
            ensure_ascii=False)))
        for r in rows:
            print("  %-16s %-10s %-10s → %-8s %-10s %s" % (
                r["tid"], r.get("status"), r.get("level"), r.get("approver"),
                r.get("assignee") or "-", str(r.get("desc"))[:44]))
        return 0

    if args.trace:
        t = trace(state, args.trace)
        if not t:
            print("队列里没有 %s" % args.trace)
            return 2
        if args.json:
            print(json.dumps(t, ensure_ascii=False, indent=1))
            return 0
        print("%s  状态=%s  定级=%s  审批人=%s  承接=%s" % (
            t["tid"], t["status"], t["level"], t["approver"], t["assignee"]))
        if t.get("meeting_id"):
            print("  会议出处: %s" % t["meeting_id"])
        if t.get("kanban_id"):
            print("  kanban 卡: %s" % t["kanban_id"])
        print("  %s" % (t["desc"] or ""))
        for s in t["steps"]:
            flag = " ←超时" if s.get("overdue") else ""
            mark = " ←代批（%s）" % (s.get("basis") or "AI 代批") if s.get("proxy") else ""
            print("  %-12s %-20s by=%-10s 停留 %.1fh/%sh%s%s" % (
                s["event"], s["at"][:19], s["by"] or "-", s["dwell_h"],
                s.get("sla_h") or "-", flag, mark))
        return 0

    if args.overdue:
        rows = overdue_list(state)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return 0
        print("超时 %d 条（SLA：%s）" % (len(rows), SLA_HOURS))
        for r in rows:
            print("  %-16s %-10s %-8s %-8s 停留 %.1fh/限 %sh  %s" % (
                r["tid"], r["status"], r["level"], r["assignee"] or "-",
                r["dwell_h"] or 0, r["sla_h"], str(r["desc"])[:40]))
        return 0

    if args.accept or args.done:
        tid = args.accept or args.done
        cur = state.get(tid)
        if not cur:
            print("队列里没有 %s" % tid)
            return 2
        if not args.by:
            print("--by 必填（谁接/谁完成）")
            return 2
        if args.accept:
            if cur.get("status") not in ("approved", "dispatched"):
                print("只有 approved/dispatched 能接单；当前 %s" % cur.get("status"))
                return 3
            ev = {"event": "accepted", "tid": tid, "by": args.by, "why": args.why[:300],
                  "at": datetime.now(BEIJING).isoformat(timespec="seconds")}
            label = "已接单"
        else:
            if cur.get("status") not in ("accepted", "dispatched"):
                print("只有 accepted/dispatched 能完成；当前 %s" % cur.get("status"))
                return 3
            ev = {"event": "done", "tid": tid, "by": args.by, "why": args.why[:300],
                  "at": datetime.now(BEIJING).isoformat(timespec="seconds")}
            label = "已完成"
        if not args.dry_run:
            append(ev)
        print("%s %s → %s（%s）" % (tid, label, args.by, args.why or "-"))
        return 0

    if args.eligible:
        rows = [(t, c) for t, c in state.items() if proxy_eligible(c)[0]]
        print("有代批资格 %d 张（判据：L1 + desc 含「%s」+ 有审批人）" % (len(rows), PROXY_MARK))
        for t, c in rows:
            print("  %-16s 审批人 %-8s 承接 %-8s %s" % (
                t, c.get("approver"), c.get("assignee") or "-", str(c.get("desc"))[:50]))
        return 0

    if args.proxy_approve:
        by = args.by
        if not by:
            print("--by 必填（代批人必须是该单审批人席位）")
            return 2
        if args.proxy_approve == "all":
            targets = [t for t, c in state.items()
                       if proxy_eligible(c)[0] and c.get("approver") == by]
            if not targets:
                print("%s 名下没有符合条件的代批单" % by)
                return 0
        else:
            targets = [args.proxy_approve]
        # 护栏：单次上限（审批权下放必须限量，一次批一大片等于没卡）
        if len(targets) > PROXY_MAX_PER_RUN:
            print("拒绝：一次代批 %d 张，超过单次上限 %d 张。请分批执行。"
                  % (len(targets), PROXY_MAX_PER_RUN))
            return 4
        dry = not args.apply          # 默认 dry-run，显式 --apply 才写
        rc_all = 0
        for tid in targets:
            rc, msg = proxy_approve(tid, by, state, dry=dry)
            print(("  [dry] " if dry else "  ") + msg)
            if rc:
                rc_all = rc
        print("代批 %d 张（上限 %d）｜%s" % (
            len(targets), PROXY_MAX_PER_RUN,
            "dry-run，加 --apply 才写盘" if dry else "已写入事件流"))
        return rc_all

    if args.approve or args.reject:
        tid = args.approve or args.reject
        cur = state.get(tid)
        if not cur:
            print("队列里没有 %s" % tid)
            return 2
        if not args.by:
            print("--by 必填（谁批的，别人不能代签）")
            return 2
        expect = cur.get("approver") or ""
        if expect and args.by != expect and args.by not in ("老田",):
            print("审批人不符：该单定级 %s，审批人应为 %s；实际 --by %s" % (
                cur.get("level"), expect, args.by))
            return 3
        ev = {"event": "approved" if args.approve else "rejected", "tid": tid,
              "by": args.by, "why": args.why[:300],
              "at": datetime.now(BEIJING).isoformat(timespec="seconds")}
        if not args.dry_run:
            append(ev)
        print("%s %s → %s（%s）" % (tid, "已批准" if args.approve else "已驳回",
                                    args.by, args.why or "-"))
        return 0

    if args.dispatch:
        tid = args.dispatch
        cur = state.get(tid)
        if not cur:
            print("队列里没有 %s" % tid)
            return 2
        if cur.get("status") not in ("approved",):
            print("只有 approved 的单能建单；当前 %s" % cur.get("status"))
            return 3

        # 2026-11-27 A 方案：默认派到 hermes kanban，不再写 .worktrees/tasks.json。
        # 依据：当天实测 kanban 能派、能跑、有 task_runs/task_events/心跳；
        #       而 tasks.json 是 2288 条生产账本、无状态机、追不动。
        # dispatched 的判据 = kanban.db 里存在 idempotency_key == tid 的卡。
        if args.devtask:
            # 旧路径保留（不推荐）：写共享任务账本
            if not args.dry_run and not args.apply:
                print("[dry] 将执行：python tools/devtask.py new %s --project %s --approver %s"
                      % (tid, cur.get("project") or "general", cur.get("approver")))
                print("      真建单请加 --apply（会写 .worktrees/tasks.json，属跨域写入）")
                return 0
            cmd = [sys.executable, "-X", "utf8", str(TOOLS / "devtask.py"), "new", tid,
                   "--project", cur.get("project") or "general",
                   "--approver", cur.get("approver") or "", cur.get("desc") or ""]
            r = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=180,
                               stdin=subprocess.DEVNULL)
            ok = r.returncode == 0
            append({"event": "dispatched" if ok else "rejected", "tid": tid,
                    "by": "dispatch_task/devtask", "why": (r.stdout or r.stderr or "")[:300],
                    "at": datetime.now(BEIJING).isoformat(timespec="seconds")})
            print("devtask rc=%d %s" % (r.returncode, (r.stdout or r.stderr or "")[:300]))
            return 0 if ok else 1

        # ---- 默认：派到 kanban ----
        kanban_id, why = dispatch_to_kanban(tid, cur, dry=not args.apply)
        if args.apply and kanban_id:
            append({"event": "dispatched", "tid": tid, "by": "dispatch_task/kanban",
                    "kanban_id": kanban_id, "meeting_id": cur.get("meeting_id") or "",
                    "why": why[:300],
                    "at": datetime.now(BEIJING).isoformat(timespec="seconds")})
            print("%s 已派到 kanban：%s" % (tid, kanban_id))
            return 0
        if args.apply and not kanban_id:
            print("派单失败：%s" % why)
            return 1
        # dry-run：把将要做的事打印清楚
        print("[dry] 将派到 kanban：assignee=%s  max_runtime=%s  idempotency_key=%s"
              % (cur.get("assignee") or "?", args.max_runtime, tid))
        print("      title: %s" % (cur.get("desc") or "")[:60])
        print("      真派请加 --apply")
        if why:
            print("      预检：%s" % why)
        return 0

    # ---- 入队 ----
    made = []
    if args.desc:
        if not args.assignee:
            print("--assignee 必填（派给谁）；或先用 --from-suggest 从建议清单取")
            return 2
        r = propose(args.desc, args.project, args.assignee, seats, heads, state,
                    dry=args.dry_run, meeting_id=args.meeting)
        made.append(r)
    elif args.from_suggest:
        if not DUTY.is_file():
            print("缺 %s：先跑 tools/build_department_duty.py" % DUTY)
            return 2
        duty = json.loads(DUTY.read_text(encoding="utf-8"))
        cands = duty.get("idle_suggestions") or []
        for s in cands:
            if len(made) >= args.from_suggest:
                break
            take = s.get("can_take") or []
            if not take:
                continue
            desc = "%s：%s（%s 建议首单）" % (
                s.get("dept") or "—", take[0], s.get("agent_id"))
            r = propose(desc, args.project or "", s["agent_id"], seats, heads, state,
                        dry=args.dry_run, meeting_id=args.meeting)
            made.append(r)
    else:
        ap.print_help()
        return 0

    if args.json:
        print(json.dumps(made, ensure_ascii=False, indent=1))
    else:
        for r in made:
            if "skipped" in r:
                print("  skip %s（%s，当前 %s）" % (r["tid"], r["skipped"], r.get("status")))
            else:
                print("  + %s  %s → 审批人 %-8s（%s）｜派给 %s" % (
                    r["tid"], r["level"], r["approver"],
                    "；".join(r["reasons"]), r["dept"] or "—"))
        print("\n入队 %d 条（%s）" % (
            sum(1 for r in made if "skipped" not in r),
            "dry-run 未写盘" if args.dry_run else str(QUEUE)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
