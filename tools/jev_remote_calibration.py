# -*- coding: utf-8 -*-
"""【修正版】JEV 远端复核·校准统计 v3。

v2 的重大口径缺陷（已定位并修正）：
  11-25 的「分歧池 6,329 条」是**对 11-23 主批次里全部 6,317 条 disagree 样本的重跑**。
  写回器按「同 id 取最后一条有效判定」聚合 ⇒ 分歧池结果**覆盖**了主批次的原始判定。
  于是 v2 的「分歧率 54.68%」是**人造数字**：
    - 主批次 agree=True 的 4,095 条 → 永远 correct（分歧率贡献 0）
    - 主批次 disagree 的 6,317 条 → 被重跑结果覆盖
  ⇒ 「wrong 4,940 / correct 4,095」不是全样本错误率，
    而是「**曾经分歧的 6,329 条里，重跑后仍分歧的 4,940 条**」。

本脚本按**分析集**分层重算，三个口径互不混：
  集 A「主分析集」= 主批次 11-23 的 10,405 条原始判定（未被重跑污染）
                     → 唯一可用于 conf 阈值判别力校准的样本
  集 B「确认分歧集」= 分歧池 6,329 条重跑结果
                     → 已确认顽固分歧，用于成因拆解
  集 C「翻转集」= 1,389 条 False->True（远端自翻案）→ 判 uncertain 的真实来源

另标注 conf_replay_46（11-24 精选高判别力样本，conf 全 0.6，非随机）
为集 A 的污染项，单列剔除后的对照。

本脚本**只读**，不写 news.db，不写 news.jev。
"""
from __future__ import annotations

import json
import math
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DELIVERED = Path(r"C:\Users\t\WorkBuddy\2026-11-05-02-38-30"
                  r"\work\jev_remote\delivered")
DB = ROOT / "news_collector" / "news.db"

POOL = "jev_queue_disagree6329_20261125.done.jsonl"
MAIN = "jev_queue_20261123_112530.done.jsonl"
REPLAY = "conf_replay_46_20261124.done.jsonl"
OPPOSITE = {"bull": "bear", "bear": "bull", "neutral": ""}


def wilson(k: int, n: int, z: float = 1.96):
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    d = 1.0 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - m) / d, (c + m) / d)


def chi2_2x2(a, b, c, d):
    n = a + b + c + d
    if n <= 0:
        return 0.0
    exp = [(a + b) * (a + c) / n, (a + b) * (b + d) / n,
           (c + d) * (a + c) / n, (c + d) * (b + d) / n]
    obs = [a, b, c, d]
    if min(exp) < 1e-9:
        return 0.0
    return sum((o - e) ** 2 / e for o, e in zip(obs, exp))


def conf_of(r):
    c = r.get("conf")
    if c is not None:
        try:
            return float(c)
        except (TypeError, ValueError):
            pass
    oj = r.get("original_jev")
    if isinstance(oj, str):
        try:
            o = json.loads(oj)
            return float(o.get("conf")) if isinstance(o, dict) else None
        except (TypeError, ValueError):
            return None
    return None


def llmconf_of(r):
    c = r.get("llm_conf")
    if c is None:
        return None
    try:
        return float(c)
    except (TypeError, ValueError):
        return None


def meta_of(r):
    oj = r.get("original_jev")
    o = {}
    if isinstance(oj, str):
        try:
            x = json.loads(oj)
            if isinstance(x, dict):
                o = x
        except (TypeError, ValueError):
            pass
    return {"scope": str(o.get("scope") or ""),
            "impact": str(o.get("impact") or ""),
            "src": str(o.get("src") or "")}


def read(fp):
    out = []
    for line in fp.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and str(r.get("id") or "").strip():
            out.append(r)
    return out


def item_of(r):
    d = {"id": str(r.get("id") or ""), "agree": bool(r.get("agree")),
         "llm_bias": str(r.get("llm_bias") or ""),
         "bias": str(r.get("bias") or ""),
         "conf": conf_of(r), "llm_conf": llmconf_of(r),
         "judged_at": str(r.get("judged_at") or "")}
    d.update(meta_of(r))
    return d


def bucket(c):
    if c is None:
        return "unknown"
    if c < 0.5:
        return "a <0.50"
    if c < 0.6:
        return "b 0.50-0.59"
    if c < 0.65:
        return "c 0.60-0.64"
    if c < 0.7:
        return "d 0.65-0.69"
    return "e >=0.70"


def stat(items, label):
    n = len(items)
    if not n:
        return
    w = sum(1 for x in items if not x["agree"])
    a = n - w
    opp = sum(1 for x in items
              if x["llm_bias"] and x["llm_bias"] == OPPOSITE.get(x["bias"], "\x00"))
    lo, hi = wilson(w, n)
    print("  %-26s n=%-6d 分歧率=%.4f (CI %.3f~%.3f) 严格反向=%-4d(%.2f%%)"
          % (label, n, w / n, lo, hi, opp, 100.0 * opp / n))


def main() -> int:
    files = {fp.name: read(fp) for fp in sorted(DELIVERED.glob("*.done.jsonl"))}

    print("== 0. 批次结构（关键前提） ==")
    for name in (MAIN, POOL, REPLAY):
        rs = files.get(name, [])
        ok = [r for r in rs if str(r.get("judge") or "") == "ok"
              and r.get("agree") is not None]
        print("  %-42s rows=%-6d ok=%-6d agree=%-6d disagree=%-6d"
              % (name, len(rs), len(ok), sum(1 for r in ok if r.get("agree")),
                 sum(1 for r in ok if not r.get("agree"))))
    main_ids = set(str(r.get("id")) for r in files.get(MAIN, []))
    pool_ids = set(str(r.get("id")) for r in files.get(POOL, []))
    print("  主批次∩分歧池 = %d  （分歧池 = 主批次 disagree 的子集 + %d 条新 id）"
          % (len(main_ids & pool_ids), len(pool_ids - main_ids)))

    # ---- 集 A：主批次原始判定（唯一无污染的分析集） ----
    setA = [item_of(r) for r in files.get(MAIN, [])
            if str(r.get("judge") or "") == "ok" and r.get("agree") is not None]
    setA_ids = set(x["id"] for x in setA)

    print("\n== 1. 集 A：主批次原始判定（11-23，未被重跑污染） ==")
    stat(setA, "全量")
    replay_ids = set(str(r.get("id")) for r in files.get(REPLAY, []))
    setA_noreplay = [x for x in setA if x["id"] not in replay_ids]
    stat(setA_noreplay, "剔除 replay46(精选)")
    small = set()
    for name in ("jev_queue_20261123_065500.done.jsonl",
                 "jev_queue_20261123_073611.done.jsonl",
                 "jev_queue_20261123_112113.done.jsonl"):
        small |= set(str(r.get("id")) for r in files.get(name, []))
    setA_clean = [x for x in setA if x["id"] not in replay_ids and x["id"] not in small]
    stat(setA_clean, "剔除 replay46+小批次")

    print("\n== 2. 集 A：conf 分档 → 分歧率（阈值判别力） ==")
    groups = defaultdict(list)
    for x in setA_clean:
        groups[bucket(x["conf"])].append(x)
    stats = {}
    for k in sorted(groups):
        g = groups[k]
        w = sum(1 for x in g if not x["agree"])
        opp = sum(1 for x in g if x["llm_bias"]
                  and x["llm_bias"] == OPPOSITE.get(x["bias"], "\x00"))
        lo, hi = wilson(w, len(g))
        stats[k] = {"w": w, "a": len(g) - w, "opp": opp, "n": len(g)}
        print("  %-14s n=%-6d 分歧率=%.4f (CI %.3f~%.3f) 严格反向=%-4d(%.2f%%)"
              % (k, len(g), w / len(g), lo, hi, opp, 100.0 * opp / len(g)))
    ks = sorted(stats)
    print("  卡方(%s vs %s 分歧率) = %.2f"
          % (ks[0], ks[-1], chi2_2x2(stats[ks[0]]["w"], stats[ks[0]]["a"],
                                      stats[ks[-1]]["w"], stats[ks[-1]]["a"])))
    print("  卡方(%s vs %s 严格反向率) = %.2f"
          % (ks[0], ks[-1], chi2_2x2(stats[ks[0]]["opp"],
                                      stats[ks[0]]["n"] - stats[ks[0]]["opp"],
                                      stats[ks[-1]]["opp"],
                                      stats[ks[-1]]["n"] - stats[ks[-1]]["opp"])))

    print("\n== 3. 集 A：主源 bias 分歧率（偏度，干净口径） ==")
    bg = defaultdict(list)
    for x in setA_clean:
        bg[x["bias"] or "(空)"].append(x)
    for k in ("bull", "bear", "neutral"):
        if k not in bg:
            continue
        stat(bg[k], "主源 " + k)
    print("  卡方(bull vs bear) = %.2f"
          % chi2_2x2(sum(1 for x in bg["bull"] if not x["agree"]),
                     sum(1 for x in bg["bull"] if x["agree"]),
                     sum(1 for x in bg["bear"] if not x["agree"]),
                     sum(1 for x in bg["bear"] if x["agree"])))

    print("\n== 4. 集 A：分歧成因拆解（严格反向 vs 远端判中性） ==")
    for k in ("bull", "bear", "neutral"):
        sub = [x for x in setA_clean if x["bias"] == k and not x["agree"]]
        if not sub:
            continue
        opp = sum(1 for x in sub if x["llm_bias"] == OPPOSITE.get(k))
        cons = sum(1 for x in sub if x["llm_bias"] == "neutral")
        print("  主源%-8s 分歧=%-5d 反向=%-4d(%.1f%%) 远端判中性=%-5d(%.1f%%)"
              % (k, len(sub), opp, 100.0 * opp / len(sub),
                 cons, 100.0 * cons / len(sub)))

    print("\n== 5. 集 B：分歧池重跑（确认顽固分歧） ==")
    setB = [item_of(r) for r in files.get(POOL, [])
            if str(r.get("judge") or "") == "ok" and r.get("agree") is not None]
    stat(setB, "分歧池全部")
    still = [x for x in setB if not x["agree"]]
    stat(still, "重跑后仍分歧")
    flipped = [x for x in setB if x["agree"]]
    stat(flipped, "重跑后翻案(agree)")
    # 翻案样本的原始判定对照
    main_by_id = {x["id"]: x for x in setA}
    print("  翻案样本在主批次的原始判定：%s"
          % dict(Counter("agree" if main_by_id[x["id"]]["agree"] else "disagree"
                         for x in flipped if x["id"] in main_by_id)))
    print("  翻案后远端 bias 变化：%s" % _flip_detail(main_by_id, flipped))

    print("\n== 6. 集 C：1,389 条 uncertain 的真实来源 ==")
    # 库内 uncertain 的成因：主批次 disagree + 分歧池 agree
    u = [x for x in setB if x["agree"] and x["id"] in main_by_id
         and not main_by_id[x["id"]]["agree"]]
    print("  库内 uncertain=1390；其中「主批次disagree + 重跑agree」= %d" % len(u))
    print("  ⇒ 这批**不是**「结论自相矛盾无法裁决」，而是**远端两次判定方向不一致**")
    print("    （第一次判与主源相反，第二次判与主源一致）→ 模型自翻案。")

    print("\n== 7. 库内交叉核对（回归） ==")
    con = sqlite3.connect("file:%s?mode=ro" % DB.as_posix(), uri=True)
    try:
        rows = con.execute("SELECT id, decision, note FROM jev_review_queue "
                           "WHERE review_type='ai_remote_review'").fetchall()
        dm = {}
        for rid, dec, note in rows:
            llm = ""
            for p in str(note or "").split(";"):
                if p.startswith("llm_bias="):
                    llm = p.split("=", 1)[1]
            dm[rid] = (dec, llm)
        all_ids = set(main_ids) | set(pool_ids) | replay_ids | small
        print("  库内=%d  真源 union=%d  仅库=%d  仅真源=%d"
              % (len(dm), len(all_ids), len(set(dm) - all_ids),
                 len(all_ids - set(dm))))
    finally:
        con.close()
    return 0


def _flip_detail(main_by_id, flipped):
    d = Counter()
    for x in flipped:
        if x["id"] in main_by_id:
            d["%s->%s" % (main_by_id[x["id"]]["llm_bias"], x["llm_bias"])] += 1
    return " ".join("%s:%d" % (k, v) for k, v in sorted(d.items(), key=lambda kv: -kv[1]))


if __name__ == "__main__":
    raise SystemExit(main())
