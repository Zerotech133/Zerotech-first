# -*- coding: utf-8 -*-
"""①的减负层：754 条主锚择一按「候选项目组合模式」批量判（2026-11-21）。

背景
--------------------------------------------------------------------
逐条表 review_anchor_primary_20261121.csv 有 754 行，实则候选模式只有 4 种：
  628  8博主分篇 vs 全部文案全量（机械主锚 100% 是 8博主）
   82  全部文案项目内多单元（单项目，选哪条段）
   37  全部文案 vs 第二期
    7  缠论108课 vs 8博主 vs 全部文案
让人逐条判 754 行太重。本工具让人先判「模式 -> 主锚项目」（4 行），
一次覆盖 754 条；再用逐条表覆盖例外。两级合并时逐条优先。

模式判词域：填一个「项目名」（主锚挂该项目），或 `per_row`=留给逐条表判，
或 `keep_machine`=认可机械主锚。每行列出该模式条数、机械主锚项目、候选项目集、
3 条样例 quote，供人判断。

纪律：不替人填；空表自锁；非法项目整批拒；模式表与逐条表冲突时逐条优先并记录。

产物（80_复核）
--------------------------------------------------------------------
  review_anchor_pattern_20261121.csv        4 行模式可填表
  manual_anchor_pattern_20261121.jsonl      模式判定档（--collect 后）
  manual_anchor_pattern_summary_20261121.json
  anchor_pattern_apply_20261121.jsonl       两级合并后的 754 条最终主锚建议（逐条>模式>机械）
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

KB_REVIEW = Path(r"C:/项目/知识库/80_复核")
CAND = KB_REVIEW / "anchor_primary_candidates_20261121.json"
ROWFILL = KB_REVIEW / "review_anchor_primary_20261121.csv"
CANDMAP = KB_REVIEW / "anchor_primary_candidates_20261121.json"
PATFILL = KB_REVIEW / "review_anchor_pattern_20261121.csv"
PATJSON = KB_REVIEW / "anchor_pattern_defs_20261121.json"
PATVERDICT = KB_REVIEW / "manual_anchor_pattern_20261121.jsonl"
PATSUM = KB_REVIEW / "manual_anchor_pattern_summary_20261121.json"
APPLY = KB_REVIEW / "anchor_pattern_apply_20261121.jsonl"

CHOICE = "primary_project"      # 模式表可填列
ROW_CHOICE = "primary_choice"   # 逐条表可填列（与模式表不同！混用会让逐条优先整个失效）
NOTE = "note"
SPECIAL = ("per_row", "keep_machine")


def proj_of(uid: str) -> str:
    p = str(uid or "").split("_")
    return "_".join(p[1:-1]) if len(p) >= 3 else (p[1] if len(p) > 1 else "")


def build_patterns():
    cm = json.loads(CAND.read_text(encoding="utf-8"))
    rows = list(csv.DictReader(open(ROWFILL, encoding="utf-8-sig")))
    rowmap = {r["assertion_id"]: r for r in rows}
    pats = collections.defaultdict(list)
    for aid, cands in cm.items():
        projects = tuple(sorted(set(proj_of(x) for x in cands)))
        pats[projects].append(aid)
    defs = []
    for projects, aids in sorted(pats.items(), key=lambda x: -len(x[1])):
        pid = "|".join(projects)
        machine = collections.Counter(proj_of(rowmap[a]["machine_primary"]) for a in aids).most_common(1)[0][0]
        samples = []
        for a in aids[:3]:
            samples.append({"assertion_id": a, "quote_head": rowmap[a]["quote_norm"][:60]})
        defs.append({"pattern_id": pid, "count": len(aids), "projects": list(projects),
                     "machine_primary_project": machine, "samples": samples,
                     "assertion_ids": aids})
    return cm, rowmap, defs


def prepare(force: bool) -> int:
    if not CAND.is_file() or not ROWFILL.is_file():
        print("[错误] 缺候选全集或逐条可填表（先跑 anchor_primary_review --prepare）", file=sys.stderr)
        return 3
    existing = [p for p in (PATFILL, PATJSON) if p.exists()]
    if existing and not force:
        print("[拒绝] 目标已存在，拒覆盖（除非 --force）：" + ", ".join(str(p) for p in existing), file=sys.stderr)
        return 2
    _, _, defs = build_patterns()
    fields = ["pattern_id", "count", "machine_primary_project", "candidate_projects",
              "sample_quotes", CHOICE, NOTE]
    with PATFILL.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for d in defs:
            w.writerow({
                "pattern_id": d["pattern_id"],
                "count": d["count"],
                "machine_primary_project": d["machine_primary_project"],
                "candidate_projects": " / ".join(d["projects"]),
                "sample_quotes": " ; ".join(s["quote_head"] for s in d["samples"]),
                CHOICE: "", NOTE: "",
            })
    PATJSON.write_text(json.dumps(defs, ensure_ascii=False), encoding="utf-8")
    guide = KB_REVIEW / "review_anchor_pattern_guide_20261121.md"
    guide.write_text("\n".join([
        "# 主锚模式批量判说明（2026-11-21）",
        "",
        "754 条主锚择一按候选项目组合归成 4 个模式，**只判这 4 行**，一次覆盖 754 条。",
        "",
        f"在 `{CHOICE}` 列填：",
        "- 一个项目名（从 candidate_projects 里原样复制）：该模式全部断言的主锚挂此项目；",
        "- `keep_machine`：认可机械主锚（机器一律取排序第一个，8博主模式即挂 8博主）；",
        "- `per_row`：该模式留给逐条表 review_anchor_primary_20261121.csv 逐条判。",
        "",
        "优先级：**逐条填值 > 模式取值 > 机械主锚**。逐条表填了值的以逐条为准，没填的按模式，",
        "模式也 per_row 的最终退回机械主锚（并在汇总里单列未决数）。",
        "",
        "判词域严格：`keep_machine`/`per_row`/candidate_projects 中的项目名，其余整批拒。",
        "本表与 166+51 两批 verdict、扫描台账完全独立。",
        "",
        "```bash",
        "python tools/kb_corpus/anchor_pattern_review_20261121.py --status",
        "python tools/kb_corpus/anchor_pattern_review_20261121.py --collect",
        "```",
    ]), encoding="utf-8")
    print(f"→ {PATFILL}（{len(defs)} 个模式）")
    print(f"→ {PATJSON}")
    print(f"→ {guide}")
    print("模式：" + " ; ".join(f"{d['pattern_id']}×{d['count']}" for d in defs))
    return 0


def read_pat():
    if not PATFILL.is_file() or not PATJSON.is_file():
        return None, None, ["模式可填表或定义缺失（先跑 --prepare）"]
    rows = list(csv.DictReader(open(PATFILL, encoding="utf-8-sig")))
    defs = json.loads(PATJSON.read_text(encoding="utf-8"))
    return rows, defs, []


def collect(force: bool) -> int:
    rows, defs, errs = read_pat()
    if errs:
        for e in errs: print("[错误] " + e, file=sys.stderr)
        return 3
    filled = {}
    illegal = []
    for r in rows:
        v = (r.get(CHOICE) or "").strip()
        if not v:
            continue
        allowed = set(r["candidate_projects"].split(" / ")) | set(SPECIAL)
        if v not in allowed:
            illegal.append((r["pattern_id"], v))
            continue
        filled[r["pattern_id"]] = v
    if illegal:
        print(f"[拒绝] 非法模式判词 {len(illegal)} 条，整批不落库：", file=sys.stderr)
        for p, v in illegal[:10]: print(f"  {p} -> {v!r}", file=sys.stderr)
        return 4
    if not filled:
        print("[拒绝] 模式表无任何填写，不生成判定档（空表自锁）", file=sys.stderr)
        return 5
    if APPLY.exists() and not force:
        print(f"[拒绝] 合并建议档已存在，拒覆盖（除非 --force）：{APPLY}", file=sys.stderr)
        return 2

    ts = datetime.now().astimezone().isoformat(timespec="seconds")
    with PATVERDICT.open("w", encoding="utf-8") as f:
        for r in rows:
            pid = r["pattern_id"]
            if pid in filled:
                f.write(json.dumps({"pattern_id": pid, "choice": filled[pid], "note": (r.get(NOTE) or "").strip(),
                                    "collected_at": ts}, ensure_ascii=False) + "\n")

    # 两级合并：逐条表(人填) > 模式表(人填) > 机械主锚
    cm = json.loads(CANDMAP.read_text(encoding="utf-8"))
    rowmap = {r["assertion_id"]: r for r in csv.DictReader(open(ROWFILL, encoding="utf-8-sig"))}
    stat = collections.Counter()

    def pattern_pick(pv, cands, d, machine):
        """模式判词(project) -> 该项目下第一个候选 unit_id；per_row/keep_machine/未填 -> 机械。"""
        if pv and pv not in SPECIAL and pv in d["projects"]:
            pick = next((u for u in cands if proj_of(u) == pv), None)
            return (pick, "pattern") if pick else (machine, "pattern_no_unit")
        return machine, "machine"

    with APPLY.open("w", encoding="utf-8") as f:
        for d in defs:
            pid = d["pattern_id"]
            pv = filled.get(pid)
            for a in d["assertion_ids"]:
                cands = cm.get(a, [])
                rm = rowmap.get(a, {})
                rv = (rm.get(ROW_CHOICE) or "").strip()
                machine = rm.get("machine_primary", "")
                if rv and rv in cands:
                    final, src = rv, "row"
                elif rv:
                    # 逐条填了但不在候选 -> 不采纳，退回模式/机械，并单独记异常
                    final, src = pattern_pick(pv, cands, d, machine)
                    stat["row_invalid"] += 1
                else:
                    final, src = pattern_pick(pv, cands, d, machine)
                stat[src] += 1
                f.write(json.dumps({"assertion_id": a, "pattern_id": pid,
                                    "final_primary": final, "source": src}, ensure_ascii=False) + "\n")

    summary = {"version": "20261121", "pattern_filled": len(filled), "pattern_total": len(defs),
               "source_dist": dict(stat), "collected_at": ts,
               "note": "优先级 逐条表人填 > 模式表人填 > 机械主锚；row_invalid=逐条填了非法值(不采纳)。"}
    PATSUM.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"→ {PATVERDICT}")
    print(f"→ {APPLY}")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


def status() -> int:
    rows, _, errs = read_pat()
    if errs:
        for e in errs: print("[错误] " + e, file=sys.stderr)
        return 3
    filled = [r for r in rows if (r.get(CHOICE) or "").strip()]
    print(f"模式表已填 {len(filled)}/{len(rows)}")
    for r in rows:
        print(f"  {r['pattern_id']}: {len(r['candidate_projects'].split(' / '))}项目 "
              f"×{r['count']}条  choice={r.get(CHOICE) or '(空)'}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--prepare", action="store_true")
    g.add_argument("--status", action="store_true")
    g.add_argument("--collect", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    if args.prepare: return prepare(args.force)
    if args.status: return status()
    return collect(args.force)


if __name__ == "__main__":
    sys.exit(main())
