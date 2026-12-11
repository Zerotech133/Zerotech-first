#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
legacy flip 47 第二票盲读（INTEL0-PR-20261211-01 WP3+WP2，老田授权「flip 47 重点」）。

对 legacy_manual_queue 中 legacy_preclass=flip 的行（第一票=deepseek-v4-flash
盲读反对主源）补第二票：glm-5.3@8796（与 deepseek/远端 qwen 均异族）。
双票同向反对主源 → 消费时可落 wrong（规范 §七 双独立判据）；否则 uncertain。

纪律：binding 校验必须 glm 系（防降级链 fallback 到 deepseek 与第一票同源——
降级票无效记 error）；只产判据不写库。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

from hq_cloud_think import call_cloud  # noqa: E402

WORK = Path(__file__).resolve().parent / "work" / "wp2_flip2nd"
JSONL = WORK / "flip_second_vote.jsonl"
SYSTEM = "你是独立的第三方判定席，只输出要求的一行 JSON，不解释。"


def _db():
    repo = Path(__file__).resolve().parents[1]
    local = repo / "news_collector" / "news.db"
    env = os.environ.get("JEV_DB", "").strip()
    path = Path(env) if env else (local if local.exists()
                                  else Path(r"C:\aios") / "news_collector" / "news.db")
    return sqlite3.connect("file:%s?mode=ro" % path.as_posix(), uri=True)


def main():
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
            "SELECT id, bias, title FROM jev_review_queue WHERE"
            " review_type='legacy_manual_queue' AND status='pending'"
            " AND note LIKE '%legacy_preclass=flip%' ORDER BY id").fetchall()
    finally:
        db.close()
    todo = [r for r in rows if r[0] not in done]
    print("flip 第二票目标 %d 条（已判 %d）" % (len(todo), len(done)))
    ok = fail = 0
    t0 = time.time()
    with open(JSONL, "a", encoding="utf-8") as f:
        for i, (qid, bias, title) in enumerate(todo):
            user = (
                "第三方盲读裁定。一条新闻的标题与主源判定如下：\n"
                "标题: %s\n主源AI判定: %s\n"
                "此前一批异族模型判定与主源方向相反。请你不看任何一方立场，"
                "独立判定该新闻对相关商品/标的的方向影响，"
                "只输出一行 JSON: {\"dir\": \"bull|bear|neutral\", \"why\": \"<=30字\"}"
            ) % ((title or "")[:200], bias or "(无)")
            try:
                res = call_cloud({"agent": "INTEL0", "system": SYSTEM,
                                  "purpose": "flip_second_vote", "user": user})
                binding = str(res.get("binding") or "")
                raw = res.get("text") or ""
                m = re.search(r'\{[^{}]*"dir"[^{}]*\}', raw)
                d = json.loads(m.group(0)).get("dir") if m else None
                if not binding.startswith("glm"):
                    # 降级链 fallback 到非 glm（与第一票 deepseek 同源）→ 票无效
                    f.write(json.dumps({"id": qid, "error": "binding_degraded:%s" % binding},
                                       ensure_ascii=False) + "\n")
                    fail += 1
                else:
                    f.write(json.dumps({"id": qid, "dir": d,
                                        "binding": binding,
                                        "ts": time.strftime("%H:%M:%S")},
                                       ensure_ascii=False) + "\n")
                    ok += 1
            except Exception as exc:  # noqa: BLE001
                f.write(json.dumps({"id": qid, "error": "%s: %s" % (
                    type(exc).__name__, str(exc)[:150])}, ensure_ascii=False) + "\n")
                fail += 1
            f.flush()
            if (i + 1) % 20 == 0:
                print("  进度 %d/%d ok=%d fail=%d 已用 %.0fs" % (
                    i + 1, len(todo), ok, fail, time.time() - t0), flush=True)
    print("第二票完成: ok=%d fail=%d -> %s" % (ok, fail, JSONL))


if __name__ == "__main__":
    main()
