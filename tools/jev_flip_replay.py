#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
2026-12-11 INTEL0：R1-P0 回源重放（老田回贴授权）。

对 1,389 个远端批间双判相反的样本，用 8796 INTEL0 通道（主绑 deepseek/deepseek-v4-flash，
与远端 qwen/R1-32B 异族）第三方盲读裁定：输入标题+主源判定+「远端两次相反」事实，
输出独立方向 {dir, why}。逐条落 JSONL（幂等：已判 id 跳过），供后续统计
远端双判随机率与主源方向一致率。

用法：python jev_flip_replay.py            # 全量（约 1.4s/条）
      python jev_flip_replay.py --limit N  # 限量试跑
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

from hq_cloud_think import call_cloud  # noqa: E402

OUT = Path(__file__).resolve().parent / "work" / "flip_replay" / (
    "replay_%s.jsonl" % time.strftime("%Y%m%d_%H%M%S") if "--limit" in sys.argv
    else "replay_full.jsonl")

SYSTEM = "你是独立的第三方判定席，只输出要求的一行 JSON，不解释。"


def main():
    limit = None
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    done_ids = set()
    if OUT.exists():
        for line in open(OUT, encoding="utf-8"):
            try:
                done_ids.add(json.loads(line)["id"])
            except (ValueError, KeyError):
                pass
    db = sqlite3.connect(r"file:C:/aios/news_collector/news.db?mode=ro", uri=True)
    cur = db.cursor()
    rows = cur.execute(
        "SELECT q.id, q.title, q.bias, q.original_jev FROM jev_review_queue q"
        " WHERE q.review_type='remote_flip_conflict' AND q.status='pending'").fetchall()
    todo = [r for r in rows if r[0] not in done_ids]
    if limit:
        todo = todo[:limit]
    print("目标 %d 条（已判 %d），输出 %s" % (len(todo), len(done_ids), OUT.name))
    ok = fail = 0
    t0 = time.time()
    with open(OUT, "a", encoding="utf-8") as f:
        for i, (qid, title, bias, jev) in enumerate(todo):
            reason = ""
            try:
                o = json.loads(jev or "{}")
                reason = (o.get("reason") or "")[:200]
            except ValueError:
                pass
            user = (
                "第三方盲读裁定。一条新闻的标题与各方判定如下：\n"
                "标题: %s\n主源AI判定: %s（理由: %s）\n"
                "远端模型两次判定结果相反: 一次=agree(认同主源), 一次=disagree(不认同)。\n"
                "请你不看任何一方立场，独立判定该新闻对相关商品/标的的方向影响，"
                "只输出一行 JSON: {\"dir\": \"bull|bear|neutral\", \"why\": \"<=30字\"}"
            ) % ((title or "")[:200], bias or "(无)", reason or "(无)")
            try:
                res = call_cloud({"agent": "INTEL0", "system": SYSTEM,
                                  "purpose": "remote_flip_replay", "user": user})
                f.write(json.dumps({"id": qid, "dir": None, "raw": res["text"][:300],
                                    "binding": res.get("binding"),
                                    "degraded": res.get("degraded"),
                                    "ts": time.strftime("%H:%M:%S")},
                                   ensure_ascii=False) + "\n")
                f.flush()
                ok += 1
            except Exception as exc:  # noqa: BLE001
                f.write(json.dumps({"id": qid, "error": "%s: %s" % (
                    type(exc).__name__, str(exc)[:150])}, ensure_ascii=False) + "\n")
                f.flush()
                fail += 1
            if (i + 1) % 100 == 0:
                print("  进度 %d/%d ok=%d fail=%d 已用 %.0fs" % (
                    i + 1, len(todo), ok, fail, time.time() - t0), flush=True)
    print("完成: ok=%d fail=%d -> %s" % (ok, fail, OUT))


if __name__ == "__main__":
    main()
