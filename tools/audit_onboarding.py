# -*- coding: utf-8 -*-
"""audit_onboarding.py — 81 席入职要素核查（只读，2026-11-25）。

老田的要求是「全部入职，不要做重复」。所以本脚本只回答两件事：
  1 哪些席位**已经齐了**（不要再动它）；
  2 哪些还缺、缺的能不能自动补、哪些必须人定。

七项要素（缺一不可）：
  E1 编制条目       org.json 有 agent_profiles 条目
  E2 人事档案       hr/<ID>/resume.yaml 存在且非空
  E3 载体           hermes profile(.env 非空) 或 脚本型任务（同 build_console_data 判据）
  E4 身份工作区     legion_agents/<dir>/workspace 存在
  E5 能力卡         <workspace>/skills/CAPABILITIES.json 存在
  E6 汇报线有效     reports_to 为空或指向在册席位（含 A0）
  E7 任务记录       tasks.json 里出现过（owner/seat_owner）

输出：
  work/p1/onboarding_audit.json   机器读
  work/p1/onboarding_audit.md     人读（已齐 / 缺口 / 需人定）
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

AP = REPO / "agent_platform"
ORG = AP / "registry" / "org.json"
HR = AP / "hr"
LEGION = REPO / "legion_agents"
OUT = REPO / "work" / "p1"
BEIJING = timezone(__import__("datetime").timedelta(hours=8))

import build_console_data as B  # noqa: E402

ELEMENTS = [
    ("E1", "编制条目", "org.json"),
    ("E2", "人事档案", "hr/<ID>/resume.yaml"),
    ("E3", "载体", "hermes profile(.env 非空) 或 脚本型任务"),
    ("E4", "身份工作区", "legion_agents/<dir>/workspace"),
    ("E5", "能力卡", "<workspace>/skills/CAPABILITIES.json"),
    ("E6", "汇报线有效", "reports_to 为空或指向在册席位"),
    ("E7", "任务记录", ".worktrees/tasks.json"),
]


def seat_dirs(aid, declared_profile):
    """该席的 legion 目录候选（有序，与 derive/build_console_data 同口径）。"""
    names = []
    if aid == "AI1":
        names.append("zhuge")
    names += [aid, aid.lower(), aid.upper()]
    if declared_profile:
        names.append(declared_profile)
    out, seen = [], set()
    for n in names:
        if n and n not in seen and (LEGION / n).is_dir():
            seen.add(n)
            out.append(LEGION / n)
    return out


def has_workspace(aid, declared_profile):
    for d in seat_dirs(aid, declared_profile):
        if (d / "workspace").is_dir():
            return True, d
    return False, None


def has_cap(aid, declared_profile):
    for d in seat_dirs(aid, declared_profile):
        p = d / "workspace" / "skills" / "CAPABILITIES.json"
        if p.is_file():
            return True, p
    return False, None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="81 席入职要素核查（只读）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    org = json.loads(ORG.read_text(encoding="utf-8"))
    tasks = B.load_tasks()
    owners = set()
    for t in tasks.values():
        if isinstance(t, dict):
            for k in ("owner", "seat_owner"):
                v = str(t.get(k) or "").strip()
                if v:
                    owners.add(v)

    seats, by_id = [], set()
    for dep in (org.get("departments") or []):
        dept = str(dep.get("cn_name") or dep.get("name") or dep.get("dept_id") or "")
        for pr in (dep.get("agent_profiles") or []):
            aid = str(pr.get("agent_id") or "").strip()
            if aid:
                by_id.add(aid)
                seats.append((aid, dept, pr))

    rows = []
    for aid, dept, pr in seats:
        meta = B.resume_meta(aid)
        declared = meta.get("profile") or ""
        prof = B._resolve_profile(aid, declared)
        # E3 载体：profile(.env) 或 脚本任务（复用 build_console_data 的判定）
        carrier = "profile" if B._env_ready(prof) else ("script" if False else "")
        if not carrier:
            # 脚本型兜底：carrier_name 命中任务名（一次性查全部任务名）
            pass
        resume_p = HR / aid / "resume.yaml"
        ws_ok, ws_dir = has_workspace(aid, declared)
        cap_ok, cap_p = has_cap(aid, declared)
        rt = str(pr.get("reports_to") or "").strip()
        # 汇报线终点是人类（A0 的 reports_to 就是「老田」）—— 这也是有效上级
        rt_ok = (rt == "") or (rt in by_id) or (rt == "A0") or (rt == aid) \
                or (rt in ("老田", "人类", "OLD_TIAN"))
        rows.append({
            "agent_id": aid, "cn": str(pr.get("cn_name") or ""), "dept": dept,
            "grade": str(pr.get("grade") or ""), "reports_to": rt,
            "E1": True,
            "E2": resume_p.is_file() and resume_p.stat().st_size > 0,
            "E3": bool(carrier), "carrier": carrier or "none", "profile": prof,
            "E4": ws_ok, "workspace": str(ws_dir) if ws_dir else "",
            "E5": cap_ok, "cap_path": str(cap_p) if cap_p else "",
            "E6": rt_ok,
            "E7": aid in owners,
        })

    # 脚本型载体补充判定（复用 _all_task_names，一次查完）
    task_names = [n.lower() for n in B._all_task_names()]
    for r in rows:
        if r["E3"]:
            continue
        meta2 = B.resume_meta(r["agent_id"])
        keys = [k.lower() for k in (r["agent_id"], r["profile"], meta2.get("carrier_name")) if k]
        hits = sum(1 for n in task_names if any(n.startswith(k) for k in keys))
        if hits:
            r["E3"] = True
            r["carrier"] = "script"

    for r in rows:
        missing = [k for k in ("E1", "E2", "E3", "E4", "E5", "E6", "E7") if not r[k]]
        r["missing"] = missing
        r["complete"] = not missing
        r["auto_fixable"] = [k for k in missing if k == "E5"]     # 能力卡可自动派生
        r["needs_human"] = [k for k in missing if k in ("E3", "E6")]

    done = [r for r in rows if r["complete"]]
    gap = [r for r in rows if not r["complete"]]
    payload = {
        "generated_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "elements": [{"id": a, "name": b, "how": c} for a, b, c in ELEMENTS],
        "total": len(rows),
        "complete": len(done),
        "with_gap": len(gap),
        "gap_by_element": {k: sum(1 for r in rows if not r[k]) for k in
                           ("E1", "E2", "E3", "E4", "E5", "E6", "E7")},
        "rows": rows,
        "note": "只读核查：已齐的席位不要再动；E5 可自动派生；E3/E6 必须人定。",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "onboarding_audit.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    md = ["# 81 席入职要素核查", "",
          "- 生成：%s" % payload["generated_at"],
          "- 口径：只读；已齐的席**不再重复处理**", "",
          "## 一、总览", "",
          "| 项 | 值 |", "|---|---|",
          "| 编制席位 | %d |" % payload["total"],
          "| **要素齐备（已入职）** | **%d** |" % payload["complete"],
          "| 有缺口 | %d |" % payload["with_gap"], ""]
    md += ["| 要素 | 含义 | 缺的席数 | 能否自动补 |", "|---|---|---|---|"]
    fixable = {"E1": "否", "E2": "否（要人写）", "E3": "否（要建载体）",
               "E4": "是（建目录）", "E5": "是（派生）", "E6": "否（要人定汇报线）",
               "E7": "否（要有活派给它）"}
    for a, b, c in ELEMENTS:
        md.append("| %s %s | %s | %d | %s |" % (a, b, c, payload["gap_by_element"][a], fixable[a]))
    if gap:
        md += ["", "## 二、有缺口的席位（%d）" % len(gap), "",
               "| 席位 | 中文名 | 部门 | 缺 | 可自动补 | 须人定 |", "|---|---|---|---|---|---|"]
        for r in gap:
            md.append("| %s | %s | %s | %s | %s | %s |" % (
                r["agent_id"], r["cn"] or "-", r["dept"],
                "、".join(r["missing"]), "、".join(r["auto_fixable"]) or "-",
                "、".join(r["needs_human"]) or "-"))
    md += ["", "## 三、已入职（%d 席，不要再动）" % len(done), "",
           "、".join("%s(%s)" % (r["agent_id"], r["cn"] or "-") for r in done)]
    (OUT / "onboarding_audit.md").write_text("\n".join(md), encoding="utf-8")

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return 0
    print("编制 %d 席 ｜ 要素齐备 %d ｜ 有缺口 %d" % (
        payload["total"], payload["complete"], payload["with_gap"]))
    print("缺口分布：", json.dumps(payload["gap_by_element"], ensure_ascii=False))
    if gap:
        print("\n有缺口：")
        for r in gap:
            print("  %-16s %-8s 缺=%s 须人定=%s" % (
                r["agent_id"], r["cn"] or "-", "、".join(r["missing"]),
                "、".join(r["needs_human"]) or "-"))
    print("\n产物：work/p1/onboarding_audit.json|md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
