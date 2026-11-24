# -*- coding: utf-8 -*-
"""build_capture_drafts.py — 逾期质询卡催办草稿（2026-11-24）。

一句话：把超 SLA 的质询卡按责任人归集，生成**只出稿、不发送**的催办草稿。

设计纪律（照视频产品那条「未发送」）：
- 草稿落 `work/console/drafts/`，status=draft，**本脚本不发送任何消息**；
- 每段必须写清「哪张卡、超几天、问的是什么」，不写套话；
- 同一责任人同一任务的多轮质询合并成一条，避免同一件事催 20 遍；
- 发送是人的动作：确认后再由既有通知通道发（不在本脚本内）。

用法：
  python -X utf8 tools/build_capture_drafts.py
  python -X utf8 tools/build_capture_drafts.py --due-days 3
"""
from __future__ import annotations

import argparse
import json
import re
import os
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CARDS = os.path.join(REPO, "work", "zhuge_challenge", "cards.jsonl")
TASKS = os.path.join(REPO, ".worktrees", "tasks.json")
OUT_DIR = os.path.join(REPO, "work", "console", "drafts")

SLA = {"critical": 1, "high": 2, "medium": 3, "low": 5, "info": 7}
ESCALATE = "A0"


def now():
    return datetime.now(BEIJING)


def parse(ts):
    try:
        d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=BEIJING)


def load_cards():
    if not os.path.isfile(CARDS):
        return []
    out = []
    for line in open(CARDS, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("event") == "created" and isinstance(ev.get("card"), dict):
            out.append(ev["card"])
    return out


# 2026-11-24：owner 兜底解析。
# 质询卡的责任人来自 devtask 账本的 owner 字段，但历史任务有 6 个是
# unknown-agent / UNOWNED（入库时 owner 没填对或任务已不在账本）。
# 不改源账本，只在导出层按**任务单号与前缀**推导责任人。
OWNER_OVERRIDES = {
    # 需求单原文：「ARCH1 派单，BACK1 主责实现、DEV4 复核、ARCH1 终审」
    # 该任务在 tasks.json 里已无记录，只能按需求单定主责
    "WO-LCS1-HARNESS-20261027": "BACK1",
}


def owner_from_task(tid: str, desc: str = "") -> str:
    """从任务单号/描述前缀推导责任人（空串表示推不出）。"""
    tid = str(tid or "").strip()
    if tid in OWNER_OVERRIDES:
        return OWNER_OVERRIDES[tid]
    m = re.match(r"^WO-([A-Za-z0-9]+)-", tid)
    if m:
        return m.group(1).upper()
    m = re.match(r"^\[([A-Za-z0-9]+)\]", str(desc or "").strip())
    if m:
        return m.group(1).upper()
    return ""


def load_owner_map():
    try:
        data = json.load(open(TASKS, encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {k: {"owner": (v.get("owner") or ""), "desc": (v.get("desc") or "")}
            for k, v in data.items() if isinstance(v, dict)}


def _shorten_task_ref(text: str, max_len: int = 40) -> str:
    """把问题里的《长任务描述》压成前 N 字，保留 task_id 与疑问句。

    质询问题模板是「任务《<整段任务描述>》的完成判据是什么？…」，
    任务描述常有 100+ 字，直接转发给人可读性极差。
    """
    def repl(m):
        inner = m.group(1)
        return m.group(0) if len(inner) <= max_len else ("《" + inner[:max_len] + "…》")
    return re.sub(r"《([^》]{" + str(max_len) + r",})》", repl, text or "")


def _clip(t, n=150):
    t = " ".join(t.split())
    return t if len(t) <= n else t[: n - 1] + "…"


def build(due_days=3):
    cards = load_cards()
    owners = load_owner_map()
    n = now()
    groups = {}   # owner -> {task -> {...}}
    flat = []
    for c in cards:
        if c.get("status") == "closed":
            continue
        days = SLA.get(str(c.get("severity") or "medium").lower(), due_days)
        created = parse(c.get("created_at"))
        if not created:
            continue
        overdue = (n - (created + timedelta(days=days))).total_seconds() / 86400.0
        if overdue <= 0:
            continue
        for q in (c.get("ref_questions") or []):
            tid = str(q.get("target_task") or "").strip()
            meta = owners.get(tid) or {}
            owner = (meta.get("owner") if isinstance(meta, dict) else meta) or ""
            if not owner or owner in ("unknown-agent", "UNOWNED"):
                derived = owner_from_task(tid, (meta or {}).get("desc", "")) if isinstance(meta, dict) else ""
                owner = derived or "UNOWNED"
            row = {
                "card_id": c.get("card_id"), "date": c.get("date"),
                "severity": c.get("severity"), "sla_days": days,
                "overdue_days": round(overdue, 1), "owner": owner,
                "target_task": tid, "dimension": q.get("dimension"),
                "question": _clip(_shorten_task_ref(str(q.get("question") or "").strip()), 200),
                "escalate_to": ESCALATE if owner in ("UNOWNED", "unknown-agent", "") else owner,
            }
            flat.append(row)
            g = groups.setdefault(owner, {}).setdefault(tid, {
                "target_task": tid, "rounds": 0, "latest_card": row["card_id"],
                "max_overdue": 0.0, "questions": []})
            g["rounds"] += 1
            g["max_overdue"] = max(g["max_overdue"], row["overdue_days"])
            if row["card_id"] > (g["latest_card"] or ""):
                g["latest_card"] = row["card_id"]
            if len(g["questions"]) < 3:
                g["questions"].append(row["question"])
    return groups, flat


def render_md(groups, flat, due_days):
    n = now()
    lines = [
        "# 逾期质询卡 · 催办草稿",
        "",
        "- 生成时间：%s" % n.isoformat(timespec="seconds"),
        "- **状态：draft（未发送）**。发送是人的动作，本文件仅为草稿。",
        "- 口径：超 SLA 的未结案质询卡；同一责任人同一任务的多轮合并。",
        "- SLA：critical 1 / high 2 / medium 3 / low 5 / info 7 天（默认 %d 天）。" % due_days,
        "",
        "## 汇总",
        "",
        "| 责任人 | 涉及任务 | 质询轮次 | 最久超期 | 升级对象 |",
        "|---|---|---|---|---|",
    ]
    stats = []
    for owner, tasks in groups.items():
        rounds = sum(t["rounds"] for t in tasks.values())
        mx = max(t["max_overdue"] for t in tasks.values())
        esc = ESCALATE if owner in ("UNOWNED", "unknown-agent", "") else owner
        stats.append((owner, len(tasks), rounds, mx, esc))
    for owner, nt, rounds, mx, esc in sorted(stats, key=lambda x: -x[3]):
        lines.append("| %s | %d | %d | +%.1f 天 | %s |" % (owner, nt, rounds, mx, esc))
    lines += ["", "---", ""]

    for owner, nt, rounds, mx, esc in sorted(stats, key=lambda x: -x[3]):
        lines += [
            "## 致 %s（%d 个任务 / %d 轮质询 / 最久 +%.1f 天）" % (owner, nt, rounds, mx),
            "",
            "草稿正文（可直接复制发送）：",
            "",
            "> 以下事项已超质询回复期限，请在本周内逐条书面答复；"
            "答复需含「已完成 / 未完成 + 原因 + 下一步动作 + 完成日期」。",
            "",
        ]
        for tid, t in sorted(groups[owner].items(), key=lambda kv: -kv[1]["max_overdue"]):
            lines.append("**%s**（最新卡 %s，累计 %d 轮，超期 +%.1f 天）"
                         % (tid or "（未指向具体任务）", t["latest_card"], t["rounds"], t["max_overdue"]))
            for i, q in enumerate(t["questions"], 1):
                lines.append("%d. %s" % (i, q))
            if t["rounds"] > len(t["questions"]):
                lines.append("   （另 %d 轮问题内容近似，已合并）" % (t["rounds"] - len(t["questions"])))
            lines.append("")
        if esc != owner:
            lines += ["> 责任人不可解析 → 升级至 **%s** 归口派单。" % esc, ""]
        lines.append("---")
        lines.append("")

    lines += ["", "*本文件由 tools/build_capture_drafts.py 生成；未发送任何通知。*"]
    return "\n".join(lines)


def _safe_name(owner: str) -> str:
    """owner 名转安全文件名：只留字母数字与 _-，其余换 _。"""
    out = []
    for ch in str(owner or "UNOWNED"):
        out.append(ch if (ch.isalnum() or ch in "_-") else "_")
    name = "".join(out).strip("_") or "UNOWNED"
    return name[:60]


def render_owner_md(owner: str, tasks: dict) -> str:
    """单个责任人的独立催办文本：可直接复制转发，每条问题后留「答：」。"""
    n = now()
    tasks_sorted = sorted(tasks.items(), key=lambda kv: -(kv[1].get("max_overdue") or 0))
    rounds = sum(t.get("rounds") or 0 for t in tasks.values())
    mx = max([(t.get("max_overdue") or 0) for t in tasks.values()] or [0])
    esc = ESCALATE if owner in ("UNOWNED", "unknown-agent", "") else owner
    L = []
    L.append("# 质询待答复 · %s" % owner)
    L.append("")
    L.append("- 生成：%s" % n.isoformat(timespec="seconds"))
    L.append("- 你名下：**%d 个任务 / %d 轮质询 / 最久超期 +%.1f 天**" % (len(tasks), rounds, mx))
    L.append("- 答复要求：每条写 **已完成 / 未完成 + 原因 + 下一步 + 完成日期**，缺任何一项都不算答复。")
    L.append("- 回填：把「答：」后面的空白填上即可，不需要改动问题原文。")
    L.append("")
    if esc != owner:
        L.append("> 责任人不可解析 → 本单升级至 **%s** 归口派单。" % esc)
        L.append("")
    L.append("---")
    L.append("")
    for idx, (tid, t) in enumerate(tasks_sorted, 1):
        L.append("## %d. `%s`" % (idx, tid or "（未指向具体任务）"))
        L.append("")
        L.append("- 超期 **+%.1f 天** · 累计 **%d 轮**质询 · 最新卡 `%s`"
                 % (t.get("max_overdue") or 0, t.get("rounds") or 0, t.get("latest_card") or "-"))
        L.append("")
        for qi, q in enumerate(t.get("questions") or [], 1):
            L.append("%d. %s" % (qi, q))
            L.append("")
            L.append("   答：")
            L.append("")
        if (t.get("rounds") or 0) > len(t.get("questions") or []):
            L.append("> 另 %d 轮问题内容近似，已合并（答一次即可）。"
                     % ((t.get("rounds") or 0) - len(t.get("questions") or [])))
            L.append("")
        L.append("---")
        L.append("")
    L.append("*本文件由 tools/build_capture_drafts.py 生成；未发送任何通知，转发由人决定。*")
    return chr(10).join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--due-days", type=int, default=3, help="缺失 severity 时的默认 SLA 天数")
    args = ap.parse_args(argv)

    groups, flat = build(args.due_days)
    os.makedirs(OUT_DIR, exist_ok=True)
    stamp = now().strftime("%Y%m%d_%H%M")
    md = os.path.join(OUT_DIR, "capture_drafts_%s.md" % stamp)
    js = os.path.join(OUT_DIR, "capture_drafts_%s.json" % stamp)
    text = render_md(groups, flat, args.due_days)
    with open(md, "w", encoding="utf-8") as fh:
        fh.write(text)
    payload = {
        "schema": "capture_drafts/v1",
        "generated_at": now().isoformat(timespec="seconds"),
        "status": "draft",
        "sent": False,
        "total_rows": len(flat),
        "owners": len(groups),
        "tasks": sum(len(v) for v in groups.values()),
        "groups": {o: list(ts.values()) for o, ts in groups.items()},
    }
    with open(js, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    latest = os.path.join(OUT_DIR, "latest.json")
    with open(latest, "w", encoding="utf-8") as fh:
        json.dump({**payload, "md": md}, fh, ensure_ascii=False, indent=1)

    bydir = os.path.join(OUT_DIR, "by_owner")
    os.makedirs(bydir, exist_ok=True)
    for old_f in os.listdir(bydir):
        if old_f.endswith(".md"):
            try:
                os.remove(os.path.join(bydir, old_f))
            except OSError:
                pass
    index = []
    for owner, tasks in sorted(groups.items(),
                               key=lambda kv: -max((t.get("max_overdue") or 0)
                                                   for t in kv[1].values())):
        fn = _safe_name(owner) + ".md"
        with open(os.path.join(bydir, fn), "w", encoding="utf-8") as fh:
            fh.write(render_owner_md(owner, tasks))
        rounds = sum(t.get("rounds") or 0 for t in tasks.values())
        mx = max(t.get("max_overdue") or 0 for t in tasks.values())
        index.append("| %s | %d | %d | +%.1f | `by_owner/%s` |"
                     % (owner, len(tasks), rounds, mx, fn))
    with open(os.path.join(bydir, "_index.md"), "w", encoding="utf-8") as fh:
        fh.write(chr(10).join([
            "# 按责任人分发的催办文本", "",
            "生成：%s" % now().isoformat(timespec="seconds"), "",
            "| 责任人 | 任务 | 轮次 | 最久超期 | 文件 |", "|---|---|---|---|---|",
        ] + index + ["", "每个文件都是独立可转发文本，每条问题后留了「答：」空位。"]))
    print("by_owner:", bydir, "(%d 个责任人文件 + _index.md)" % len(groups))

    print("draft:", md)
    print("json :", js)
    print("status=draft sent=False owners=%d tasks=%d rows=%d"
          % (payload["owners"], payload["tasks"], payload["total_rows"]))
    for o, ts in sorted(groups.items(), key=lambda kv: -max(t["max_overdue"] for t in kv[1].values()))[:6]:
        mx = max(t["max_overdue"] for t in ts.values())
        print("  %-16s tasks=%-3d rounds=%-3d max_overdue=+%.1fd"
              % (o, len(ts), sum(t["rounds"] for t in ts.values()), mx))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
