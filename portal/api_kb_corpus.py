# -*- coding: utf-8 -*-
"""语料知识库只读接口（YouTube 量化语料，portal 独立 handler 文件）。

GET /api/kb_corpus/stats        → 索引规模/更新时间
GET /api/kb_corpus/ask?q=...    → 检索 top5 + 本地 qwen3.5 生成答案（带 [S#] 引用）

数据：C:\\项目\\知识库\\50_RAG\\packed\\{docs.json, emb.f32, meta.json}
模型：Ollama bge-m3（embedding）+ qwen3.5:9b（生成，think=false）
只读：不写任何业务数据；无外部网络。

★ 2026-12-07 接入两项（默认都不改变现有行为）：
  ① rerank 灰度（tools/kb_corpus/kb_rerank_service.py）
     由环境变量 KB_RERANK_MODE 控制：off（默认）/ shadow / on。
     - shadow：算 rerank 但不改返回顺序，产出「原排序 vs rerank 排序」对照样本
     - on：用 rerank 后的顺序返回
     候选池口径与离线评测一致（向量+BM25 RRF 混合召回，取 20 候选）。
  ② LLM 调用台账埋点（tools/llm_telemetry.py）
     生成调用进 PG 表 v2_llm_call_ledger；埋点失败绝不阻断问答。
"""
from __future__ import annotations

import json
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

try:  # 与 portal 其他模块一致的导入兜底（包内/脚本两种入口）
    from safe_urlopen import safe_urlopen
except ImportError:  # pragma: no cover
    from portal.safe_urlopen import safe_urlopen

PACKED = Path(r"C:\项目\知识库\50_RAG\packed")
OLLAMA = "http://127.0.0.1:11434"
EMBED_MODEL = "bge-m3:latest"
CHAT_MODEL = "qwen3.5:9b"
TOP_K = 5
_LOCK = threading.RLock()
_CACHE: dict = {}

# 灰度模块与埋点模块的绝对路径（portal/ 与 tools/ 同级）
_ROOT = Path(__file__).resolve().parent.parent
_RERANK_MOD = _ROOT / "tools" / "kb_corpus" / "kb_rerank_service.py"
_TELEMETRY_MOD = _ROOT / "tools" / "llm_telemetry.py"


def _load_mod(name: str, path: Path):
    """按绝对路径加载 tools/ 下的模块（不依赖 sys.path 与工作目录）。

    ★ 必须先注册进 sys.modules 再 exec：llm_telemetry / llm_ledger 里
      的 @dataclass 会反查 sys.modules[cls.__module__].__dict__，
      未注册时抛 AttributeError: 'NoneType' object has no attribute '__dict__'。
    """
    if not path.exists():
        return None
    if name in sys.modules:
        return sys.modules[name]
    import importlib.util

    try:
        spec = importlib.util.spec_from_file_location(name, str(path))
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod
    except Exception:  # noqa: BLE001 — 灰度/埋点模块不可用时降级，不影响接口
        return None


def _rerank_service():
    """取 rerank 灰度服务单例；不可用返回 None（走原检索路径）。

    ★ 返回的是**服务实例**（RerankService），不是模块本身 ——
      灰度档位/统计/候选池都挂在实例上。
    """
    mod = _load_mod("kb_rerank_service_portal", _RERANK_MOD)
    if mod is None:
        return None
    try:
        return mod.get_service()
    except Exception:  # noqa: BLE001 — 取服务失败降级到原路径
        return None


def _record_call(model: str, endpoint: str, prompt_tokens: int, response_tokens: int,
                 latency_ms: int, status: str, error_type: str = "") -> None:
    """写 LLM 调用台账；失败不阻断。"""
    tel = _load_mod("llm_telemetry_portal", _TELEMETRY_MOD)
    if tel is None:
        return
    try:
        tel.record_llm_call(
            model=model, endpoint=endpoint,
            prompt_tokens=prompt_tokens, response_tokens=response_tokens,
            latency_ms=latency_ms, status=status, caller="portal.kb_corpus",
            error_type=error_type,
        )
    except Exception:  # noqa: BLE001 — 埋点异常绝不外泄
        pass



def _load() -> dict:
    with _LOCK:
        if _CACHE.get("docs"):
            return _CACHE
        docs = json.loads((PACKED / "docs.json").read_text(encoding="utf-8"))
        meta = json.loads((PACKED / "meta.json").read_text(encoding="utf-8"))
        dim = int(meta["dim"])
        rows = len(docs)
        emb = np.fromfile(str(PACKED / "emb.f32"), dtype="<f4").reshape(rows, dim)
        emb = emb / (np.linalg.norm(emb, axis=1, keepdims=True) + 1e-9)
        _CACHE.update({"docs": docs, "emb": emb, "meta": meta})
        return _CACHE


def _post(path: str, payload: dict, timeout: int = 180) -> dict:
    req = urllib.request.Request(OLLAMA + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with safe_urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _embed(text: str) -> np.ndarray:
    r = _post("/api/embed", {"model": EMBED_MODEL, "input": text}, timeout=120)
    return np.array(r["embeddings"][0], dtype=np.float32)


def _retrieve(question: str, k: int = TOP_K) -> list[dict]:
    """召回。默认纯向量 top-k；rerank 灰度开启时改走混合候选池。

    ★ 灰度路径必须用**混合**候选池（向量+BM25 RRF）：
      离线实测的 0.832 基线来自混合检索、0.912 来自混合+rerank；
      若线上候选池只有纯向量，增益无法归因到 rerank。
      BM25 索引在 lite 语料（4,926 文档）上构建 11.8s / 24MB，可接受；
      全量 62,401 文档需 279s / 397MB，不在线上构建。
    """
    svc = _rerank_service()
    if svc is None or svc.mode == "off":
        return _retrieve_vector(question, k)

    try:
        retriever = svc.retriever
        # 索引未就绪时**不**同步构建（要 11.8s，会把接口拖死）——
        # 触发后台构建并本次回退到原路径，用户无感。
        if not retriever.ready:
            threading.Thread(target=_safe_build, args=(retriever,),
                             name="kb-hybrid-build", daemon=True).start()
            return _retrieve_vector(question, k)
        res = retriever.search(question, top_k=k, candidates=svc.candidates)
        cand = res["candidate_hits"]
        out = svc.rerank_hits(question, cand)
        hits = out["hits"][:k]
        # 把灰度状态透出，便于线上观测（默认 off 时不产生任何变化）
        for h in hits:
            h["rerank_mode"] = svc.mode
            h["rerank_applied"] = bool(out["rerank_applied"])
            if out["rerank_error"]:
                h["rerank_error"] = out["rerank_error"]
        return hits
    except Exception as exc:  # noqa: BLE001 — 灰度链路异常必须降级到原路径
        svc.stats["errors"] += 1
        return _retrieve_vector(question, k)


def _safe_build(retriever) -> None:
    """后台构建混合召回索引；失败只记不抛（用户侧走回退路径）。"""
    try:
        retriever.ensure_built()
    except Exception as exc:  # noqa: BLE001
        print("[api_kb_corpus] WARN 混合索引构建失败: %s: %s"
              % (type(exc).__name__, str(exc)[:120]), flush=True)


def _retrieve_vector(question: str, k: int = TOP_K) -> list[dict]:
    """原有纯向量召回（灰度关闭 / 灰度链路异常时的回退路径）。"""
    idx = _load()
    q = _embed(question)
    q = q / (np.linalg.norm(q) + 1e-9)
    scores = idx["emb"] @ q
    order = np.argsort(-scores)[:k]
    out = []
    for i in order:
        d = idx["docs"][int(i)]
        out.append({"doc_id": d["id"], "source": d["source"], "text": d["text"][:800],
                    "score": round(float(scores[int(i)]), 4)})
    return out


def _answer(question: str) -> dict:
    hits = _retrieve(question)
    ctx = []
    for n, h in enumerate(hits, 1):
        ctx.append("[S%d] source=%s\n%s" % (n, h["source"], h["text"][:600]))
    prompt = ("你是量化研究助理。仅根据下面资料回答；资料不足时明确说“资料未覆盖”。"
              "用中文，300 字内；关键结论后标注 [S1]/[S2] 来源。\n\n资料：\n"
              + "\n\n".join(ctx) + "\n\n问题：" + question + "\n回答：")
    t0 = time.time()
    try:
        r = _post("/api/chat", {"model": CHAT_MODEL, "stream": False, "think": False,
                                "messages": [{"role": "user", "content": prompt}],
                                "options": {"temperature": 0.2, "num_predict": 500}},
                   timeout=300)
    except Exception as exc:  # noqa: BLE001 — 生成失败也要落账（失败率是可观测指标）
        _record_call(CHAT_MODEL, "/api/chat", 0, 0, int((time.time() - t0) * 1000),
                     "error", error_type=type(exc).__name__)
        raise
    answer = ((r.get("message") or {}).get("content") or "").strip()
    _record_call(
        CHAT_MODEL, "/api/chat",
        int(r.get("prompt_eval_count") or 0),
        int(r.get("eval_count") or 0),
        int((time.time() - t0) * 1000),
        "ok" if answer else "error",
        error_type="" if answer else "empty_response",
    )
    return {"ok": True, "question": question, "answer": answer,
            "sources": [{"sid": "S%d" % (i + 1), "source": h["source"],
                         "score": h["score"], "text": h["text"][:300]} for i, h in enumerate(hits)]}


KB_ROOT = Path(r"C:\项目\知识库")
REPORT = KB_ROOT / "90_报告"
VAULT = Path(r"C:\项目\_vault\kb_corpus")


def _read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _governance() -> dict:
    """治理状态汇总（只读报告文件；失败字段置 None，不阻断问答）。"""
    p0 = _read_json(REPORT / "p0_verify_report.json") or {}
    p1 = _read_json(REPORT / "p1_export_report.json") or {}
    p2 = _read_json(REPORT / "p2_clean_report.json") or {}
    full = _read_json(KB_ROOT / "50_RAG" / "packed_full" / "meta.json") or {}
    backups = []
    try:
        backups = sorted([d for d in VAULT.iterdir() if d.is_dir()], key=lambda x: x.name)
    except Exception:  # noqa: BLE001
        backups = []
    latest = None
    if backups:
        rec = _read_json(backups[-1] / "receipt.json") or {}
        latest = {"stamp": backups[-1].name, "result": rec.get("result"),
                  "files": rec.get("total_files"), "bytes": rec.get("total_bytes")}
    catalog_registered = False
    try:
        cat = Path(r"C:\项目\老田的AI助手\agent_platform\catalogs\data_catalog.yaml").read_text(encoding="utf-8")
        catalog_registered = "youtube_quant_corpus" in cat
    except Exception:  # noqa: BLE001
        catalog_registered = False
    c = p0.get("counts") or {}
    return {
        "verify": {"zips": c.get("zips"), "hash_ok": c.get("hash_ok"), "hash_bad": c.get("hash_bad"),
                   "snapshots": c.get("snapshots")},
        "normalized": {"videos": p1.get("videos"), "comments": p1.get("comments"),
                       "channels": p1.get("channels")},
        "cleaned": {"kept": p2.get("kept"), "retention_pct": p2.get("retention_pct"),
                    "pii_masked": p2.get("pii")},
        "index_full": {"rows": full.get("rows"), "dim": full.get("dim")},
        "backup": latest,
        "catalog_registered": catalog_registered,
        "lineage_manifest": "agent_platform/catalogs/youtube_quant_corpus_lineage.yaml",
    }


def handle_get(handler, path: str, qs: str) -> None:
    try:
        if path == "/api/kb_corpus/stats":
            meta = _load()["meta"]
            handler._json({"ok": True, "rows": meta.get("rows"), "dim": meta.get("dim"),
                           "generated_at": meta.get("generated_at"),
                           "index": "youtube_quant_corpus/50_RAG",
                           "embed_model": EMBED_MODEL, "chat_model": CHAT_MODEL,
                           "governance": _governance()})
            return
        if path == "/api/kb_corpus/ask":
            q = (urllib.parse.parse_qs(qs or "").get("q") or [""])[0].strip()
            if not q:
                handler._json({"ok": False, "error": "q 必填"}, 400)
                return
            handler._json(_answer(q))
            return
        handler._json({"ok": False, "error": "not found"}, 404)
    except Exception as exc:  # noqa: BLE001 — fail-visible：错误回给请求方
        handler._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])}, 503)
