# -*- coding: utf-8 -*-
"""dispatch_suggest.py — 派单路由建议（AI 判断该派给谁）。

背景（老田 2026-11-27）：「加一个 AI 判断应该是谁，用系统的人不见得看得明白专业术语」
—— 派单面板原来要人从 81 个席位里猜，专业术语（P2.7 / test_api_customer / 断言）
根本对不上席位名。

两层设计：
  第一层 bge-m3 语义粗筛：desc 与 81 席 charter_detail 求余弦，取 top N（默认 8）。
     - 实测纯文本 bigram 只能命中 1 席且判错；embedding 能把正确候选带进 top8。
     - 席位向量缓存到 work/p1/seat_embeddings.json，按 org.json sha256 失效。
  第二层 qwen3.5:9b 精判：把 desc + top N（id/姓名/部门/职责摘要）给它，只输出 JSON。
     - 候选已缩到 8 个，模型只需"选一个 + 说理由"，比让它从 81 席里挑可靠。
  降级链：9b 不可用/输出非法 → 回退 embedding top1，并如实标 mode。

用法：
  python -X utf8 tools/dispatch_suggest.py --desc "P2.7 测试隔离修复：..." 
  python -X utf8 tools/dispatch_suggest.py --desc "..." --top 10 --no-llm --json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ORG = REPO / "agent_platform" / "registry" / "org.json"
CACHE = REPO / "work" / "p1" / "seat_embeddings.json"

OLLAMA = os.environ.get("OLLAMA_BASE", "http://127.0.0.1:11434")
EMBED_MODEL = os.environ.get("ZHUGE_EMBED_MODEL", "bge-m3")
LLM_MODEL = os.environ.get("ZHUGE_ROUTE_MODEL", "qwen3.5:9b")
EMBED_TIMEOUT = float(os.environ.get("ZHUGE_EMBED_TIMEOUT", "180"))
LLM_TIMEOUT = float(os.environ.get("ZHUGE_ROUTE_TIMEOUT", "120"))
TOP_N = int(os.environ.get("ZHUGE_ROUTE_TOP", "8"))


# ─────────────────────────── 席位池 ───────────────────────────
def load_seats(org_path: Path = ORG) -> list[dict]:
    org = json.loads(org_path.read_text(encoding="utf-8"))
    out = []
    for d in org.get("departments") or []:
        dept = str(d.get("name") or d.get("cn_title") or "")
        for p in d.get("agent_profiles") or []:
            aid = str(p.get("agent_id") or "").strip()
            if not aid:
                continue
            txt = " ".join(str(p.get(k) or "") for k in (
                "name", "office_title", "actual_position", "role_profile",
                "charter_detail", "seat_position"))
            if not txt.strip():
                continue
            out.append({
                "id": aid,
                "name": str(p.get("name") or ""),
                "dept": dept,
                "grade": str(p.get("grade") or ""),
                "reports_to": str(p.get("reports_to") or ""),
                "text": txt[:600],
            })
    return out


# ─────────────────────────── 向量 ───────────────────────────
def _post(path: str, payload: dict, timeout: float) -> dict:
    req = urllib.request.Request(
        OLLAMA + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def embed(texts: list[str]) -> list[list[float]]:
    return _post("/api/embed", {"model": EMBED_MODEL, "input": texts},
                 EMBED_TIMEOUT)["embeddings"]


def _cos(a: list[float], b: list[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b)) / (na * nb) if na and nb else 0.0


def seat_vectors(seats: list[dict]) -> list[list[float]]:
    """席位向量缓存：按 org.json 内容 sha256 失效，避免每次重算 81 席。"""
    sig = hashlib.sha256(
        ORG.read_bytes() + ("|%s" % EMBED_MODEL).encode()).hexdigest()[:16]
    try:
        c = json.loads(CACHE.read_text(encoding="utf-8"))
        if c.get("sig") == sig and len(c.get("vectors") or []) == len(seats):
            return c["vectors"]
    except (OSError, ValueError, KeyError):
        pass
    vecs = embed([s["text"] for s in seats])
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps({"sig": sig, "model": EMBED_MODEL,
                                 "ids": [s["id"] for s in seats],
                                 "vectors": vecs}, ensure_ascii=False),
                     encoding="utf-8")
    return vecs


# ─────────────────────────── 精判 ───────────────────────────
ROUTE_PROMPT = """你是派单路由助手。给定一条任务描述和候选席位，选出最合适的承接席位。

任务描述：
{desc}

候选席位（id | 姓名 | 部门 | 职级 | 职责摘要）：
{cands}

规则：
- 只从候选里选，不得发明 id。
- 优先选职责直接对口的执行席；若描述横跨两域，选"出问题那一域"的执行席。
- 理由用一句中文说清为什么，不超过 40 字。

只输出这一行 JSON，不要 reasoning/thinking 字段，不要解释文字：
{{"assignee": "<候选 id>", "why": "<理由>", "confidence": 0.0}}
"""


def llm_pick(desc: str, cands: list[dict]) -> dict | None:
    lines = "\n".join(
        "- %s | %s | %s | %s | %s" % (c["id"], c["name"] or "-", c["dept"] or "-",
                                      c["grade"] or "-", c["text"][:110])
        for c in cands)
    prompt = ROUTE_PROMPT.format(desc=desc[:1200], cands=lines)
    try:
        r = _post("/api/generate", {
            "model": LLM_MODEL, "prompt": prompt, "stream": False,
            "format": "json",
            # 2026-11-27：qwen3.5:9b 带 reasoning，200 token 会被推理吃满导致
            # done_reason=length 且 JSON 里只有 reasoning 没有 assignee（实测）。
            "think": False,
            "options": {"temperature": 0.1, "num_predict": 700},
        }, LLM_TIMEOUT)
    except (urllib.error.URLError, OSError, ValueError):
        return None
    raw = (r.get("response") or "").strip()
    try:
        d = json.loads(raw)
    except ValueError:
        return None
    aid = str(d.get("assignee") or "").strip()
    if not aid:
        # 兜底：模型有时把结论埋在 reasoning 里。只接受「候选中恰好出现一次」的 id，
        # 出现多个就放弃（宁可降级到 embedding top1，也不猜）。
        blob = json.dumps(d, ensure_ascii=False)
        seen = [c["id"] for c in cands if c["id"] in blob]
        if len(seen) == 1:
            aid = seen[0]
        else:
            return None
    if aid not in {c["id"] for c in cands}:
        return None
    return {"assignee": aid,
            "why": str(d.get("why") or "")[:80],
            "confidence": d.get("confidence")}


# ─────────────────────────── 主流程 ───────────────────────────
def suggest(desc: str, top_n: int = TOP_N, use_llm: bool = True) -> dict:
    desc = (desc or "").strip()
    if not desc:
        return {"ok": False, "error": "empty_desc", "suggestions": []}
    seats = load_seats()
    if not seats:
        return {"ok": False, "error": "no_seats", "suggestions": []}

    try:
        vecs = seat_vectors(seats)
        q = embed([desc])[0]
    except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
        return {"ok": False, "error": "embed_failed: %s" % str(exc)[:120],
                "suggestions": []}

    scored = sorted(((round(_cos(q, v), 4), s) for v, s in zip(vecs, seats)),
                    key=lambda x: -x[0])
    cands = [s for _, s in scored[:max(1, top_n)]]
    suggestions = [{"assignee": s["id"], "name": s["name"], "dept": s["dept"],
                    "score": sc, "why": "语义相近（bge-m3 余弦）"}
                   for sc, s in scored[:max(1, top_n)]]

    mode = "embedding"
    picked = None
    if use_llm:
        picked = llm_pick(desc, cands)
        if picked:
            mode = "embedding+llm"
            # 2026-11-27 修：LLM 选中项必须排到第一位，否则 top 仍返回 embedding 的
            # top1，界面出现「建议派给 A，但勾选在 B」的自相矛盾。
            suggestions.sort(key=lambda x: (0 if x["assignee"] == picked["assignee"] else 1))
            suggestions[0]["why"] = picked.get("why") or suggestions[0]["why"]
            suggestions[0]["confidence"] = picked.get("confidence")
            suggestions[0]["picked"] = True

    return {"ok": True, "mode": mode, "model": LLM_MODEL if mode.endswith("llm") else EMBED_MODEL,
            "top": suggestions[0] if suggestions else None,
            "suggestions": suggestions}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="派单路由建议（语义粗筛 + 本地模型精判）")
    ap.add_argument("--desc", required=True)
    ap.add_argument("--top", type=int, default=TOP_N)
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    r = suggest(a.desc, a.top, not a.no_llm)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=1))
    else:
        if not r.get("ok"):
            print("[FAIL]", r.get("error"))
            return 2
        t = r.get("top") or {}
        print("建议派给：%s（%s / %s）  mode=%s" % (
            t.get("assignee"), t.get("name"), t.get("dept"), r.get("mode")))
        print("理由：%s" % (t.get("why") or "-"))
        print("\n候选：")
        for s in r["suggestions"]:
            print("  %-10s %-6s %-12s %.4f%s" % (
                s["assignee"], s["name"] or "-", s["dept"] or "-", s.get("score") or 0,
                "  ←" if s.get("picked") else ""))
    return 0 if r.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
