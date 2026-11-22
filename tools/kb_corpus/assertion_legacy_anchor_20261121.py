# -*- coding: utf-8 -*-
"""P0：给 v12_final 的 2,642 条断言补 legacy_unit_id（quote 精确回查）。

硬闸
----
复用 `assertion_extract.norm()`（A7 同款：空白 + 全半角标点归一），
只有 quote 归一化后是现行单元 claim 的**子串**才算锚定，不做模糊兜底。

  同项目唯一命中  -> anchored
  跨项目唯一命中  -> anchored（跨项目，如旧「缠话股今」文案收进「8博主」）
  多处命中        -> anchored_ambiguous，主锚取同项目优先，alternatives 全留
  无命中          -> unanchored，reason 区分 source_project_retired / quote_missing / no_match

产物（均新建，不改 v12_final）
--------------------------------
  95_KG/_assertions/legacy_anchor_map_20261121.jsonl
  95_KG/_assertions/_merged_all_20261121_anchored.jsonl
  95_KG/_assertions/legacy_anchor_summary_20261121.json
"""
from __future__ import annotations

import collections
import glob
import json
import sys
from pathlib import Path

sys.path.insert(0, r"C:/项目/老田的AI助手/tools/kb_corpus")
from assertion_extract import norm  # noqa: E402  A7 硬闸原样复用

KG = Path(r"C:/项目/知识库/95_KG")
OUT = KG / "_assertions"
SRC = OUT / "_merged_all_20261106_v12_final.jsonl"
MAP = OUT / "legacy_anchor_map_20261121.jsonl"
ANCHORED = OUT / "_merged_all_20261121_anchored.jsonl"
SUMMARY = OUT / "legacy_anchor_summary_20261121.json"
UNITS_GLOB = r"C:/项目/知识库/30_知识单元/*_units_effective.jsonl"


def proj_of(unit_id: str) -> str:
    p = str(unit_id or "").split("_")
    return "_".join(p[1:-1]) if len(p) >= 3 else (p[1] if len(p) > 1 else "")


def load_units():
    units = []
    for p in glob.glob(UNITS_GLOB):
        if ".bak" in p:
            continue
        for line in open(p, encoding="utf-8"):
            if not line.strip():
                continue
            d = json.loads(line)
            c = d.get("claim") or ""
            if c:
                units.append({"unit_id": d["unit_id"], "proj": proj_of(d["unit_id"]),
                              "norm": norm(c), "project_id": d.get("project_id") or ""})
    return units


def main() -> int:
    rows = [json.loads(l) for l in open(SRC, encoding="utf-8") if l.strip()]
    units = load_units()
    for p in (MAP, ANCHORED):
        if p.exists():
            print(f"[错误] 输出已存在，拒绝覆盖：{p}", file=sys.stderr)
            return 2

    by_proj = collections.defaultdict(list)
    for u in units:
        by_proj[u["proj"]].append(u)

    maps, kept = [], []
    stat = collections.Counter()
    reason_stat = collections.Counter()
    for a in rows:
        ev = a.get("evidence") or {}
        q = norm(ev.get("quote") or "")
        old = ev.get("unit_id") or ""
        oldproj = proj_of(old)
        same = [u["unit_id"] for u in by_proj.get(oldproj, []) if q and q in u["norm"]]
        if same:
            scope, found = "same_project", same
        else:
            allhit = [u["unit_id"] for u in units if q and q in u["norm"]]
            scope, found = ("cross_project" if allhit else "none"), allhit

        if not q:
            status, reason = "unanchored", "quote_missing"
        elif not found:
            status, reason = "unanchored", ("source_project_retired"
                                            if oldproj and oldproj not in by_proj else "no_match")
        elif len(found) == 1:
            status, reason = "anchored", "ok"
        else:
            status, reason = "anchored_ambiguous", "multi_unit_same_quote"

        primary = found[0] if found else None
        if status == "anchored_ambiguous" and len(found) > 1:
            # 主锚优先同项目；同项目无则取第一个（全部记入 alternatives，可人工改）
            primary = found[0]
        rec = {
            "assertion_id": a.get("assertion_id"),
            "old_unit_id": old,
            "legacy_unit_id": primary,
            "anchor_status": status,
            "match_scope": scope,
            "candidate_count": len(found),
            "alternatives": found[:8],
            "reason": reason,
            "quote_norm_head": q[:80],
        }
        maps.append(rec)
        stat[status] += 1
        if scope != "none":
            stat["scope_" + scope] += 1
        reason_stat[reason] += 1

        b = dict(a)
        b["legacy_unit_id"] = primary
        b["anchor_status"] = status
        b["anchor_map_version"] = "20261121"
        kept.append(b)

    with MAP.open("w", encoding="utf-8", newline="\n") as f:
        for r in maps:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with ANCHORED.open("w", encoding="utf-8", newline="\n") as f:
        for r in kept:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    summary = {
        "version": "20261121",
        "source": str(SRC),
        "gate": "assertion_extract.norm() (A7), exact substring of current unit claim",
        "total": len(rows),
        "anchored": stat["anchored"],
        "anchored_ambiguous": stat["anchored_ambiguous"],
        "unanchored": stat["unanchored"],
        "scope_same_project": stat["scope_same_project"],
        "scope_cross_project": stat["scope_cross_project"],
        "reasons": dict(reason_stat),
        "note": "旧源项目已退出现行语料库的断言如实标 unanchored，不造锚；"
                "多处命中保留 alternatives 供人工择一",
    }
    SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
