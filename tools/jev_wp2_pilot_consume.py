#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
WP2 试运行消费（INTEL0-PR-20261211-01，关羽 ACK v1.1 后执行④）。

抽样 20 条跑通「取件→复核→落 decision→抽检」闭环：
  - fc hard_flip 10：双独立判据同向反对主源（远端批间冲突 llm_bias=qwen/R1-32B
    + 异族盲读=deepseek-v4-flash@8796，均 != 主源且同向）→ wrong；
    不同向/证据缺失 → uncertain；
  - xc 10（A5/B3/X2）：单判据强度不足（规范 §七，关羽意见采纳）→ 全 uncertain。

纪律：wrong 只标记进回写待批清单（tools/work/wp2_pilot/writeback_pending.json），
     主源 news.jev 不碰；写前备份 20 行全字段；幂等（只取 status='pending'）；
     note 证据摘要含最小三字段（判据来源/差异点/主源定位，关羽意见①）。
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
import re
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

REPO = Path(__file__).resolve().parents[1]
WORK = Path(__file__).resolve().parent / "work" / "wp2_pilot"
REVIEWER = "INTEL0-pilot:deepseek-v4-flash@8796"

BLIND_JSONL = Path(__file__).resolve().parent / "work" / "flip_replay" / "replay_full.jsonl"
REMOTE_JSONL = Path(r"C:\项目\老田的AI助手\tools\work\disagree_cross\disagree_cross_detail_20261211_093618.jsonl")


def _default_db() -> Path:
    import os
    env = os.environ.get("JEV_DB", "").strip()
    if env:
        return Path(env)
    local = REPO / "news_collector" / "news.db"
    if local.exists():
        return local
    return Path(r"C:\aios") / "news_collector" / "news.db"


def _blind_dirs() -> dict:
    out = {}
    for line in open(BLIND_JSONL, encoding="utf-8"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if "error" in r:
            continue
        m = re.search(r'\{[^{}]*"dir"[^{}]*\}', r.get("raw") or "")
        if m:
            try:
                out[r["id"]] = json.loads(m.group(0)).get("dir")
            except ValueError:
                pass
    return out


def _remote_dirs() -> dict:
    out = {}
    for line in open(REMOTE_JSONL, encoding="utf-8"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        out[r["id"]] = r.get("llm_bias")
    return out


def _db():
    return sqlite3.connect(str(_default_db()))


def pick_and_consume(dry=False, full_fc=False):
    blind = _blind_dirs()
    remote = _remote_dirs()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    picks = []  # (id, decision, evidence)
    db = _db()
    try:
        # fc：试运行取 10 条 hard_flip；--full-fc 取全部剩余 fc（hard_flip/boundary，
        # replay_error 留人工不消费——规范 §七）
        fc_where = ("review_type='remote_flip_conflict' AND status='pending'"
                    + ("" if full_fc else " AND note LIKE '%hard_flip%'"))
        for qid, bias, note in db.execute(
                "SELECT id, bias, note FROM jev_review_queue WHERE %s"
                " ORDER BY id%s" % (fc_where, "" if full_fc else " LIMIT 10")).fetchall():
            nid = qid.split(":", 1)[1] if ":" in qid else qid
            bdir = blind.get(qid) or blind.get(nid)
            rdir = remote.get(nid)
            if (bdir and rdir and bdir == rdir and bdir in ("bull", "bear")
                    and bdir != bias):
                dec = "wrong"
            elif bdir in ("bull", "bear") and bdir != bias:
                dec = "uncertain"  # 盲读反对但与远端不同向（判据不同向）
            elif bdir and bdir != bias:
                dec = "uncertain"  # 边界漂移
            else:
                dec = None  # 无有效盲读（replay_error）→ 不消费留人工
            if dec is None:
                continue
            ev = ("判据来源:远端批间冲突llm_bias=%s(qwen/R1-32B)+异族盲读=%s"
                  "(deepseek-v4-flash@8796); 差异点:主源%s vs 盲读%s/远端%s; "
                  "主源定位:%s" % (rdir, bdir, bias, bdir, rdir, qid))
            picks.append((qid, dec, ev))
        if not full_fc:
            # xc 10: A5 B3 X2（仅试运行批；xc 真消费按 WP2 节奏每周 100 另批）
            for cat, n in (("A", 5), ("B", 3), ("X", 2)):
                rows = db.execute(
                    "SELECT id, bias, note FROM jev_review_queue WHERE"
                    " review_type='human_cross_disagree' AND status='pending'"
                    " AND note LIKE ? ORDER BY id LIMIT ?",
                    ("%%| %s |%%" % cat if cat != "B" else "%B真翻转%", n)).fetchall()
                for qid, bias, note in rows:
                    ev = ("判据来源:远端单判据(规范§七判据强度不足双独立,关羽意见采纳); "
                          "差异点:主源%s,类别%s待人工/补盲读; 主源定位:%s" % (
                              bias, cat, qid))
                    picks.append((qid, "uncertain", ev))
        if dry:
            from collections import Counter
            print("dry-run picks=%d %s" % (len(picks),
                  dict(Counter(p[1] for p in picks))))
            for qid, dec, _ev in picks:
                print(" ", qid, "->", dec)
            return
        # 备份
        WORK.mkdir(parents=True, exist_ok=True)
        ids = [p[0] for p in picks]
        bak_rows = db.execute(
            "SELECT * FROM jev_review_queue WHERE id IN (%s)" %
            ",".join("?" * len(ids)), ids).fetchall()
        cols = [c[1] for c in db.execute(
            "PRAGMA table_info(jev_review_queue)").fetchall()]
        bak = WORK / ("backup_pilot_%s.json" % time.strftime("%Y%m%d_%H%M%S"))
        bak.write_text(json.dumps(
            [dict(zip(cols, r)) for r in bak_rows], ensure_ascii=False, indent=1),
            encoding="utf-8")
        print("备份 %d 行 -> %s" % (len(bak_rows), bak.name))
        # 落 decision
        wrong_ids = []
        for qid, dec, ev in picks:
            db.execute(
                "UPDATE jev_review_queue SET status='resolved', decision=?,"
                " reviewer=?, reviewed_at=?, note=? WHERE id=? AND status='pending'",
                (dec, REVIEWER, now,
                 " | pilot_decision=%s | 证据:%s" % (dec, ev), qid))
            if dec == "wrong":
                wrong_ids.append(qid)
        db.commit()
        # 回写待批清单
        (WORK / "writeback_pending.json").write_text(json.dumps(
            {"date": now, "wrong_ids": wrong_ids,
             "note": "wrong 只标记不回写，回写主源须 A0 单独报批"},
            ensure_ascii=False, indent=1), encoding="utf-8")
        # 后置核对
        from collections import Counter
        check = Counter()
        for qid in ids:
            row = db.execute(
                "SELECT status, decision, reviewer FROM jev_review_queue"
                " WHERE id=?", (qid,)).fetchone()
            check[(row[0], row[1])] += 1
        print("落库 %d 条，后置核对: %s" % (len(ids), dict(check)))
        print("wrong(回写待批) %d 条: %s" % (len(wrong_ids), wrong_ids))
    finally:
        db.close()


def main():
    argv = sys.argv[1:]
    dry = "--dry-run" in argv
    full_fc = "--full-fc" in argv
    pick_and_consume(dry=dry, full_fc=full_fc)


if __name__ == "__main__":
    main()
