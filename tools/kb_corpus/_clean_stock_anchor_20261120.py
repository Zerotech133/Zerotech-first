# -*- coding: utf-8 -*-
r"""存量清理：用 v2 硬门槛全量刷一遍已生效单元，产出剥离清单（2026-11-20）。

做三件事，都不改原档：
  1. 对 30_知识单元/*_units_effective.jsonl 每一条跑 v2 判定
     （unit_classify.anchor_stats + is_finance_anchored + classify_v1）
  2. 落 v2 全量档到 30_知识单元/_reclass_v2_20261120/<原名>_v2.jsonl
  3. 落剥离清单（non_finance 全列 + CTA 标记）到 80_复核/

口径说明（必须如实写进报告）：
  存量档里**没有** unit_class 字段（历史只对北斗股术 108 条跑过分型，备份在
  _backup_20261108_reclassify/）。所以这一轮不是"改判旧标签"，是"首次给全库打
  v2 判定并剥离" —— 没有 prev 可比，不要写"纠正了 N 条"。

用法：
  python tools/kb_corpus/_clean_stock_anchor_20261120.py            # 干跑，只打印
  python tools/kb_corpus/_clean_stock_anchor_20261120.py --write    # 落档 + 清单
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
OUT_DIR = SRC / "_reclass_v2_20261120"
REVIEW = KB / "80_复核"
LIST_CSV = REVIEW / "off_domain_list_20261120.csv"
SUM_JSON = REVIEW / "off_domain_summary_20261120.json"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from unit_classify import anchor_stats, is_finance_anchored, classify_v1  # noqa: E402


def text_of(rec: dict) -> str:
    """与口径一致：claim 为主，evidence 只在是字符串时并入（dict 形式含文件名/行号，
    拼进去会让文件名里的字（如「股票」）变成锚点，属于污染）。"""
    c = rec.get("claim") if isinstance(rec.get("claim"), str) else ""
    return c


def run(write: bool) -> int:
    files = sorted(SRC.glob("*_units_effective.jsonl"))
    if not files:
        print("没找到 *_units_effective.jsonl", file=sys.stderr)
        return 2
    if write:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        REVIEW.mkdir(parents=True, exist_ok=True)

    rows, summary = [], {}
    for p in files:
        proj = p.name.replace("_units_effective.jsonl", "")
        n = kept = 0
        cta = 0
        cls = Counter()
        out_lines = []
        with io.open(p, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                rec = json.loads(line)
                n += 1
                c = text_of(rec)
                st = anchor_stats(c)
                fin = is_finance_anchored(c, st)
                uc = classify_v1(c) if fin else "U"
                rec["unit_class"] = uc
                rec["classify_rule_version"] = "v2"
                rec["unit_domain"] = "finance" if fin else "non_finance"
                rec["anchor_score"] = st["anchor_score"]
                rec["anchor_strong"] = st["anchor_strong"]
                rec["anchor_hits"] = st["anchor_hits"]
                rec["cta_hit"] = st["cta_hit"]
                if fin:
                    kept += 1
                    cls[uc] += 1
                else:
                    if st["cta_hit"]:
                        cta += 1
                    rows.append({
                        "project": proj,
                        "unit_id": rec.get("unit_id", ""),
                        "anchor_score": st["anchor_score"],
                        "anchor_strong": st["anchor_strong"],
                        "anchor_hits": "|".join(st["anchor_hits"]),
                        "cta_hit": int(bool(st["cta_hit"])),
                        "claim_chars": len(c),
                        "claim_head": c[:80].replace("\n", " "),
                        "evidence_file": (rec.get("evidence") or {}).get("file", "")
                        if isinstance(rec.get("evidence"), dict) else "",
                    })
                if write:
                    out_lines.append(json.dumps(rec, ensure_ascii=False))
        if write:
            (OUT_DIR / (proj + "_v2.jsonl")).write_text(
                "\n".join(out_lines) + "\n", encoding="utf-8", newline="\n")
        summary[proj] = {
            "total": n, "finance": kept, "non_finance": n - kept,
            "pass_rate": round(kept / n, 4) if n else 0.0,
            "classes": dict(cls), "cta_hit": cta,
        }
        print(f"{proj[:42]:44s} n={n:<6d} 放行 {kept:<6d} ({kept/n*100 if n else 0:5.1f}%) "
              f"剥离 {n-kept:<6d} 其中CTA {cta}")

    tot = sum(v["total"] for v in summary.values())
    fin = sum(v["finance"] for v in summary.values())
    print("-" * 78)
    print(f"合计 {tot} 条：放行 {fin}（{fin/tot*100:.1f}%），剥离 {tot-fin}（{(tot-fin)/tot*100:.1f}%）")
    print(f"剥离中带 CTA 话术：{sum(1 for r in rows if r['cta_hit'])} 条")

    if write:
        with io.open(LIST_CSV, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        SUM_JSON.write_text(json.dumps({
            "generated_at": "2026-11-20",
            "rule_version": "v2",
            "gate": {"min_score": 6, "min_strong": 1},
            "note": "存量档原无 unit_class，本轮为首刷 v2，不是改判",
            "by_project": summary,
            "totals": {"total": tot, "finance": fin, "non_finance": tot - fin},
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"→ {OUT_DIR}")
        print(f"→ {LIST_CSV}（{len(rows)} 行）")
        print(f"→ {SUM_JSON}")
    else:
        print("（干跑：加 --write 才落档）")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="落 v2 档与剥离清单")
    return run(ap.parse_args(argv).write)


if __name__ == "__main__":
    raise SystemExit(main())
