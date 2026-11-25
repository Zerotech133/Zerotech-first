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
def propose(desc, project, assignee, seats, heads, state, dry=False):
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
          "created_at": datetime.now(BEIJING).isoformat(timespec="seconds")}
    if not dry:
        append(ev)
        state.setdefault(tid, {"tid": tid, "status": "proposed", "desc_key": key})
    return {"tid": tid, "level": lv, "approver": who, "reasons": why, "dept": dept}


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
    ap.add_argument("--by", default="")
    ap.add_argument("--why", default="")
    ap.add_argument("--devtask", action="store_true", help="真建单（写共享任务账本，需显式）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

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
        if not args.devtask:
            print("[dry] 将执行：python tools/devtask.py new %s --project %s --approver %s"
                  % (tid, cur.get("project") or "general", cur.get("approver")))
            print("      真建单请加 --devtask（会写 .worktrees/tasks.json，属跨域写入）")
            return 0
        cmd = [sys.executable, "-X", "utf8", str(TOOLS / "devtask.py"), "new", tid,
               "--project", cur.get("project") or "general",
               "--approver", cur.get("approver") or "", cur.get("desc") or ""]
        r = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=180,
                           stdin=subprocess.DEVNULL)
        ok = r.returncode == 0
        append({"event": "dispatched" if ok else "rejected", "tid": tid,
                "by": "dispatch_task", "why": (r.stdout or r.stderr or "")[:300],
                "at": datetime.now(BEIJING).isoformat(timespec="seconds")})
        print("devtask rc=%d %s" % (r.returncode, (r.stdout or r.stderr or "")[:300]))
        return 0 if ok else 1

    # ---- 入队 ----
    made = []
    if args.desc:
        if not args.assignee:
            print("--assignee 必填（派给谁）；或先用 --from-suggest 从建议清单取")
            return 2
        r = propose(args.desc, args.project, args.assignee, seats, heads, state,
                    dry=args.dry_run)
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
                        dry=args.dry_run)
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
            "dry-run 未写盘" if args.dry_run else str(QUEUE.relative_to(REPO))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
