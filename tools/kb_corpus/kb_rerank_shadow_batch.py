# -*- coding: utf-8 -*-
"""影子采样批跑：产出线上口径的「原排序 vs rerank 排序」对照样本。

用途（2026-12-07）：
  离线全量评测已证明混合+rerank 的 Recall@5 = 0.912（vs 混合 0.832），
  但那是 packed_full（62,401 文档）上的离线结论。
  线上走的是 lite 索引（4,926 文档），**线上口径的增益尚未验证**。
  本脚本在 lite 索引上用真实 query 跑影子模式，产出可核对的对照样本：
    - base_top5 / rerank_top5 的文档身份（title + source）
    - rerank 分数分布与阈值通过数
    - 排序变动比例
  产出文件：tools/kb_corpus/_rerank_shadow.jsonl（追加）

用法：
    python tools/kb_corpus/kb_rerank_shadow_batch.py
    python tools/kb_corpus/kb_rerank_shadow_batch.py --queries queries.json
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kb_rerank_service import (  # noqa: E402
    SHADOW_LOG,
    RerankService,
    _safe_build,
)

# 真实 query：取自知识库问答与检索场景（含中文、英文、量化术语）
DEFAULT_QUERIES = [
    "如何避免回测过拟合",
    "walk-forward 验证怎么做",
    "交易成本和滑点",
    "凯利公式和仓位管理",
    "机器学习预测股价的风险",
    "均值回归策略",
    "期权交易策略",
    "风险管理和最大回撤",
    "夏普比率",
    "组合优化",
]


def main() -> int:
    ap = argparse.ArgumentParser(description="rerank 影子采样批跑")
    ap.add_argument("--queries", default="", help="查询 JSON 文件（字符串数组）")
    ap.add_argument("--out", default=str(SHADOW_LOG))
    args = ap.parse_args()

    queries = DEFAULT_QUERIES
    if args.queries:
        queries = json.loads(Path(args.queries).read_text(encoding="utf-8"))

    svc = RerankService(mode="shadow")
    t0 = time.time()
    # 两段预热：混合索引 11.8s + 模型冷加载 36s + 首次推理 25s
    threading.Thread(target=_safe_build, args=(svc.retriever,),
                     name="kb-hybrid-build", daemon=True).start()
    svc.warmup_async()
    while time.time() - t0 < 180 and not (svc.ready and svc.retriever.ready):
        time.sleep(1.0)
    if not (svc.ready and svc.retriever.ready):
        print(json.dumps({"ok": False, "status": svc.status()},
                         ensure_ascii=False, indent=1))
        return 1

    rows = []
    for q in queries:
        t1 = time.time()
        res = svc.retriever.search(q, top_k=5, candidates=svc.candidates)
        out = svc.rerank_hits(q, res["candidate_hits"], trace_id="shadow-batch")
        sample = out.get("shadow_sample") or {}
        # ★ shadow 模式下 rerank_hits 返回的是**原顺序**（设计如此：影子不改结果），
        #   所以真实对照必须从 shadow_sample 的 base_order / rerank_order 取，
        #   拿 out["hits"] 跟 base 比会恒等（这个坑踩过一次）。
        base_order = sample.get("base_order") or []
        rr_order = sample.get("rerank_order") or []
        base_ids = [h.get("id") for h in base_order[:5]]
        rr_ids = [h.get("id") for h in rr_order[:5]]
        rows.append({
            "query": q,
            "base_top5_ids": base_ids,
            "rerank_top5_ids": rr_ids,
            "top5_overlap": len(set(base_ids) & set(rr_ids)),
            "top5_changed": base_ids != rr_ids,
            "base_titles": [(h.get("title") or "")[:70] for h in base_order[:5]],
            "rerank_titles": [(h.get("title") or "")[:70] for h in rr_order[:5]],
            "rerank_scores_top5": [round(s, 4) for s in
                                   [h.get("rerank_score") or 0 for h in rr_order[:5]]],
            "above_threshold": sample.get("above_threshold"),
            "search_ms": int((time.time() - t1) * 1000),
        })
        print("  %-28s overlap=%d/5 changed=%s scores=%s"
              % (q[:28], rows[-1]["top5_overlap"], rows[-1]["top5_changed"],
                 rows[-1]["rerank_scores_top5"]), flush=True)

    summary = {
        "queries": len(rows),
        "top5_changed_rate": round(
            sum(1 for r in rows if r["top5_changed"]) / max(1, len(rows)), 3),
        "mean_top5_overlap": round(
            sum(r["top5_overlap"] for r in rows) / max(1, len(rows)), 3),
        "mean_above_threshold": round(
            sum(r["above_threshold"] or 0 for r in rows) / max(1, len(rows)), 2),
        "mean_search_ms": int(sum(r["search_ms"] for r in rows) / max(1, len(rows))),
        "shadow_log": args.out,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1), flush=True)
    outp = Path(args.out).with_suffix(".batch.json")
    outp.write_bytes(json.dumps(
        {"summary": summary, "rows": rows}, ensure_ascii=False, indent=1
    ).encode("utf-8"))
    print("BATCH:", outp, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
