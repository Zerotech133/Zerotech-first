# -*- coding: utf-8 -*-
"""线上检索的 rerank 灰度服务（Phase 6）。

★ 提交归属勘误（2026-12-07）：
  本文件的实际提交落在 dd8c97d9d（"prompt_versions.json 重生成…"）——
  那是并行会话的提交信息，与本文件无关。成因：git add 与 git commit 之间
  插入了别的进程，把暂存内容连同它自己的 message 一起提交走
  （文件内容完整未丢，只是提交信息语义被覆盖）。
  按惯例不改写他人提交，勘误写在此 docstring 里，
  `git show dd8c97d9d -- tools/kb_corpus/kb_rerank_service.py` 可读到。
  配套报告：osint_pipeline/osint_opt/灰度与埋点接入_实测报告_20261207.md

为什么需要这个模块（2026-12-07 实测驱动）：
  - 离线全量评测（tools/kb_corpus/rag_eval_rerank.py）已证明：
      纯向量 Recall@5 = 0.800 → 混合检索 0.832 → 混合+rerank(候选20) = 0.912
    MRR 0.973；候选放到 50 反而掉到 0.880 且慢 75%。
  - 但线上检索入口（portal/api_kb_corpus.py）目前只有「向量 top5 → LLM 生成」，
    排序错等于白召回 —— 而排序质量此前从未在线上验证过。

灰度三档（环境变量 KB_RERANK_MODE 控制）：
    off     不启用（默认；保持现有行为，零风险）
    shadow  计算 rerank 但**不改变**返回顺序；同时把「原排序 vs rerank 排序」
            的对照样本写入本地 JSONL，供线上真实 query 上验证 Recall@5 是否
            复现离线的 0.912（离线结论不能直接当线上结论）
    on      用 rerank 后的顺序返回（灰度放量阶段）

★ 关键工程约束（都是 2026-12-07 本机实测值，不是估算）：
    - CrossEncoder 冷加载 36.3s、首次推理 25.3s、热推理 2.1~2.9s（候选20）
      ⇒ 绝不能同步冷启：模块用「后台预热线程 + 未就绪则跳过」，
        未就绪时请求走原排序，绝不阻塞用户请求。
    - 全量 62,401 文档 BM25 建索引 279s / 397MB；lite 4,926 文档 11.8s / 24MB
      ⇒ 线上默认用 lite 索引做混合召回（startup 成本可接受），
        全量索引的 BM25 索引**不在线上构建**（内存与启动时间都不可接受）。
    - rerank 输入文本 = title + text[:500]，与评测口径一致
      （bge-reranker-base 512 token 上限）。

失败降级原则：rerank 任何异常（模型缺失、推理超时、维度不符）都**不阻断**，
直接回退到原排序，并在返回体里标 rerank_error，绝不静默假装成功。

用法：
    from kb_rerank_service import get_service
    svc = get_service()
    hits = svc.rerank_hits(question, hits, docs_lookup=None)

CLI（自检 / 影子采样）：
    python tools/kb_corpus/kb_rerank_service.py --selftest
    python tools/kb_corpus/kb_rerank_service.py --shadow "如何避免回测过拟合"
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

# lite 索引：4,926 文档 / 20MB emb.f32 —— 线上启动成本可接受
PACKED_LITE = Path(r"C:\项目\知识库\50_RAG\packed")
PACKED_FULL = Path(r"C:\项目\知识库\50_RAG\packed_full")

# 灰度日志（影子模式对照样本）
SHADOW_LOG = Path(r"C:\项目\老田的AI助手\tools\kb_corpus\_rerank_shadow.jsonl")

# ★ 进程启动即设离线开关（2026-12-07 实测）：
#   transformers 在 import 期读取 HF_HUB_OFFLINE，运行期再设已经太晚。
#   本机 huggingface.co 走系统代理返回 502，会让「本机已有缓存」也加载失败。
#   设为 0 可关闭（需要联网拉新模型时用）。
if os.environ.get("KB_RERANK_FORCE_OFFLINE", "1") != "0":
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

# 复用评测模块的检索组件，避免两套 BM25/RRF 口径漂移
_KB_DIR = str(Path(__file__).resolve().parent)
if _KB_DIR not in os.sys.path:
    os.sys.path.insert(0, _KB_DIR)

RERANK_CANDIDATES = 20      # 候选上限（实测 50 无增益且慢 75%）
RERANK_THRESHOLD = 0.35     # 相关性阈值：低于此分视为无相关答案
RERANK_MODEL = "BAAI/bge-reranker-base"
RERANK_TEXT_CHARS = 500     # 精排输入文本长度（与评测口径一致）

MODE_OFF = "off"
MODE_SHADOW = "shadow"
MODE_ON = "on"
VALID_MODES = (MODE_OFF, MODE_SHADOW, MODE_ON)


def _env_mode() -> str:
    """读灰度档位；非法值一律当 off（fail-safe）。"""
    m = (os.environ.get("KB_RERANK_MODE") or MODE_OFF).strip().lower()
    return m if m in VALID_MODES else MODE_OFF


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(os.environ.get(name) or default)
    except (TypeError, ValueError):
        return default
    return max(lo, min(v, hi))


def _title_from_text(text: str) -> str:
    """从正文提取一个可读标题。

    ★ lite 索引（packed）没有独立 title 字段（实测 0/4926 有），
      标题藏在正文里，但首行**不一定是标题** —— 实测首行常是
      URL / 频道名 / 片段句（如 "www.instagram.com/rene_bmtrading/"）。
      所以这里按「可用性」排序取候选：
        1) Markdown 一级/二级标题（# / ##）
        2) 前 3 行里像标题的短行（≤120 字符、不以 URL 开头、不以标点结尾）
        3) 退回首行
      目的：让精排输入与影子样本的标题字段有实际信息，
      而不是拿 URL 片段当标题（第一版就是这样，影子样本无法核对）。
    """
    if not text:
        return ""
    lines = text.split("\n", 6)

    # 1) Markdown 标题
    for line in lines:
        s = line.strip()
        if s.startswith("## "):
            return s[3:].strip()[:120]
        if s.startswith("# "):
            return s[2:].strip()[:120]

    # 2) 像标题的短行
    for line in lines[:3]:
        s = line.strip()
        if not s or len(s) > 120:
            continue
        low = s.lower()
        if low.startswith(("http://", "https://", "www.")):
            continue
        if s.endswith(("。", ".", ",", "，", "、", "|", "…")):
            continue
        if s.count(" ") > 20:          # 整句不像标题
            continue
        return s[:120]

    # 3) 退回首行
    first = (lines[0] or "").strip()
    return first[:120]

class HybridRetriever:
    """混合召回检索器（向量 + BM25 RRF），带进程内缓存。

    ★ 为什么必须有缓存（2026-12-07 实测）：
      每次请求重建 BM25 索引要 11.8s（lite 4,926 文档）/ 279s（全量 62,401），
      直接放进 HTTP 请求路径会让接口彻底不可用。索引构建一次、常驻复用。
      实测索引体积：lite 24MB / 全量 397MB —— 所以线上默认 lite。

    线程安全：portal 是多线程服务，构建期加锁，构建完只读。
    """

    def __init__(self, packed: Path = PACKED_LITE):
        self.packed = Path(packed)
        self._lock = threading.Lock()
        self._ready = False
        self._docs: List[Dict[str, Any]] = []
        self._emb = None
        self._bm25 = None
        self._build_seconds = 0.0

    @property
    def ready(self) -> bool:
        return self._ready

    def ensure_built(self) -> None:
        """构建索引（幂等）。失败抛异常由调用方降级。"""
        if self._ready:
            return
        with self._lock:
            if self._ready:
                return
            t0 = time.time()
            import numpy as np  # noqa: PLC0415

            from rag_eval_rerank import BM25  # noqa: PLC0415

            self._docs = json.loads((self.packed / "docs.json").read_text(encoding="utf-8"))
            meta = json.loads((self.packed / "meta.json").read_text(encoding="utf-8"))
            rows = len(self._docs)
            dim = int(meta.get("dim") or 1024)
            emb = np.fromfile(str(self.packed / "emb.f32"), dtype="<f4").reshape(rows, dim)
            self._emb = emb / (np.linalg.norm(emb, axis=1, keepdims=True) + 1e-9)
            self._bm25 = BM25([(d.get("title") or "") + " " + (d.get("text") or "")
                               for d in self._docs])
            self._build_seconds = time.time() - t0
            self._ready = True

    def search(self, question: str, top_k: int = 5,
               candidates: int = RERANK_CANDIDATES) -> Dict[str, Any]:
        """返回 {'hits': top_k, 'candidate_hits': candidates, ...}。"""
        import numpy as np  # noqa: PLC0415

        from rag_eval_rerank import embed, rrf_fuse  # noqa: PLC0415

        self.ensure_built()
        q = embed(question)
        q = q / (np.linalg.norm(q) + 1e-9)
        vs = self._emb @ q
        bs = self._bm25.score(question)
        fused = rrf_fuse(vs, bs)

        cand_idx = np.argsort(fused)[:candidates]
        top_idx = cand_idx[:top_k]

        def _mk(i, score: float) -> Dict[str, Any]:
            d = self._docs[int(i)]
            text = (d.get("text") or "")
            return {
                "id": d.get("id"),
                "source": d.get("source"),
                "title": d.get("title") or _title_from_text(text),
                "text": text[:1500],
                "score": round(float(score), 4),
            }

        return {
            "hits": [_mk(i, float(fused[i])) for i in top_idx],
            "candidate_hits": [_mk(i, float(fused[i])) for i in cand_idx],
            "n_docs": len(self._docs),
            "index": str(self.packed),
            "build_seconds": round(self._build_seconds, 2),
        }


# ── 混合召回候选池（向量 + BM25 RRF） ─────────────────────────────


class RerankService:
    """线上 rerank 灰度服务。

    线程安全：portal 是多线程 HTTP 服务，模型加载与调用都加锁保护。
    """

    def __init__(
        self,
        mode: str = MODE_OFF,
        candidates: int = RERANK_CANDIDATES,
        threshold: float = RERANK_THRESHOLD,
        model_name: str = RERANK_MODEL,
        packed: Path = PACKED_LITE,
    ):
        self.mode = mode if mode in VALID_MODES else MODE_OFF
        self.candidates = max(1, min(int(candidates), 50))
        self.threshold = float(threshold)
        self.model_name = model_name
        self.packed = Path(packed)

        self._lock = threading.Lock()
        self._model = None
        self._warm_state = "cold"          # cold / warming / ready / failed
        self._warm_error = ""
        self._warm_started_at = 0.0
        self._offline_fallback = False     # 是否走了离线缓存兜底

        self.stats = {
            "calls": 0,
            "reranked": 0,
            "skipped_not_ready": 0,
            "skipped_disabled": 0,
            "errors": 0,
            "total_latency_ms": 0,
        }
        self._shadow_lock = threading.Lock()
        # 混合召回检索器（带缓存；首次建索引 11.8s，之后常驻复用）
        self._retriever = HybridRetriever(self.packed)

    @property
    def retriever(self) -> HybridRetriever:
        return self._retriever

    # ── 模型生命周期 ────────────────────────────────────────────────

    def _load_model(self):
        """懒加载 CrossEncoder；失败抛明确异常由调用方降级。

        ★ 必须强制离线（2026-12-07 实测）：
          本机 huggingface.co 走系统代理返回 502 Bad Gateway，
          导致「模型明明在本机缓存里」却加载失败（实测 ProxyError）。
          关键点：HF_HUB_OFFLINE 必须在 **sentence_transformers 导入之前**
          设进 os.environ 才生效（transformers 在 import 期读取它）；
          运行期再设已经太晚 —— 这就是「在线失败→离线重试」仍报 ProxyError
          的原因。正确做法：进程启动即设，或在 import 之前设。
        """
        if self._model is not None:
            return self._model

        # 必须在 import sentence_transformers 之前设好离线开关
        if os.environ.get("KB_RERANK_FORCE_OFFLINE", "1") != "0":
            os.environ["HF_HUB_OFFLINE"] = "1"
            os.environ["TRANSFORMERS_OFFLINE"] = "1"

        from sentence_transformers import CrossEncoder  # noqa: PLC0415

        try:
            self._model = CrossEncoder(self.model_name)
        except Exception as exc:  # noqa: BLE001 — 缓存缺失时给出明确口径
            raise RuntimeError(
                "rerank 模型加载失败（%s: %s）；本机缓存路径: %s"
                % (type(exc).__name__, str(exc)[:120],
                   os.environ.get("HF_HUB_CACHE") or "(默认)")
            ) from exc
        return self._model

    def warmup_async(self) -> None:
        """后台预热线程：加载模型 + 跑一次空推理。

        绝不阻塞请求线程（实测冷加载 36s + 首次推理 25s）。
        """
        with self._lock:
            if self._warm_state in ("warming", "ready"):
                return
            self._warm_state = "warming"
            self._warm_started_at = time.time()

        def _worker():
            try:
                m = self._load_model()
                m.predict([("预热", "预热文本")])   # 触发首次推理的懒编译
                with self._lock:
                    self._warm_state = "ready"
                    self._warm_error = ""
            except Exception as exc:  # noqa: BLE001 — 预热失败不抛到主流程
                with self._lock:
                    self._warm_state = "failed"
                    self._warm_error = "%s: %s" % (type(exc).__name__, str(exc)[:160])

        threading.Thread(target=_worker, name="kb-rerank-warmup", daemon=True).start()

    @property
    def ready(self) -> bool:
        with self._lock:
            return self._warm_state == "ready"

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "mode": self.mode,
                "warm_state": self._warm_state,
                "warm_error": self._warm_error,
                "warm_uptime_s": round(time.time() - self._warm_started_at, 1)
                if self._warm_started_at else 0.0,
                "model": self.model_name,
                "candidates": self.candidates,
                "threshold": self.threshold,
                "index": str(self.packed),
                "offline_fallback": self._offline_fallback,
                "retriever_ready": self._retriever.ready,
                "stats": dict(self.stats),
            }

    # ── 核心：rerank 一组 hits ─────────────────────────────────────

    def rerank_hits(
        self,
        question: str,
        hits: Sequence[Dict[str, Any]],
        texts: Optional[Sequence[str]] = None,
        trace_id: str = "",
    ) -> Dict[str, Any]:
        """对召回结果做精排。

        返回 {'hits': [...], 'rerank_applied': bool, 'rerank_error': str,
              'rerank_scores': [...], 'shadow_sample': {...}}

        ★ 契约：无论发生什么，hits 一定被返回（绝不抛异常、绝不返回空），
          调用方不需要 try/except 就能安全使用。
        """
        self.stats["calls"] += 1

        def _noop(reason: str, error: str = "") -> Dict[str, Any]:
            if reason == "disabled":
                self.stats["skipped_disabled"] += 1
            elif reason == "not_ready":
                self.stats["skipped_not_ready"] += 1
            return {
                "hits": list(hits),
                "rerank_applied": False,
                "rerank_error": error,
                "rerank_skip_reason": reason,
                "rerank_scores": [],
                "shadow_sample": None,
            }

        if self.mode == MODE_OFF:
            return _noop("disabled")
        if not hits:
            return _noop("empty_hits")
        if len(hits) < 2:
            return _noop("too_few_hits")
        if not self.ready:
            # 关键：模型未就绪时**不**同步加载（会阻塞 36s+），
            # 而是跳过本次精排 + 触发后台预热 + 保持原顺序。
            self.warmup_async()
            return _noop("not_ready")

        t0 = time.time()
        try:
            cands = list(hits)[: self.candidates]
            cand_texts = []
            for i, h in enumerate(cands):
                if texts is not None and i < len(texts):
                    cand_texts.append(str(texts[i]))
                else:
                    cand_texts.append(
                        "%s %s" % (h.get("title") or "", (h.get("text") or "")[:RERANK_TEXT_CHARS])
                    )
            model = self._load_model()
            scores = model.predict([(question, t) for t in cand_texts])
            scores = [float(s) for s in scores]

            # 按精排分降序；分数相同保持原顺序（稳定排序，避免无谓抖动）
            order = sorted(range(len(cands)), key=lambda i: (-scores[i], i))
            reranked = [cands[i] for i in order]
            reranked_scores = [scores[i] for i in order]
            # 把精排分写回 hit，便于前端展示与线下核验
            for pos, h in enumerate(reranked):
                try:
                    h["rerank_score"] = round(reranked_scores[pos], 4)
                    h["rerank_pos"] = pos + 1
                except (TypeError, AttributeError):
                    pass

            latency_ms = int((time.time() - t0) * 1000)
            self.stats["reranked"] += 1
            self.stats["total_latency_ms"] += latency_ms

            above = sum(1 for s in reranked_scores if s >= self.threshold)

            if self.mode == MODE_SHADOW:
                sample = {
                    "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "trace_id": trace_id,
                    "question": question[:200],
                    "n_hits": len(hits),
                    "n_candidates": len(cands),
                    "latency_ms": latency_ms,
                    "threshold": self.threshold,
                    "above_threshold": above,
                    "base_order": [
                        {"id": h.get("id"), "title": (h.get("title") or "")[:80],
                         "source": Path(h.get("source") or "").name[:60],
                         "score": h.get("score")}
                        for h in list(hits)[: self.candidates]
                    ],
                    "rerank_order": [
                        {"id": h.get("id"), "title": (h.get("title") or "")[:80],
                         "source": Path(h.get("source") or "").name[:60],
                         "rerank_score": round(s, 4)}
                        for h, s in zip(reranked, reranked_scores)
                    ],
                    "base_top1": (list(hits)[0].get("title") or "")[:80] if hits else "",
                    "rerank_top1": (reranked[0].get("title") or "")[:80] if reranked else "",
                    "changed": [
                        (list(hits)[i].get("id"), h.get("id"))
                        for i, h in enumerate(reranked)
                        if i < len(list(hits)) and list(hits)[i].get("id") != h.get("id")
                    ][:10],
                }
                self._write_shadow(sample)
                # shadow 模式：**不改顺序**，只产出对照样本
                out = list(hits)
                return {
                    "hits": out,
                    "rerank_applied": False,
                    "rerank_error": "",
                    "rerank_skip_reason": "",
                    "rerank_scores": reranked_scores,
                    "shadow_sample": sample,
                }

            # MODE_ON：用 rerank 顺序
            return {
                "hits": reranked,
                "rerank_applied": True,
                "rerank_error": "",
                "rerank_skip_reason": "",
                "rerank_scores": reranked_scores,
                "shadow_sample": None,
            }
        except Exception as exc:  # noqa: BLE001 — 精排失败必须降级不阻断
            self.stats["errors"] += 1
            return _noop("error", "%s: %s" % (type(exc).__name__, str(exc)[:160]))

    def _write_shadow(self, sample: Dict[str, Any]) -> None:
        """影子对照样本落盘（追加 JSONL）。写失败不抛。"""
        try:
            SHADOW_LOG.parent.mkdir(parents=True, exist_ok=True)
            with self._shadow_lock:
                with SHADOW_LOG.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(sample, ensure_ascii=False) + "\n")
        except OSError:
            pass


_SERVICE: Optional[RerankService] = None
_SERVICE_LOCK = threading.Lock()


def get_service() -> RerankService:
    """进程级单例。"""
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None:
            _SERVICE = RerankService(
                mode=_env_mode(),
                candidates=_env_int("KB_RERANK_CANDIDATES", RERANK_CANDIDATES, 1, 50),
                threshold=float(os.environ.get("KB_RERANK_THRESHOLD") or RERANK_THRESHOLD),
                packed=Path(os.environ.get("KB_RERANK_INDEX") or str(PACKED_LITE)),
            )
        return _SERVICE


def set_mode(mode: str) -> None:
    """运行时切换灰度档位（供 portal 管理接口/测试用）。"""
    svc = get_service()
    if mode in VALID_MODES:
        svc.mode = mode


def build_hybrid_candidates(
    question: str,
    top_k: int = 5,
    candidates: int = RERANK_CANDIDATES,
    packed: Path = PACKED_LITE,
) -> Dict[str, Any]:
    """一次性混合召回（无缓存版，仅供离线脚本与自检使用）。

    线上请用 HybridRetriever（有缓存），否则每次请求重建索引要 11.8s。
    """
    return HybridRetriever(packed).search(question, top_k=top_k, candidates=candidates)


def _safe_build(retriever) -> None:
    """后台构建混合召回索引；失败只记不抛。"""
    try:
        retriever.ensure_built()
    except Exception as exc:  # noqa: BLE001
        print("[kb_rerank_service] WARN 混合索引构建失败: %s: %s"
              % (type(exc).__name__, str(exc)[:120]), flush=True)


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="rerank 灰度服务自检")
    ap.add_argument("--selftest", action="store_true", help="跑降级/影子自检")
    ap.add_argument("--shadow", default="", help="对给定问题跑一次影子采样")
    ap.add_argument("--mode", default="", choices=VALID_MODES, help="本次运行档位")
    args = ap.parse_args(argv)

    if args.mode:
        os.environ["KB_RERANK_MODE"] = args.mode

    if args.shadow:
        svc = get_service()
        # 预热包含两段：混合索引构建 11.8s + 模型冷加载 36s + 首次推理 25s
        # ⇒ 窗口必须给到 150s，否则影子采样会误判为「预热失败」
        t0 = time.time()
        threading.Thread(target=_safe_build, args=(svc.retriever,),
                         name="kb-hybrid-build", daemon=True).start()
        svc.warmup_async()
        while time.time() - t0 < 150 and not (svc.ready and svc.retriever.ready):
            time.sleep(1.0)
        if not (svc.ready and svc.retriever.ready):
            print(json.dumps({"ok": False, "status": svc.status()},
                             ensure_ascii=False, indent=1))
            return 1
        res = svc.retriever.search(args.shadow, top_k=5, candidates=svc.candidates)
        out = svc.rerank_hits(args.shadow, res["candidate_hits"])
        print(json.dumps({
            "ok": True,
            "status": svc.status(),
            "base_top5": [h.get("title", "")[:60] for h in res["hits"]],
            "rerank_applied": out["rerank_applied"],
            "rerank_top5": [h.get("title", "")[:60] for h in out["hits"]],
            "rerank_scores": [round(s, 4) for s in out["rerank_scores"][:5]],
            "shadow_sample": out.get("shadow_sample"),
        }, ensure_ascii=False, indent=1))
        return 0

    if args.selftest:
        svc = get_service()
        svc.mode = MODE_ON
        # 1) 模型未就绪时必须降级而不是抛异常
        svc._warm_state = "cold"
        r1 = svc.rerank_hits("测试", [{"id": 1, "title": "a", "text": "x"},
                                      {"id": 2, "title": "b", "text": "y"}])
        print("not_ready 降级:", r1["rerank_applied"], r1["rerank_skip_reason"])
        # 2) 候选上限必须被夹住
        svc2 = RerankService(mode=MODE_ON, candidates=999)
        print("candidates 夹紧:", svc2.candidates)
        # 3) 非法 mode 必须 fail-safe
        print("非法 mode 归零:", RerankService(mode="bogus").mode)
        # 4) 空 hits
        r2 = svc.rerank_hits("测试", [])
        print("空 hits:", r2["rerank_skip_reason"], len(r2["hits"]))
        print("status:", json.dumps(svc.status(), ensure_ascii=False))
        return 0

    print(json.dumps(get_service().status(), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
