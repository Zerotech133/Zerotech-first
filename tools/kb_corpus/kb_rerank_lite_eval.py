# -*- coding: utf-8 -*-
"""线上语料（lite 索引）上的 Recall@5 对照：混合召回 vs 混合+rerank。

为什么必须单独测（2026-12-07）：
  离线全量评测的 0.832 → 0.912 是在 **packed_full（62,401 文档）** 上测的；
  线上 portal/api_kb_corpus.py 走的是 **packed（4,926 文档）** —— 语料不同、
  规模差 12 倍，检索难度与命中分布都不一样。
  直接把 full 的结论搬到线上就是「拿旧口径顶当前」，属于汇报失真。

★ 口径修正（2026-12-07 实测发现，必须记住）：
  既有评测（rag_eval.py / rag_eval_rerank.py）用
      qtext = query + " " + golden关键词
  去检索 —— 这等于**把答案关键词告诉检索器**，BM25 分量被直接灌满，
  基线被系统性高估，rerank 的增益被系统性低估。
  实测（lite 25 条 Golden）：
      泄漏口径   hybrid 0.648 → rerank 0.536（Δ=-0.112，看起来是掉点）
      生产口径   hybrid 0.232 → rerank 0.336（Δ=+0.104，实际是正收益）
  ⇒ 默认用**生产口径**（只用 query）；泄漏口径仅用于与历史基线对齐。

Golden 集口径与 rag_eval_rerank.py 一致：
  期望文档 = 标题+正文含关键词；命中即 1；Recall@5 = 命中数 / min(5, 期望数)

用法：
    python tools/kb_corpus/kb_rerank_lite_eval.py
    python tools/kb_corpus/kb_rerank_lite_eval.py --query-mode leaked  # 对齐历史基线
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kb_rerank_service import HybridRetriever, RerankService, _safe_build  # noqa: E402

# 两种检索口径
QUERY_MODE_PRODUCTION = "production"   # 只用 query —— 代表线上真实情况
QUERY_MODE_LEAKED = "leaked"           # query + golden 关键词 —— 仅用于对齐历史基线
QUERY_MODES = (QUERY_MODE_PRODUCTION, QUERY_MODE_LEAKED)

# Golden 集：沿用 rag_eval_rerank.py 的 25 条（口径可比）
GOLD = [
    ("如何避免回测过拟合", ["过拟合", "overfit"]),
    ("walk-forward 验证怎么做", ["walk forward", "walk-forward"]),
    ("交易成本和滑点", ["slippage", "commission", "滑点"]),
    ("凯利公式和仓位管理", ["kelly", "凯利"]),
    ("机器学习预测股价的风险", ["machine learning", "lstm", "机器学习"]),
    ("均值回归策略", ["mean reversion", "均值回归"]),
    ("动量策略", ["momentum", "动量"]),
    ("期权交易策略", ["option", "期权"]),
    ("风险管理和最大回撤", ["drawdown", "回撤"]),
    ("因子投资与 alpha", ["factor", "alpha", "因子"]),
    ("夏普比率", ["sharpe", "夏普"]),
    ("组合优化", ["portfolio", "组合"]),
    ("波动率交易", ["volatility", "波动率"]),
    ("加密货币量化", ["crypto", "bitcoin", "加密"]),
    ("期货交易系统", ["future", "期货"]),
    ("套利策略", ["arbitrage", "套利"]),
    ("回测框架选择", ["backtest", "回测"]),
    ("交易心理与纪律", ["psychology", "心理", "discipline"]),
    ("参数优化", ["optimization", "优化", "parameter"]),
    ("趋势跟踪", ["trend", "趋势"]),
    ("资金曲线管理", ["equity curve", "资金"]),
    ("市场状态识别", ["regime", "市场状态"]),
    ("止盈止损", ["stop loss", "止损"]),
    ("量化策略开发的流程", ["strategy development", "开发流程"]),
    ("数据清洗与缺失值", ["data cleaning", "缺失值", "数据清洗"]),
]


def hit_rate(titles, keys) -> float:
    """与 rag_eval_rerank.hit_rate 同口径。"""
    if not titles:
        return 0.0
    hit = 0
    for t in titles:
        low = (t or "").lower()
        if any(k.lower() in low for k in keys):
            hit += 1
    return hit / len(titles)


def mrr(titles, keys) -> float:
    for i, t in enumerate(titles):
        low = (t or "").lower()
        if any(k.lower() in low for k in keys):
            return round(1.0 / (i + 1), 4)
    return 0.0


def main() -> int:
    ap = argparse.ArgumentParser(description="lite 线上语料 Recall@5 对照")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent
                                         / "_rerank_lite_eval.json"))
    ap.add_argument("--query-mode", default=QUERY_MODE_PRODUCTION,
                    choices=QUERY_MODES,
                    help="production=只用 query（线上真实口径，默认）；"
                         "leaked=query+golden 关键词（仅用于对齐历史基线）")
    args = ap.parse_args()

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
    rows = []
    for q, keys in GOLD:
        if args.query_mode == QUERY_MODE_LEAKED:
            qtext = q + " " + " ".join(keys)
        else:
            qtext = q
        res = retr.search(qtext, top_k=5, candidates=svc.candidates)
        cand = res["candidate_hits"]

        # 精排（on 档：真的会改变顺序）
        out = svc.rerank_hits(qtext, cand)
        rr_hits = out["hits"][:5]

        def _titles(hits):
            return [(h.get("title") or "") + " " + (h.get("text") or "")[:200]
                    for h in hits]

        base_titles = _titles(cand[:5])
        rr_titles = _titles(rr_hits)
        rows.append({
            "query": q,
            "hybrid_recall5": round(hit_rate(base_titles, keys), 2),
            "rerank_recall5": round(hit_rate(rr_titles, keys), 2),
            "hybrid_mrr5": mrr(base_titles, keys),
            "rerank_mrr5": mrr(rr_titles, keys),
            "above_threshold": sum(1 for s in out["rerank_scores"]
                                   if s >= svc.threshold),
            "base_top1": (cand[0].get("title") or "")[:70] if cand else "",
            "rerank_top1": (rr_hits[0].get("title") or "")[:70] if rr_hits else "",
        })
        print("  %-26s hybrid=%.2f rerank=%.2f  %s"
              % (q[:26], rows[-1]["hybrid_recall5"], rows[-1]["rerank_recall5"],
                 rows[-1]["rerank_top1"]), flush=True)

    def avg(key):
        vals = [r[key] for r in rows]
        return round(sum(vals) / max(1, len(vals)), 3)

    summ = {
        "queries": len(rows),
        "index": str(retr.packed),
        "n_docs": len(retr._docs),
        "query_mode": args.query_mode,
        "hybrid_recall5": avg("hybrid_recall5"),
        "rerank_recall5": avg("rerank_recall5"),
        "hybrid_mrr5": avg("hybrid_mrr5"),
        "rerank_mrr5": avg("rerank_mrr5"),
        "candidates": svc.candidates,
        "threshold": svc.threshold,
    }
    summ["recall_delta"] = round(summ["rerank_recall5"] - summ["hybrid_recall5"], 3)
    improved = sum(1 for r in rows if r["rerank_recall5"] > r["hybrid_recall5"])
    worse = sum(1 for r in rows if r["rerank_recall5"] < r["hybrid_recall5"])
    summ["improved"] = improved
    summ["worse"] = worse
    summ["same"] = len(rows) - improved - worse

    rep = {"summary": summ, "rows": rows}
    Path(args.out).write_bytes(json.dumps(rep, ensure_ascii=False, indent=1)
                               .encode("utf-8"))
    print(json.dumps(summ, ensure_ascii=False, indent=1), flush=True)
    print("OUT:", args.out, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
