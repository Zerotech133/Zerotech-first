# -*- coding: utf-8 -*-
"""知识库检索 API（portal 挂载用）。

与 tools/kb_query.py 同源，但：
  - 常驻进程内的向量矩阵（不每次从磁盘读 255 MB）
  - 不调 LLM 生成（Web 端先只做检索；生成走单独按钮、单独超时）
  - 结构化返回，前端直接渲染

数据：C:\\项目\\知识库\\50_RAG\\packed_full
  62,401 条 × 1024 维 float32（已归一化）
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from pathlib import Path

BASE_FULL = Path(r"C:\项目\知识库\50_RAG\packed_full")
BASE_LITE = Path(r"C:\项目\知识库\50_RAG\packed")
OLLAMA = "http://127.0.0.1:11434"
EMBED_MODEL = "bge-m3"
CHAT_MODEL = "qwen3.5:9b"

_lock = threading.Lock()
_state = {"M": None, "docs": None, "meta": None, "base": None, "loaded_at": None}


def _load(base: Path):
    """加载向量矩阵（进程内缓存）。"""
    with _lock:
        if _state["M"] is not None and _state["base"] == base:
            return _state
        import numpy as np
        meta = json.loads((base / "meta.json").read_text(encoding="utf-8"))
        docs = json.loads((base / "docs.json").read_text(encoding="utf-8"))
        npy = base / "emb_norm.f32.npy"
        if npy.exists():
            M = np.load(str(npy))
        else:
            arr = np.fromfile(str(base / "emb.f32"), dtype=np.float32)
            dim = int(meta.get("dim") or 1024)
            M = arr.reshape(len(docs), dim)
        norms = np.linalg.norm(M, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        M = M / norms
        _state.update(M=M, docs=docs, meta=meta, base=base,
                      loaded_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        return _state


def _embed(text: str, timeout=60):
    import numpy as np
    body = json.dumps({"model": EMBED_MODEL, "prompt": text,
                       "keep_alive": -1}).encode("utf-8")
    req = urllib.request.Request(OLLAMA + "/api/embeddings", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.loads(r.read().decode("utf-8"))
    v = np.asarray(j["embedding"], dtype=np.float32)
    n = float(np.linalg.norm(v))
    return v / n if n else v


def search(query: str, top: int = 10, lite: bool = False,
           min_score: float = 0.0) -> dict:
    """检索。返回 {query, hits, timing, index}。"""
    if not query or not query.strip():
        return {"error": "query 为空"}
    top = max(1, min(int(top or 10), 50))

    t0 = time.time()
    try:
        st = _load(BASE_LITE if lite else BASE_FULL)
    except Exception as e:
        return {"error": "索引加载失败: %s" % str(e)[:120]}
    t_load = time.time() - t0

    t1 = time.time()
    try:
        qv = _embed(query)
    except Exception as e:
        return {"error": "嵌入失败: %s" % str(e)[:120]}
    t_embed = time.time() - t1

    import numpy as np
    t2 = time.time()
    M, docs = st["M"], st["docs"]
    scores = M @ qv
    k = min(top, len(scores))
    idx = np.argpartition(-scores, k - 1)[:k]
    idx = idx[np.argsort(-scores[idx])]
    t_search = time.time() - t2

    hits = []
    for i in idx:
        s = float(scores[int(i)])
        if s < min_score:
            continue
        d = docs[int(i)]
        hits.append({
            "score": round(s, 4),
            "id": d.get("id"),
            "source": d.get("source"),
            "kind": d.get("kind"),
            "title": d.get("title"),
            "text": (d.get("text") or "")[:1500],
        })

    return {
        "query": query,
        "hits": hits,
        "timing": {"load_s": round(t_load, 3), "embed_s": round(t_embed, 3),
                   "search_s": round(t_search, 4),
                   "total_s": round(time.time() - t0, 3)},
        "index": {"rows": len(docs), "dim": int(M.shape[1]),
                  "mode": "lite" if lite else "full",
                  "generated_at": (st["meta"] or {}).get("generated_at"),
                  "loaded_at": st["loaded_at"]},
    }


def ask(query: str, hits: list, model: str = CHAT_MODEL, timeout=150) -> dict:
    """基于命中片段生成回答。

    2026-11-24 三个必须的参数条件：
      ① think=false —— Qwen3 默认开 thinking，会先吐一大段 "Thinking Process:"
         再给答案，实测 122 秒且答案被截断；关掉后 1.4 秒正常返回。
         另：prompt 末尾加 `/no_think` 在 Ollama /api/generate 里无效。
      ② **绝对不要传 num_ctx** —— 本机环境 OLLAMA_CONTEXT_LENGTH=32768，
         传任何其它值（如 4096）都会触发模型重载，实测从 22 秒劣化到 180 秒+超时。
         要么不传（用环境默认），要么传 32768（与之一致）。
      ③ num_predict=400 —— 400 tokens 约 12 秒；原来 800 会拖到 280 秒。
    """
    if not hits:
        return {"error": "没有可用的资料片段"}
    ctx = "\n\n".join(
        "[%d] %s\n%s" % (i + 1, h.get("title") or h.get("source") or h.get("id"),
                         (h.get("text") or "")[:900])
        for i, h in enumerate(hits[:4]))
    prompt = (
        "你是量化交易知识助手。只根据下面这些资料片段回答，不要编造。\n"
        "如果资料里没有答案，直接说「资料里没有」。\n"
        "回答要具体，用 [编号] 标注引用来源。控制在 400 字内。\n\n"
        "=== 资料 ===\n%s\n\n"
        "=== 问题 ===\n%s\n" % (ctx, query))
    body = json.dumps({"model": model, "prompt": prompt, "stream": False,
                       "think": False, "keep_alive": "2h",
                       "options": {"temperature": 0.2,
                                   "num_predict": 400}}).encode("utf-8")
    req = urllib.request.Request(OLLAMA + "/api/generate", data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        return {"error": "生成失败: %s" % str(e)[:120]}
    return {"answer": j.get("response", ""), "model": model,
            "elapsed_s": round(time.time() - t0, 1)}


def stats() -> dict:
    """索引状态（不触发全量加载时只报文件信息）。"""
    out = {"full": {}, "lite": {}, "loaded": _state["M"] is not None}
    for tag, base in (("full", BASE_FULL), ("lite", BASE_LITE)):
        try:
            meta = json.loads((base / "meta.json").read_text(encoding="utf-8"))
            docs_p = base / "docs.json"
            out[tag] = {"path": str(base), "meta": meta,
                        "docs_bytes": docs_p.stat().st_size if docs_p.exists() else 0}
        except Exception as e:
            out[tag] = {"error": str(e)[:80]}
    if _state["M"] is not None:
        out["loaded_index"] = {"rows": len(_state["docs"]),
                               "dim": int(_state["M"].shape[1]),
                               "base": str(_state["base"]),
                               "loaded_at": _state["loaded_at"]}
    out["models"] = {"embed": EMBED_MODEL, "chat": CHAT_MODEL}
    return out

# ══════════════════════════════════════════════════════════════
# portal 挂载入口（照 api_catalog_data / api_data_governance 的模式）
# ══════════════════════════════════════════════════════════════
PAGE_PATH = Path(__file__).resolve().parent / "static" / "kb.html"


def handle_get(handler, path: str, qs: str) -> bool:
    """portal_api.do_GET 的分派入口。返回 True 表示已处理。"""
    from urllib.parse import parse_qs

    if path in ("/kb", "/kb.html"):
        if not PAGE_PATH.exists():
            handler._json({"error": "kb.html 未部署", "path": str(PAGE_PATH)}, 500)
            return True
        html = PAGE_PATH.read_text(encoding="utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(html.encode("utf-8"))))
        handler.end_headers()
        handler.wfile.write(html.encode("utf-8"))
        return True

    if path == "/api/kb/stats":
        handler._json(stats())
        return True

    if path == "/api/kb/search":
        q = parse_qs(qs or "")
        query = (q.get("q") or [""])[0]
        try:
            top = int((q.get("top") or ["10"])[0])
        except ValueError:
            top = 10
        lite = (q.get("lite") or ["0"])[0] in ("1", "true", "yes")
        try:
            min_score = float((q.get("min_score") or ["0"])[0])
        except ValueError:
            min_score = 0.0
        handler._json(search(query, top=top, lite=lite, min_score=min_score))
        return True

    if path == "/api/kb/ask":
        q = parse_qs(qs or "")
        query = (q.get("q") or [""])[0]
        model = (q.get("model") or [CHAT_MODEL])[0]
        try:
            top = int((q.get("top") or ["4"])[0])
        except ValueError:
            top = 4
        r = search(query, top=top)
        if "error" in r:
            handler._json(r)
            return True
        ans = ask(query, r["hits"], model=model)
        ans["hits"] = r["hits"]
        ans["timing"] = r["timing"]
        handler._json(ans)
        return True

    handler._json({"error": "unknown kb path", "path": path}, 404)
    return True

