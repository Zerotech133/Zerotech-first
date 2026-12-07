# -*- coding: utf-8 -*-
"""诊断：为什么 rerank 在 lite 线上语料上反而掉点（2026-12-07）。

已观测事实：
    full 索引（62,401 研报，英文为主）：hybrid 0.832 → rerank 0.912（+0.080）
    lite 索引（4,926 YouTube chunk，多语言）：hybrid 0.648 → rerank 0.536（-0.112）
本脚本验证三个候选根因，不靠猜：
    H1 语言：bge-reranker-base 是英文为主的交叉编码器，多语言语料上判别力下降
    H2 语料形态：lite 是视频口语转录 chunk，标题缺失、文本噪声大
    H3 语料覆盖：这些 Golden 查询的主题在 lite 语料里本来就没覆盖，
       rerank 把「同样不相关」的文档排前面，放大了噪声

用法：
    python tools/kb_corpus/kb_rerank_diag.py
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kb_rerank_service import RerankService, _safe_build  # noqa: E402

CJK = re.compile(r"[一-鿿]")
JP = re.compile(r"[぀-ヿ]")
LATIN = re.compile(r"[A-Za-z]")


def lang_guess(text: str) -> str:
    """粗分语种：看前 300 字符里哪类字符占比高。"""
    s = (text or "")[:300]
    if not s:
        return "empty"
    c = len(CJK.findall(s))
    j = len(JP.findall(s))
    l = len(LATIN.findall(s))
    if j > c and j > l:
        return "ja"
    if c > l:
        return "zh"
    if l > 0:
        return "latin"
    return "other"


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
    docs = retr._docs

    # ── H1：语料语言分布 ────────────────────────────────────────────
    langs = {}
    for d in docs:
        lg = lang_guess(d.get("text") or "")
        langs[lg] = langs.get(lg, 0) + 1
    print("=== H1 lite 语料语言分布 ===", flush=True)
    for k, v in sorted(langs.items(), key=lambda x: -x[1]):
        print("  %-6s %5d (%.1f%%)" % (k, v, v * 100.0 / len(docs)), flush=True)

    # 对照：full 索引
    full_path = Path(r"C:\项目\知识库\50_RAG\packed_full\docs.json")
    if full_path.exists():
        fdocs = json.loads(full_path.read_text(encoding="utf-8"))
        flangs = {}
        for d in fdocs:
            lg = lang_guess(d.get("text") or "")
            flangs[lg] = flangs.get(lg, 0) + 1
        print("=== H1 对照：full 语料语言分布（n=%d）===" % len(fdocs), flush=True)
        for k, v in sorted(flangs.items(), key=lambda x: -x[1]):
            print("  %-6s %6d (%.1f%%)" % (k, v, v * 100.0 / len(fdocs)), flush=True)

    # ── H2：标题缺失率 + 文本形态 ───────────────────────────────────
    print("=== H2 标题字段缺失率 ===", flush=True)
    have_title = sum(1 for d in docs if d.get("title"))
    print("  lite 有独立 title 字段: %d/%d" % (have_title, len(docs)), flush=True)
    if full_path.exists():
        fh = sum(1 for d in fdocs if d.get("title"))
        print("  full 有独立 title 字段: %d/%d" % (fh, len(fdocs)), flush=True)
    avg_len = sum(len(d.get("text") or "") for d in docs) / max(1, len(docs))
    print("  lite 平均正文长度: %.0f 字符" % avg_len, flush=True)
    if full_path.exists():
        fl = sum(len(d.get("text") or "") for d in fdocs) / max(1, len(fdocs))
        print("  full 平均正文长度: %.0f 字符" % fl, flush=True)

    # ── H3：主题覆盖度 —— 这些 Golden 主题在 lite 语料里到底有没有 ──
    print("=== H3 Golden 主题在 lite 语料中的覆盖率 ===", flush=True)
    from kb_rerank_lite_eval import GOLD

    cov = []
    for q, keys in GOLD:
        n = 0
        for d in docs:
            low = ((d.get("title") or "") + " " + (d.get("text") or "")).lower()
            if any(k.lower() in low for k in keys):
                n += 1
        cov.append((q, n))
    with_cov = sum(1 for _, n in cov if n > 0)
    print("  有覆盖的查询: %d/%d" % (with_cov, len(cov)), flush=True)
    zero = [q for q, n in cov if n == 0]
    print("  零覆盖查询: %s" % ("; ".join(zero) if zero else "（无）"), flush=True)
    low_cov = [(q, n) for q, n in cov if 0 < n < 5]
    print("  覆盖 <5 篇的查询: %s" % ("; ".join("%s(%d)" % x for x in low_cov)
                                     if low_cov else "（无）"), flush=True)

    # ── 判别力测试：分数与关键词命中的相关性 ─────────────────────────
    print("=== 判别力：rerank 分数高的文档是否更相关 ===", flush=True)
    import numpy as np

    corr_hit, corr_miss = [], []
    for q, keys in GOLD:
        res = retr.search(q + " " + " ".join(keys), top_k=5, candidates=20)
        out = svc.rerank_hits(q + " " + " ".join(keys), res["candidate_hits"])
        ranked = out["hits"]
        scores = out["rerank_scores"]
        for h, s in zip(ranked, scores):
            low = ((h.get("title") or "") + " " + (h.get("text") or "")).lower()
            if any(k.lower() in low for k in keys):
                corr_hit.append(s)
            else:
                corr_miss.append(s)
    if corr_hit and corr_miss:
        print("  命中文档 rerank 分: mean=%.4f median=%.4f n=%d"
              % (np.mean(corr_hit), np.median(corr_hit), len(corr_hit)), flush=True)
        print("  未命中文档 rerank 分: mean=%.4f median=%.4f n=%d"
              % (np.mean(corr_miss), np.median(corr_miss), len(corr_miss)), flush=True)
        # 判别力 AUC（Mann-Whitney）
        wins = sum((1.0 if h > m else 0.5 if h == m else 0.0)
                   for h in corr_hit for m in corr_miss)
        auc = wins / (len(corr_hit) * len(corr_miss))
        print("  判别力 AUC = %.4f（0.5=无判别力，>0.6 才有实用价值）" % auc, flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
