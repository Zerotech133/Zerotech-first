# -*- coding: utf-8 -*-
"""derive_seat_capabilities.py — 从 hr/<ID>/resume.yaml 派生席位能力卡（2026-11-25）。

一句话：73 席有能力、没能力卡 —— 派活时不知道它能干什么。本工具把 resume.yaml
里已经声明的 skills / role_profile / charter_detail 落成 `seat_capabilities/v1` 卡，
写入 `legion_agents/<SEAT>/workspace/skills/CAPABILITIES.json`。

纪律：
- **默认 dry-run**，`--apply` 才写盘。
- **不覆盖已有卡**：任何 legion 目录下已有 CAPABILITIES.json 的席位整席跳过
  （8 席 curated 卡一个字都不动）；`--force` 才重写且先备份。
- **status=pending_wiring**：这是「声明未验证」——resume 里写了不等于是真的能用，
  必须运行态复核后才能改 ready。绝不虚报。
- 只写自己目录（legion_agents/*/workspace/skills/），不碰别人账本。

用法：
  python -X utf8 tools/derive_seat_capabilities.py                # 预演（只打印）
  python -X utf8 tools/derive_seat_capabilities.py --apply        # 落盘
  python -X utf8 tools/derive_seat_capabilities.py --apply --force --seat DSGN1
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
AP = REPO / "agent_platform"
ORG = AP / "registry" / "org.json"
HR = AP / "hr"
LEGION = REPO / "legion_agents"
BEIJING = timezone(__import__("datetime").timedelta(hours=8))
SCHEMA = "seat_capabilities/v1"


# ---------------- 解析 ----------------
def parse_skills(text: str) -> list:
    """解析 resume.yaml 的 skills —— 支持单行列表与多行 `- item` 两种写法。"""
    m = re.search(r"^skills:(.*)$", text, re.M)
    if not m:
        return []
    rest = m.group(1).strip()
    if rest.startswith("["):
        inner = rest.strip().strip("[]")
        return [x.strip().strip("'\"") for x in inner.split(",") if x.strip()]
    out = []
    for line in text[m.end():].splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("- "):
            out.append(s[2:].strip().strip("'\""))
        elif s == "-":
            continue
        else:
            break
    return [x for x in out if x]


def scalar(text: str, key: str) -> str:
    m = re.search(r"^%s:\s*(.+)$" % re.escape(key), text, re.M)
    if not m:
        return ""
    v = m.group(1).strip()
    return v.strip("'\"")


def load_resume(aid: str) -> dict:
    p = HR / aid / "resume.yaml"
    if not p.is_file():
        return {}
    t = p.read_text(encoding="utf-8", errors="replace")
    return {
        "raw_len": len(t),
        "skills": parse_skills(t),
        "role_profile": scalar(t, "role_profile"),
        "charter_detail": scalar(t, "charter_detail"),
        "charter": scalar(t, "charter"),
        "cn_name": scalar(t, "cn_name"),
        "grade": scalar(t, "grade"),
        "dept": scalar(t, "dept"),
        "profile": scalar(t, "profile"),
        "carrier_type": scalar(t, "carrier_type"),
        "self_statement": scalar(t, "self_statement"),
    }


def load_org():
    try:
        return json.loads(ORG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"departments": []}


def iter_seats(org):
    for dep in (org.get("departments") or []):
        dept = str(dep.get("cn_name") or dep.get("name") or dep.get("dept_id") or "")
        for pr in (dep.get("agent_profiles") or []):
            aid = str(pr.get("agent_id") or "").strip()
            if aid:
                yield aid, dept, pr


def legion_dirs_for(aid: str, declared_profile: str = "") -> list:
    """该席可能对应的 legion 目录，**有序**（顺序决定 existing_cap/target_dir 选哪个）。

    顺序：curated 别名 → 原 id → 小写 → 大写 → profile 名。
    用列表不用 set：set 无序会让 same 输入每次落到不同目录（曾因此让 AI1 落到 ai1
    而不是 curated 的 zhuge）。
    """
    names = []
    if aid == "AI1":
        names.append("zhuge")          # 历史遗留：诸葛亮的 legion 目录叫 zhuge
    names += [aid, aid.lower(), aid.upper()]
    if declared_profile:
        names.append(declared_profile)
    out, seen = [], set()
    for n in names:
        if n and n not in seen and (LEGION / n).is_dir():
            seen.add(n)
            out.append(LEGION / n)
    return out


def existing_cap(aid: str, declared_profile: str = "") -> Path | None:
    for d in legion_dirs_for(aid, declared_profile):
        p = d / "workspace" / "skills" / "CAPABILITIES.json"
        if p.is_file():
            return p
    return None


def target_dir(aid: str, declared_profile: str = "") -> Path:
    """落盘位置：优先沿用已存在的 legion 目录，否则新建 legion_agents/<ID>/workspace/skills。"""
    for d in legion_dirs_for(aid, declared_profile):
        if (d / "workspace").is_dir():
            return d / "workspace" / "skills"
    return LEGION / aid / "workspace" / "skills"


# ---------------- 生成 ----------------
def build_card(aid: str, dept: str, resume: dict) -> dict:
    skills = [s for s in (resume.get("skills") or []) if s][:20]
    role = resume.get("role_profile") or ""
    charter = (resume.get("charter_detail") or resume.get("charter") or "")[:400]
    src = "hr/%s/resume.yaml" % aid
    caps = []
    if skills:
        for s in skills:
            caps.append({
                "name": s[:40],
                "what": s[:120],
                "how": "resume.yaml 声明（role=%s）；调用入口待接线" % (role or "-"),
                "boundary": "声明未验证：derived 自 %s#skills；实际可用性须运行态复核后才可改 ready" % src,
                "status": "pending_wiring",
                "verified_scope": "resume_declared",
                "derived_from": src,
            })
    else:
        # 无 skills 字段的席位（如 ZHAOYUN 只写了 charter）：按标点把 charter 拆成能力点，
        # 总比只给一条「未声明」有用；拆不出就整体兜底一条。
        parts = [p.strip() for p in re.split(r"[、，,；;/／]", charter) if len(p.strip()) >= 4][:5]
        if parts:
            for p in parts:
                caps.append({
                    "name": p[:40],
                    "what": p[:120],
                    "how": "resume.yaml 无 skills 字段，按 charter 拆分；调用入口待接线",
                    "boundary": "声明未验证：derived 自 %s#charter；实际可用性须运行态复核" % src,
                    "status": "pending_wiring",
                    "verified_scope": "resume_declared_charter",
                    "derived_from": src,
                })
        else:
            caps.append({
                "name": "role:%s" % (role or aid),
                "what": charter or (resume.get("self_statement") or "")[:120] or "（resume 未声明 skills）",
                "how": "resume.yaml 无 skills/charter；调用入口待接线",
                "boundary": "声明未验证：derived 自 %s（无 skills，无 charter）" % src,
                "status": "pending_wiring",
                "verified_scope": "resume_declared",
                "derived_from": src,
            })
    return {
        "schema": SCHEMA,
        "generated_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "generator": "tools/derive_seat_capabilities.py",
        "seat": aid,
        "cn_name": resume.get("cn_name") or "",
        "dept": dept,
        "grade": resume.get("grade") or "",
        "source": src,
        "total": len(caps),
        "ready": 0,
        "degraded_relay": 0,
        "degraded_rule": 0,
        "pending_wiring": len(caps),
        "pending_key": 0,
        "paper": 0,
        "capabilities": caps,
        "note": "本卡由 resume.yaml 派生：status=pending_wiring 表示「声明存在、运行态未验证」。"
                "八席 curated 卡不受影响（已存在则整席跳过）。",
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="从 resume.yaml 派生席位能力卡（默认 dry-run）")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--force", action="store_true", help="已存在的卡也重写（先备份）")
    ap.add_argument("--seat", default="", help="只处理某个 agent_id")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    org = load_org()
    plan = []
    for aid, dept, _pr in iter_seats(org):
        if args.seat and aid != args.seat:
            continue
        resume = load_resume(aid)
        if not resume:
            plan.append({"seat": aid, "action": "skip", "why": "无 resume.yaml"})
            continue
        prof = resume.get("profile") or ""
        have = existing_cap(aid, prof)
        if have and not args.force:
            plan.append({"seat": aid, "action": "skip", "why": "已有能力卡", "path": str(have)})
            continue
        card = build_card(aid, dept, resume)
        dst_dir = target_dir(aid, prof)
        plan.append({"seat": aid, "action": "write", "path": str(dst_dir / "CAPABILITIES.json"),
                     "caps": card["total"], "backup": str(have) if have else "",
                     "card": card})

    writes = [p for p in plan if p["action"] == "write"]
    skips = [p for p in plan if p["action"] == "skip"]

    if args.apply:
        for p in writes:
            dst = Path(p["path"])
            dst.parent.mkdir(parents=True, exist_ok=True)
            if p["backup"] and Path(p["backup"]).is_file():
                bak = Path(p["backup"]).with_suffix(".json.bak-derive-20261125")
                shutil.copy2(p["backup"], bak)
            dst.write_text(json.dumps(p["card"], ensure_ascii=False, indent=1), encoding="utf-8")
            p["written"] = True

    if args.json:
        print(json.dumps([{k: v for k, v in p.items() if k != "card"} for p in plan],
                         ensure_ascii=False, indent=1))
    else:
        print("模式：%s" % ("APPLY（已落盘）" if args.apply else "DRY-RUN（未写盘）"))
        print("待写 %d 席 ｜ 跳过 %d 席" % (len(writes), len(skips)))
        for p in writes[:80]:
            print("  + %-20s %2d 条 → %s" % (p["seat"], p["caps"],
                                              p["path"].replace(str(REPO) + os.sep, "")))
        print("\n跳过（已有卡 / 无简历）：")
        for p in skips[:30]:
            print("  - %-20s %s" % (p["seat"], p["why"]))
        if len(skips) > 30:
            print("  … 另 %d 席" % (len(skips) - 30))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
