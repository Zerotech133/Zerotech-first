# -*- coding: utf-8 -*-
"""军团每日复盘引擎（K-ORG-122）：每个 Agent 每天回答三问
① 我今天有没有任务 ② 我的任务是什么/进展 ③ 我的进化在哪里

产出：agent_platform/data/daily_review/YYYY-MM-DD/<agent>.md
流程：17:40 各成员自动复盘（任务来自工单+心跳）→ 部长汇总(17:50) → A0 总判读(17:55) → 大屏展示
挂载：计划任务 LegionDailyReview 17:40

2026-12-12 L1-1（老田拍板：方案 A「重写生成器加判据」）
--------------------------------------------------------
问题：复盘卡正文是模板拼装。把「日期→<DATE>、数字→<N>」归一化后算 md5，
2026-11-23~12-11 的 80 席里 80/80 席连续 ≥3 天是同一个 md5，60 席 12/12 天完全没变 ——
复盘退化成「每天重排同一段话」，看不出真实变化。

本模块新增两个判据（不改 org/工单/心跳数据源，只在复盘链上多算一层）：
  1) `norm_body()` 归一化（剔除 ⑤ 标记行 → 日期→<DATE> → 数字→<N> → 空白折叠）后取 md5；
     与「上一个存在的复盘日」同席位 md5 相同 → 正文尾追加
     `**⑤ 实质变化**：UNCHANGED …`，并在 `_summary.json` 的 `unchanged{}` 里留 md5/连续天数；
     不同 → 追加 `**⑤ 实质变化**：CHANGED …`（带上一日 md5 前 12 位）。
  2) 连续天数（含当日）≥ `STALL_MIN_DAYS`(3) 的席位写进 `_summary.json` 的 `stalled[]`
     （id 列表，另配 `stalled_detail[]` 带 streak/since/md5）。

历史回放（只读历史目录，产物落别处）：
  python -X utf8 tools/daily_review.py --day 2026-12-11 --out C:/Temp/replay --from-history
  · `--from-history`：正文取自 `<root>/<day>/<aid>.md`（只读），用于对历史日期复算判据；
  · 安全阀 `_guard_out_dir()`：目标目录在复盘根下、已有 *.md、且 day 不是今天 → 直接拒绝写入。
"""
import hashlib
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from legion_pulse import heartbeat, recent
import logging

ORG = ROOT / "agent_platform" / "registry" / "org.json"
HR = ROOT / "agent_platform" / "hr"
WORKTREES = ROOT / ".worktrees"
OUT = ROOT / "agent_platform" / "data" / "daily_review"

# ── L1-1 判据常量 ──────────────────────────────────────────────────────────
CHANGE_MARK = "**⑤ 实质变化**"
STALL_MIN_DAYS = 3          # 连续 ≥3 天同 md5 → stalled
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_RE = re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{8}")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def norm_body(text: str) -> str:
    """归一化正文：去 ⑤ 标记行 → 日期→<DATE> → 数字→<N> → 空白折叠。"""
    t = (text or "").replace("\r\n", "\n")
    t = "\n".join(ln for ln in t.split("\n") if CHANGE_MARK not in ln)
    t = _DATE_RE.sub("<DATE>", t)
    t = _NUM_RE.sub("<N>", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{2,}", "\n", t)
    return t.strip()


def body_md5(text: str) -> str:
    """归一化正文的 md5（对已带 ⑤ 标记的正文幂等：标记行会被剔除）。"""
    return hashlib.md5(norm_body(text).encode("utf-8")).hexdigest()


def review_days(root: Path = None) -> list:
    """已存在的复盘日期目录，升序（ISO 日期字典序 = 时间序）。"""
    root = Path(root or OUT)
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir() and DAY_RE.match(p.name))


def prior_days(day: str, root: Path = None) -> list:
    return [d for d in review_days(root) if d < day]


def _read_day_file(day: str, aid: str, root: Path = None):
    p = Path(root or OUT) / day / (aid + ".md")
    return p.read_text(encoding="utf-8") if p.is_file() else None


def compare_history(day: str, aid: str, md5_hex: str, root: Path = None) -> dict:
    """把当日 md5 与历史逐日比对。

    返回 {"state": "UNCHANGED"|"CHANGED"|"BASELINE", "prev": 上一复盘日,
          "prev_md5": 上一日 md5, "streak": 连续天数(含当日), "since": 连续起点}
    """
    prior = prior_days(day, root)
    if not prior:
        return {"state": "BASELINE", "prev": None, "prev_md5": None,
                "streak": 1, "since": day}
    last = prior[-1]
    last_txt = _read_day_file(last, aid, root)
    if last_txt is None:
        return {"state": "BASELINE", "prev": last, "prev_md5": None,
                "streak": 1, "since": day}
    last_md5 = body_md5(last_txt)
    if last_md5 != md5_hex:
        return {"state": "CHANGED", "prev": last, "prev_md5": last_md5,
                "streak": 1, "since": day}
    streak, since = 1, day
    for d in reversed(prior):
        txt = _read_day_file(d, aid, root)
        if txt is None:
            break
        if body_md5(txt) != md5_hex:
            break
        streak += 1
        since = d
    return {"state": "UNCHANGED", "prev": last, "prev_md5": last_md5,
            "streak": streak, "since": since}


def change_line(aid: str, cmp: dict) -> str:
    """⑤ 实质变化 一行的正文。"""
    if cmp["state"] == "UNCHANGED":
        return ("%s：UNCHANGED —— 归一化 md5 %s，与上一复盘日 %s 相同，"
                "连续 %d 天（自 %s）未变%s。"
                % (CHANGE_MARK, cmp["md5"][:12] if cmp.get("md5") else "-",
                   cmp["prev"], cmp["streak"], cmp["since"],
                   "，已列 stalled" if cmp["streak"] >= STALL_MIN_DAYS else ""))
    if cmp["state"] == "CHANGED":
        return ("%s：CHANGED —— 归一化 md5 %s，上一复盘日 %s 为 %s。"
                % (CHANGE_MARK, cmp["md5"][:12] if cmp.get("md5") else "-",
                   cmp["prev"], (cmp.get("prev_md5") or "-")[:12]))
    return "%s：BASELINE —— 归一化 md5 %s，无可比的历史复盘日。" % (
        CHANGE_MARK, cmp["md5"][:12] if cmp.get("md5") else "-")


def _guard_out_dir(out_dir: Path, day: str, root: Path = None) -> None:
    """历史复盘只读：目标目录**在复盘数据根下**、已有 *.md、且 day 不是今天 → 拒绝写入。

    - `--out` 指到仓外/临时目录（回放）时不受限 —— 那里可以反复重跑；
    - 仓内 `data/daily_review/<历史日>` 一旦已有产物就绝不覆盖；
    - 今日目录允许重跑（计划任务失败重试的正常路径）。
    """
    out_dir = Path(out_dir)
    root = Path(root or OUT)
    today = time.strftime("%Y-%m-%d")
    inside_root = True
    try:
        out_dir.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        inside_root = False
    if inside_root and out_dir.is_dir() and day != today and any(out_dir.glob("*.md")):
        raise SystemExit(
            "拒绝覆盖历史复盘目录：%s（已有 %d 份 *.md，day=%s 非今日 %s）。"
            "回放请用 --out 指向仓外新目录。"
            % (out_dir, len(list(out_dir.glob("*.md"))), day, today))


def my_tasks(aid: str) -> tuple:
    """我（aid）的未结/近期完成单。

    t53（owner/assignee 语义收口）：
      · **承接人** = devtask 账本的 `assignee`（谁该干活）；`owner` 是**开单人**，不是承接人。
      · 判定「是我的单」只看：承接人 == aid，或 desc 里有显式 `[aid]` 标记。
      · 旧卡没有 assignee → 承接人标 `未指派`，仍按 `[aid]` 显式标记或开单人字段单列展示，
        **绝不把开单人当成承接人**（t48：002/009/010 三卡 owner=AI1 / assignee=ARCH1）。
    """
    t = {}
    try:
        t = json.loads((WORKTREES / "tasks.json").read_text(encoding="utf-8"))
    except Exception as exc:
        logging.getLogger(__name__).warning("silent-except %s: %s", "tools/daily_review.py", exc)
    mine_open, mine_done_recent = [], []
    for k, v in t.items():
        if not isinstance(v, dict):
            continue
        desc = str(v.get("desc", ""))
        opener = str(v.get("owner") or "").strip()      # 开单人
        assignee = str(v.get("assignee") or "").strip()  # 承接人
        tagged = f"[{aid}]" in desc
        if assignee == aid or (not assignee and tagged):
            item = {"tid": k, "desc": desc[:60], "status": v.get("status"),
                    "assignee": assignee or "未指派", "opener": opener or "未知"}
            if v.get("status") in ("doing", "review"):
                mine_open.append(item)
            elif v.get("status") == "done":
                mine_done_recent.append(k)
    return mine_open, mine_done_recent


def my_acts_today(aid: str, day: str = None) -> list:
    day = day or time.strftime("%Y-%m-%d")
    return [r for r in recent(60 * 24) if r.get("caller") == aid and str(r.get("ts", "")).startswith(day)]


def evolution_hint(aid: str, acts, tasks_open) -> str:
    """进化点：从活动与任务推导一句可执行的成长建议。"""
    if tasks_open:
        return f"今日有 {len(tasks_open)} 张在途单——复盘完成后在工单留 3 行小结（做了什么/卡在哪/明天首步），沉淀进 decision 记忆。"
    if acts:
        return f"今日有 {len(acts)} 次活动但无正式工单——把重复性动作固化为工具/判例，写进 knowledge 记忆。"
    return "今日无任务无活动——主动向部长领单，或自主研修（把学到的一条判例写进知识库）。"


def member_review(aid: str, day: str = None) -> dict:
    day = day or time.strftime("%Y-%m-%d")
    tasks_open, done_recent = my_tasks(aid)
    acts = my_acts_today(aid, day)
    skill_line = ""
    try:
        for ln in (HR / aid / "resume.yaml").read_text(encoding="utf-8").splitlines():
            if ln.startswith("skills:"):
                skill_line = ln.split(":", 1)[1].strip()[:80]
                break
    except Exception as exc:
        logging.getLogger(__name__).warning("silent-except %s: %s", "tools/daily_review.py", exc)
    has_task = bool(tasks_open or acts)
    return {
        "agent_id": aid, "has_task": has_task,
        "q1": "✅ 有任务" if has_task else "❌ 今日无任务",
        "q2": ("；".join(
            "%s(%s·承接人 %s·开单人 %s)" % (t["tid"], t["status"], t["assignee"], t["opener"])
            for t in tasks_open) or
               ("，".join(sorted(set(str(a.get("action")) for a in acts))) if acts else "—"))[:120],
        "q3": evolution_hint(aid, acts, tasks_open),
        "acts_n": len(acts), "skills": skill_line,
    }


_ACT_RE = re.compile(r"活动 (\d+) 次")


def member_from_history(aid: str, text: str) -> dict:
    """回放用：从历史复盘卡反解出 member 记录（不依赖当前心跳/工单）。"""
    q1 = ""
    for ln in text.split("\n"):
        if "① 我今天有没有任务" in ln:
            q1 = ln.split("：", 1)[-1].strip()
            break
    q2, q3 = "", ""
    for ln in text.split("\n"):
        if "② 我的任务" in ln:
            q2 = ln.split("：", 1)[-1].strip()
        elif "③ 我的进化" in ln:
            q3 = ln.split("：", 1)[-1].strip()
    m = _ACT_RE.search(text)
    acts_n = int(m.group(1)) if m else 0
    sk = ""
    sm = re.search(r"技能 ([^*\n]*)", text)
    if sm:
        sk = sm.group(1).strip()[:80]
    has_task = ("❌" not in q1) and ("✅" in q1)
    return {"agent_id": aid, "has_task": has_task,
            "q1": q1 or ("✅ 有任务" if has_task else "❌ 今日无任务"),
            "q2": q2 or "—", "q3": q3 or "—",
            "acts_n": acts_n, "skills": sk}


def _render_md(aid: str, day: str, r: dict) -> str:
    return (f"# {aid} 每日复盘 {day}\n\n"
            f"**① 我今天有没有任务**：{r['q1']}\n\n"
            f"**② 我的任务/进展**：{r['q2']}\n\n"
            f"**③ 我的进化**：{r['q3']}\n\n"
            f"*活动 {r['acts_n']} 次 ｜ 技能 {r['skills'] or '待赋'}*\n")


def _append_change(f: Path, line: str) -> None:
    """把 ⑤ 实质变化 写到正文尾（幂等：先剔除旧标记行）。"""
    txt = f.read_text(encoding="utf-8")
    kept = "\n".join(ln for ln in txt.replace("\r\n", "\n").split("\n")
                     if CHANGE_MARK not in ln).rstrip("\n")
    f.write_text(kept + "\n\n" + line + "\n", encoding="utf-8")


def run(daily_dir: Path = None, day: str = None, from_history: bool = False,
        emit_heartbeat: bool = True, root: Path = None) -> dict:
    day = day or time.strftime("%Y-%m-%d")
    root = Path(root or OUT)
    out_dir = Path(daily_dir) if daily_dir else (root / day)
    _guard_out_dir(out_dir, day, root)
    out_dir.mkdir(parents=True, exist_ok=True)
    org = json.loads(ORG.read_text(encoding="utf-8"))
    members, depts = [], {}
    chief = org.get("chief", {}).get("agent_id", "A0")
    all_ids = [chief]
    for d in org.get("departments", []):
        all_ids += d.get("agents", [])
    for aid in dict.fromkeys(all_ids):
        if from_history:
            txt = _read_day_file(day, aid, root)
            if txt is None:
                r = member_review(aid, day)
                body = _render_md(aid, day, r)
            else:
                r = member_from_history(aid, txt)
                body = "\n".join(ln for ln in txt.replace("\r\n", "\n").split("\n")
                                 if CHANGE_MARK not in ln).rstrip("\n") + "\n"
        else:
            r = member_review(aid, day)
            body = _render_md(aid, day, r)
        members.append(r)
        depts.setdefault(_dept_of(aid, org), []).append(r)
        (out_dir / f"{aid}.md").write_text(body, encoding="utf-8")
    # 部长汇总
    summary = {"day": day, "n": len(members),
               "no_task": [m["agent_id"] for m in members if not m["has_task"]],
               "depts": {k: {"n": len(v), "no_task": [m["agent_id"] for m in v if not m["has_task"]]} for k, v in depts.items()}}

    # ── v2 四段工作流（K-ORG-123）：部长点评 → 部门日报 → A0 军团日报 ──
    org_full = json.loads(ORG.read_text(encoding="utf-8"))
    lead_of = {d.get("dept"): d.get("lead") for d in org_full.get("departments", []) if d.get("lead")}
    dept_reports = []
    for dept, mems in depts.items():
        lead = lead_of.get(dept, "—")
        n_active = sum(1 for m in mems if m["has_task"])
        is_academy = dept == "academy"
        no_task = [m["agent_id"] for m in mems if not m["has_task"]]
        top_acts = sorted(mems, key=lambda m: -m["acts_n"])[:3]
        # 部长点评（规则版：逐员一句评语写进成员卡）
        for m in mems:
            if m["has_task"]:
                cmt = f"部长点评({lead})：今日履职，任务推进{m['acts_n']}次活动，保持节奏。"
            else:
                cmt = f"部长点评({lead})：今日无任务——明日主动领单（已列入部门催办）。"
            if from_history and "部长点评" in (out_dir / f"{m['agent_id']}.md").read_text(encoding="utf-8"):
                m["lead_comment"] = next(
                    (ln.split("：", 1)[-1].strip()
                     for ln in (out_dir / f"{m['agent_id']}.md").read_text(encoding="utf-8").split("\n")
                     if "部长点评" in ln), cmt)
                continue
            m["lead_comment"] = cmt
            f = out_dir / f"{m['agent_id']}.md"
            txt = f.read_text(encoding="utf-8") if f.exists() else ""
            if "部长点评" not in txt:
                f.write_text(txt + "\n**④ 部长点评**：" + cmt + "\n", encoding="utf-8")
        # 部门日报（部长 → A0 的汇报材料）
        rep = {"dept": dept, "lead": lead, "n": len(mems), "n_active": n_active,
               "no_task": no_task,
               "top": [{"agent": m["agent_id"], "acts": m["acts_n"]} for m in top_acts],
               "to_a0": f"{dept}日报({lead}→A0)：{len(mems)}员在册/{n_active}人履职/{len(no_task)}人无任务；"
                        + (f"表扬 {'、'.join(str(t.get('agent', t.get('agent_id', '?'))) for t in top_acts[:2])}；催办 {'、'.join(no_task[:5])}明日领单。" if mems else ""),
               "special_focus": ("研究课题必须记录假设、数据口径、验证证据、评审结论和下一步转化动作。" if is_academy else "")}
        (out_dir / f"_dept_{dept}.md").write_text(
            "# %s 部门日报 %s（%s → 田丰）\n\n%s\n\n- 在册 %d｜履职 %d｜无任务 %d\n" % (
                dept, day, lead, rep["to_a0"], len(mems), n_active, len(no_task))
            + ("\n- 研究院专题：" + rep["special_focus"] if rep["special_focus"] else "")
            + "".join("\n- %s：%s %s" % (m["agent_id"], "✅" if m["has_task"] else "❌", m["q2"][:50]) for m in mems),
            encoding="utf-8")
        dept_reports.append(rep)
        if emit_heartbeat:
            heartbeat(lead, "dept_daily_report", rep["to_a0"][:100], {"to": "A0"})

    # ── L1-1：实质变化 + 停滞标记（在 ④ 部长点评落盘之后算，正文口径一致） ──
    unchanged, stalled, stalled_detail = {}, [], []
    for m in members:
        aid = m["agent_id"]
        f = out_dir / f"{aid}.md"
        md5_hex = body_md5(f.read_text(encoding="utf-8"))
        cmp = compare_history(day, aid, md5_hex, root)
        cmp["md5"] = md5_hex
        _append_change(f, change_line(aid, cmp))
        m["change"] = {"state": cmp["state"], "md5": md5_hex,
                       "streak": cmp["streak"], "since": cmp["since"],
                       "prev": cmp["prev"]}
        if cmp["state"] == "UNCHANGED":
            unchanged[aid] = {"md5": md5_hex, "streak": cmp["streak"],
                              "since": cmp["since"], "prev": cmp["prev"]}
            if cmp["streak"] >= STALL_MIN_DAYS:
                stalled.append(aid)
                stalled_detail.append({"agent_id": aid, "streak": cmp["streak"],
                                       "since": cmp["since"], "md5": md5_hex})
    summary["unchanged"] = unchanged
    summary["stalled"] = sorted(stalled)
    summary["stalled_detail"] = sorted(stalled_detail, key=lambda x: (-x["streak"], x["agent_id"]))
    summary["stalled_rule"] = ("归一化 md5（日期/数字已替换）与上一复盘日相同=UNCHANGED；"
                               "连续 ≥%d 天=stalled" % STALL_MIN_DAYS)

    # A0 军团日报
    tot_active = sum(1 for m in members if m["has_task"])
    corps = {"day": day, "n": len(members), "n_active": tot_active,
             "n_no_task": len(summary["no_task"]), "n_stalled": len(stalled),
             "verdict": f"军团日报：{len(members)}员/{tot_active}履职/{len(summary['no_task'])}无任务；"
                        f"{len(dept_reports)}部门已交日报；{len(stalled)}席复盘停滞"}
    (out_dir / "_corps_daily.md").write_text(
        "# 军团日报 %s（田丰 → 老田）\n\n%s\n" % (day, corps["verdict"])
        + "".join("\n## %s（%s）\n%s\n" % (r["dept"], r["lead"], r["to_a0"]) for r in dept_reports),
        encoding="utf-8")
    summary["dept_reports"] = dept_reports
    summary["corps"] = corps
    (out_dir / "_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if emit_heartbeat:
        heartbeat("A0A", "daily_review", f"{day} 复盘汇总：{len(members)}员/{len(summary['no_task'])}人无任务/"
                                          f"{len(stalled)}席停滞")
        heartbeat("A0", "corps_daily", corps["verdict"])
    return summary


def _dept_of(aid, org) -> str:
    for d in org.get("departments", []):
        if aid in d.get("agents", []):
            return d.get("dept", "?")
    return "chief"


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default=None, help="复盘日 YYYY-MM-DD（默认今天）")
    ap.add_argument("--out", default=None, help="输出目录（默认 <root>/<day>）")
    ap.add_argument("--from-history", action="store_true",
                    help="正文取自 <root>/<day>/<aid>.md（只读；历史回放用）")
    ap.add_argument("--root", default=None, help="复盘数据根目录（默认 agent_platform/data/daily_review）")
    ap.add_argument("--json", action="store_true", help="打印完整 summary")
    ap.add_argument("--no-heartbeat", action="store_true", help="不发心跳（回放/测试用）")
    a = ap.parse_args(argv)
    day = a.day or time.strftime("%Y-%m-%d")
    s = run(daily_dir=(Path(a.out) if a.out else None), day=day,
            from_history=a.from_history, root=(Path(a.root) if a.root else None),
            emit_heartbeat=(not a.no_heartbeat) and day == time.strftime("%Y-%m-%d"))
    if a.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"day": s["day"], "n": s["n"], "no_task": len(s["no_task"]),
                          "unchanged": len(s["unchanged"]), "stalled": s["stalled"]},
                         ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
