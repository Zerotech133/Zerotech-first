# -*- coding: utf-8 -*-
r"""v2.1 词表存量重刷（2026-11-20 批准动作）。

与 `_clean_stock_anchor_20261120.py`（v2 首刷）的关系：
  * 原档 `*_units_effective.jsonl` 一律不动；
  * v2 产物目录 `_reclass_v2_20261120/` 与两份 v2 清单一律不动；
  * 本脚本写到全新目录 `_reclass_v2_1_20261120/`，清单另起 `_v21` 后缀。

审计关键：v2.1 只扩 12 个中锚点词，判据与阈值不动。因此
  v2 放行集合 ⊆ v2.1 放行集合（只可能从剥离变放行，不可能反向）。
这个包含关系是脚本的硬断言，红了就说明词表实现或门槛被误改。

用法：
  python tools/kb_corpus/_clean_stock_anchor_v21_20261120.py            # 干跑
  python tools/kb_corpus/_clean_stock_anchor_v21_20261120.py --write    # 落档 + 清单
  python tools/kb_corpus/_clean_stock_anchor_v21_20261120.py --write --force  # 仅重建本脚本自己的新目录
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from collections import Counter
from pathlib import Path

KB = Path(r"C:\项目\知识库")
SRC = KB / "30_知识单元"
OUT_DIR = SRC / "_reclass_v2_1_20261120"
V2_DISK_DIR = SRC / "_reclass_v2_20261120"   # 首刷落盘档（补书籍词之前，放行 6,948）
REVIEW = KB / "80_复核"
LIST_CSV = REVIEW / "off_domain_list_v21_20261120.csv"
SUM_JSON = REVIEW / "off_domain_summary_v21_20261120.json"
DIFF_CSV = REVIEW / "v2_to_v21_diff_20261120.csv"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from unit_classify import (ANCHOR_MID_EXTRA_V21, ANCHOR_MIN_SCORE,  # noqa: E402
                           ANCHOR_MIN_STRONG, anchor_stats,
                           is_finance_anchored, classify_v1)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def text_of(rec: dict) -> str:
    """与 v2 首刷完全同口径：只取 claim，不拼 evidence 的文件名。"""
    c = rec.get("claim")
    return c if isinstance(c, str) else ""


def run(write: bool, force: bool) -> int:
    files = sorted(SRC.glob("*_units_effective.jsonl"))
    if not files:
        print("没找到 *_units_effective.jsonl", file=sys.stderr)
        return 2
    targets = [OUT_DIR, LIST_CSV, SUM_JSON, DIFF_CSV]
    existing = [p for p in targets if p.exists()]
    if write and existing and not force:
        print("[错误] 目标已存在，拒绝覆盖（--force 仅允许重建本脚本自己的新目录）：",
              file=sys.stderr)
        for p in existing:
            print("  " + str(p), file=sys.stderr)
        return 2
    if write:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        REVIEW.mkdir(parents=True, exist_ok=True)

    rows, diffs, summary = [], [], {}
    changed_dom = 0
    reverse = 0
    disk_total = disk_fin = disk_to_cur = cur_reverse = disk_to_v21 = disk_reverse = 0
    v2cur_fin = 0
    for p in files:
        proj = p.name.replace("_units_effective.jsonl", "")
        # 落盘 v2 基线：首刷时的判定，必须按 (项目, unit_id) 对齐，不能只比总数
        disk_map = {}
        disk_path = V2_DISK_DIR / (proj + "_v2.jsonl")
        if disk_path.is_file():
            with io.open(disk_path, encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    d = json.loads(line)
                    disk_map[d.get("unit_id", "")] = d.get("unit_domain") == "finance"
        n = kept = cta = 0
        cls = Counter()
        rescued = reversed_here = 0
        out_lines = []
        with io.open(p, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                rec = json.loads(line)
                n += 1
                c = text_of(rec)
                st2 = anchor_stats(c, "v2")
                st21 = anchor_stats(c, "v2.1")
                fin2 = is_finance_anchored(c, st2, "v2")
                fin21 = is_finance_anchored(c, st21, "v2.1")
                v2cur_fin += 1 if fin2 else 0
                dd = disk_map.get(rec.get("unit_id", ""))
                if dd is not None:
                    disk_total += 1
                    disk_fin += 1 if dd else 0
                    if dd and not fin2:
                        cur_reverse += 1
                    if (not dd) and fin2:
                        disk_to_cur += 1
                    if dd and not fin21:
                        disk_reverse += 1
                    if (not dd) and fin21:
                        disk_to_v21 += 1
                if fin2 and not fin21:
                    reversed_here += 1
                    reverse += 1
                if (not fin2) and fin21:
                    rescued += 1
                    changed_dom += 1
                    diffs.append({
                        "project": proj,
                        "unit_id": rec.get("unit_id", ""),
                        "old_domain": "non_finance", "new_domain": "finance",
                        "v2_score": st2["anchor_score"], "v21_score": st21["anchor_score"],
                        "v2_hits": "|".join(st2["anchor_hits"]),
                        "v21_hits": "|".join(st21["anchor_hits"]),
                        "claim_head": c[:80].replace("\n", " "),
                    })

                uc = classify_v1(c) if fin21 else "U"
                rec["unit_class"] = uc
                rec["classify_rule_version"] = "v2.1"
                rec["unit_domain"] = "finance" if fin21 else "non_finance"
                rec["anchor_score"] = st21["anchor_score"]
                rec["anchor_strong"] = st21["anchor_strong"]
                rec["anchor_hits"] = st21["anchor_hits"]
                rec["cta_hit"] = st21["cta_hit"]
                rec["wordlist_version"] = "v2.1"
                if fin21:
                    kept += 1
                    cls[uc] += 1
                else:
                    if st21["cta_hit"]:
                        cta += 1
                    rows.append({
                        "project": proj,
                        "unit_id": rec.get("unit_id", ""),
                        "anchor_score": st21["anchor_score"],
                        "anchor_strong": st21["anchor_strong"],
                        "anchor_hits": "|".join(st21["anchor_hits"]),
                        "cta_hit": int(bool(st21["cta_hit"])),
                        "claim_chars": len(c),
                        "claim_head": c[:80].replace("\n", " "),
                        "evidence_file": (rec.get("evidence") or {}).get("file", "")
                        if isinstance(rec.get("evidence"), dict) else "",
                    })
                if write:
                    out_lines.append(json.dumps(rec, ensure_ascii=False))
        if write:
            (OUT_DIR / (proj + "_v21.jsonl")).write_text(
                "\n".join(out_lines) + "\n", encoding="utf-8", newline="\n")
        summary[proj] = {
            "total": n, "finance": kept, "non_finance": n - kept,
            "pass_rate": round(kept / n, 4) if n else 0.0,
            "classes": dict(cls), "cta_hit": cta,
            "rescued_from_v2": rescued, "reversed_from_v2": reversed_here,
            "v2_disk_finance": sum(1 for v in disk_map.values() if v),
            "v2_disk_total": len(disk_map),
        }
        print(f"{proj[:36]:38s} n={n:<6d} 放行 {kept:<6d} ({kept/n*100 if n else 0:5.1f}%) "
              f"剥离 {n-kept:<6d} 本轮救回 {rescued:<5d} 反转 {reversed_here}")

    tot = sum(v["total"] for v in summary.values())
    fin = sum(v["finance"] for v in summary.values())
    print("-" * 86)
    print(f"合计 {tot} 条：放行 {fin}（{fin/tot*100:.1f}%），剥离 {tot-fin}（{(tot-fin)/tot*100:.1f}%）")
    print(f"v2→v2.1 救回 {changed_dom} 条；反向（放行变剥离）{reverse} 条")
    print(f"三层口径：首刷落盘 v2 {disk_fin}/{disk_total} → 现码 v2 {v2cur_fin}/{tot} → v2.1 {fin}/{tot}")
    print(f"  落盘 v2→现码 v2（书籍补词）净 +{disk_to_cur - cur_reverse}，"
          f"反向 {cur_reverse}；落盘 v2→v2.1 净 +{disk_to_v21 - disk_reverse}，反向 {disk_reverse}")
    if reverse or cur_reverse or disk_reverse:
        print("[错误] 出现反向变化：扩词只可能让剥离变放行，不可能反向", file=sys.stderr)
        return 3

    if write:
        with io.open(LIST_CSV, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        with io.open(DIFF_CSV, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(diffs[0].keys()))
            w.writeheader()
            w.writerows(diffs)
        SUM_JSON.write_text(json.dumps({
            "generated_at": "2026-11-20",
            "rule_version": "v2.1",
            "base_rule_version": "v2",
            "wordlist_version": "v2.1",
            "added_mid_anchors": list(ANCHOR_MID_EXTRA_V21),
            "gate": {"min_score": ANCHOR_MIN_SCORE, "min_strong": ANCHOR_MIN_STRONG},
            "invariant": "v2_finance ⊆ v2.1_finance；反向变化必须为 0",
            "note": "存量档原无 unit_class；首刷 v2 落盘档是补书籍词之前的口径(6,948)，"
                    "其后补词使现码 v2 变为 8,217 但未重刷存量，v2.1 本轮一次补齐两层差额",
            "by_project": summary,
            "totals": {
                "total": tot, "finance": fin, "non_finance": tot - fin,
                "rescued_from_v2": changed_dom, "reversed_from_v2": reverse,
                "v2_disk_finance": disk_fin, "v2_disk_total": disk_total,
                "v2_current_finance": v2cur_fin,
                "disk_to_v2_current": disk_to_cur - cur_reverse,
                "disk_to_v21": disk_to_v21 - disk_reverse,
                "reverse_any": reverse + cur_reverse + disk_reverse,
            },
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"→ {OUT_DIR}")
        print(f"→ {LIST_CSV}（{len(rows)} 行）")
        print(f"→ {DIFF_CSV}（{len(diffs)} 行）")
        print(f"→ {SUM_JSON}")
    else:
        print("（干跑：加 --write 才落档）")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="落 v2.1 档与清单")
    ap.add_argument("--force", action="store_true", help="允许重建本脚本自己的新目录/清单")
    args = ap.parse_args(argv)
    return run(args.write, args.force)


if __name__ == "__main__":
    raise SystemExit(main())
