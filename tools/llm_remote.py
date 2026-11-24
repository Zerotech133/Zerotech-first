# -*- coding: utf-8 -*-
"""llm_remote.py — 三后端推理路由（2026-11-24 建立）。

一台机器一个强项，别选最强的那个当主力，让每台只干它最擅长的：

  tier="fast"   4070 9b       85 tok/s · 1.75s    交互 / 巡检 / 批量出题
    ↓ 不可达回落
  本机 9b                      35 tok/s · 1.10s    生产同款参数
    ↓
  本机 4b                       兜底，只求有答案

  tier="local"  本机 9b        35 tok/s            生产同款（hermes/zhice 在用的那套）
  
  tier="deep"   V100 32B Dense 32.6 tok/s         长思考（必须给足 token 预算）
    ↓ 不可达回落
  本机 35b-a3b                 50 tok/s            长输出岗（num_predict 4000 已验证）

关键实测（2026-11-24）：
  · think:false 在 qwen3.5 系上生效（本机生产早已这么配：engine/llm.py:186）
  · think:false 在 V100 的 DeepSeek-R1-Distill 上**无效**——R1 的思考是训练出来的，
    不是 template 开关；短任务会烧完预算还没给答案，所以 deep 档必须给 ≥1500 token
  · 4070 与 V100 都走 WireGuard，有网络依赖；本机是唯一不依赖内网的

判据（两次修正后的最终版，附全过程，别只看结论）：

  第一轮：4070 上 27B(18.8G) 与 9B 同驻
    短答 31 tok   fast 80.5 tok/s / 0.93s   ≫  local 35.5 / 1.04s
    长答 159 tok  fast 16.2 tok/s / 10.74s  ≪  local 33.7 / 5.12s
    → 结论：fast 只跑短答，默认 local

  第二轮：27B 已自动卸载；9B 空载实测 + keep_alive=-1 常驻
    短答 22 tok   fast 98.6 tok/s / 1.07s
    长答 165 tok  fast 96.3 tok/s / 2.32s   （比第一轮快 6 倍）
    冷加载 4.4s（仅首次；常驻后 0.00s）
    → 结论：fast 长短都快，恢复为默认档

  ⇒ **fast 是默认**；`deep` 给要长思考的场景；`local` 留作「确定稳定」的显式选择。
  ⇒ 风险：若有人在 4070 上再加载 27B，9B 会被挤出显存、长答掉回 16 tok/s。
     代码里加了 degraded 检测（tps<40 时标 warning），避免隐性退化被当成正常。

用法（推荐用 expect，不用记档位）：
  from llm_remote import chat
  r = chat("一句话解释X")                    # 不传 → fast（≈96 tok/s）
  r = chat("一句话解释X", expect="short")     # → fast
  r = chat("写 200 字方案", expect="long")    # → fast（长答也是 96）
  r = chat("分析这个取舍", expect="deep")      # → V100（2000 token 预算）
  r = chat("问题", tier="local")             # → 本机 9b，确定稳定（不依赖内网）
  print(r["text"], r["tps"], r["backend"], r["fallbacks"], r.get("degraded"))

CLI：
  python -X utf8 tools/llm_remote.py --status
  python -X utf8 tools/llm_remote.py --ask "问题" --tier fast
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_THINK_RE = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.S | re.I)

H4070 = "http://10.8.0.4:11434"
HLOCAL = "http://127.0.0.1:11434"
HV100 = "http://10.8.0.5:11434"

# (backend_id, host, model, think, num_predict, timeout)
# 预期输出长度 → 档位。4070 的 9B 在长短两种长度都 ≈96 tok/s，所以全走 fast；
# deep 单独给长思考；本机 local 作为「确定稳定」的显式备选（不依赖内网）。
EXPECT_TIER = {
    "short": "fast",   # 预期 <50 token
    "mid":   "fast",   # 50–150 token
    "long":  "fast",   # >150 token（27B 不占显存时同样 96 tok/s）
    "deep":  "deep",   # 需要长思考 / 复杂推理
}

TIERS = {
    "fast": [
        ("4070", H4070, "qwen3.5-9b-local:latest", False, 400, 60),
        ("local", HLOCAL, "qwen3.5:9b", False, 400, 60),
        ("local-4b", HLOCAL, "qwen3.5:4b", False, 400, 60),
    ],
    "local": [
        ("local", HLOCAL, "qwen3.5:9b", False, 400, 90),
        ("local-35b", HLOCAL, "qwen3.6:35b-a3b", False, 800, 300),
    ],
    "deep": [
        ("v100", HV100, "hengwen/DeepSeek-R1-Distill-Qwen-32B:q4_k_m", None, 2000, 600),
        ("local-35b", HLOCAL, "qwen3.6:35b-a3b", False, 2000, 900),
    ],
}


def _req(host, path, payload=None, timeout=120):
    url = host + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json"} if data else {})
    with _OPENER.open(req, timeout=timeout) as r:
        body = r.read().decode("utf-8", "replace")
    return json.loads(body) if body.strip() else {}


def ping(host, timeout=4):
    """轻量探活：/api/version。"""
    try:
        d = _req(host, "/api/version", timeout=timeout)
        return {"ok": True, "version": d.get("version")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, str(exc)[:80])}


def _one(host, model, prompt, think, num_predict, timeout, system=None):
    payload = {
        "model": model, "prompt": prompt, "stream": False,
        "options": {"num_predict": num_predict, "temperature": 0.3},
    }
    if think is not None:
        payload["think"] = think
    if system:
        payload["system"] = system
    t0 = time.time()
    d = _req(host, "/api/generate", payload, timeout=timeout)
    wall = time.time() - t0
    text = d.get("response") or ""
    thinking = ""
    m = _THINK_RE.search(text)
    if m:
        thinking = m.group(0)
        text = _THINK_RE.sub("", text)
    ec = d.get("eval_count") or 0
    ed = (d.get("eval_duration") or 0) / 1e9
    return {
        "text": text.strip(), "thinking": thinking[:600],
        "tokens": ec, "tps": round(ec / ed, 1) if ed else None,
        "wall_s": round(wall, 2),
    }


def chat(prompt, tier=None, system=None, num_predict=None, timeout=None,
         expect=None):
    """按档位调用，逐级退化。返回统一结构，失败时 ok=False 且带每层原因。

    tier 显式指定优先；否则按 expect 选（short/mid/long/deep）；都不传 → local。
    """
    if tier is None:
        tier = EXPECT_TIER.get(expect or "long", "fast")
    if tier not in TIERS:
        return {"ok": False, "tier": tier, "expect": expect,
                "error": "unknown_tier", "known": list(TIERS)}
    chain = TIERS[tier]
    fallbacks = []
    for backend, host, model, think, np_, to in chain:
        try:
            r = _one(host, model, prompt,
                     think, num_predict or np_, timeout or to, system)
            ok = bool(r["text"]) or (r["tokens"] or 0) > 0
            if not ok:
                fallbacks.append({"backend": backend, "error": "empty_response"})
                continue
            out = {
                "ok": True, "tier": tier, "backend": backend, "model": model,
                "think": think, "text": r["text"], "thinking": r["thinking"],
                "tokens": r["tokens"], "tps": r["tps"], "wall_s": r["wall_s"],
                "fallbacks": fallbacks,
            }
            # 隐性退化检测：4070 的 9B 正常 ≈96 tok/s；掉到 40 以下说明显存被抢
            # （典型原因：有人在同一台 ollama 上加载了 27B）。不算失败，但要可见。
            if backend == "4070" and (r["tps"] or 0) < 40 and (r["tokens"] or 0) > 20:
                out["degraded"] = ("4070 9B 速度异常（%s tok/s，正常≈96）——"
                                   "很可能有其他模型挤占显存" % r["tps"])
            return out
        except Exception as exc:  # noqa: BLE001
            fallbacks.append({"backend": backend,
                              "error": "%s: %s" % (type(exc).__name__, str(exc)[:120])})
    return {"ok": False, "tier": tier, "error": "all_backends_failed",
            "fallbacks": fallbacks}


def status():
    """三台 + 各自模型/加载情况。"""
    out = {}
    for name, host in (("4070", H4070), ("local", HLOCAL), ("v100", HV100)):
        p = ping(host)
        row = {"host": host, "ok": p.get("ok"), "version": p.get("version"),
               "models": [], "loaded": []}
        if not p.get("ok"):
            row["error"] = p.get("error")
            out[name] = row
            continue
        try:
            tags = _req(host, "/api/tags", timeout=15)
            row["models"] = [{"name": m.get("name"),
                              "size_gb": round((m.get("size") or 0) / 1e9, 1)}
                             for m in (tags.get("models") or [])]
        except Exception:  # noqa: BLE001
            pass
        try:
            ps = _req(host, "/api/ps", timeout=10)
            row["loaded"] = [{"name": m.get("name"),
                              "vram_gb": round((m.get("size_vram") or 0) / 1e9, 1)}
                             for m in (ps.get("models") or [])]
        except Exception:  # noqa: BLE001
            pass
        out[name] = row
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--ask", default="")
    ap.add_argument("--tier", default=None, choices=list(TIERS),
                    help="显式档位；不传则按 --expect 选（默认 local）")
    ap.add_argument("--expect", default=None, choices=list(EXPECT_TIER),
                    help="预期输出长度：short→fast / mid,long→local / deep→deep")
    ap.add_argument("--num-predict", type=int, default=0)
    args = ap.parse_args(argv)

    if args.status or not args.ask:
        st = status()
        for name, row in st.items():
            flag = "OK " if row["ok"] else "DOWN"
            print("\n[%s] %s %s %s" % (name, flag, row["host"], row.get("version") or row.get("error", "")))
            if row["models"]:
                print("  models: " + ", ".join("%s(%.1fG)" % (m["name"], m["size_gb"])
                                               for m in row["models"][:5]))
            if row["loaded"]:
                print("  loaded: " + ", ".join("%s(%.1fG)" % (m["name"], m["vram_gb"])
                                               for m in row["loaded"]))
        print("\n档位：" + " / ".join("%s→%s" % (t, "→".join(c[0] for c in chain))
                                    for t, chain in TIERS.items()))
        print("expect：" + " / ".join("%s→%s" % (k, v) for k, v in EXPECT_TIER.items())
              + "   （默认 fast；fast 正常≈96 tok/s，掉到 <40 会标 degraded）")
        print("提示：4070 的 9B 已 keep_alive=-1 常驻；若有人加载 27B 会把它挤出显存")
        return 0

    r = chat(args.ask, tier=args.tier, expect=args.expect,
             num_predict=args.num_predict or None)
    if not r["ok"]:
        print("FAIL:", json.dumps(r, ensure_ascii=False)[:500], file=sys.stderr)
        return 1
    print(r["text"])
    fb = ("  (退化链: %s)" % "; ".join(f["backend"] + ":" + f["error"]
                                       for f in r["fallbacks"])) if r["fallbacks"] else ""
    print("\n--- tier=%s backend=%s model=%s | %s tok | %s tok/s | %.2fs%s ---"
          % (r["tier"], r["backend"], r["model"], r["tokens"], r["tps"], r["wall_s"], fb),
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
