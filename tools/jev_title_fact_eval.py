# -*- coding: utf-8 -*-
"""T 判据（标题原文事实判据）评估器（2026-12-11，老田清单第 3 项配套）。

为什么需要这个
--------------
扩充 T 判据词表时，最容易犯的错是**只看命中率**：
命中从 3 条涨到 17 条看起来是进步，但实测与主源方向「反向 8 / 同向仅 9」，
是系统性误判而非改进。
⇒ 本评估器把**同向率**作为正确性判据，命中率只作为覆盖面指标。

评估口径
--------
样本域：news 表中**有标的绑定**且**标的名出现在标题中**的条目
      （事件叙述类词表的适用前提，见 tools/jev_title_fact.py 的说明）。
      无标的的新闻（纯宏观/海外）不参与评估 ——
      标题的供需方向对任何具体标的都没有因果关系。

指标：
  命中率 = T 能定方向的条数 / 样本数        （覆盖面，不是正确性）
  同向率 = 与主源同向 / (同向 + 反向)         （★正确性判据）

反例清单输出：全部「T 与主源反向」的条目，逐条列出标题与判定依据，
              供人工复核。这是判据调优的唯一依据来源。

用法
----
    python tools/jev_title_fact_eval.py                    # 全库评估
    python tools/jev_title_fact_eval.py --json-out out.json
"""
import argparse
import collections
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from jev_title_fact import title_direction  # noqa: E402

DB = ROOT / "news_collector" / "news.db"


def load_rows(db_path):
    """取样本域：有标的绑定 且 标的名出现在标题中 且 主源 bias 合法。"""
    con = sqlite3.connect("file:%s?mode=ro" % str(db_path).replace("\\", "/"), uri=True)
    rows = []
    for nid, title, stocks, jev in con.execute(
            "SELECT id, title, stocks, jev FROM news"):
        if not title:
            continue
        try:
            st = json.loads(stocks) if isinstance(stocks, str) else stocks
        except Exception:
            st = None
        if not st or not isinstance(st, list):
            continue
        st = [str(x).strip() for x in st if isinstance(x, str) and x.strip()]
        if not st or not any(s in title for s in st):
            continue
        try:
            o = json.loads(jev) if jev else {}
        except Exception:
            continue
        if not isinstance(o, dict):
            continue
        mb = (o.get("bias") or "").lower()
        if mb not in ("bull", "bear"):
            continue
        d, basis = title_direction(title, st)
        rows.append({"id": nid, "dir": d, "basis": basis, "main_bias": mb,
                     "title": title, "stocks": st})
    con.close()
    return rows


def report(rows, show_all_contra=False, limit=40):
    hit = [x for x in rows if x["dir"]]
    same = [x for x in hit if x["dir"] == x["main_bias"]]
    contra = [x for x in hit if x["dir"] != x["main_bias"]]
    comp = len(same) + len(contra)
    print("=" * 74)
    print("T 判据评估（样本域：有标的绑定 且 标的名在标题中 且 主源 bias 合法）")
    print("=" * 74)
    print("  样本数     %d" % len(rows))
    print("  命中       %d 条（命中率 %.2f%%）  ← 覆盖面指标"
          % (len(hit), len(hit) / len(rows) * 100 if rows else 0))
    print("  同向/反向  %d / %d（同向率 %.1f%%）  ← ★正确性判据"
          % (len(same), len(contra), len(same) / comp * 100 if comp else 0))
    print()
    if contra:
        print("--- 反例清单（全部 %d 条，供人工复核）---" % len(contra))
        lst = contra if show_all_contra else contra[:limit]
        for i, x in enumerate(lst, 1):
            print("%3d. T=%-4s main=%-4s | %s"
                  % (i, x["dir"], x["main_bias"], x["basis"][:44]))
            print("     %s" % x["title"][:100])
        if len(lst) < len(contra):
            print("     ...（其余 %d 条见 --json-out 产物）"
                  % (len(contra) - len(lst)))
    else:
        print("  无反例。")
    print()
    by_basis = collections.Counter(x["basis"].split("（")[0].split("「")[0].strip()
                                   for x in hit)
    print("--- 命中依据分布 ---")
    for k, v in by_basis.most_common():
        print("  %-44s %d" % (k, v))
    return {"total": len(rows), "hit": len(hit), "same": len(same),
            "contra": len(contra),
            "hit_rate": round(len(hit) / len(rows) * 100, 2) if rows else 0,
            "same_rate": round(len(same) / comp * 100, 2) if comp else 0}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DB))
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--all-contra", action="store_true",
                    help="打印全部反例（默认只前 40 条）")
    a = ap.parse_args(argv)

    rows = load_rows(Path(a.db))
    stats = report(rows, show_all_contra=a.all_contra)
    if a.json_out:
        p = Path(a.json_out)
        p.write_text(json.dumps({"stats": stats, "rows": rows},
                                 ensure_ascii=False, indent=1), encoding="utf-8")
        print("→ %s" % p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
