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
import re  # 2026-11-28：desc_key 归一化用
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

STATUS_ORDER = ["proposed", "approved", "dispatched", "accepted", "parked", "done", "rejected"]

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


def _devtask_record(ref_task: str) -> dict:
    """取 devtask 任务记录（只读）。kanban 卡号 / 空 / 查不到 → {}。"""
    ref = str(ref_task or "").strip()
    if not ref or ref.startswith("t_"):
        return {}
    try:
        data = json.loads((REPO / ".worktrees" / "tasks.json").read_text(encoding="utf-8"))
        rec = data.get(ref) if isinstance(data, dict) else None
        return rec if isinstance(rec, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def deliverable_of(ref_task: str) -> str:
    """这张卡「到底交付了什么」：code-diff / md-only / unknown。

    2026-11-30 t29：假闭环的根因是账本分不清这两件事 —— D-20261130-002 的 desc 要改门禁代码，
    LegionWorker 写了一份 7161B 的设计稿（md），devtask 标 done，worktree HEAD 未变、
    脏文件 0，账本上却和「真改好了代码」长得一模一样。所以 done 事件必须带产出类型。
    """
    rec = _devtask_record(ref_task)
    if not rec:
        return "unknown"
    produced = str(rec.get("produced") or "").strip()
    if produced in ("md-only", "code-diff"):
        return produced
    kind = str(rec.get("deliverable_kind") or "").strip().lower()
    if kind == "code" or rec.get("code_worker"):
        return "code-diff"
    if kind == "report" or rec.get("legion_worker"):
        return "md-only"
    return "unknown"


def _devtask_status(ref_task: str):
    """只读 devtask 账本中 ref_task 的状态；账本不可读/任务不存在返回 None。

    用于派单 done/rejected 回写校验：ref_task 仍是 doing/review 时说明
    任务账本未闭环（缺陷②的僵尸场景），必须告警而非静默。
    """
    ref = str(ref_task or "").strip()
    # 2026-11-30 t27：ref_task 可能是 kanban 卡号（t_ 前缀）—— 拿它去查 devtask 账本永远是
    # 查不到。改查 kanban；查不到就返回 None（调用方据此**不升级**，否则每张 done 卡都被误升级）。
    if ref.startswith("t_"):
        return kanban_status(ref)
    try:
        tasks = json.loads((REPO / ".worktrees" / "tasks.json").read_text(encoding="utf-8"))
        rec = tasks.get(ref)
        if not isinstance(rec, dict):
            return None
        return rec.get("status") or None
    except Exception:  # noqa: BLE001  fail-open：账本不可读按未知处理，不挡派单主链
        return None


# ---------------- legion_worker 写入可见性（2026-12-04 t2 · 断言 B）----------------
def legion_worker_of(ref_task: str):
    """这张卡在账本里是不是 legion_worker 执行单 → True / False / None。

    2026-12-04 t2：本文件原先全文没有 legion_worker 字样。一张 report 卡能不能被领，
    全靠 devtask.py 的**默认值**（`--kind` 缺省 report → legion_worker=true；2026-11-30
    t16 之前缺省是 code，那期间建的卡 legion_worker 永远不置）。派单侧看不到这个字段的
    后果：卡停在 dispatched、谁都没领，在派单账本上和正常卡长得一模一样，只能等 48h SLA
    超时才发现。所以建单成功后必须把账本事实读回来、落在 dispatched 事件上。
    """
    ref = str(ref_task or "").strip()
    if not ref or ref.startswith("t_"):      # kanban 卡号不走 devtask 账本
        return None
    rec = _devtask_record(ref)
    if not rec:
        return None
    return bool(rec.get("legion_worker"))


def kanban_progress(ref_task: str) -> dict:
    """kanban 卡进度（只读）→ {status, started, done}；非 kanban 卡号返回 {}。

    tasks.status 实测枚举（2026-12-04）：todo 4 / blocked 11 / cancelled 7 / done 144 /
    archived 44 —— **没有 running**。「真开工」看 started_at 是否非空，不看 status；
    「完成」看 status == done。别拿 task_runs.status 当卡状态：runs 里有
    crashed/rate_limited/timed_out 等执行尝试态，一张卡可以有多条 run。
    """
    kid = str(ref_task or "").strip()
    if not kid.startswith("t_") or not KANBAN_DB.exists():
        return {}
    try:
        import sqlite3
        con = sqlite3.connect("file:%s?mode=ro" % KANBAN_DB.as_posix(), uri=True)
        try:
            r = con.execute("SELECT status, started_at, completed_at FROM tasks WHERE id=? LIMIT 1",
                            (kid,)).fetchone()
        finally:
            con.close()
    except Exception:  # noqa: BLE001  库结构差异/文件锁 → 当作查不到，不挡主链
        return {}
    if not r:
        return {}
    return {"status": str(r[0] or "").strip().lower(),
            "started": bool(str(r[1] or "").strip()),
            "done": str(r[0] or "").strip().lower() == "done"}


def _needs_closeout(ref: str, st) -> bool:
    """该单 done 之后要不要升级 A0 收口。

    2026-11-30 t27：ref_task 可能是 kanban 卡号（t_ 前缀）。kanban 里查不到 → st=None，
    但「查不到」不等于「未闭环」，据此升级会让每张 done 卡都被误升级。所以：
      · t_ 前缀且查不到状态 → 不升级
      · 其余沿用原判据（doing/review/in_progress/blocked/None）
    """
    if st is None and str(ref or "").strip().startswith("t_"):
        return False
    return st in ("doing", "review", "in_progress", "blocked", None)


def _recently_escalated(state: dict, tid: str, window_h: float = 24.0) -> bool:
    """近 window_h 内该单是否已升级过（幂等闸，防 done/report 自动升级刷屏）。"""
    tr = trace(state, tid) or {}
    last = tr.get("last_escalated_at") or ""
    if not last:
        return False
    try:
        age = (datetime.now(BEIJING) - datetime.fromisoformat(last)).total_seconds() / 3600.0
        return age < window_h
    except ValueError:
        return True


def trace(state: dict, tid: str) -> dict | None:
    """一条单的全生命周期：事件 + 每步停留时长 + 是否超时。"""
    cur = state.get(tid)
    if not cur:
        return None
    evs = cur.get("events") or []
    # 2026-11-27 修：urged（催办）不是状态步 —— 若把它算进 steps，
    # 它的 dwell 会变成 0，等于「催一下就重置了 SLA 计时」，
    # 超期单会凭空变成不超期（实测催完 D-007 后 --overdue 立刻归零）。
    # 催办次数与时间另由 urge_count / last_urged_at 统计，不参与 dwell。
    # urged / escalated 都是旁注事件，不推进状态、不参与 dwell/SLA 计时
    evs = [e for e in evs if e.get("event") not in ("urged", "escalated", "reported")]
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
    all_evs = cur.get("events") or []
    urges = [e for e in all_evs if e.get("event") == "urged"]
    escs = [e for e in all_evs if e.get("event") == "escalated"]
    reps = [e for e in all_evs if e.get("event") == "reported"]
    return {"tid": tid, "status": cur.get("status"), "level": cur.get("level"),
            "approver": cur.get("approver"), "assignee": cur.get("assignee"),
            "desc": cur.get("desc"), "steps": steps,
            "ref_task": cur.get("ref_task") or "",
            "urge_count": len(urges),
            "last_urged_at": (urges[-1].get("at") if urges else ""),
            "escalate_count": len(escs),
            "last_escalated_at": (escs[-1].get("at") if escs else ""),
            "escalated_to": (escs[-1].get("to") if escs else ""),
            "report_count": len(reps),
            "last_report": (reps[-1] if reps else None),
            "meeting_id": cur.get("meeting_id") or "",
            "kanban_id": kbid,
            "overdue": any(s.get("overdue") for s in steps)}


def overdue_list(state: dict) -> list:
    out = []
    for tid in state:
        t = trace(state, tid)
        # 2026-12-14：parked = 已挂起待裁定，不再催办（否则催办上限形同虚设）
        if not t or t["status"] in ("done", "rejected", "parked"):
            continue
        # 2026-11-27 修：原判据用 t["overdue"]（= 历史上任一步超期过），
        # 会把「曾经卡过、现已推进到 dispatched 且只停留 7h」的单也列为超期催办。
        # 正确判据：只看**当前状态这一步**是否超期。
        last = t["steps"][-1] if t["steps"] else {}
        if not last.get("overdue"):
            continue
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
                  "approver", "reasons", "created_at", "ref_task",
                  # 2026-11-30 t23：卡片带文件范围/交付物类型/验收命令，建单时要读出来
                  # t31：intent 标记（modify/inspect/none）也要摊平，reconcile 要用
                  "deliverable_kind", "allowed_paths", "acceptance",
                  "intent", "intent_evidence", "allow_new_files"):
            if k in ev and k not in cur:
                cur[k] = ev[k]
        # 2026-11-30 修（缺陷 b）：ref_task 是**后置才有的**字段 —— proposed 里就写了
        # ref_task:""（propose() L275 恒定落键），于是下面「k not in cur」的语义让
        # dispatched 带回的非空 ref_task 永远进不来，两本账永远对不上。
        # 只对 ref_task 这一个键放行「非空覆盖空」：其它键仍先到先得，
        # 否则任意事件都能覆盖任意字段，风险面失控。
        rt = str(ev.get("ref_task") or "").strip()
        if rt and not str(cur.get("ref_task") or "").strip():
            cur["ref_task"] = rt
        # 2026-11-30 t15：`--regrade` 追加的 regraded 事件要能把「propose 时写死的
        # 定级」拉正（规则改了但存量卡存值不变 → --approve 只读 cur["approver"]，
        # A0 永远签不了）。与上面 ref_task 同构：**只对这三个键**放行「后者覆盖」，
        # 其它键（desc/assignee/project/dept/created_at…）仍先到先得 —— 否则任意
        # 事件都能改任意字段，历史就不可解释了。
        if ev.get("event") == "regraded":
            for _k in ("level", "approver", "reasons"):
                if _k in ev:
                    cur[_k] = ev[_k]
        if ev.get("event") == "proposed":
            cur["status"] = "proposed"
        elif ev.get("event") in ("approved", "dispatched", "accepted", "parked", "done", "rejected"):
            cur["status"] = ev["event"]
            cur.setdefault("approved_by", ev.get("by"))
        cur["last"] = ev
    return state


def append(ev: dict, path: Path = None) -> None:
    path = Path(path) if path else QUEUE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(ev, ensure_ascii=False) + "\n")


WORKTREES = REPO / ".worktrees"


def _ledger_has_task(tid: str) -> bool:
    """devtask 账本里有没有这张单（只读）。"""
    try:
        data = json.loads((WORKTREES / "tasks.json").read_text(encoding="utf-8"))
        return isinstance(data, dict) and tid in data
    except Exception:  # noqa: BLE001
        return False


def _worktree_exists(tid: str) -> bool:
    try:
        return (WORKTREES / tid).is_dir()
    except Exception:  # noqa: BLE001
        return False


def _ledger_status(tid: str) -> str:
    """devtask 账本里的 status（只读）；无条目/读失败返回空串。

    2026-12-14 修：--park 原先只看 dispatch_queue 的 status，不看 devtask 账本，
    结果把 11 张 tasks.json 已是 done 的卡也 park 了（两账从此不一致）。
    park 是把卡从催办队列摘出来，绝不能覆盖"这件事已经做完"这个事实。
    """
    try:
        data = json.loads((WORKTREES / "tasks.json").read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return ""
        rec = data.get(tid)
        if rec is None:
            # devtask drop 后键会带 ``-aborted-HHMMSS`` 后缀（2026-12-14 t11 实证：
            # 42 张 parked 里 4 张属这种），按精确单号 join 会漏，必须再扫一次前缀。
            for k, v in data.items():
                if str(k).startswith(tid + "-aborted-"):
                    rec = v
                    break
        rec = rec or {}
        return str(rec.get("status") or "")
    except Exception:  # noqa: BLE001
        return ""


def _branch_exists(tid: str) -> bool:
    """分支 task/<tid> 是否存在（只读 git 查询）。"""
    try:
        r = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--verify", "--quiet",
                            "task/%s" % tid], capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def probe_built(tid: str) -> dict:
    """查证「这张单到底建过没有」—— 决定补 ref_task 还是真补派。

    2026-11-30 t26：t6 之前 dispatch --devtask 建单成功但不写 ref_task，于是卡片停在
    dispatched + ref_task="" 的死状态（既不能再 dispatch —— 要求 approved；也不能
    accept/done —— 活没干）。一律重派会给「其实建过」的卡再造一个 worktree（实测单个
    509 MB）+ 一条重复任务，所以必须先查三处：devtask 账本 / .worktrees/<tid> / 分支
    task/<tid>。**任一为真即视为已建过**，只补写 ref_task。
    """
    ledger = _ledger_has_task(tid)
    wt = _worktree_exists(tid)
    branch = _branch_exists(tid)
    # t27：第 4 条判据 —— kanban。实测 3 张「死状态」卡在 kanban 里全是 done（活已经干完，
    # 只是从没把结果写回派单账本）。只查 devtask 三处会把它们判成 needs_dispatch，
    # 对已完成的活再造三个并行任务 + 3 个 worktree（约 1.5 GB），还可能被模型重做一遍。
    kanban = kanban_task_for_tid(tid)
    evidence = []
    if kanban:
        evidence.append("kanban")
    if ledger:
        evidence.append("ledger")
    if wt:
        evidence.append("worktree")
    if branch:
        evidence.append("branch")
    # ref_task 预填值：kanban 命中就写 kanban 卡号（t_ 前缀），否则写 devtask 的 tid
    return {"tid": tid, "ledger": ledger, "worktree": wt, "branch": branch,
            "kanban": kanban or "", "evidence": evidence,
            "ref": kanban or tid,
            "built": bool(evidence)}


def next_tid(state: dict) -> str:
    day = datetime.now(BEIJING).strftime("%Y%m%d")
    n = sum(1 for t in state if t.startswith("D-%s-" % day)) + 1
    return "D-%s-%03d" % (day, n)


def rules_fingerprint() -> str:
    """当前定级规则的指纹（L3_RULES + L2_RULES 的 sha256 前 12 位）。

    --regrade 写进事件，事后能回答「这条卡是按哪一版规则改的级」——
    规则以后再改，也能看出当时依据的是哪套判据。
    """
    blob = json.dumps([G.L3_RULES, G.L2_RULES], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


def desc_key(desc: str) -> str:
    """描述指纹（去噪后哈希）。

    2026-11-28：原实现直接 sha256 原文，导致「…+ 断言：」与「…+ 断言」判成两张单
    （实测 D-20261127-003 与 D-20261128-001 同内容因结尾冒号漏判，队列凭空多一张）。
    归一化：中英标点统一、压缩空白、去首尾与尾部标点。
    """
    t = str(desc or "")
    for a, b in (("：", ":"), ("（", "("), ("）", ")"), ("，", ","),
                 ("。", "."), ("；", ";"), ("、", ","), ("！", "!"), ("？", "?")):
        t = t.replace(a, b)
    t = re.sub(r"\s+", " ", t).strip()
    t = t.rstrip(":;,.!? ")
    return hashlib.sha256(t.encode("utf-8")).hexdigest()[:12]


def desc_key_legacy(desc: str) -> str:
    """改归一化之前的原文哈希 —— 只用于兼容历史单的重复检测。"""
    return hashlib.sha256(str(desc or "").encode("utf-8")).hexdigest()[:12]


# ---------------- 派单 ----------------
def propose(desc, project, assignee, seats, heads, state, dry=False, meeting_id="",
            ref_task="", deliverable_kind="", allowed_paths=None, acceptance="",
            allow_new_files=False):
    """ref_task：来源任务 id（如 devtask 的 K-STOCK-ANALYSIS-P2-7-20261030）。

    2026-11-27：加这一列是为了让「任务列表」能显示该任务已被派单、以及派单卡在哪个状态；
    没有它两本账永远对不上，界面上派完跟没派一样。只读关联，不写 devtask 账本。
    """
    lv, who, why = G.grade(desc, project, seats, heads, assignee)
    dept = (seats.get(assignee) or {}).get("dept") or ""
    key = desc_key(desc)
    # 兼容（2026-11-28 二次修）：只比「存的 desc_key」不够 ——
    # 历史单存的是归一化之前的原文哈希，两边的原文若差一个标点，两个 key 都对不上
    # （实测：D-003 存 726ff6b9fca3 [带冒号]，新单算出 5975ab2c3e24 [不带]，漏判）。
    # 正确做法：拿每条单自己的 desc 重算新 key 再比，让新旧算法在同一口径上对齐。
    legacy = desc_key_legacy(desc)
    for t in state.values():
        if t.get("status") in ("rejected", "done"):
            continue
        stored = t.get("desc_key")
        recomputed = desc_key(t.get("desc") or "") if t.get("desc") else None
        if stored in (key, legacy) or recomputed == key:
            # 2026-11-28：原来只回 tid/status，前端结果卡显示「? ｜ 审批人 —」。
            # 重复单也要能看出定级、审批人、承接，否则用户以为派丢了。
            return {"skipped": "重复派单（同描述已在队列）", "tid": t["tid"],
                    "status": t.get("status"), "level": t.get("level"),
                    "approver": t.get("approver"), "assignee": t.get("assignee")}
    tid = next_tid(state)
    ev = {"event": "proposed", "tid": tid, "desc": desc[:300], "desc_key": key,
          "project": project or "general", "assignee": assignee, "dept": dept,
          "level": lv, "approver": who, "reasons": why,
          "meeting_id": (meeting_id or "").strip(),
          "ref_task": str(ref_task or "").strip()[:120],
          "created_at": datetime.now(BEIJING).isoformat(timespec="seconds")}
    # 2026-11-30 t23：只有显式给了才落键（旧调用字段集不变）
    _kind = str(deliverable_kind or "").strip().lower()
    _paths = [str(x).strip() for x in (allowed_paths or []) if str(x).strip()]
    # 2026-11-30 t29：假闭环根因 —— `--desc` 建单不指定 kind 时卡片是 report，
    # LegionWorker 只会写一份 md（写满「执行结论/证据/风险/后续」就算过），worktree 一动不动，
    # 而 desc 里要求的其实是改代码。所以 code 卡必须建单时就带写域（沿用 t21 硬条件），
    # 建单阶段拒最便宜；report 卡带路径只 warn（不生效，但留档不至于误导）。
    if _kind == "code" and not _paths:
        raise SystemExit("--kind code 必须同时给 --allowed-paths <相对路径,…>："
                         "没有写域的代码单会被 legion_worker 拒绝执行（不猜写域）")
    if _kind in ("", "report") and _paths:
        # 2026-12-01 t39：**必须 stderr** —— `--json` 的 stdout 只允许有 JSON。
        # 这行以前打 stdout，把 `python dispatch_task.py --desc … --json` 的输出污染成
        # 「[warn]…\n{json}」，上游 meeting_to_dispatch._parse_propose_json 解析失败 →
        # 卡片静默不建、rc 仍是 0（比报错更糟：看不见）。
        print("[warn] --kind %s 的卡不使用 allowed_paths：%s（仅留档，执行时按 report 处理）"
              % (_kind or "report", ",".join(_paths)), file=sys.stderr)
    # 即便没显式指定也要落 "report"：账本必须一眼看出「这是报告卡」，
    # 否则又回到 D-20261130-002 那种「字段为空、只能靠猜」的假闭环形态。
    ev["deliverable_kind"] = (_kind or "report")[:16]
    # 2026-11-30 t31：给卡片打 intent 标记（复用会议侧 t24 的动词判据）。
    # 刻意**不拒绝**：D-20261130-004 是「晨会裁定」决策单，desc 里有「改」字但确实不该改代码；
    # 强行 SystemExit 会挡住它。所以只打标记 + warn，交给 reconcile 的风险清单盯。
    try:
        from meeting_to_dispatch import classify_intent  # noqa: WPS433
        _verdict, _reason, _ev_hit = classify_intent(ev.get("desc") or "")
        ev["intent"] = ("modify" if _verdict == "code"
                        else ("inspect" if _reason == "inspect_only" else "none"))
        ev["intent_evidence"] = _ev_hit
        if ev["intent"] == "modify" and (_kind or "report") != "code":
            print("[warn] 工单含修改动词 %r 但声明为 report（intent=modify）："
                  "若确为文档交付可忽略；要改代码请用 --kind code --allowed-paths …" % _ev_hit,
                  file=sys.stderr)
    except Exception as _e:  # noqa: BLE001  判据不可用不许挡住建单
        print("[warn] intent 判据不可用（%s），本卡不打 intent 标记" % type(_e).__name__,
              file=sys.stderr)
    if _paths:
        ev["allowed_paths"] = _paths[:50]
    if str(acceptance or "").strip():
        ev["acceptance"] = str(acceptance).strip()[:300]
    if allow_new_files:
        if _kind != "code" and _kind:
            raise SystemExit("--allow-new-files 只对 --kind code 生效")
        ev["allow_new_files"] = True
    if not dry:
        append(ev)
    # dry 也要登记进内存 state：否则连续 dry 每张单都算出同一个单号（2026-11-25 实测）
    state[tid] = {"tid": tid, "status": "proposed", "desc_key": key,
                  "level": lv, "approver": who, "assignee": assignee, "desc": desc[:300],
                  "meeting_id": ev["meeting_id"], "ref_task": ev["ref_task"],
                  "created_at": ev["created_at"], "events": [ev]}
    return {"tid": tid, "level": lv, "approver": who, "reasons": why, "dept": dept}


# ---------------- L1 代批（老田 2026-11-25 明确授权） ----------------
PROXY_MARK = "完成后审计"          # 单内自带可机检验收判据的标志
PROXY_RULE = "L1-proxy/2026-11-25"
PROXY_MAX_PER_RUN = 5              # 单次代批上限：审批权下放必须限量，超出要求分批

# ---------------- 催办上限与 parked（2026-12-14） ----------------
# 背景：2026-12-14 实测 dispatch_queue 1654 条事件里 urged 1166 / escalated 257，
# 而 done 仅 14；1166 条催办只压在 64 张单上（平均 18.2 次/张），最高一张被催 49 次、
# 升级 12 次、状态 12 天未动。根因不是催得不够，是 escalated 不是终态 ——
# 升级后卡片状态仍是 dispatched，下一轮 SLA 检查照旧超期，于是无限催下去。
# 处置：给催办设上限，达上限转 parked（停止催办，仍可被 approve/reject/reassign 唤醒）。
MAX_URGE_PER_CARD = 8              # 单张卡催办上限；达到后不再催，转 parked 等裁定
PARK_STATUS = "parked"             # 挂起待裁：不参与 SLA/催办，不是终态


KANBAN_CLI = Path(r"C:\Users\t\.hermes\bin\hermes.exe")
KANBAN_HOME = r"C:\Users\t\.hermes"


# 2026-11-29：agent_id 与 profile 目录名不一定一致。
# hermes kanban 把 assignee 转小写去找 profile，凡目录名与 agent_id 小写不同的必须映射，
# 否则卡建成功后永远停在 ready —— worker 找不到 profile 就不会领取（实测 D-20261128-009
# 派给 A0 后 44 分钟无人领，因为 profiles/ 下没有 a0，真名是 tianfeng）。
# 核对方式：ls ~/.hermes/profiles/ 与 org.json command_hq/departments 的 agent_profiles 对照。
SEAT_PROFILE_MAP = {
    "A0": "tianfeng",      # 田丰（profiles/tianfeng/config.yaml 首行：「田丰 profile 配置」）
    "DATA1": "zhangsong",  # 张松（profiles/zhangsong/config.yaml 首行：「张松…profile 配置」）
}


def resolve_profile(assignee: str) -> str:
    """agent_id → 真实 profile 目录名。映射表命中就返回映射值，否则原样返回。"""
    aid = (assignee or "").strip()
    if not aid:
        return aid
    return SEAT_PROFILE_MAP.get(aid.upper()) or SEAT_PROFILE_MAP.get(aid) or aid


# ---------------- 归因兜底（2026-11-30 P1-d）----------------
# 背景（t7 实测）：dispatch_task --devtask 直接调 `devtask.py new`，而 devtask 有归因闸
# （devtask.py:_attribution_gate）——AGENT_NAME / DEVTOOL_AGENT 都为空时 rc=2 直接拒建单，
# 原文 `[attribution] 拒绝建单：请先设置 AGENT_NAME 或 DEVTOOL_AGENT`。dispatch_task 收到
# rc≠0 就 append 一条 **rejected**，而队列是 append-only，卡被打脏拉不回来。
# 之前只有调用方自觉（meeting_to_dispatch 设了、ops 的日跑包装器设了、t7 手动设了），
# 任何人/脚本直接调 dispatch_task 都可能在无人察觉时批量打脏。
# 兜底原则：环境优先（不覆盖调用方身份）；环境为空才按**承接席码**推导；
# 推导不出来的绝不默认成某个固定席位，直接拒绝并说清怎么补。
AGENT_ALIAS = {"TIANFENG": "A0"}   # owner_domain.json 里没有 TIANFENG（田丰的合法席码是 A0）

# 2026-12-13 t66：承接席形状与 devtask.py 的 --assignee 校验保持一致（同一正则，两处都拦）。
# 队列侧先拦住，才能做到「建单前 fail-closed」—— 否则 devtask 会先 worktree add 再拒，
# 留下一个只有目录没有单的半成品。
ASSIGNEE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _owner_known(code: str):
    """该席码在 owner_domain 里认不认：True / False / None（不可判定）。只读。"""
    try:
        if str(TOOLS) not in sys.path:
            sys.path.insert(0, str(TOOLS))
        import devtask as _dev  # 延迟导入：只有走兜底时才需要
        ok, _domain, _size = _dev._owner_check(code)
        return ok
    except Exception:  # noqa: BLE001  读不到取值域时按不可判定处理（fail-open，只告警）
        return None


def resolve_attribution(assignee: str, env: dict | None = None):
    """→ (agent|None, mode, why)。mode ∈ {'env','derived','refused'}。

    · 'env'     ：AGENT_NAME / DEVTOOL_AGENT 已设 → 原样沿用（agent=None 表示不改环境）
    · 'derived' ：两者皆空 → 按承接席码推导，agent 为推导结果（需写进子进程环境）
    · 'refused' ：承接席为空 / 推导出的码在 owner_domain 里不认 → 不猜，不调 devtask
    """
    env = os.environ if env is None else env
    for k in ("AGENT_NAME", "DEVTOOL_AGENT"):
        if str(env.get(k) or "").strip():
            return None, "env", "%s 已设" % k
    raw = (assignee or "").strip()
    if not raw:
        return None, "refused", "承接席为空，无法推导归因（devtask 会拒建单）"
    code = AGENT_ALIAS.get(raw.upper(), raw.upper())
    known = _owner_known(code)
    if known is False:
        return None, "refused", ("承接席 %s 推导出的 %s 不在 owner_domain（org.json/profile_seats）"
                                 "——不猜；请显式设 AGENT_NAME=<合法席码> 后重跑" % (raw, code))
    note = ("AGENT_NAME 未设，按承接席 %s 兜底为 %s" % (raw, code)) if raw.upper() == code else \
           ("AGENT_NAME 未设，按承接席 %s 兜底为 %s（%s 不在 owner_domain，映射到 A0）"
            % (raw, code, raw.upper()))
    if known is None:
        note += "；取值域不可判定，仅告警"
    return code, "derived", note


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


def kanban_task_for_tid(tid: str) -> str | None:
    """按 **title 含 tid** 反查 kanban 卡号（只读）。

    2026-11-30 t27：`kanban_task_for()` 只认 idempotency_key，而 t6 之前派出去的那批卡
    没写 idempotency_key —— 用 title 反查才找得到。实测 3 张死状态卡在 kanban 里都是 done。
    """
    if not KANBAN_DB.exists():
        return None
    try:
        import sqlite3
        con = sqlite3.connect("file:%s?mode=ro" % KANBAN_DB.as_posix(), uri=True)
        try:
            r = con.execute(
                # 不引用 created_at 等可选列：库结构稍有差异也不该让判据失效
                "SELECT id FROM tasks WHERE title LIKE ? LIMIT 1",
                ("%" + str(tid) + "%",)).fetchone()
            return r[0] if r else None
        finally:
            con.close()
    except Exception:  # noqa: BLE001  库不存在/表结构不同/无 title 列 → 一律当作查不到
        return None


def kanban_status(kid: str) -> str | None:
    """kanban 卡状态（只读）。查不到/库坏 → None。"""
    if not KANBAN_DB.exists() or not str(kid or "").strip():
        return None
    try:
        import sqlite3
        con = sqlite3.connect("file:%s?mode=ro" % KANBAN_DB.as_posix(), uri=True)
        try:
            r = con.execute("SELECT status FROM tasks WHERE id=? LIMIT 1",
                            (str(kid),)).fetchone()
            return r[0] if r else None
        finally:
            con.close()
    except Exception:  # noqa: BLE001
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
    # 2026-11-29：转成真实 profile 名，否则 kanban 找不到 profile 卡会永远 ready
    assignee = resolve_profile(assignee)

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


# ---------------- 五态推进：accept / done 的唯一写入口（2026-12-04 t2） ----------------
AUTO_ACCEPT_ENV = "DISPATCH_AUTO_ACCEPT"


def auto_accept_enabled(env=None) -> bool:
    """自动 accept/done 的总开关。**默认 off**（见 sync_plan 的说明）。"""
    src = os.environ if env is None else env
    return str(src.get(AUTO_ACCEPT_ENV) or "").strip().lower() in ("1", "true", "yes", "on")


def advance(tid, want, by, why, state, dry=False, auto=False, basis=""):
    """把一张卡推进到 accepted / done —— **唯一写入口**（CLI 与 --sync 共用）。

    2026-12-04 t2（断言 B）：本文件此前 accept 只有 CLI 一条路，全仓没有任何调用方
    （`grep 'dispatch_task.py.*--accept'` 0 命中）→ 派出去的卡永久停在 dispatched，
    历史账本里五态闭环一张都没有（两张 done 卡都是 approved→accepted→done 同秒，
    跳过 dispatched）。现在把推进逻辑收成一个函数，`--accept/--done` 与 `--sync` 都调它：
    护栏只有一份，自动路径不会比人工路径松。

    返回 rc：0 已推进 / 2 无此单或缺 --by / 3 状态不许。
    """
    if want not in ("accepted", "done"):
        raise ValueError("want 只能是 accepted / done")
    cur = state.get(tid)
    if not cur:
        print("队列里没有 %s" % tid)
        return 2
    if not by:
        print("--by 必填（谁接/谁完成）")
        return 2
    why = str(why or "")[:300]
    if want == "accepted":
        # 2026-11-29 裁定（D-20261128-003 A）：accepted 必须后置 dispatched。
        # 缺陷①根因 = approved 直跳 accepted：D-20261127-003 approved 9 秒后
        # accepted，而 dispatched（建单步骤）从未发生 → 无 kanban 卡、无 devtask
        # 任务 =「接了单未开工」。收紧后只有 dispatched 能接单。
        if cur.get("status") != "dispatched":
            print("只有 dispatched 能接单（先 --dispatch 建单）；当前 %s" % cur.get("status"))
            return 3
        ev = {"event": "accepted", "tid": tid, "by": by, "why": why,
              "at": datetime.now(BEIJING).isoformat(timespec="seconds")}
        if auto:
            ev["auto"] = True
            ev["basis"] = basis
        if not dry:
            append(ev)
        print("%s 已接单 → %s（%s）" % (tid, by, why or "-"))
        return 0
    if cur.get("status") not in ("accepted", "dispatched"):
        print("只有 accepted/dispatched 能完成；当前 %s" % cur.get("status"))
        return 3
    ev = {"event": "done", "tid": tid, "by": by, "why": why,
          "at": datetime.now(BEIJING).isoformat(timespec="seconds")}
    if auto:
        ev["auto"] = True
        ev["basis"] = basis
    # t29：done 必须写清产出类型，别让「写了份 md」和「改好了代码」在账本上长得一样
    _dlv = deliverable_of(cur.get("ref_task") or "")
    ev["deliverable"] = _dlv
    if _dlv == "md-only":
        label = "已完成（产出类型：md-only｜report 卡只写了文档，未改代码）"
    elif _dlv == "code-diff":
        label = "已完成（产出类型：code-diff｜代码已改并提交）"
    else:
        label = "已完成（产出类型：unknown｜查不到 devtask 记录）"
    # 2026-11-29 裁定（D-20261128-003 B）：done 必须回写校验任务账本。
    # 缺陷② = 派单 done 后 devtask 任务仍 review 挂 25.5 天无人发现。回写规则：读
    # ref_task 的 devtask 状态，未闭环（doing/review）时追加 escalated 事件升级 A0，不许静默。
    ref = str(cur.get("ref_task") or "").strip()
    if ref:
        st = _devtask_status(ref)
        ev["ref_task"] = ref
        ev["ref_task_status"] = st
        if _needs_closeout(ref, st):
            note = ("派单 done 但任务 %s 未闭环（devtask 状态=%s），"
                    "请收口（merge 或 drop）" % (ref, st or "未知"))
            print("[回写] %s" % note)
    if not dry:
        append(ev)
    # done 落盘后再升级（升级事件引用 done 之后的 trace 状态）
    if ref and not dry:
        st = _devtask_status(ref)
        if _needs_closeout(ref, st) and not _recently_escalated(state, tid):
            note = ("派单 done 但任务 %s 未闭环（devtask 状态=%s），"
                    "请收口（merge 或 drop）" % (ref, st or "未知"))
            append({"event": "escalated", "tid": tid, "to": "A0",
                    "by": "dispatch_task/done",
                    "why": note[:300], "from_approver": cur.get("approver"),
                    "status": "done", "at": datetime.now(BEIJING)
                    .isoformat(timespec="seconds")})
    print("%s %s → %s（%s）" % (tid, label, by, why or "-"))
    return 0


def sync_plan(state, tid="__ALL__"):
    """按**执行侧实况**推导该推的态 → [(tid, want, by, basis)]（只算不写）。

    判据（两本账各用自己的字段，不猜）：
      · devtask 账本：execution_status == claimed → accepted（worker 真领单）
                      status == done 或 execution_status == done → done（产出已过 evidence 闸）
      · kanban：started_at 非空且未 done → accepted；tasks.status == done → done
    `queued` **不算接单**：排队不等于开工，worker 可能一轮就 failed/needs_evidence，
    把 queued 写成 accepted 就是本任务要消灭的那种假闭环。

    为什么开关默认 off（三条，都是实测教训）：
      ① accepted 是**署名**事件（谁接了这单）。自动署名把责任边界抹平，而队列是
         append-only —— 写错了撤不回来，只能再追加一条更正，历史从此不可解释。
      ② claimed ≠ 开工：legion_worker 领单后可能立刻 failed（实测 runs 里
         crashed 106 / timed_out 96 / rate_limited 201）。自动 accept 会把「领了就死」
         记成「已接单」，正是缺陷①的同构翻版，只不过这次是机器造的假。
      ③ 账本里有历史遗留形态（t_ 卡号、老 explore 单、code_worker 混标），
         自动推进会成批改状态且无人察觉；开关让人显式承认「这一批」。
    """
    rows = []
    for t_id, c in sorted(state.items()):
        if tid and tid != "__ALL__" and t_id != tid:
            continue
        st = str(c.get("status") or "")
        if st not in ("dispatched", "accepted"):
            continue
        ref = str(c.get("ref_task") or "").strip()
        kb = kanban_progress(ref) if ref.startswith("t_") else {}
        if kb:
            who = str(c.get("assignee") or "kanban")
            if kb["done"]:
                if st == "dispatched":
                    rows.append((t_id, "accepted", who,
                                 "kanban 已开工并完成，补记接单（started_at 非空）"))
                rows.append((t_id, "done", who, "kanban status=done"))
            elif kb["started"] and st == "dispatched":
                rows.append((t_id, "accepted", who, "kanban started_at 非空（worker 已开工）"))
            continue
        rec = _devtask_record(ref)
        if not rec:
            continue
        ex = str(rec.get("execution_status") or "").strip().lower()
        led = str(rec.get("status") or "").strip().lower()
        who = str(rec.get("agent") or rec.get("owner") or "legion_worker")
        if led == "done" or ex == "done":
            if st == "dispatched":
                rows.append((t_id, "accepted", who,
                             "账本已 done，按 claimed_at 补记接单（worker 已领并完成）"))
            rows.append((t_id, "done", who,
                         "账本 status=%s/execution_status=%s（产出已过闸）"
                         % (led or "-", ex or "-")))
        elif st == "dispatched" and ex == "claimed":
            rows.append((t_id, "accepted", who, "账本 execution_status=claimed（worker 已领单）"))
    return rows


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
    ap.add_argument("--sync", nargs="?", const="__ALL__", default="",
                    help="按执行侧实况推进派单卡（accept/done 的自动调用点）：不带值=全部，"
                         "或指定单号。只读两份账本，不写 kanban；默认 dry-run，写盘需 --apply 且"
                         "开关打开（%s=1 或 --auto-accept）" % AUTO_ACCEPT_ENV)
    ap.add_argument("--auto-accept", action="store_true",
                    help="本次运行打开自动 accept/done 开关（默认关闭，见 sync_plan 的三条理由）")
    ap.add_argument("--trace", default="")
    ap.add_argument("--regrade", default="", metavar="TID",
                    help="按**现行** grade 规则重判单张卡的 level/approver，追加 regraded 事件；"
                         "默认 dry-run，--apply 才写（解决存量卡定级写死、原审批人签不了）")
    ap.add_argument("--overdue", action="store_true")
    ap.add_argument("--audit-redispatch", action="store_true",
                    help="只读审计：列出 dispatched 且 ref_task 为空的卡，标注 needs_backfill/needs_dispatch")
    ap.add_argument("--urge", nargs="?", const="__ALL__", default="",
                    help="催办：单号，或不带值=催所有超期 proposed 单（幂等：同单 6h 内不重复催）")
    ap.add_argument("--min-hours", type=float, default=6.0,
                    help="催办幂等窗口（小时），默认 6")
    ap.add_argument("--escalate", nargs="?", const="__ALL__", default="",
                    help="升级上报指挥部：不带值=升级「超期且已催>=2次」的单，或指定单号")
    ap.add_argument("--park", nargs="?", const="__ALL__", default="",
                    help="挂起待裁：单号，或不带值=把所有催办达上限(%d 次)的单转 parked；"
                         "parked 不参与 SLA/催办，仍可被 approve/reject/reassign 唤醒；"
                         "默认 dry-run，加 --apply 才写" % MAX_URGE_PER_CARD)
    ap.add_argument("--unpark", nargs="?", const="__ALL__", default="",
                    help="纠正误挂起：单号，或不带值=把所有 parked 且 tasks.json 已 done 的卡恢复为 done；"
                         "判据是「两账不一致时以 devtask 账本为准」；默认 dry-run，加 --apply 才写")
    ap.add_argument("--to", default="A0", help="升级对象，默认 A0（幕府参谋长）")
    ap.add_argument("--min-escalate-hours", type=float, default=24.0,
                    help="升级幂等窗口（小时），默认 24")
    ap.add_argument("--report", default="", metavar="TID",
                    help="汇报：对已接的单追加汇报（不新建单）。须配 --rtype/--why")
    ap.add_argument("--rtype", default="progress",
                    choices=["progress", "blocked", "need_help", "wrong"],
                    help="汇报类型：progress 进度 / blocked 阻塞 / need_help 需支援 / wrong 判断有误")
    ap.add_argument("--need", default="",
                    help="需支援时点名席位，逗号分隔（如 DEV3,DATA3）")
    ap.add_argument("--proxy-approve", default="",
                    help="L1 代批：<tid> 或 all（all=代批该审批人名下所有合格单）")
    ap.add_argument("--eligible", action="store_true", help="列出有代批资格的单")
    ap.add_argument("--by", default="")
    ap.add_argument("--why", default="")
    ap.add_argument("--devtask", action="store_true", help="旧路径：真建单写共享任务账本（不推荐，默认走 kanban）")
    ap.add_argument("--max-runtime", type=int, default=3600,
                    help="派到 kanban 时的 max_runtime 秒（默认 3600；内网模型 ~15.7s/轮，复杂任务要放大）")
    ap.add_argument("--kind", default="", choices=["", "code", "report"],
                    help="交付物类型（t23）：code=代码单（必须配 --allowed-paths）；report=报告单")
    ap.add_argument("--allowed-paths", default="",
                    help="代码单的写域白名单（逗号分隔的相对路径），落 allowed_paths")
    ap.add_argument("--acceptance", default="",
                    help="代码单的验收命令（单条、白名单内），落 acceptance")
    ap.add_argument("--allow-new-files", action="store_true",
                    help="允许该单新建白名单内的文件（仅 code 单；默认关，逐单显式开白）")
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

    if args.regrade:
        tid = args.regrade
        cur = state.get(tid)
        if not cur:
            print("队列里没有 %s" % tid)
            return 2
        st_now = str(cur.get("status") or "")
        if st_now in ("done", "rejected"):
            print("%s 状态为 %s（已终结），历史定级不追改；拒绝对已终结单 regrade" % (tid, st_now))
            return 3
        lv_old = str(cur.get("level") or "")
        who_old = str(cur.get("approver") or "")
        lv_new, who_new, why_new = G.grade(
            str(cur.get("desc") or ""), str(cur.get("project") or ""),
            seats, heads, str(cur.get("assignee") or ""))
        if lv_new == lv_old and who_new == who_old:
            print("%s 无需变更：现行规则重判仍为 %s / 审批人 %s（不写事件）"
                  % (tid, lv_old or "?", who_old or "?"))
            return 0
        ev = {"event": "regraded", "tid": tid,
              "from_level": lv_old, "from_approver": who_old,
              "to_level": lv_new, "to_approver": who_new,
              # 下面三个键才是 fold() 放行覆盖的那三个
              "level": lv_new, "approver": who_new, "reasons": why_new,
              "rules": rules_fingerprint(),
              "by": args.by or "dispatch_task/regrade",
              "why": (args.why or "")[:300],
              "at": datetime.now(BEIJING).isoformat(timespec="seconds")}
        print("%s 重判：%s/%s → %s/%s（依据：%s）"
              % (tid, lv_old or "?", who_old or "?", lv_new, who_new,
                 "；".join(why_new)))
        if args.dry_run or not args.apply:
            print("[dry] 未写盘。真写请加 --apply（追加一条 regraded 事件，append-only，不改历史）")
            print("[dry] 事件：%s" % json.dumps(ev, ensure_ascii=False))
            return 0
        append(ev)
        print("%s 已写入 regraded｜rules=%s｜by=%s" % (tid, ev["rules"], ev["by"]))
        return 0

    if args.audit_redispatch:
        rows = []
        for t_id, c in sorted(state.items()):
            if str(c.get("status") or "") != "dispatched":
                continue
            if str(c.get("ref_task") or "").strip():
                continue
            pr = probe_built(t_id)
            rows.append({"tid": t_id, "desc": str(c.get("desc") or "")[:60],
                         "assignee": c.get("assignee") or "", "level": c.get("level") or "",
                         "ledger": pr["ledger"], "worktree": pr["worktree"],
                         "branch": pr["branch"], "kanban": pr["kanban"],
                         "evidence": pr["evidence"], "ref_prefill": pr["ref"],
                         "verdict": "needs_backfill" if pr["built"] else "needs_dispatch"})
        if args.json:
            print(json.dumps({"total": len(rows), "rows": rows}, ensure_ascii=False, indent=1))
            return 0
        print("dispatched 且 ref_task 为空：%d 张" % len(rows))
        for r in rows:
            print("  %-16s %-14s evidence=%-22s ref=%-12s → %s  %s"
                  % (r["tid"], r["assignee"], ",".join(r["evidence"]) or "-",
                     r["ref_prefill"], r["verdict"], r["desc"]))
        if not rows:
            print("  （没有死状态卡）")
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
        # 2026-12-04 t2：推进逻辑已收进 advance()（唯一写入口，--sync 同源）。
        # 行为与文案逐字不变：'只有 dispatched 能接单' 仍是那句话。
        return advance(args.accept or args.done,
                       "accepted" if args.accept else "done",
                       args.by, args.why, state, dry=args.dry_run)

    if args.sync:
        # accept/done 的**自动调用点**：读两份账本（dispatch 队列 / tasks.json / kanban 只读），
        # 把 dispatched 的卡按实况推到 accepted / done。开关默认 off（理由见 sync_plan）。
        plan = sync_plan(state, args.sync)
        on = bool(args.auto_accept) or auto_accept_enabled()
        write = on and bool(args.apply) and not args.dry_run
        n_acc = sum(1 for p in plan if p[1] == "accepted")
        n_done = sum(1 for p in plan if p[1] == "done")
        if not plan:
            print("无可推进的卡（判据：dispatched 且 账本 execution_status=claimed / "
                  "status=done，或 kanban started_at 非空 / status=done）")
            print("would_accept=0 would_done=0 applied=0")
            return 0
        rc_all = 0
        applied = 0
        for t_id, want, by, basis in plan:
            print("  %-16s %-10s → %-8s by=%-12s %s%s" % (
                t_id, state.get(t_id, {}).get("status") or "?", want, by, basis,
                "" if write else "   [not-applied]"))
            if not write:
                continue
            rc = advance(t_id, want, args.by or by, basis, state,
                         dry=False, auto=True, basis=basis)
            rc_all = rc_all or rc
            if rc == 0:
                applied += 1
            state = fold()      # 一次一折：同一张卡的 accepted→done 要按推进后的状态判
        if not write:
            reasons = []
            if not args.apply:
                reasons.append("缺 --apply")
            if not on:
                reasons.append("开关 %s 关（默认 off）" % AUTO_ACCEPT_ENV)
            if args.dry_run:
                reasons.append("显式 --dry-run")
            print("[not-applied] %s。打开方式：--apply + 开关（%s=1 或 --auto-accept）"
                  % ("、".join(reasons) or "-", AUTO_ACCEPT_ENV))
        print("would_accept=%d would_done=%d applied=%d" % (n_acc, n_done, applied))
        return rc_all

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

    if args.unpark:
        # 2026-12-14：纠正误挂起。--park 修前的判据只看 dispatch_queue 的 status，
        # 把 11 张 tasks.json 已 done 的卡也 park 了，导致「已完成」被覆盖成「挂起」。
        # 判据：两账不一致时以 devtask 账本为准 —— 账本 done 就恢复成 done。
        if args.unpark == "__ALL__":
            targets = [tid for tid in state
                       if trace(state, tid) and trace(state, tid)["status"] == "parked"]
        else:
            targets = [args.unpark]
        if not targets:
            print("无 parked 卡可纠正")
            return 0
        nowt = datetime.now(BEIJING)
        done, skipped = 0, []
        for t in targets:
            tr = trace(state, t)
            if not tr:
                skipped.append((t, "队列无此单"))
                continue
            if tr.get("status") != "parked":
                skipped.append((t, "不是 parked（%s）" % tr.get("status")))
                continue
            led = _ledger_status(t)
            if led != "done":
                skipped.append((t, "账本状态=%r，非 done，保持挂起" % led))
                continue
            ev = {"event": "done", "tid": t,
                  "by": args.by or "dispatch_task",
                  "why": "纠正误 park：tasks.json 已 done，两账不一致时以账本为准",
                  "from_status": "parked",
                  "ledger_status": led,
                  "at": nowt.isoformat(timespec="seconds")}
            done += 1
            if not args.apply:
                print("将恢复 %s：parked → done（账本 status=%s）—— dry-run，加 --apply 才写" % (t, led))
            else:
                append(ev)
                print("已恢复 %s：parked → done（账本 status=%s）" % (t, led))
        for t, w in skipped:
            print("跳过 %s：%s" % (t, w))
        print("恢复：计划 %d 张 / 实际写入 %d 条" % (done, 0 if not args.apply else done))
        return 0

    if args.park:
        # 2026-12-14：把催办达上限的单转 parked —— 给「无限催办」一个出口。
        # 只追加 parked 事件（不改历史事件），status 由事件流推导。
        # parked 不参与 SLA/催办，但仍可被 --approve/--reject/--reassign 唤醒。
        if args.park == "__ALL__":
            targets = []
            for x in overdue_list(state):
                t = trace(state, x["tid"])
                if t and (t.get("urge_count") or 0) >= MAX_URGE_PER_CARD:
                    targets.append(x["tid"])
        else:
            targets = [args.park]
        if not targets:
            print("无「催办达上限(%d 次)」的单可挂起（可用 --park <单号> 显式挂起）" % MAX_URGE_PER_CARD)
            return 0
        nowt = datetime.now(BEIJING)
        done, skipped = 0, []
        for t in targets:
            tr = trace(state, t)
            if not tr:
                skipped.append((t, "队列无此单"))
                continue
            if tr.get("status") in ("done", "rejected", "parked"):
                skipped.append((t, "已是终态或已挂起（status=%s）" % tr.get("status")))
                continue
            # 2026-12-14 修：账本里已 done 的卡不许 park（否则把"做完了"覆盖成"挂起"）
            led = _ledger_status(t)
            if led == "done":
                skipped.append((t, "tasks.json 已 done，不 park（账本已完成的事实优先）"))
                continue
            ev = {"event": "parked", "tid": t,
                  "by": args.by or "dispatch_task",
                  "why": (args.why or "催办 %d 次达上限，停止催办，待指挥部裁定" % (
                      tr.get("urge_count") or 0))[:300],
                  "from_status": tr.get("status"),
                  "urge_count": tr.get("urge_count") or 0,
                  "escalate_count": tr.get("escalate_count") or 0,
                  "at": nowt.isoformat(timespec="seconds")}
            done += 1
            if not args.apply:
                print("将挂起 %s（%s，已催 %d 次）—— dry-run，加 --apply 才写" % (
                    t, tr.get("status"), ev["urge_count"]))
            else:
                append(ev)
                print("已挂起 %s：%s → parked（已催 %d 次）" % (
                    t, tr.get("status"), ev["urge_count"]))
        for t, w in skipped:
            print("跳过 %s：%s" % (t, w))
        print("挂起：计划 %d 张 / 实际写入 %d 条" % (done, 0 if not args.apply else done))
        return 0

    if args.urge:
        # 2026-11-27 B：超期催办。只追加 urged 事件，不改 state（append-only 纪律）。
        all_over = overdue_list(state)
        if args.urge == "__ALL__":
            targets = [x["tid"] for x in all_over]
        else:
            targets = [args.urge]
        if not targets:
            print("无超期单可催（SLA：proposed 24h / approved 24h / dispatched 48h / accepted 72h）")
            return 0
        nowt = datetime.now(BEIJING)
        done, skipped = 0, []
        for t in targets:
            tr = trace(state, t)
            if not tr:
                skipped.append((t, "队列无此单"))
                continue
            # 2026-12-14：催办上限 —— 达上限的卡不再催，改由 --park 挂起
            if (tr.get("urge_count") or 0) >= MAX_URGE_PER_CARD:
                skipped.append((t, "已催 %d 次达上限(%d)，请 --park 挂起" % (
                    tr.get("urge_count") or 0, MAX_URGE_PER_CARD)))
                continue
            last = tr.get("last_urged_at") or ""
            if last:
                try:
                    age_h = (nowt - datetime.fromisoformat(last)).total_seconds() / 3600.0
                except ValueError:
                    age_h = 1e9
                if age_h < float(args.min_hours):
                    skipped.append((t, "%.1fh 前刚催过（窗口 %.0fh）" % (age_h, args.min_hours)))
                    continue
            ev = {"event": "urged", "tid": t,
                  "by": args.by or "dispatch_task",
                  "why": (args.why or "超期未处置，自动催办")[:300],
                  "approver": tr.get("approver") or "",
                  "status": tr.get("status"),
                  "urge_no": (tr.get("urge_count") or 0) + 1,
                  "at": nowt.isoformat(timespec="seconds")}
            if not args.dry_run:
                append(ev)
            done += 1
            print("催办 %s → %s（第 %d 次，状态 %s）" % (
                t, tr.get("approver") or "-", ev["urge_no"], tr.get("status")))
        for t, why_skip in skipped:
            print("跳过 %s：%s" % (t, why_skip))
        print("催办 %d 张%s" % (done, "（dry-run 未写盘）" if args.dry_run else "（已写入事件流）"))
        return 0

    if args.escalate:
        # 2026-11-27 D-007：催办无效 → 上报指挥部。只追加事件，不改状态。
        if args.escalate == "__ALL__":
            targets = []
            for x in overdue_list(state):
                t = trace(state, x["tid"])
                if t and (t.get("urge_count") or 0) >= 2:
                    targets.append(x["tid"])
        else:
            targets = [args.escalate]
        if not targets:
            print("无「超期且已催>=2次」的单可升级（可用 --escalate <单号> 显式升级）")
            return 0
        nowt = datetime.now(BEIJING)
        done, skipped = 0, []
        for t in targets:
            tr = trace(state, t)
            if not tr:
                skipped.append((t, "队列无此单"))
                continue
            last = tr.get("last_escalated_at") or ""
            if last:
                try:
                    age_h = (nowt - datetime.fromisoformat(last)).total_seconds() / 3600.0
                except ValueError:
                    age_h = 1e9
                if age_h < float(args.min_escalate_hours):
                    skipped.append((t, "%.1fh 前刚升级过（窗口 %.0fh）" % (
                        age_h, args.min_escalate_hours)))
                    continue
            cur_approver = tr.get("approver") or "-"
            ev = {"event": "escalated", "tid": t, "to": args.to,
                  "by": args.by or "dispatch_task",
                  "why": (args.why or "催办 %d 次无响应，升级上报" % (tr.get("urge_count") or 0))[:300],
                  "from_approver": cur_approver,
                  "status": tr.get("status"),
                  "urge_count": tr.get("urge_count") or 0,
                  "at": nowt.isoformat(timespec="seconds")}
            if not args.dry_run:
                append(ev)
            done += 1
            print("升级 %s：%s → %s（已催 %d 次）" % (
                t, cur_approver, args.to, ev["urge_count"]))
        for t, w in skipped:
            print("跳过 %s：%s" % (t, w))
        print("升级 %d 张%s" % (done, "（dry-run 未写盘）" if args.dry_run else "（已写入事件流）"))
        return 0

    if args.report:
        # 2026-11-28：汇报 = 对已接单的反馈，追加事件不新建单。
        # 2026-11-29 裁定（D-20261128-003 C）：reported 必须带下游动作，不许只留痕。
        #   blocked   → 自动升级给 A0（升级收口）
        #   need_help → 自动升级给 A0（注明点名席位，供派单）
        #   wrong     → 自动升级给审批人（重新裁定）
        # 幂等闸：24h 内已升级过的单不重复升级（防刷屏）。
        tid = args.report
        cur = state.get(tid)
        if not cur:
            print("队列里没有 %s" % tid)
            return 2
        tr = trace(state, tid)
        if not tr or tr.get("status") in ("done", "rejected"):
            print("%s 状态为 %s，已关闭的单不需要汇报" % (tid, (tr or {}).get("status")))
            return 3
        if not args.by:
            print("--by 必填（谁在汇报）")
            return 2
        why = (args.why or "").strip()
        if not why:
            print("--why 必填：汇报必须说明具体内容（不接受空汇报）")
            return 2
        need = [x.strip() for x in (args.need or "").split(",") if x.strip()]
        if args.rtype == "need_help" and not need:
            print("--rtype need_help 必须配 --need 点名席位（否则无法分派）")
            return 2
        ev = {"event": "reported", "tid": tid, "by": args.by,
              "rtype": args.rtype, "why": why[:500], "need": need,
              "status_at": tr.get("status"),
              "urge_count": tr.get("urge_count") or 0,
              "at": datetime.now(BEIJING).isoformat(timespec="seconds")}
        if not args.dry_run:
            append(ev)
        # 下游动作（2026-11-29）：三类非 progress 汇报 → 自动升级
        down = ""
        if args.rtype != "progress" and not args.dry_run:
            if not _recently_escalated(state, tid):
                if args.rtype == "wrong":
                    to = tr.get("approver") or "A0"
                    down = ("自动升级：%s 汇报 wrong，升级给审批人 %s 重新裁定"
                            % (tid, to))
                else:
                    to = "A0"
                    extra = "（点名支援席位：%s）" % ",".join(need) if need else ""
                    down = "自动升级：%s 汇报 %s，升级给 A0 处置%s" % (
                        tid, args.rtype, extra)
                append({"event": "escalated", "tid": tid, "to": to,
                        "by": "dispatch_task/report",
                        "why": ("[%s 汇报] %s" % (args.rtype, why[:280])),
                        "from_approver": tr.get("approver"), "status": tr.get("status"),
                        "need": need, "at": ev["at"]})
            else:
                down = "24h 内已升级过，跳过自动升级"
        label = {"progress": "进度", "blocked": "阻塞",
                 "need_help": "需支援", "wrong": "判断有误"}[args.rtype]
        extra = ("（需要 %s 配合）" % ",".join(need)) if need else ""
        print("%s 已汇报[%s]：%s%s" % (tid, label, why[:60], extra))
        if down:
            print("[下游] %s" % down)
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
        # 2026-11-30 t26：放行「dispatched + ref_task 空」的死状态。
        # 历史成因：t6 之前 --devtask 建单成功但不写 ref_task，卡停在 dispatched，
        # 之后既不能再 dispatch（要求 approved）、也不能 accept/done（活没干）。
        # 补派前必须查证是否已建过单（见 probe_built）：已建过只补 ref_task，
        # 绝不重建 —— 否则会给同一张卡造第二个 worktree（实测单个 509 MB）。
        need_probe = False
        st = str(cur.get("status") or "")
        if st == "approved":
            pass
        elif st == "dispatched":
            if str(cur.get("ref_task") or "").strip():
                print("该单已有 ref_task=%s，拒绝重复派单" % cur.get("ref_task"))
                return 3
            need_probe = True
        else:
            print("只有 approved 的单能建单；当前 %s" % st)
            return 3

        probe = probe_built(tid) if need_probe else None
        if probe and probe["built"]:
            ev = {"event": "dispatched", "tid": tid, "by": "dispatch_task/backfill",
                  "ref_task": probe["ref"],
                  "why": "补写 ref_task（幂等补派，未新建单）｜判据：%s%s"
                         % ("kanban=%s " % probe["kanban"] if probe["kanban"] else "",
                            "ledger=%s worktree=%s branch=%s"
                            % (probe["ledger"], probe["worktree"], probe["branch"])),
                  "at": datetime.now(BEIJING).isoformat(timespec="seconds")}
            print("[补派] %s 已建过单（evidence=%s）→ 只补 ref_task=%s，不新建单"
                  % (tid, ",".join(probe["evidence"]), probe["ref"]))
            if args.dry_run or not args.apply:
                print("[dry] 未写盘。将追加：%s" % json.dumps(ev, ensure_ascii=False))
                return 0
            append(ev)
            print("%s ref_task 已补写为 %s" % (tid, tid))
            return 0
        if probe:
            print("[补派] %s 三处皆无（ledger/worktree/branch 都不存在）→ 真补派" % tid)

        # 2026-11-27 A 方案：默认派到 hermes kanban，不再写 .worktrees/tasks.json。
        # 依据：当天实测 kanban 能派、能跑、有 task_runs/task_events/心跳；
        #       而 tasks.json 是 2288 条生产账本、无状态机、追不动。
        # dispatched 的判据 = kanban.db 里存在 idempotency_key == tid 的卡。
        if args.devtask:
            # 旧路径保留（不推荐）：写共享任务账本
            # 2026-11-30 修（缺陷 a）：project 为空 / "general" 时**不拼 --project**。
            # devtask.py:1542-1554 缺省即归 general 线（显式提示、不拒收）；而显式
            # `--project general` 会被 _resolve_project（devtask.py:140-149，只认
            # registry/projects.json 的注册线）判「项目线 general 未注册——拒收」。
            # propose() 缺省把 project 写成 "general"、meeting_to_dispatch 又从不传
            # --project，所以所有会议卡都撞这道墙，且 --apply 会把卡打成 rejected。
            proj = str(cur.get("project") or "").strip()
            proj_args = ["--project", proj] if proj and proj.lower() != "general" else []
            # 2026-11-30 t23：卡片自带文件范围/验收命令时，建单要把它们透传给 devtask ——
            # 否则所有卡都是 report 类，B（自动改码）永远不会被触发。
            # 只在 deliverables=code 且 allowed_paths 非空时才传 --kind code；
            # report 卡一律不传（devtask 默认就是 report）。
            kind_args = []
            if str(cur.get("deliverable_kind") or "").strip().lower() == "code" \
                    and cur.get("allowed_paths"):
                kind_args = ["--kind", "code", "--allowed-paths",
                             ",".join(str(x) for x in cur["allowed_paths"])]
            acc_args = ["--acceptance", str(cur.get("acceptance"))] \
                if str(cur.get("acceptance") or "").strip() else []
            # 2026-12-13 t66：把队列里的**承接席**透传给 devtask（t56 起 devtask 有 --assignee，
            # 落 rec["assignee"]，与 rec["owner"]＝开单人 是两个字段）。
            # 两个纪律：
            #   ① 形状非法 → **建单前 fail-closed**（不调 devtask、不建 worktree、不写任何事件）。
            #      否则 devtask 会先 `worktree add` 再拒，留下半成品目录。
            #   ② 本参数**不参与**开单人归因：开单人仍由 AGENT_NAME/DEVTOOL_AGENT 决定，
            #      只在它们皆空时才由 resolve_attribution 按承接席**兜底推导**（fallback，
            #      那种情况下开单人与承接人同源，不能声称两者独立）。
            asg = str(cur.get("assignee") or "").strip()
            asg_args = []
            if asg:
                if not ASSIGNEE_RE.match(asg):
                    print("[assignee] 拒绝建单：承接席 %r 形状非法（应匹配 %s）——"
                          "建单前 fail-closed：未调 devtask、未建 worktree、未写事件"
                          % (asg, ASSIGNEE_RE.pattern))
                    return 4
                asg_args = ["--assignee", asg]
            # t33：新建文件能力逐单透传（默认不带；卡片上显式开了才带）
            if cur.get("allow_new_files"):
                kind_args = kind_args + ["--allow-new-files"] if kind_args else kind_args
                if not kind_args:
                    print("[warn] 卡片开了 allow_new_files 但不是 code 单，已忽略该开关")
            # 2026-11-30 P1-d：归因兜底。放在 dry 闸之前，预演也要如实反映。
            #   env 已设 → 不覆盖；env 空 → 按承接席码推导并打印；推导不出 → 拒绝（不写任何事件）。
            agent, agent_mode, agent_why = resolve_attribution(cur.get("assignee") or "")
            if agent_mode == "refused":
                print("[attribution] 拒绝建单：%s" % agent_why)
                print("      %s 保持 %s，未写任何事件（不打 rejected）；补 AGENT_NAME=<合法席码> 后重跑"
                      % (tid, cur.get("status")))
                return 4
            if agent_mode == "derived":
                print("[attribution] %s" % agent_why)
            child_env = None
            if agent:
                child_env = dict(os.environ)
                child_env["AGENT_NAME"] = agent
            # 2026-11-30 修（缺陷 c，顺带发现）：原条件是 `not dry_run and not apply`，
            # 于是 `--dry-run` 会**穿过**这道闸去真跑 devtask 建单（写生产
            # .worktrees/tasks.json）——dry 与「真执行」的语义正好反了。
            # 现语义：只有显式 --apply 且未 --dry-run 才真建单。
            if args.dry_run or not args.apply:
                print("[dry] 将执行：python tools/devtask.py new %s %s%s%s%s--approver %s"
                      % (tid, (" ".join(proj_args) + " ") if proj_args else "",
                         (" ".join(kind_args) + " ") if kind_args else "",
                         (" ".join(acc_args) + " ") if acc_args else "",
                         (" ".join(asg_args) + " ") if asg_args else "",
                         cur.get("approver")))
                if not proj_args:
                    print("      项目线缺省归 general（devtask.py 默认分支），故不拼 --project")
                print("      子进程 AGENT_NAME=%s（%s）｜承接席 --assignee=%s"
                      % (agent if agent else "（沿用当前环境）",
                         "兜底推导" if agent_mode == "derived" else "环境已有",
                         asg if asg_args else "（卡上无承接席，不拼）"))
                if agent_mode == "derived":
                    print("      注：AGENT_NAME 缺失，开单人由承接席兜底推导 —— 此情形两者同源，"
                          "不构成独立的开单人字段")
                print("      真建单请加 --apply（会写 .worktrees/tasks.json，属跨域写入）")
                return 0
            cmd = [sys.executable, "-X", "utf8", str(TOOLS / "devtask.py"), "new", tid]
            cmd += proj_args
            cmd += kind_args
            cmd += acc_args
            cmd += asg_args
            cmd += ["--approver", cur.get("approver") or "", cur.get("desc") or ""]
            r = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=180,
                               stdin=subprocess.DEVNULL, env=child_env)
            ok = r.returncode == 0
            # 缺陷 b 之一：dispatched 必须带回 ref_task，否则任务列表永远显示「未关联」。
            # devtask 的任务 id 就是传入的 tid（devtask.py:1721 tasks[tid] = rec）。
            _why = (r.stdout or r.stderr or "")[:300]
            if probe:
                _why = "补派：原 dispatched 缺 ref_task｜" + _why
            # 2026-12-04 t2（断言 B）：建单成功就把账本的 legion_worker 事实读回来落账。
            # 读不到（账本坏/记录没落）记 None —— 不猜 false，也不当成通过。
            lw = legion_worker_of(tid) if ok else None
            append({"event": "dispatched" if ok else "rejected", "tid": tid,
                    "by": "dispatch_task/devtask", "ref_task": tid if ok else "",
                    "legion_worker": lw,
                    "why": _why,
                    "at": datetime.now(BEIJING).isoformat(timespec="seconds")})
            print("devtask rc=%d %s" % (r.returncode, (r.stdout or r.stderr or "")[:300]))
            if ok and lw is False:
                # code 单按设计就是 code_worker=true（不走 legion_worker 文本路径），只对
                # report 单告警：这种卡 legion_worker 不会领，会停在 dispatched 直到 SLA。
                if str(cur.get("deliverable_kind") or "report").strip().lower() != "code":
                    print("[warn] 账本 %s 缺 legion_worker=true（deliverable_kind=%s）——"
                          "这张卡不会被 legion_worker 领取，将停在 dispatched 直到超时；"
                          "查 devtask.py new 的 kind 落字段分支" % (tid, cur.get("deliverable_kind")))
            return 0 if ok else 1

        # ---- 默认：派到 kanban ----
        kanban_id, why = dispatch_to_kanban(tid, cur, dry=not args.apply)
        if args.apply and kanban_id:
            # 缺陷 b 之二：kanban 分支同样必须写 ref_task（kanban 卡号），否则
            # dispatched 之后 ref_task 仍是 proposed 时的空串，任务账本对不上。
            _why2 = why[:300]
            if probe:
                _why2 = "补派：原 dispatched 缺 ref_task｜" + _why2
            append({"event": "dispatched", "tid": tid, "by": "dispatch_task/kanban",
                    "kanban_id": kanban_id, "ref_task": kanban_id,
                    "meeting_id": cur.get("meeting_id") or "",
                    # 2026-12-04 t2：执行体写清楚。kanban 卡不落 devtask 账本 →
                    # legion_worker 恒为 None，别让「查不到」被读成「不是 legion 单」。
                    "worker": "kanban", "legion_worker": None,
                    "why": _why2,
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
                    dry=args.dry_run, meeting_id=args.meeting,
                    deliverable_kind=args.kind,
                    allowed_paths=[x.strip() for x in args.allowed_paths.split(",") if x.strip()],
                    acceptance=args.acceptance,
                    allow_new_files=bool(args.allow_new_files))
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
        # t39：--json 的 stdout **只允许有 JSON**。诊断语句已全部改走 stderr；
        # 这里再加一道保险：把 stdout 上非本行的输出记到 stderr（见 _json_guard 注释）。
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
