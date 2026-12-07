# -*- coding: utf-8 -*-
"""决定性实验：评测口径的 query 泄题检验（2026-12-07）。

已观测的表面矛盾：
    lite 语料上 rerank 掉点（0.648→0.536），但判别力 AUC=0.788（rerank 排序确实更准）
    饱和度假设被证伪（lite 65% < full 83%，却掉点）

候选解释 A（泄漏口径）：
    rag_eval_rerank.py 与本脚本都用 qtext = query + " " + golden关键词 去检索。
    ⇒ 检索器**拿到了答案关键词**，BM25 分量被直接灌满，
      基线 top-5 变成「关键词最优解」，rerank 再做语义换位必然掉点。
    ⇒ 泄漏口径会**系统性高估基线**，从而系统性低估 rerank 的增益。
    生产里用户 query 不含答案关键词，所以泄漏口径不能代表线上。

本脚本对 lite 语料跑两种口径：
    A（泄漏，与既有基线同口径）: qtext = query + keys
    B（生产忠实）              : qtext = query
每种口径各对比 hybrid vs hybrid+rerank 的 Recall@5。

用法：
    python tools/kb_corpus/kb_rerank_leak_check.py
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kb_rerank_service import RerankService, _safe_build  # noqa: E402
from kb_rerank_lite_eval import GOLD, hit_rate, mrr  # noqa: E402


def _titles(hits):
    return [(h.get("title") or "") + " " + (h.get("text") or "")[:200] for h in hits]


def main() -> int:
    svc = RerankService(mode="on")
    t0 = time.time()
    threading.Thread(target=_safe_build, args=(svc.retriever,),
                     name="kb-hybrid-build", daemon=True).start()
    svc.warmup_async()
    while time.time() - t0 < 180 and not (svc.ready and svc.retriever.ready):
        time.sleep(1.0)
    if not (svc.ready and svc.retriever.ready):
        print(json.dumps({"ok": False, "status": svc.status()},
                         ensure_ascii=False, indent=1))
        return 1

    retr = svc.retriever
    modes = {
        "A_leaked_q_plus_keys": lambda q, k: q + " " + " ".join(k),
        "B_production_query_only": lambda q, k: q,
    }
    results = {}

    for label, mk in modes.items():
        rows = []
        for q, keys in GOLD:
            qtext = mk(q, keys)
            res = retr.search(qtext, top_k=5, candidates=20)
            cand = res["candidate_hits"]
            out = svc.rerank_hits(qtext, cand)
            rr = out["hits"][:5]
            base_t, rr_t = _titles(cand[:5]), _titles(rr)
            rows.append({
                "query": q,
                "hybrid_recall5": round(hit_rate(base_t, keys), 2),
                "rerank_recall5": round(hit_rate(rr_t, keys), 2),
                "hybrid_mrr5": mrr(base_t, keys),
                "rerank_mrr5": mrr(rr_t, keys),
            })
        base = sum(r["hybrid_recall5"] for r in rows) / len(rows)
        rr = sum(r["rerank_recall5"] for r in rows) / len(rows)
        imp = sum(1 for r in rows if r["rerank_recall5"] > r["hybrid_recall5"])
        wor = sum(1 for r in rows if r["rerank_recall5"] < r["hybrid_recall5"])
        results[label] = {
            "hybrid_recall5": round(base, 3),
            "rerank_recall5": round(rr, 3),
            "delta": round(rr - base, 3),
            "improved": imp, "worse": wor, "same": len(rows) - imp - wor,
            "rows": rows,
        }
        print("=== %s ===" % label)
        print("  hybrid=%.3f  rerank=%.3f  Δ=%+.3f  (改善%d/变差%d/持平%d)"
              % (base, rr, rr - base, imp, wor, len(rows) - imp - wor), flush=True)

    outp = Path(__file__).resolve().parent / "_rerank_leak_check.json"
    outp.write_bytes(json.dumps(results, ensure_ascii=False, indent=1)
                     .encode("utf-8"))
    print("OUT:", outp, flush=True)

    a = results["A_leaked_q_plus_keys"]
    b = results["B_production_query_only"]
    print("=== 结论 ===")
    print("  泄漏口径   Δ=%+.3f   生产口径 Δ=%+.3f" % (a["delta"], b["delta"]))
    if a["delta"] < 0 <= b["delta"]:
        print("  ⇒ 根因确认：既有评测把 golden 关键词拼进 query，")
        print("    等于给检索器泄题，系统性高估基线、低估 rerank；")
        print("    按生产口径（query 不含答案关键词）复测，rerank 才是正收益。")
    elif b["delta"] < 0:
        print("  ⇒ 泄漏不是根因：生产口径下 rerank 仍然掉点。")
        print("    ⇒ 需要在语料形态/模型适配上继续查（不要下结论）。")
    else:
        print("  ⇒ 两种口径下 rerank 均不劣于基线。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
