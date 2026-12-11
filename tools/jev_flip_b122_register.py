#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
2026-12-11 INTEL0：真翻转 149 的 B 类 122 条补入人工队列（老田「按你的计划实施」授权）。

背景：三方交叉明细（disagree_cross_detail_20261211_093618）中，
主源与远端均为方向且相反的「真翻转」共 149 条，分布 B122/A17/X6/U4。
A17+X6 已随 X/A 入队并标 critical_flip；本脚本补齐 B 类 122 条
（此前 B 类按「主源有理」未入队——但真翻转子集不适用该豁免，
方向性冲突一律人工，不因类别豁免）。U4 维持 defect 记录不重复入队。

口径：复用 xc 登记器——review_type='human_cross_disagree'、id 前缀 'xc:'
（queue.id 全局主键，源 news id 已被 ai_remote_review 行占用）、
direction_conflict=1、note 记 src_id/类别/两侧方向/T 方向/critical_flip/SLA。

安全纪律：写库前备份 queue 表；只 INSERT 新行；幂等（id 已存在即跳过，
含任何 review_type——id 是全局主键）；写后逐条核对。

用法：python jev_flip_b122_register.py            # 执行
      python jev_flip_b122_register.py --dry-run  # 预检
"""
from __future__ import annotations

import json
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

DETAIL = Path(r"C:\项目\老田的AI助手\tools\work\disagree_cross"
              r"\disagree_cross_detail_20261211_093618.jsonl")
BACKUP_DIR = Path(r"C:\项目\_vault\patches\dbbackup")
RT = "human_cross_disagree"
NOW = time.strftime("%Y-%m-%d %H:%M:%S")
SLA_DEADLINE = time.strftime("%Y-%m-%d",
                             time.localtime(time.time() + 7 * 86400))
SLA_NOTE = (f"SLA=7天(至{SLA_DEADLINE})；B类真翻转=方向性冲突一律人工"
            "（不因B类豁免）；逾期升级A0例会")
EXPECT_N = 122


def load_b_flips():
    out = []
    for line in open(DETAIL, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        o = json.loads(line)
        if o.get("cat") != "B":
            continue
        if o.get("main_bias") in ("bull", "bear") \
                and o.get("llm_bias") in ("bull", "bear") \
                and o["main_bias"] != o["llm_bias"]:
            out.append(o)
    return out


def main():
    dry = "--dry-run" in sys.argv
    flips = load_b_flips()
    print("B 类真翻转: %d 条（期望 %d）" % (len(flips), EXPECT_N))
    assert len(flips) == EXPECT_N, "明细口径漂移: %d != %d" % (len(flips), EXPECT_N)

    conn = sqlite3.connect(str(DB))
    conn.execute("PRAGMA busy_timeout=5000")
    cur = conn.cursor()

    qids = ["xc:" + r["id"] for r in flips]
    have = set()
    for i in range(0, len(qids), 500):
        ch = qids[i:i + 500]
        have |= {r[0] for r in cur.execute(
            "SELECT id FROM jev_review_queue WHERE id IN (%s)"
            % ",".join("?" * len(ch)), ch)}
    new = [(r, "xc:" + r["id"]) for r in flips if ("xc:" + r["id"]) not in have]
    print("幂等预检: 已存在 %d / 待写 %d" % (len(have), len(new)))
    if dry:
        print("(dry-run，不写库)")
        return

    if new:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        qrows = cur.execute("SELECT * FROM jev_review_queue").fetchall()
        cols = [r[1] for r in cur.execute("PRAGMA table_info(jev_review_queue)")]
        fp = BACKUP_DIR / ("jev_review_queue_bak_%s.jsonl" % stamp)
        with open(fp, "w", encoding="utf-8") as f:
            for r in qrows:
                f.write(json.dumps(dict(zip(cols, r)), ensure_ascii=False,
                                   default=str) + "\n")
        print("备份: queue %d 行 -> %s" % (len(qrows), fp.name))

    ins = 0
    skip_news = []
    for r, qid in new:
        row = cur.execute("SELECT title, stocks, jev FROM news WHERE id=?",
                          [r["id"]]).fetchone()
        if row is None:
            skip_news.append(r["id"])
            continue
        title, stocks, jev_txt = row
        conf = bias = None
        try:
            j = json.loads(jev_txt) if jev_txt else {}
            conf = j.get("model_conf", j.get("conf"))
            bias = j.get("bias")
        except ValueError:
            pass
        cur.execute(
            "INSERT INTO jev_review_queue"
            " (id, queued_at, conf, bias, title, stocks, original_jev, status,"
            "  review_type, direction_conflict, note)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, 1, ?)",
            (qid, NOW, conf, bias, title, stocks, jev_txt, RT,
             "src_id=%s | B真翻转 | 主源:%s 远端:%s T:%s | %s"
             " |critical_flip(真翻转 %s->%s) | %s"
             % (r["id"], r["main_bias"], r["llm_bias"], r.get("t_dir") or "None",
                (r.get("why") or "")[:70], r["main_bias"], r["llm_bias"],
                SLA_NOTE)))
        ins += cur.rowcount
    conn.commit()

    # 写后逐条核对
    miss = []
    for i in range(0, len(qids), 500):
        ch = qids[i:i + 500]
        got = {x[0] for x in cur.execute(
            "SELECT id FROM jev_review_queue WHERE id IN (%s)"
            % ",".join("?" * len(ch)), ch)}
        miss.extend(x for x in ch if x not in got)
    print("落库: +%d (news 缺失跳过 %d)；逐条核对缺失 %d" %
          (ins, len(skip_news), len(miss)))
    if skip_news:
        print("!! news 无此 id:", skip_news[:5])
    if miss:
        print("!! 队列缺失抽查:", miss[:5])
        sys.exit(1)
    print("OK: B122 已入人工队列（xc: 前缀，critical_flip + SLA 已写入 note）")


if __name__ == "__main__":
    main()
