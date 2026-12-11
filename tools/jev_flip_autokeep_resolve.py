#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
2026-12-11 INTEL0：fc auto_keep 1,035 条批量 resolve（老田回贴授权「执行①」）。

消费动作：按 jev_flip_triage.py 打的 auto_keep 标记，把「盲读与主源一致或仅
边界漂移」的 fc 行一次性 resolve——**维持主源判定，不改 news 主源**。

decision 口径（与既有 correct/uncertain/wrong 体系对齐，不失真分档）：
- correct（947）：盲读方向与主源严格同向（含 neutral/neutral）；
- uncertain（88）：盲读未给同向方向（bear→neutral 49 / neutral→bull 30 /
  neutral→bear 9），维持主源但如实标注不确定。
reviewer = 'INTEL0-batch:deepseek-v4-flash@8796'（异族盲读来源可追溯）。

安全纪律：写前备份 fc 行；只 UPDATE status='pending' 且带 auto_keep 标记的
fc 行（幂等）；分布断言 correct=947/uncertain=88；写后查库逐类核对；
不信任退出码。

用法：python jev_flip_autokeep_resolve.py            # 执行
      python jev_flip_autokeep_resolve.py --dry-run  # 预检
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

try:
    from jev_backup_paths import default_db
    DB = default_db()
except ImportError:
    DB = Path(r"C:\aios\news_collector\news.db")

REPLAY = Path(__file__).resolve().parent / "work" / "flip_replay" / "replay_full.jsonl"
BACKUP_DIR = Path(r"C:\项目\_vault\patches\dbbackup")
RT = "remote_flip_conflict"
REVIEWER = "INTEL0-batch:deepseek-v4-flash@8796"
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
EXPECT = {"correct": 947, "uncertain": 88}


def parse_dir(raw: str):
    m = re.search(r'\{[^{}]*"dir"[^{}]*\}', raw or "")
    if not m:
        return None
    try:
        return json.loads(m.group(0)).get("dir")
    except ValueError:
        return None


def load_replay():
    out = {}
    for line in open(REPLAY, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        o = json.loads(line)
        if "error" not in o:
            out[o["id"]] = parse_dir(o.get("raw"))
    return out


def main():
    dry = "--dry-run" in sys.argv
    replay = load_replay()
    conn = sqlite3.connect(str(DB))
    conn.execute("PRAGMA busy_timeout=5000")
    cur = conn.cursor()

    rows = cur.execute(
        "SELECT id, bias FROM jev_review_queue"
        " WHERE review_type=? AND status='pending' AND note LIKE ?",
        [RT, "%auto_keep%"]).fetchall()
    print("auto_keep 且 pending: %d 条" % len(rows))

    plan = []
    for qid, bias in rows:
        blind = replay.get(qid)
        if bias == blind:            # 严格同向（含 neutral/neutral）
            decision = "correct"
        else:                        # bear→neutral / neutral→bull / neutral→bear
            decision = "uncertain"
        plan.append((qid, decision))
    dist = {}
    for _q, d in plan:
        dist[d] = dist.get(d, 0) + 1
    print("decision 分布: %s（期望 %s）" % (dist, EXPECT))
    if dry:
        print("(dry-run，不写库)")
        return

    assert dist == EXPECT, "分布与授权口径不符: %s" % dist

    stamp = time.strftime("%Y%m%d_%H%M%S")
    qrows = cur.execute("SELECT * FROM jev_review_queue WHERE review_type=?",
                        [RT]).fetchall()
    cols = [r[1] for r in cur.execute("PRAGMA table_info(jev_review_queue)")]
    fp = BACKUP_DIR / ("jev_review_queue_fc_bak_%s.jsonl" % stamp)
    with open(fp, "w", encoding="utf-8") as f:
        for r in qrows:
            f.write(json.dumps(dict(zip(cols, r)), ensure_ascii=False,
                               default=str) + "\n")
    print("备份: fc %d 行 -> %s" % (len(qrows), fp.name))

    upd = 0
    for qid, decision in plan:
        cur.execute(
            "UPDATE jev_review_queue SET status='resolved', decision=?,"
            " reviewer=?, reviewed_at=?"
            " WHERE id=? AND review_type=? AND status='pending'",
            (decision, REVIEWER, NOW, qid, RT))
        upd += cur.rowcount
    conn.commit()

    # 写后核对（不信任退出码）
    got = cur.execute(
        "SELECT decision, COUNT(*) FROM jev_review_queue"
        " WHERE review_type=? AND reviewer=? GROUP BY 1",
        [RT, REVIEWER]).fetchall()
    pend_left = cur.execute(
        "SELECT COUNT(*) FROM jev_review_queue"
        " WHERE review_type=? AND status='pending'", [RT]).fetchone()[0]
    gd = dict(got)
    print("落库: UPDATE %d 行；后置核对 %s；fc 剩余 pending %d（期望 354）"
          % (upd, gd, pend_left))
    ok = (gd == EXPECT and pend_left == 354 and upd == sum(EXPECT.values()))
    print("OK" if ok else "!! 存在缺口，须核查")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
