#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
2026-12-11 INTEL0：老田回贴授权三件事的登记落地（只动 INTEL0 自建行/新行，不改主源）。

1. R1 冲突标记：done.jsonl 回源，同 id 批间双判且 agree 相反的 1,389 个 id
   写入 jev_review_queue，review_type='remote_flip_conflict'，id 前缀 'fc:'，
   note 记两侧判定值与来源文件。幂等：fc: 行已存在则跳过。
2. direction_conflict 语义修正：2 条已升级 B 硬证据的库存语境样本
   (sina:5149391 / sina:5175969) 的 xc: 行 direction_conflict 1→0，
   UPDATE 前后 count 断言（前后各 count=0 才算过）。
3. critical_flip 标记：入队 xc: 行中真翻转（main/llm 均方向且相反）23 条
   note 追加 '|critical_flip'，count 断言 23。★149 真翻转实际分布
   A17/B122/U4/X6——B122 不在队列，入队属扩大范围待老田示下，本脚本不动。

安全纪律：写库前备份 queue 表；只 INSERT 新行 / UPDATE INTEL0 自建 xc:/fc: 行；
写后查库逐条核对；活库口径禁全表指纹。
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

try:
    from jev_backup_paths import default_db
    DB = default_db()
except ImportError:
    DB = Path(r"C:\aios\news_collector\news.db")

DONE_DIR = Path(r"C:/Users/t/WorkBuddy/2026-11-05-02-38-30/work/jev_remote/delivered/done_arch")
DETAIL = Path(r"C:\项目\老田的AI助手\tools\work\disagree_cross\disagree_cross_detail_20261211_093618.jsonl")
BACKUP_DIR = Path(r"C:\项目\_vault\patches\dbbackup")
NOW = time.strftime("%Y-%m-%d %H:%M:%S")


def load_conflicts():
    per_file = defaultdict(dict)
    for fp in sorted(DONE_DIR.glob("*.done.jsonl")):
        name = fp.name
        for line in open(fp, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get("judge") == "ok" and o.get("id"):
                per_file[o["id"]][name] = bool(o.get("agree"))
    conflicts = {}
    for nid, vals in per_file.items():
        if len(set(vals.values())) > 1:
            conflicts[nid] = vals
    return conflicts


def load_flip_in_queue():
    rows = [json.loads(l) for l in open(DETAIL, encoding="utf-8")]
    return [r for r in rows if r["cat"] in ("A", "X")
            and r["main_bias"] in ("bull", "bear") and r["llm_bias"] in ("bull", "bear")
            and r["main_bias"] != r["llm_bias"]]


def main():
    dry = "--dry-run" in sys.argv
    conflicts = load_conflicts()
    flips = load_flip_in_queue()
    print("冲突 id: %d / 真翻转在队(A/X): %d" % (len(conflicts), len(flips)))

    conn = sqlite3.connect(str(DB))
    conn.execute("PRAGMA busy_timeout=5000")
    cur = conn.cursor()

    fc_ids = ["fc:" + nid for nid in conflicts]
    have_fc = set()
    for i in range(0, len(fc_ids), 500):
        ch = fc_ids[i:i + 500]
        have_fc |= {r[0] for r in cur.execute(
            "SELECT id FROM jev_review_queue WHERE review_type='remote_flip_conflict' AND id IN (%s)"
            % ",".join("?" * len(ch)), ch)}
    new_fc = [(nid, files) for nid, files in conflicts.items() if ("fc:" + nid) not in have_fc]
    print("fc: 已有 %d / 待写 %d" % (len(have_fc), len(new_fc)))

    # 语义修正核查（关羽 R5）：2 条已升级 B 的库存语境样本不应有任何 direction_conflict=1
    # 的队列行。实测（2026-12-11）入队明细已是修正后 093618，B 类未入队 ⇒ 天然满足，
    # 无需 UPDATE；此断言防将来有人以旧明细重跑入队造成漂移。
    fix_ids = ["sina:5149391", "sina:5175969"]
    ph = ",".join("?" * len(fix_ids))
    bad = cur.execute(
        "SELECT COUNT(*) FROM jev_review_queue WHERE direction_conflict=1 AND id IN (%s)" % ph,
        fix_ids).fetchone()[0]
    print("语义核查: 升级成员 direction_conflict=1 的行 = %d (期望 0)" % bad)
    flip_ids = ["xc:" + r["id"] for r in flips]
    ph2 = ",".join("?" * len(flip_ids))
    pre_flip = cur.execute(
        "SELECT COUNT(*) FROM jev_review_queue WHERE id IN (%s)"
        " AND note NOT LIKE '%%critical_flip%%'" % ph2, flip_ids).fetchone()[0]
    print("critical_flip 待标记(未标记现存量) = %d (期望 23)" % pre_flip)
    if dry:
        print("(dry-run，不写库)")
        return

    assert bad == 0, "语义核查失败: 升级成员存在 direction_conflict=1 行 %d" % bad
    # 幂等态允许：0=上一轮已标完（判例：核对段崩溃≠事务未 commit），23=首轮
    assert pre_flip in (0, 23), "critical_flip 前置断言失败: %d" % pre_flip

    # 备份 queue 表
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    rows = cur.execute("SELECT * FROM jev_review_queue").fetchall()
    cols = [r[1] for r in cur.execute("PRAGMA table_info(jev_review_queue)")]
    fp = BACKUP_DIR / ("jev_review_queue_bak_%s.jsonl" % stamp)
    with open(fp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(dict(zip(cols, r)), ensure_ascii=False, default=str) + "\n")
    print("备份: %d 行 -> %s" % (len(rows), fp.name))

    # 1) fc: 冲突行（只 INSERT 新行；news 侧补 title/conf/bias）
    ins = 0
    for nid, files in new_fc:
        sides = ";".join("%s=%s" % (f[:24], "disagree" if v else "agree") for f, v in sorted(files.items()))
        row = cur.execute("SELECT title, stocks, jev FROM news WHERE id=?", [nid]).fetchone()
        title, stocks, jev_txt = row if row else (None, None, None)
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
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', 'remote_flip_conflict', 1, ?)",
            ("fc:" + nid, NOW, conf, bias, title, stocks, jev_txt,
             "远端批间双判相反(取值随机) | %s | %s" % (sides[:150],
             "远端复核R1-P0(关羽GY-A01)")))
        ins += cur.rowcount

    # 2) direction_conflict 语义：天然满足（升级成员无队列行），仅保留断言见上

    # 3) critical_flip 标记（只动 xc: 自建行 note）
    marked = 0
    for qid, r in zip(flip_ids, flips):
        cur.execute(
            "UPDATE jev_review_queue SET note = note || ? "
            "WHERE id=? AND note NOT LIKE '%critical_flip%'",
            (" |critical_flip(真翻转 %s->%s)" % (r["main_bias"], r["llm_bias"]), qid))
        marked += cur.rowcount

    conn.commit()

    # 写后逐条核对
    got_fc = 0
    for i in range(0, len(fc_ids), 500):
        ch = fc_ids[i:i + 500]
        got_fc += cur.execute(
            "SELECT COUNT(*) FROM jev_review_queue WHERE review_type='remote_flip_conflict' AND id IN (%s)"
            % ",".join("?" * len(ch)), ch).fetchone()[0]
    post_flip = cur.execute(
        "SELECT COUNT(*) FROM jev_review_queue WHERE id IN (%s) AND note LIKE '%%critical_flip%%'" % ph2,
        flip_ids).fetchone()[0]
    print("落库: fc 冲突行 +%d (在库 %d/%d)" % (ins, got_fc, len(fc_ids)))
    print("critical_flip: 标记 %d 条, 后置核对 %d/23" % (marked, post_flip))
    ok = (got_fc == len(fc_ids) and post_flip == 23)
    print("OK" if ok else "!! 存在缺口，须核查")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
