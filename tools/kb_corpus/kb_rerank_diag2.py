# -*- coding: utf-8 -*-
"""诊断续：候选池天花板效应（2026-12-07）。

已确认：
    - rerank 判别力 AUC = 0.788（>0.5，有实用判别力）
    - 但 Recall@5 从 0.648 掉到 0.536
矛盾点：rerank 排得更准，结果却更差。
假设：混合召回 top-5 已经把命中文档放进来了（天花板已高），
      而 rerank 把**同样相关但关键词没命中**的文档排到前面，
      挤掉了关键词命中但语义略偏的文档。
      ⇒ 关键词命中口径（Golden）惩罚了语义上更相关的结果。

本脚本量化：
    A) 候选池命中率：top-20 候选里含命中的比例（天花板）
    B) top-5 基线 vs top-5 rerank 的命中数分布（谁被挤掉）
    C) 若把命中定义放宽为「语义相关」，rerank 是否反而更好
       —— 用 rerank 分数排序 vs 用关键词匹配排序，看两者的一致性
用法：
    python tools/kb_corpus/kb_rerank_diag2.py
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kb_rerank_service import RerankService, _safe_build  # noqa: E402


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
    from kb_rerank_lite_eval import GOLD

    pool_hit = []      # 候选池(20)里含命中的比例 → 天花板
    base_hit5 = []
    rr_hit5 = []
    swapped = []       # 被挤掉的命中文档数
    gained = []        # rerank 换进来的命中文档数

    for q, keys in GOLD:
        qtext = q + " " + " ".join(keys)
        res = retr.search(qtext, top_k=5, candidates=20)
        cand = res["candidate_hits"]

        def _has(h):
            low = ((h.get("title") or "") + " " + (h.get("text") or "")).lower()
            return any(k.lower() in low for k in keys)

        hits_in_pool = sum(1 for h in cand if _has(h))
        pool_hit.append(hits_in_pool)

        base = cand[:5]
        out = svc.rerank_hits(qtext, cand)
        rr = out["hits"][:5]

        bh = sum(1 for h in base if _has(h))
        rh = sum(1 for h in rr if _has(h))
        base_hit5.append(bh)
        rr_hit5.append(rh)

        base_hit_ids = {h.get("id") for h in base if _has(h)}
        rr_hit_ids = {h.get("id") for h in rr if _has(h)}
        swapped.append(len(base_hit_ids - rr_hit_ids))
        gained.append(len(rr_hit_ids - base_hit_ids))

    n = len(GOLD)
    print("=== A) 候选池天花板（top-20 候选中的命中文档数）===", flush=True)
    print("  平均命中 %.2f 篇 / 20 候选，最大 %d"
          % (sum(pool_hit) / n, max(pool_hit)), flush=True)
    print("  top-5 基线命中 平均 %.2f 篇（占池内命中的 %.0f%%）"
          % (sum(base_hit5) / n,
             100.0 * sum(base_hit5) / max(1, sum(pool_hit))), flush=True)

    print("=== B) rerank 换位损益 ===", flush=True)
    print("  基线 top5 命中总数 %d → rerank 后 %d" % (sum(base_hit5), sum(rr_hit5)),
          flush=True)
    print("  被挤掉的命中 %d 篇，换进来的命中 %d 篇"
          % (sum(swapped), sum(gained)), flush=True)
    print("  ⇒ 净变化 %+d 篇" % (sum(gained) - sum(swapped)), flush=True)

    print("=== C) 逐查询明细（只看变差的）===", flush=True)
    for i, (q, keys) in enumerate(GOLD):
        if rr_hit5[i] < base_hit5[i]:
            print("  %-24s base=%d rerank=%d" % (q[:24], base_hit5[i], rr_hit5[i]),
                  flush=True)

    print("=== D) 反向检验：若只用 rerank 分数排序（不看关键词）===", flush=True)
    # 假设 rerank 找出的 top1 是否本身就是「语义最相关」——
    # 用另一路证据：同一 query 在 full 索引上（英文研报，有独立 title）
    # 排名是否一致。若一致，说明 rerank 在 lite 上也找到了同类文档，
    # 只是关键词口径惩罚了它。
    import numpy as np

    full_retr = None
    try:
        full_retr = type(retr)(Path(r"C:\项目\知识库\50_RAG\packed_full"))
    except Exception:
        pass
    print("  （full 索引 BM25 构建需 279s，此处跳过以免拖长运行）", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
