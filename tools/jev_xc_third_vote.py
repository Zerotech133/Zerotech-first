# -*- coding: utf-8 -*-
"""xc 53 条第三票（INTEL0-PR-20261211-01，老田「执行 xc 53」授权）。

决议（五角色会议 C）：xc 53 维持标记，待第三票（第三模型族）后另开单再议。
第三票唯一正解 = glm-5.3@8796（判据1=qwen/R1-32B 远端批间复核、判据2=
deepseek-v4-flash 盲读，glm 与两族均异源）。binding 非 glm 即无效票（防
降级链与判据2 同源假独立——判例 47/47 拦截同款）。

表决规则（先定死）：
- 三票同向反对主源 → wrong 维持 + council_upgrade=writeback_candidate
  （回写候选，另开单呈 A0 裁决，本脚本不回写）；
- 第三票与双票不同向或 neutral → 降 uncertain（关羽「共享先验」风险逻辑）；
- 第三票无效/失败 → 维持 wrong 原状（无新证据不动判定），留痕。

用法：vote 阶段只产票不写库；consume --dry-run / consume 落库。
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

WORK = Path(__file__).resolve().parent / "work" / "wp2_xc_3rd"
JSONL = WORK / "xc_third_vote.jsonl"
SYSTEM = "你是独立的第三方判定席，只输出要求的一行 JSON，不解释。"
WB_TAG = "INTEL0-PR-20261211-01-council-C-3rd"


def _db():
    repo = Path(__file__).resolve().parents[1]
    env = os.environ.get("JEV_DB", "").strip()
    path = Path(env) if env else (repo / "news_collector" / "news.db")
    if not path.exists():
        path = Path(r"C:\aios") / "news_collector" / "news.db"
    uri = "file:%s?mode=ro" % path.as_posix()
    if "consume" in sys.argv[1:] and "--dry-run" not in sys.argv[1:]:
        uri = uri.replace("mode=ro", "mode=rw")
    return sqlite3.connect(uri, uri=True)


def xc_wrong_rows(db):
    rows = db.execute(
        "SELECT id, bias, note, title FROM jev_review_queue WHERE"
        " status='resolved' AND decision='wrong' AND"
        " review_type='human_cross_disagree' ORDER BY id").fetchall()
    out = []
    for qid, bias, note, title in rows:
        m1 = re.search(r"判据1:远端llm_bias=(\w+)", note or "")
        m2 = re.search(r"判据2:异族盲读=(\w+)", note or "")
        assert m1 and m2, "双票留痕缺失: %s" % qid
        out.append((qid, bias, m1.group(1), m2.group(1), title))
    return out


def vote():
    WORK.mkdir(parents=True, exist_ok=True)
    done = set()
    if JSONL.exists():
        for line in open(JSONL, encoding="utf-8"):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            # 只把成功票记为已判；error 行留在 todo 里可重试（glm 恢复后补票）
            if "dir" in r:
                done.add(r["id"])
    db = _db()
    rows = xc_wrong_rows(db)
    db.close()
    todo = [r for r in rows if r[0] not in done]
    print("xc 第三票目标 %d 条（已判 %d）" % (len(todo), len(done)))
    ok = fail = 0
    t0 = time.time()
    with open(JSONL, "a", encoding="utf-8") as f:
        for i, (qid, bias, d1, d2, title) in enumerate(todo):
            user = (
                "第三方盲读裁定。一条新闻的标题与主源判定如下：\n"
                "标题: %s\n主源AI判定: %s\n"
                "此前两批异族模型判定与主源方向相反。请你不看任何一方立场，"
                "独立判定该新闻对相关商品/标的的方向影响，"
                "只输出一行 JSON: {\"dir\": \"bull|bear|neutral\", \"why\": \"<=30字\"}"
            ) % ((title or "")[:200], bias or "(无)")
            try:
                res = call_cloud({"agent": "INTEL0", "system": SYSTEM,
                                  "purpose": "xc_third_vote", "user": user})
                binding = str(res.get("binding") or "")
                m = re.search(r'\{[^{}]*"dir"[^{}]*\}', res.get("text") or "")
                d = json.loads(m.group(0)).get("dir") if m else None
                if not binding.startswith("glm"):
                    f.write(json.dumps({"id": qid, "error": "binding_degraded:%s" % binding},
                                       ensure_ascii=False) + "\n")
                    fail += 1
                else:
                    f.write(json.dumps({"id": qid, "dir": d, "binding": binding,
                                        "ts": time.strftime("%H:%M:%S")},
                                       ensure_ascii=False) + "\n")
                    ok += 1
            except Exception as exc:  # noqa: BLE001
                f.write(json.dumps({"id": qid, "error": "%s: %s" % (
                    type(exc).__name__, str(exc)[:150])}, ensure_ascii=False) + "\n")
                fail += 1
            f.flush()
            if (i + 1) % 10 == 0:
                print("  进度 %d/%d ok=%d fail=%d 已用 %.0fs" % (
                    i + 1, len(todo), ok, fail, time.time() - t0), flush=True)
    print("第三票完成: ok=%d fail=%d -> %s" % (ok, fail, JSONL))


def consume():
    votes = {}
    for line in open(JSONL, encoding="utf-8"):
        r = json.loads(line)
        if "dir" in r:
            votes[r["id"]] = r["dir"]
    db = _db()
    rows = xc_wrong_rows(db)
    db.close()
    plan = []  # (qid, new_decision, note_append)
    for qid, bias, d1, d2, _title in rows:
        v3 = votes.get(qid)
        if v3 is None:
            plan.append((qid, "wrong", "| 第三票:无效(留痕缺失) 维持wrong原状"))
        elif v3 == d1 == d2 and v3 in ("bull", "bear") and v3 != bias:
            plan.append((qid, "wrong", "| 第三票:glm-5.3=%s 三票同向 council_upgrade=writeback_candidate(回写候选另开单呈A0)" % v3))
        else:
            plan.append((qid, "uncertain",
                         "| 第三票:glm-5.3=%s 与双票(%s/%s)不同向→降uncertain(共享先验风险)" % (v3, d1, d2)))
    from collections import Counter
    print("表决计划:", dict(Counter(p[1] for p in plan)),
          "| 候选:", sum(1 for p in plan if "writeback_candidate" in p[2]),
          "| 降级:", sum(1 for p in plan if p[1] == "uncertain"))
    if "--dry-run" in sys.argv[1:]:
        return
    db = _db()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    n = 0
    for qid, dec, extra in plan:
        cur = db.execute(
            "UPDATE jev_review_queue SET decision=?, note=note||?, updated_at=?"
            " WHERE id=? AND status='resolved' AND decision='wrong'"
            " AND note NOT LIKE '%第三票:%'",
            (dec, extra, now, qid))
        n += int(cur.rowcount or 0)
    db.commit()
    db.close()
    print("落库 %d/%d 条" % (n, len(plan)))


if __name__ == "__main__":
    if "vote" in sys.argv[1:]:
        vote()
    elif "consume" in sys.argv[1:]:
        consume()
    else:
        print(__doc__)
