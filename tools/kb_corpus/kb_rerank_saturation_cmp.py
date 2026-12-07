# -*- coding: utf-8 -*-
"""决定性对照：用已有 full 评测报告检验「基线饱和度」假设（2026-12-07）。

输入：90_报告/phase45_rerank_eval.json（full 索引 62,401 文档，2026-12-07 早前实跑）
      tools/kb_corpus/_rerank_lite_eval.json（lite 索引 4,926 文档，本次实跑）
假设：rerank 在 full 上涨点、在 lite 上掉点，差别来自
      **基线召回的饱和度** —— 混合检索 top-5 已经命中的比例越高，
      rerank 能腾挪的空间越小，任何换位在关键词口径下都是净损失。

输出：两套语料的 base 命中数分布 + 饱和度对比 + 结论
用法：
    python tools/kb_corpus/kb_rerank_saturation_cmp.py
"""
from __future__ import annotations

import json
from pathlib import Path

FULL = Path(r"C:\项目\知识库\90_报告\phase45_rerank_eval.json")
LITE = Path(r"C:\项目\老田的AI助手\tools\kb_corpus\_rerank_lite_eval.json")


def load(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def main() -> int:
    if not FULL.exists():
        print("找不到 full 评测报告: %s" % FULL)
        return 1
    full = load(FULL)
    lite = load(LITE)

    frows = full["rows"]
    lrows = lite["rows"]

    def stats(rows, hk, rk, label):
        base = [r[hk] * 5 for r in rows]     # Recall 比例 × 5 → 命中篇数
        rr = [r[rk] * 5 for r in rows]
        imp = sum(1 for r in rows if r[rk] > r[hk])
        wor = sum(1 for r in rows if r[rk] < r[hk])
        print("=== %s ===" % label)
        print("  base 命中篇数  mean=%.2f / max 5  (饱和度 %.0f%%)"
              % (sum(base) / len(base), 100.0 * sum(base) / (5 * len(base))))
        print("  rerank 命中篇数 mean=%.2f" % (sum(rr) / len(rr)))
        print("  Δ=%+.3f   改善 %d 条 / 变差 %d 条 / 持平 %d 条"
              % ((sum(rr) - sum(base)) / (5 * len(rows)), imp, wor,
                 len(rows) - imp - wor))
        return sum(base) / (5 * len(base)), (sum(rr) - sum(base)) / (5 * len(rows))

    f_sat, f_delta = stats(frows, "hybrid_recall5", "rerank_recall5",
                           "full 索引 62,401 文档（研报/书籍，英文为主，有 title）")
    l_sat, l_delta = stats(lrows, "hybrid_recall5", "rerank_recall5",
                           "lite 索引 4,926 文档（YouTube 转录 chunk，无 title）")

    print("=== 结论 ===")
    print("  full 饱和度 %.0f%% → rerank Δ=%+.3f" % (f_sat * 100, f_delta))
    print("  lite 饱和度 %.0f%% → rerank Δ=%+.3f" % (l_sat * 100, l_delta))
    if f_sat < l_sat and f_delta > 0 > l_delta:
        print("  ⇒ 假设成立：基线越接近饱和，rerank 换位空间越小；")
        print("    在 lite 语料上混合召回已接近上限，rerank 的语义排序在")
        print("    「关键词命中」口径下是净损失。")
    else:
        print("  ⇒ 假设不成立，需另找根因（不要硬套结论）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
