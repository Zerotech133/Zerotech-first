# -*- coding: utf-8 -*-
"""P0 验证：逐条反算锚点、原档不变量、关键数字码点复核。"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, r"C:/项目/老田的AI助手/tools/kb_corpus")
from assertion_extract import norm  # noqa: E402

OUT = Path(r"C:/项目/知识库/95_KG/_assertions")
SRC = OUT / "_merged_all_20261106_v12_final.jsonl"
MAP = OUT / "legacy_anchor_map_20261121.jsonl"
NEW = OUT / "_merged_all_20261121_anchored.jsonl"
SUM = OUT / "legacy_anchor_summary_20261121.json"


def load(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def main():
    src, mp, new = load(SRC), load(MAP), load(NEW)
    errs = []
    if len(src) != 2642 or len(mp) != 2642 or len(new) != 2642:
        errs.append(f"行数不符 {len(src)}/{len(mp)}/{len(new)}")
    if any("legacy_unit_id" in a for a in src):
        errs.append("原档被污染（含 legacy_unit_id）")

    cur = {}
    import glob
    for p in glob.glob(r"C:/项目/知识库/30_知识单元/*_units_effective.jsonl"):
        if ".bak" in p:
            continue
        for l in open(p, encoding="utf-8"):
            d = json.loads(l)
            cur[d["unit_id"]] = norm(d.get("claim") or "")

    bad_anchor, bad_unanchor, bad_alt = 0, 0, 0
    for a, m, n in zip(src, mp, new):
        if a.get("assertion_id") != m.get("assertion_id") or a.get("assertion_id") != n.get("assertion_id"):
            errs.append("id 错位 " + str(a.get("assertion_id")))
            continue
        q = norm((a.get("evidence") or {}).get("quote") or "")
        lid = m.get("legacy_unit_id")
        if m["anchor_status"] in ("anchored", "anchored_ambiguous"):
            if not lid or lid not in cur:
                bad_anchor += 1
            elif q not in cur[lid]:
                bad_anchor += 1
        else:
            if lid:
                bad_unanchor += 1
            alt = [x for x in m.get("alternatives") or [] if q in cur.get(x, "")]
            if alt:
                bad_alt += 1
        # 新档必须与原档逐字段相同；evidence 只允许新增两个 id 字段
        for k, v in a.items():
            if k == "evidence" and isinstance(v, dict):
                ev2 = n.get("evidence") or {}
                drift = [x for x, y in v.items() if ev2.get(x) != y]
                extra = [x for x in ev2 if x not in v and x not in
                         ("legacy_unit_id", "anchor_status")]
                if drift or extra:
                    errs.append("证据漂移 " + str(a.get("assertion_id")) + f" {drift[:2]}/{extra[:2]}")
                continue
            if n.get(k) != v:
                errs.append("字段漂移 " + str(a.get("assertion_id")) + "/" + k)
                break

    s = json.load(open(SUM, encoding="utf-8"))
    cp = lambda x: [ord(c) for c in str(x)]
    print("断言", len(src), "映射", len(mp), "新档", len(new))
    print("锚定反算不一致", bad_anchor, "unanchored 带锚", bad_unanchor, "unanchored 其实可锚", bad_alt)
    print("摘要计数", {k: s[k] for k in ("total", "anchored", "anchored_ambiguous", "unanchored")})
    print("码点 total", cp(s["total"]), "anchored", cp(s["anchored"]),
          "ambiguous", cp(s["anchored_ambiguous"]), "unanchored", cp(s["unanchored"]))
    print("原档污染/字段漂移错误", len(errs), errs[:5])
    ok = not errs and bad_anchor == 0 and bad_unanchor == 0
    print("P0_VERIFY_OK" if ok else "P0_VERIFY_FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
