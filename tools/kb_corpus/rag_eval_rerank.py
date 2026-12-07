# -*- coding: utf-8 -*-
"""Phase 4/5 · 混合检索 + 交叉编码器精排（rerank）三阶段对照评测。

背景（2026-12-07 实测驱动）：
  - 现有 rag_eval.py 的混合检索 Recall@5 = 0.832（62,401 文档 / packed_full）。
  - 但项目从未启用精排：召回的 Top-5 里排位可能不对，LLM 只看 5 条，排序错等于白召回。
  - CowAgent 已有可插拔 Reranker 接口（agent/memory/reranker.py，CrossEncoder 封装），
    但默认关闭、且依赖 sentence_transformers 未安装 → 本模块把它接到 RAG 主链。

三阶段对照（同一批 query、同一份语料、同一 k）：
  A) vector_only    纯向量 Top-k
  B) hybrid         向量(0.7) + BM25(0.3) RRF 融合  ← 现状基线
  C) hybrid_rerank  先融合取 20 候选 → CrossEncoder 精排 → 截 Top-k

★ 候选数硬上限 20：社区实测（llama.cpp + pgvector 场景）给 50 个候选精排无增益、
  反多花 2.7 倍 token。本模块用 --rerank-candidates 控制，默认 20，可复现对比。

★★ 口径警告（2026-12-07 实测发现，读本模块结果前必看）：
  本模块用 qtext = query + " " + golden关键词 去检索 —— 这等于**把答案关键词
  告诉检索器**，BM25 分量被直接灌满，基线被系统性高估。
  在 lite 线上语料（4,926 文档）上用同一套 Golden 实测对照：
      泄漏口径（query+关键词，本模块口径）  hybrid 0.648 → rerank 0.536（Δ=-0.112）
      生产口径（只用 query，线上真实）      hybrid 0.232 → rerank 0.336（Δ=+0.104）
  ⇒ 本模块的 0.832 → 0.912 是**泄漏口径下的相对提升**，不能当作线上绝对值；
    线上评估必须用生产口径（tools/kb_corpus/kb_rerank_lite_eval.py --query-mode production）。
  保留本模块原口径是为了与历史基线可比，不是说它更准。

★ 数据边界：本地 bge-reranker-base（512 token 上限，CPU 推理），
  量化/加速方案（llama.cpp GGUF / 昇腾 NPU）未实测，标「需核实」。

用法：
    python tools/kb_corpus/rag_eval_rerank.py                       # 三阶段全跑
    python tools/kb_corpus/rag_eval_rerank.py --limit-docs 8000     # 快速冒烟
    python tools/kb_corpus/rag_eval_rerank.py --no-rerank           # 只跑 A/B 基线
    python tools/kb_corpus/rag_eval_rerank.py --rerank-candidates 50  # 候选数敏感性

★ 线上灰度接入请用 tools/kb_corpus/kb_rerank_service.py（带缓存/降级/影子采样），
  本模块是离线评测工具，不要直接放进 HTTP 请求路径。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Sequence

import numpy as np

KB = Path(r"C:/项目/知识库")
PACKED = KB / "50_RAG" / "packed_full"
REP = KB / "90_报告"
OLLAMA = "http://127.0.0.1:11434"
EMBED_MODEL = "bge-m3:latest"
TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")

# 本地嵌入后端（sentence-transformers 跑 BAAI/bge-m3）
# 用途：Ollama 模型库被清理/换机时，查询向量仍可本地算，评测不中断。
# ★ 口径必须一致：本地 bge-m3 用 CLS pooling + L2 归一化，与 Ollama bge-m3 同模型同归一，
#   语料侧向量是离线打包的 emb_norm.f32.npy（L2 归一化），故查询向量同样 L2 归一即可对齐。
LOCAL_EMBED_MODEL = "BAAI/bge-m3"

# Golden 集与 rag_eval.py 保持一致，确保两版结果可直接对比。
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

# rerank 相关性阈值：低于此分视为「无相关答案」，不进入生成。
# 取 0.35 与社区常用做法一致（需核实：不同语料需重新标定）。
RERANK_THRESHOLD = 0.35


def post(path: str, body: dict, timeout: int = 120):
    """调用 Ollama HTTP 接口（回环不走系统代理）。"""
    import urllib.request

    req = urllib.request.Request(
        OLLAMA + path,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def embed(text: str) -> np.ndarray:
    """bge-m3 向量并 L2 归一化（Ollama 后端）。"""
    v = np.array(post("/api/embed", {"model": EMBED_MODEL, "input": text})["embeddings"][0],
                   dtype=np.float32)
    return v / (np.linalg.norm(v) + 1e-9)


class LocalEmbedder:
    """本地 bge-m3 嵌入（sentence-transformers），不依赖 Ollama 模型库。

    懒加载；加载失败抛明确异常，由调用方决定降级。
    输出与 Ollama bge-m3 同为 1024 维、L2 归一化，可与离线打包向量对齐。
    """

    def __init__(self, model_name: str = LOCAL_EMBED_MODEL):
        self.model_name = model_name
        self._model = None

    def _ensure(self):
        if self._model is not None:
            return self._model
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise RuntimeError(
                "sentence_transformers 未安装；请用 python -m pip install "
                "'sentence-transformers>=3.0' -i https://pypi.org/simple"
            ) from exc
        self._model = SentenceTransformer(self.model_name)
        return self._model

    def encode(self, text: str) -> np.ndarray:
        model = self._ensure()
        v = model.encode(text, normalize_embeddings=True)
        return np.asarray(v, dtype=np.float32)


def tokenize(s: str) -> List[str]:
    """英文按词、中文按字 + 二元粗切（与 rag_eval.py 同口径，保证可比）。"""
    out = [t.lower() for t in TOKEN_RE.findall(s)]
    zh = "".join(ch for ch in s.lower() if "\u4e00" <= ch <= "\u9fff")
    out.extend(zh[i:i + 2] for i in range(len(zh) - 1))
    return out


class BM25:
    """标准 BM25（k1=1.5, b=0.75），与 rag_eval.py 参数一致。"""

    def __init__(self, docs_texts: List[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf: List[dict] = []
        self.df: dict = defaultdict(int)
        self.postings: dict = defaultdict(list)
        self.doc_len: List[int] = []
        for i, text in enumerate(docs_texts):
            toks = tokenize(text)
            self.doc_len.append(len(toks))
            tfd: dict = defaultdict(int)
            for t in toks:
                tfd[t] += 1
            self.tf.append(tfd)
            for t in tfd:
                self.df[t] += 1
        self.N = len(docs_texts)
        self.avgdl = (sum(self.doc_len) / self.N) if self.N else 0.0
        for i, tfd in enumerate(self.tf):
            for t, f in tfd.items():
                self.postings[t].append((i, f))

    def score(self, query: str) -> np.ndarray:
        scores = np.zeros(self.N, dtype=np.float32)
        for t in tokenize(query):
            if t not in self.postings:
                continue
            idf = np.log(1 + (self.N - self.df[t] + 0.5) / (self.df[t] + 0.5))
            for i, f in self.postings[t]:
                scores[i] += idf * f * (self.k1 + 1) / (
                    f + self.k1 * (1 - self.b + self.b * self.doc_len[i] / self.avgdl)
                )
        return scores


def rrf_fuse(vs: np.ndarray, bs: np.ndarray, w_vec: float = 0.7,
             w_bm25: float = 0.3, k: float = 60.0) -> np.ndarray:
    """RRF 融合：分数取负，升序即最优在前（沿用 rag_eval.py 口径）。"""
    vrank = np.empty(len(vs), dtype=np.float32)
    brank = np.empty(len(bs), dtype=np.float32)
    vrank[np.argsort(-vs)] = np.arange(len(vs), dtype=np.float32)
    brank[np.argsort(-bs)] = np.arange(len(bs), dtype=np.float32)
    return -(w_vec / (k + vrank) + w_bm25 / (k + brank))


class LocalReranker:
    """本地 CrossEncoder 精排器（复用 sentence_transformers，与 CowAgent 同实现路线）。

    懒加载：构造不触发模型下载/加载，首次 predict 时才实例化。
    加载失败抛出明确异常，由调用方决定降级（不静默吞）。
    """

    def __init__(self, model_name: str = "BAAI/bge-reranker-base"):
        self.model_name = model_name
        self._model = None

    def _ensure(self):
        if self._model is not None:
            return self._model
        try:
            from sentence_transformers import CrossEncoder
        except ImportError as exc:
            raise RuntimeError(
                "sentence_transformers 未安装；请用 python -m pip install "
                "'sentence-transformers>=3.0' -i https://pypi.org/simple"
            ) from exc
        self._model = CrossEncoder(self.model_name)
        return self._model

    def rerank(self, query: str, documents: Sequence[str]) -> List[float]:
        if not documents:
            return []
        model = self._ensure()
        pairs = [(query, d) for d in documents]
        return [float(x) for x in model.predict(pairs)]


def hit_rate(titles: Sequence[str], keys: Sequence[str]) -> float:
    """Golden 口径：期望文档 = 文本含关键词，命中即 1（与 rag_eval.py 一致）。"""
    if not titles:
        return 0.0
    hit = 0
    for t in titles:
        low = t.lower()
        if any(kk.lower() in low for kk in keys):
            hit += 1
    return hit / len(titles)


def mrr(titles: Sequence[str], keys: Sequence[str]) -> float:
    """首个命中位次的倒数（越靠前越高），补充指标。"""
    for i, t in enumerate(titles):
        low = t.lower()
        if any(kk.lower() in low for kk in keys):
            return round(1.0 / (i + 1), 4)
    return 0.0


def evaluate(
    docs: List[dict],
    mat: np.ndarray,
    bm25: BM25,
    queries,
    k: int = 5,
    reranker: Optional[LocalReranker] = None,
    rerank_candidates: int = 20,
    local_embedder: Optional[LocalEmbedder] = None,
) -> dict:
    """三阶段对照评测。

    C 阶段的精排输入文本 = title + text 前 500 字符，
    与 CowAgent 的 500 字符 snippet 口径对齐（bge-reranker-base 512 token 上限）。

    嵌入后端：默认走 Ollama /api/embed；传入 local_embedder 则走本地 bge-m3
    （Ollama 模型库被清理或换机时的降级路径，两者输出同为 1024 维 L2 归一）。

    ★ 检索 query 口径：本函数内部用 qtext = query + " " + golden关键词。
      这是**泄漏口径**（把答案关键词告诉检索器），会让基线虚高、
      rerank 增益被低估 —— 2026-12-07 实测见模块 docstring。
      需要生产口径（只用 query）请用 tools/kb_corpus/kb_rerank_lite_eval.py。
    """
    rows = []
    for q, keys in queries:
        qtext = q + " " + " ".join(keys)
        if local_embedder is not None:
            vec = local_embedder.encode(qtext)
        else:
            vec = embed(qtext)
        vs = mat @ vec
        bs = bm25.score(qtext)
        fused = rrf_fuse(vs, bs)

        v_order = np.argsort(-vs)[:k]
        v_titles = [docs[i].get("title", "") + " " + docs[i].get("text", "")[:200]
                    for i in v_order]

        h_order = np.argsort(fused)[:k]
        h_titles = [docs[i].get("title", "") + " " + docs[i].get("text", "")[:200]
                    for i in h_order]

        row = {
            "query": q,
            "vector_recall5": round(hit_rate(v_titles, keys), 2),
            "vector_mrr5": mrr(v_titles, keys),
            "hybrid_recall5": round(hit_rate(h_titles, keys), 2),
            "hybrid_mrr5": mrr(h_titles, keys),
            "hybrid_top1": docs[h_order[0]].get("title", "")[:60] if len(h_order) else "",
        }

        if reranker is not None:
            cand_idx = np.argsort(fused)[:rerank_candidates]
            cand_docs = [docs[i].get("title", "") + " " + docs[i].get("text", "")[:500]
                         for i in cand_idx]
            scores = reranker.rerank(qtext, cand_docs)
            # 按精排分数降序重排候选，再截 Top-k
            ranked = sorted(zip(scores, range(len(cand_docs))), key=lambda x: -x[0])
            r_titles = [cand_docs[j] for _, j in ranked[:k]]
            above = sum(1 for s, _ in ranked if s >= RERANK_THRESHOLD)
            row["rerank_recall5"] = round(hit_rate(r_titles, keys), 2)
            row["rerank_mrr5"] = mrr(r_titles, keys)
            row["rerank_top1"] = r_titles[0][:60] if r_titles else ""
            row["rerank_top1_score"] = round(ranked[0][0], 4) if ranked else 0.0
            row["rerank_above_threshold"] = above
            row["rerank_candidates"] = len(cand_docs)

        rows.append(row)
    return rows


def summarize(rows: List[dict]) -> dict:
    """对各阶段取均值汇总。"""
    out: dict = {"queries": len(rows)}
    for key in ("vector_recall5", "vector_mrr5", "hybrid_recall5", "hybrid_mrr5",
                "rerank_recall5", "rerank_mrr5"):
        vals = [r[key] for r in rows if key in r]
        if vals:
            out[key] = round(float(np.mean(vals)), 3)
    return out


def load_corpus(limit_docs: int = 0):
    """加载打包语料与归一化向量矩阵。"""
    docs = json.loads((PACKED / "docs.json").read_text(encoding="utf-8"))
    mat = np.load(PACKED / "emb_norm.f32.npy")
    if limit_docs:
        docs = docs[:limit_docs]
        mat = mat[:limit_docs]
    return docs, mat


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="混合检索 + rerank 三阶段对照评测")
    ap.add_argument("--limit-docs", type=int, default=0)
    ap.add_argument("--no-rerank", action="store_true", help="只跑向量/混合基线")
    ap.add_argument("--rerank-candidates", type=int, default=20,
                    help="精排候选数上限，社区实测 20 为最优边界")
    ap.add_argument("--rerank-model", default="BAAI/bge-reranker-base")
    ap.add_argument("--packed-file", default=str(PACKED))
    ap.add_argument("--embed-backend", choices=("auto", "ollama", "local"), default="auto",
                    help="查询向量后端：auto=优先 Ollama，失败降级本地 bge-m3")
    ap.add_argument("--out", default=str(REP / "phase45_rerank_eval.json"))
    args = ap.parse_args(argv)

    print("loading corpus...", flush=True)
    if str(args.packed_file).endswith(".json"):
        raw = json.loads(Path(args.packed_file).read_text(encoding="utf-8"))
        recs = raw.get("records") or raw.get("docs") or []
        docs = [{"title": r.get("title", ""), "text": r.get("text", "")} for r in recs]
        mat = np.array([r["embedding"] for r in recs], dtype=np.float32)
        mat = mat / (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
        if args.limit_docs:
            docs = docs[:args.limit_docs]
            mat = mat[:args.limit_docs]
    else:
        docs, mat = load_corpus(args.limit_docs)
    print("docs:", len(docs), "emb:", mat.shape, flush=True)

    bm25 = BM25([d.get("title", "") + " " + d.get("text", "") for d in docs])
    print("bm25 built", flush=True)

    # 嵌入后端选择：auto 模式下先探活 Ollama，失败降级本地。
    local_embedder = None
    embed_backend = args.embed_backend
    if embed_backend in ("auto", "ollama"):
        try:
            probe = embed("预热")
            print(f"embed backend: ollama ({EMBED_MODEL}) dim={len(probe)}", flush=True)
        except Exception as exc:  # noqa: BLE001 — 探活失败降级，不中断
            print(f"[warn] ollama embed 不可用 ({type(exc).__name__}: {exc})", flush=True)
            if embed_backend == "ollama":
                raise
            embed_backend = "local"
    if embed_backend == "local":
        local_embedder = LocalEmbedder(LOCAL_EMBED_MODEL)
        v = local_embedder.encode("预热")
        print(f"embed backend: local ({LOCAL_EMBED_MODEL}) dim={len(v)}", flush=True)

    reranker = None
    if not args.no_rerank:
        reranker = LocalReranker(args.rerank_model)

    t0 = time.time()
    rows = evaluate(docs, mat, bm25, GOLD, k=5, reranker=reranker,
                    rerank_candidates=args.rerank_candidates,
                    local_embedder=local_embedder)
    elapsed = time.time() - t0

    summ = summarize(rows)
    rep = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "docs": len(docs),
        "queries": len(rows),
        "embed_backend": embed_backend,
        "rerank_model": args.rerank_model if reranker else None,
        "rerank_candidates": args.rerank_candidates,
        "rerank_threshold": RERANK_THRESHOLD,
        "elapsed_sec": round(elapsed, 1),
        **summ,
        "rows": rows,
    }
    outp = Path(args.out)
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")

    print(json.dumps({k: v for k, v in rep.items() if k != "rows"},
                     ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
