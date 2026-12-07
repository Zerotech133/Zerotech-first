# -*- coding: utf-8 -*-
"""OSINT1 传导漏斗 v1 —— 互动式兴趣卡管线（关键词打分版，Ollama 富化留接口）

流水线：L0 采集读取(news.db 增量) → L1 归一去重(标题指纹) → L2 兴趣卡打分
        → L3 事件聚类(标题 3-gram Jaccard, 独立来源>=3 升格) → L4 分级简报 + 台账

用法:
    python pipeline.py [--hours 24] [--interests interests.json] [--top 40]

评分: score = base(3.5) + source_weight + sum(节点命中 * 卡力度 * 节点权重 * 0.22)
      + 1.5(簇内独立来源>=3)
分级: >=9 速报 / >=7 快讯 / 其他 观察。阈值 7 以上才进富化（先滤后富纪律）。
纪律: 只采集公开信息、只报实况；兴趣定制只改变侧重与力度，不改变事实。
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import pathlib
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict

# Windows 控制台编码加固：GBK 终端下中文/特殊符号会 UnicodeEncodeError，
# 强制 stdout/stderr 走 UTF-8 且不可编码字符 replace（Python 3.7+ reconfigure）。
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

BASE = pathlib.Path(__file__).resolve().parent
NEWS_DB = pathlib.Path(r"C:/项目/老田的AI助手/news_collector/news.db")

TITLE_W = 0.30      # 节点权重合计 × 卡力度 × TITLE_W（校准v2：力度可感知——
                    # 首跑实测力度10仍无法让单节点条目上浮，0.22→0.30）
CLUSTER_BOOST = 1.5 # 簇内独立来源数 >=3 的升格加分
CLUSTER_MIN_SRC = 3
THR_ALERT, THR_FLASH = 9.0, 7.0

# ── 富化层（先滤后富：仅速报/快讯过 LLM 摘要；Ollama 不可用则跳过不失败）──
OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
OLLAMA_MODEL = "qwen3.5:9b"     # 本机现役最小生成模型（2026-12-06 实查 /api/tags：qwen3.5:9b / qwen4:35b-a3b / bge-m3；原 qwen3.5:4b 已不在，返回 404）
OLLAMA_TIMEOUT = 45             # 秒/条；20 秒时被大模型并发挤占会整批 TimeoutError（2026-11-23 08:40 班 fail=4 实测），放宽至 45
ENRICH_RETRY = 1                # 网络类失败（超时/连接）重试次数；内容类失败（JSON/空响应）不重试


def _record_call(model: str, endpoint: str, prompt_tokens: int, response_tokens: int,
                 latency_ms: int, status: str, error_type: str = "") -> None:
    """写 LLM 调用台账（2026-12-07 埋点接入）。

    ★ 台账的价值：让 enrich_gate「调用数是否真降八成」这类结论可查、可审计，
      而不是靠数条目估算（上一轮 82% 假象就是这么来的）。
    ★ 埋点失败绝不阻断富化流程 —— 门面自带熔断与异常吞没。
    """
    try:
        import importlib.util

        tools_dir = pathlib.Path(__file__).resolve().parent.parent / "tools"
        mod_path = tools_dir / "llm_telemetry.py"
        if not mod_path.exists():
            return
        key = "llm_telemetry_osint_pipeline"
        tel = sys.modules.get(key)
        if tel is None:
            spec = importlib.util.spec_from_file_location(key, str(mod_path))
            if spec is None or spec.loader is None:
                return
            tel = importlib.util.module_from_spec(spec)
            sys.modules[key] = tel          # ★ 先注册再 exec（dataclass 反查 sys.modules）
            spec.loader.exec_module(tel)
        tel.record_llm_call(
            model=model, endpoint=endpoint,
            prompt_tokens=prompt_tokens, response_tokens=response_tokens,
            latency_ms=latency_ms, status=status, caller="osint_pipeline.enrich",
            error_type=error_type,
        )
    except Exception:  # noqa: BLE001 — 埋点异常绝不外泄到业务路径
        pass


def enrich_item(title: str) -> str | None:
    """调本机 Ollama 生成不超过 40 字的核心事实摘要；失败返回 None（逐条降级）。"""
    prompt = (f"用不超过40个字概括这条情报的核心事实，只输出摘要本身："
              f"{title[:200]}")
    last_err: Exception | None = None
    for attempt in range(ENRICH_RETRY + 1):
        if attempt:
            time.sleep(2)  # 重试前给被挤占的 Ollama 喘息
        t0 = time.time()
        try:
            req = urllib.request.Request(OLLAMA_URL, data=json.dumps({
                "model": OLLAMA_MODEL, "prompt": prompt, "stream": False,
                "think": False,  # qwen3.5 系思考型模型：不关思考则 80 token 全进 thinking、response 为空（实测 2026-11-21）
                "options": {"num_predict": 80, "temperature": 0.1},
            }).encode("utf-8"), headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT) as r:
                d = json.loads(r.read())
            summary = (d.get("response") or "").strip().replace("\n", " ")[:60] or None
            # token 优先取 Ollama 返回的真实计数，取不到才落 0（不估算冒充实测）
            _record_call(
                OLLAMA_MODEL, "/api/generate",
                int(d.get("prompt_eval_count") or 0),
                int(d.get("eval_count") or 0),
                int((time.time() - t0) * 1000),
                "ok" if summary else "error",
                error_type="" if summary else "empty_response",
            )
            return summary
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_err = e  # 网络类：可重试
            _record_call(OLLAMA_MODEL, "/api/generate", 0, 0,
                         int((time.time() - t0) * 1000), "timeout",
                         error_type=type(e).__name__)
        except json.JSONDecodeError as e:
            print(f"  [enrich skip] JSONDecodeError: {str(e)[:80]}")
            _record_call(OLLAMA_MODEL, "/api/generate", 0, 0,
                         int((time.time() - t0) * 1000), "error",
                         error_type="JSONDecodeError")
            return None  # 内容类：重试无用，直接降级
    print(f"  [enrich skip] {type(last_err).__name__} after "
          f"{ENRICH_RETRY + 1} attempts: {str(last_err)[:80]}")
    return None


def norm_title(t: str) -> str:
    """L1 标题归一：去空白/标点，取前 80 字符做指纹。"""
    t = re.sub(r"[\s\W_]+", "", (t or "").lower())
    return t[:80]


def trigrams(t: str) -> set:
    t = norm_title(t)
    return {t[i:i + 3] for i in range(len(t) - 2)} if len(t) >= 3 else {t}


def jaccard(a: set, b: set) -> float:
    u = a | b
    return len(a & b) / len(u) if u else 0.0


def node_hit(title: str, kws: list) -> bool:
    """节点词族命中：'A+B' 表示 AND（词族组合限定）；否则任一命中即 True。"""
    for kw in kws:
        parts = kw.split("+")
        if all(p in title for p in parts):
            return True
    return False


def load_interests(path: pathlib.Path) -> dict:
    cfg = json.loads(path.read_text(encoding="utf-8"))
    # TTL 衰减：created 起，每 7 天 strength-1，下限 1
    today = datetime.date.today()
    for c in cfg["cards"]:
        try:
            created = datetime.date.fromisoformat(c["created"])
            days = (today - created).days
            c["strength"] = max(1, c["strength"] - days // 7) if c["on"] else c["strength"]
        except (ValueError, KeyError):
            pass
    return cfg


def fetch_items(hours: int) -> list:
    """L0：读 news.db 增量（ts, source, title）。"""
    con = sqlite3.connect(str(NEWS_DB))
    try:
        rows = con.execute(
            "select ts, source, title from news "
            "where ts >= datetime('now', ?) order by ts",
            (f"-{hours} hours",),
        ).fetchall()
    finally:
        con.close()
    return [{"ts": r[0], "src": r[1], "title": r[2] or ""} for r in rows]


def score_item(item: dict, cards: dict, src_w: dict) -> dict:
    """L2 打分。返回 score 与判据分解（可解释）。"""
    title = item["title"]
    base = 3.5 + src_w.get(item["src"], 0.0)
    hits = []
    for cid, card in cards.items():
        if not card.get("on"):
            continue
        for nname, node in card["nodes"].items():
            if node_hit(title, node["kws"]):
                hits.append(f"{cid}/{nname}×{card['strength']}×{node['weight']}")
                base += node["weight"] * card["strength"] * TITLE_W
    return {"score": round(base, 2), "hits": hits}


def cluster(items: list) -> list:
    """L3 事件聚类：贪心 — 与已有簇首 Jaccard>=0.5 归簇。簇内独立来源>=3 记升格。"""
    clusters = []  # each: {"rep": trigrams, "items": [...], "srcs": set}
    for it in items:
        g = trigrams(it["title"])
        placed = False
        for c in clusters:
            if jaccard(g, c["rep"]) >= 0.5:
                c["items"].append(it)
                c["srcs"].add(it["src"])
                placed = True
                break
        if not placed:
            clusters.append({"rep": g, "items": [it], "srcs": {it["src"]}})
    return clusters


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--interests", default=str(BASE / "interests.json"))
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--enrich", action="store_true",
                    help="速报/快讯过本机 Ollama 生成 40 字摘要（不可用则跳过）")
    args = ap.parse_args()

    cfg = load_interests(pathlib.Path(args.interests))
    src_w = cfg.get("source_weight", {})
    cards = {c["id"]: c for c in cfg["cards"]}
    active = [c["name"] for c in cfg["cards"] if c["on"]]

    items = fetch_items(args.hours)
    # L1 归一去重：同指纹只留最早一条（源优先级不区分，保守）
    seen, uniq = set(), []
    for it in items:
        fp = hashlib.md5(norm_title(it["title"]).encode("utf-8")).hexdigest()[:12]
        if fp in seen:
            continue
        seen.add(fp)
        it["fp"] = fp
        uniq.append(it)

    # L2 打分
    for it in uniq:
        s = score_item(it, cards, src_w)
        it["score"] = s["score"]
        it["hits"] = s["hits"]

    # L3 聚类：只对≥快讯线的条目聚类加分（先滤后富）
    pool = [it for it in uniq if it["score"] >= THR_FLASH - 1.0]
    for c in cluster(pool):
        if len(c["srcs"]) >= CLUSTER_MIN_SRC:
            for it in c["items"]:
                it["score"] = round(it["score"] + CLUSTER_BOOST, 2)
                it["clustered"] = len(c["srcs"])

    # L4 分级
    alerts = [it for it in uniq if it["score"] >= THR_ALERT]
    flashes = [it for it in uniq if THR_FLASH <= it["score"] < THR_ALERT]
    obs = [it for it in uniq if it["score"] < THR_FLASH]
    alerts.sort(key=lambda x: -x["score"])
    flashes.sort(key=lambda x: -x["score"])
    obs.sort(key=lambda x: -x["score"])

    now = datetime.datetime.now().astimezone()
    stamp = now.strftime("%Y%m%d_%H%M")
    run_id = f"pipe-{stamp}-{hashlib.md5(str(now.timestamp()).encode()).hexdigest()[:6]}"

    # 富化层（--enrich 时执行）：只对速报+快讯（先滤后富）
    enrich_stat = "off"
    if args.enrich:
        ok, fail = 0, 0
        for it in alerts + flashes:
            s = enrich_item(it["title"])
            if s:
                it["summary"] = s
                ok += 1
            else:
                fail += 1
        enrich_stat = f"ok={ok}/fail={fail}"

    # 台账
    run_rec = {
        "run_id": run_id,
        "ts": now.isoformat(timespec="seconds"),
        "window_hours": args.hours,
        "cards_active": active,
        "n_in": len(items),
        "n_uniq": len(uniq),
        "n_alert": len(alerts),
        "n_flash": len(flashes),
        "n_obs": len(obs),
        "enrich": enrich_stat,
        "thresholds": {"alert": THR_ALERT, "flash": THR_FLASH},
    }
    with open(BASE / "runs.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(run_rec, ensure_ascii=False) + "\n")

    # 简报（markdown）
    lines = [
        f"# OSINT1 传导简报 · {stamp}",
        f"- run_id: `{run_id}` | 窗口: 近 {args.hours} 小时 | 激活兴趣卡: {', '.join(active) or '（无，通用模式）'}",
        f"- 输入 {len(items)} → 去重 {len(uniq)} → 速报 {len(alerts)} / 快讯 {len(flashes)} / 观察 {len(obs)}",
        f"- 兴趣卡力度: " + " | ".join(
            f"{c['name']}={'ON' if c['on'] else 'OFF'}/{c['strength']}" for c in cfg["cards"]),
        "",
        "## 速报（score>=9）",
    ]
    if not alerts:
        lines.append("（无）")
    for it in alerts[:args.top]:
        lines.append(f"- **[{it['score']}]** {it['ts'][:16]} [{it['src']}] {it['title'][:80].replace(chr(10),' ')}"
                     + (f" 〈{it['hits'][0]}{'…' if len(it['hits'])>1 else ''}〉" if it["hits"] else "")
                     + (f" 独立来源x{it['clustered']}" if it.get("clustered") else "")
                     + (f"｜摘要：{it['summary']}" if it.get("summary") else ""))
    lines.append("")
    lines.append("## 快讯（7<=score<9）")
    if not flashes:
        lines.append("（无）")
    for it in flashes[:args.top]:
        lines.append(f"- [{it['score']}] {it['ts'][:16]} [{it['src']}] {it['title'][:70].replace(chr(10),' ')}"
                     + (f" 〈{it['hits'][0]}〉" if it["hits"] else ""))
    lines.append("")
    lines.append("## 观察件 TOP10（score<7，仅列最高的）")
    for it in obs[:10]:
        lines.append(f"- {it['score']} | {it['title'][:60].replace(chr(10),' ')}")
    lines.append("")
    lines.append("---")
    lines.append("纪律：只报实况不给方向；score=base(3.5+源信度)+Σ(节点×力度×权重×0.22)+聚类升格1.5，判据可解释。"
                 f"宽词治理：词族含'+'为AND组合。产出：OSINT1 马良席")
    brief_path = BASE / f"briefing_{run_id}.md"
    brief_path.write_text("\n".join(lines), encoding="utf-8")

    print(json.dumps(run_rec, ensure_ascii=False))
    print("BRIEF:", brief_path)
    for it in alerts[:8]:
        print(f"  ALERT [{it['score']}] {it['title'][:60]} hits={it['hits'][:2]}")


if __name__ == "__main__":
    main()
