#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
xc 549 补第二判据盲读（INTEL0-PR-20261211-01 WP2，老田授权「补第二判据后升格」）。

对 human_cross_disagree 549 条 pending 逐条异族盲读（deepseek-v4-flash@8796，
与远端 qwen/R1-32B 异族），落 JSONL 幂等（已判 id 跳过，error 行可滤除重试）。
判据与 jev_flip_replay.py / jev_legacy_preclass.py 同源。只产判据不写库——
消费落库由 jev_xc_legacy_consume.py 统一执行。

用法：python jev_xc_blind_replay.py [--limit N]
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

from hq_cloud_think import call_cloud  # noqa: E402

WORK = Path(__file__).resolve().parent / "work" / "wp2_xc_blind"
JSONL = WORK / "xc_blind_full.jsonl"
SYSTEM = "你是独立的第三方判定席，只输出要求的一行 JSON，不解释。"


def _db():
    import os
    repo = Path(__file__).resolve().parents[1]
    local = repo / "news_collector" / "news.db"
    env = os.environ.get("JEV_DB", "").strip()
    path = Path(env) if env else (local if local.exists()
                                  else Path(r"C:\aios") / "news_collector" / "news.db")
    return sqlite3.connect("file:%s?mode=ro" % path.as_posix(), uri=True)


def main():
    limit = None
    if "--limit" in sys.argv[1:]:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])
    WORK.mkdir(parents=True, exist_ok=True)
    done = set()
    if JSONL.exists():
        for line in open(JSONL, encoding="utf-8"):
            try:
                done.add(json.loads(line)["id"])
            except (ValueError, KeyError):
                pass
    db = _db()
    try:
        rows = db.execute(
            "SELECT q.id, q.bias, q.title FROM jev_review_queue q WHERE"
            " q.review_type='human_cross_disagree' AND q.status='pending'"
            " ORDER BY q.id").fetchall()
    finally:
        db.close()
    todo = [r for r in rows if r[0] not in done]
    if limit:
        todo = todo[:limit]
    print("xc 盲读目标 %d 条（已判 %d）" % (len(todo), len(done)))
    ok = fail = 0
    t0 = time.time()
    with open(JSONL, "a", encoding="utf-8") as f:
        for i, (qid, bias, title) in enumerate(todo):
            user = (
                "第三方盲读裁定。一条新闻的标题与主源判定如下：\n"
                "标题: %s\n主源AI判定: %s\n"
                "远端复核模型不认同主源方向。请你不看任何一方立场，"
                "独立判定该新闻对相关商品/标的的方向影响，"
                "只输出一行 JSON: {\"dir\": \"bull|bear|neutral\", \"why\": \"<=30字\"}"
            ) % ((title or "")[:200], bias or "(无)")
            try:
                res = call_cloud({"agent": "INTEL0", "system": SYSTEM,
                                  "purpose": "xc_second_evidence", "user": user})
                f.write(json.dumps({"id": qid, "raw": res["text"][:300],
                                    "degraded": res.get("degraded"),
                                    "ts": time.strftime("%H:%M:%S")},
                                   ensure_ascii=False) + "\n")
                ok += 1
            except Exception as exc:  # noqa: BLE001
                f.write(json.dumps({"id": qid, "error": "%s: %s" % (
                    type(exc).__name__, str(exc)[:150])}, ensure_ascii=False) + "\n")
                fail += 1
            f.flush()
            if (i + 1) % 50 == 0:
                print("  进度 %d/%d ok=%d fail=%d 已用 %.0fs" % (
                    i + 1, len(todo), ok, fail, time.time() - t0), flush=True)
    print("xc 盲读完成: ok=%d fail=%d -> %s" % (ok, fail, JSONL))


if __name__ == "__main__":
    main()
