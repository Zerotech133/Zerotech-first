# -*- coding: utf-8 -*-
"""llm_v100.py — V100 服务器（10.8.0.5）Ollama 推理通道（2026-11-24 建立）。

实测（2026-11-24 13:5x）：
  模型  hengwen/DeepSeek-R1-Distill-Qwen-32B:q4_k_m（19.9 GB 权重，32.8B Dense）
  速度  32.6 tok/s（三次完全一致：32.6 / 32.6 / 32.6）
  首次调用 115s（模型/NV 缓存冷启），之后 6.5s / 7.0s（200 tokens）
  VRAM  56.9 GB

对比本机（Ryzen 8060S + 35b-a3b MoE）：45–50 tok/s。
**所以 V100 是「更准但更慢」，不是「更强」**：
  32B Dense 的质量通常高于 35b-a3b MoE（后者激活参数只 ~3B）；
  但速度低约 35%，且首调有冷启代价。

定位（刻意不替换本机）：
  - 本机 ollama 是生产在用（hermes gateway / zhice_os_v2 / agent_platform 持续调用），
    本模块**不改任何本机配置**，只作为「可选远程通道」被显式调用。
  - 适合：需要质量的批量/长文/深推理、并发跑多路时分摊本机压力。
  - 不适合：交互式快响应（用本机更快）。

用法：
  from llm_v100 import chat, models, health
  chat("解释中枢", think=False)          # 自动剥掉  reasoning 标签
  chat("...", model="hengwen/DeepSeek-R1-Distill-Qwen-32B:q4_k_m", raw=True)

CLI：
  python -X utf8 tools/llm_v100.py --health
  python -X utf8 tools/llm_v100.py --models
  python -X utf8 tools/llm_v100.py --ask "问题" [--think]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request

BASE = "http://10.8.0.5:11434"
DEFAULT_MODEL = "hengwen/DeepSeek-R1-Distill-Qwen-32B:q4_k_m"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_THINK_RE = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.S | re.I)


def _req(path, payload=None, timeout=300):
    url = BASE + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json"} if data else {})
    t0 = time.time()
    with _OPENER.open(req, timeout=timeout) as r:
        body = r.read().decode("utf-8", "replace")
    return json.loads(body) if body.strip() else {}, time.time() - t0


def health(timeout: int = 8) -> dict:
    """探活：返回 {ok, version, host}。"""
    try:
        d, el = _req("/api/version", timeout=timeout)
        return {"ok": True, "version": d.get("version"), "host": BASE,
                "elapsed_s": round(el, 2)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "host": BASE,
                "error": "%s: %s" % (type(exc).__name__, str(exc)[:160])}


def models(timeout: int = 20) -> list[dict]:
    """列出模型：[{name, size_gb, param}]. 失败返回 []。"""
    try:
        d, _ = _req("/api/tags", timeout=timeout)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for m in d.get("models") or []:
        out.append({
            "name": m.get("name"),
            "size_gb": round((m.get("size") or 0) / 1e9, 1),
            "param": (m.get("details") or {}).get("parameter_size", ""),
        })
    return out


def loaded(timeout: int = 10) -> list[dict]:
    """当前已加载（占显存）的模型。"""
    try:
        d, _ = _req("/api/ps", timeout=timeout)
    except Exception:  # noqa: BLE001
        return []
    return [{"name": m.get("name"),
             "vram_gb": round((m.get("size_vram") or 0) / 1e9, 1)}
            for m in (d.get("models") or [])]


def chat(prompt: str, system: str | None = None, model: str | None = None,
         num_predict: int = 512, temperature: float = 0.3,
         think: bool = True, raw: bool = False, timeout: int = 600) -> dict:
    """一次生成。返回 {ok, text, thinking, tokens, tps, wall_s, model, error}。

    think=False 时把  thinking…<｜end▁of▁thinking｜> 整段剥掉（DeepSeek-R1 蒸馏版会先想再答）。
    """
    payload = {
        "model": model or DEFAULT_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"num_predict": num_predict, "temperature": temperature},
    }
    if system:
        payload["system"] = system
    try:
        d, wall = _req("/api/generate", payload, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "model": payload["model"],
                "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
    text = d.get("response") or ""
    thinking = ""
    if not think:
        m = _THINK_RE.search(text)
        if m:
            thinking = m.group(0)
            text = _THINK_RE.sub("", text)
    ec = d.get("eval_count") or 0
    ed = (d.get("eval_duration") or 0) / 1e9
    return {
        "ok": True, "model": payload["model"],
        "text": text.strip() if not raw else text,
        "thinking": thinking[:800],
        "tokens": ec,
        "tps": round(ec / ed, 1) if ed else None,
        "wall_s": round(wall, 2),
        "load_s": round((d.get("load_duration") or 0) / 1e9, 2),
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--health", action="store_true")
    ap.add_argument("--models", action="store_true")
    ap.add_argument("--ask", default="")
    ap.add_argument("--think", action="store_true", help="保留  thinking 段")
    ap.add_argument("--num-predict", type=int, default=256)
    args = ap.parse_args(argv)

    if args.health or not (args.models or args.ask):
        print(json.dumps(health(), ensure_ascii=False))
        print("loaded:", json.dumps(loaded(), ensure_ascii=False))
    if args.models:
        for m in models():
            print("  %-46s %5.1f GB  %s" % (m["name"], m["size_gb"], m["param"]))
    if args.ask:
        r = chat(args.ask, num_predict=args.num_predict, think=args.think)
        if not r["ok"]:
            print("FAIL:", r["error"], file=sys.stderr)
            return 1
        print(r["text"])
        print("\n--- %s | %s tok | %s tok/s | %.2fs ---"
              % (r["model"], r["tokens"], r["tps"], r["wall_s"]), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# ---------------------------------------------------------------- 2026-11-24 实测补充
# 同题三路对比（"用不超过 60 字说明缠论中枢的作用"，num_predict=200）：
#
#   后端              tok/s   wall    是否给出答案
#   本机 qwen3.5:9b   33.9    6.2s    ❌ 200 token 被英文 "Thinking Process" 吃满
#   本机 qwen3.6:35b  50.8   40.3s    ❌ 同上（另有 36s 冷加载）
#   V100 32B          32.6    5.4s    ✅ 中文 think 后给出完整 40 字答案
#
# 结论：这个任务上速度不是瓶颈，"能不能在 token 预算内给出答案"才是。
# DeepSeek-R1-Distill 的思考链更短更聚焦，同等预算下更像"能干活的后端"。
#
# 三种接法（按侵入度递增）：
#   1) 显式调用（推荐，零影响）   from llm_v100 import chat; chat("...")
#   2) 进程级环境变量（只影响该进程）  $env:OLLAMA_HOST="http://10.8.0.5:11434"
#   3) 全局默认（会打断本机 hermes/zhice_os_v2/agent_platform，**不要随手改**）

