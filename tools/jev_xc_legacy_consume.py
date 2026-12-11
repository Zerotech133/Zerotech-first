#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
xc 549 + legacy 200 统一消费落库（INTEL0-PR-20261211-01 WP2/WP3，老田授权链）。

口径（规范 v1.1 §七，判据强度统一）：
  xc（补第二判据=deepseek 盲读后）：
    盲读 == 远端 llm_bias（均 bull/bear 且 != 主源）→ wrong（双独立判据同向反对）
    盲读 == 主源（盲读反对远端，两票冲突）→ uncertain
    盲读 neutral / 与远端不同向 → uncertain
    盲读 error → 不消费留人工
  legacy（WP3 台账）：
    agree → correct（盲读同向佐证维持主源）
    flip → deepseek 第一票 + glm 第二票同向反对主源 → wrong；否则 uncertain
    neutral_drift → uncertain
    error → 留人工

纪律：wrong 只标记进回写待批清单；主源 news.jev 不碰；写前备份全字段；
幂等（只取 status='pending'）；note 证据摘要按黄忠意见拆分双判据记录。
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

REPO = Path(__file__).resolve().parents[1]
WORK = Path(__file__).resolve().parent / "work" / "wp2_xc_legacy_consume"
REVIEWER = "INTEL0-consume:2evidence@8796"

XC_BLIND = Path(__file__).resolve().parent / "work" / "wp2_xc_blind" / "xc_blind_full.jsonl"
REMOTE_JSONL = Path(r"C:\项目\老田的AI助手\tools\work\disagree_cross\disagree_cross_detail_20261211_093618.jsonl")
LEGACY_BLIND = Path(__file__).resolve().parent / "work" / "legacy_preclass" / "preclass_full.jsonl"
FLIP_2ND = Path(__file__).resolve().parent / "work" / "wp2_flip2nd" / "flip_second_vote.jsonl"


def _db_rw():
    import os
    local = REPO / "news_collector" / "news.db"
    env = os.environ.get("JEV_DB", "").strip()
    path = Path(env) if env else (local if local.exists()
                                  else Path(r"C:\aios") / "news_collector" / "news.db")
    return sqlite3.connect(str(path))


def _dirs_from(jsonl_path, key="dir"):
    out = {}
    if not jsonl_path.exists():
        return out
    for line in open(jsonl_path, encoding="utf-8"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if "error" in r:
            continue
        if key == "dir" and "dir" not in r:
            m = re.search(r'\{[^{}]*"dir"[^{}]*\}', r.get("raw") or "")
            if m:
                try:
                    out[r["id"]] = json.loads(m.group(0)).get("dir")
                except ValueError:
                    pass
            continue
        out[r["id"]] = r.get(key)
    return out


def main():
    dry = "--dry-run" in sys.argv[1:]
    blind_xc = _dirs_from(XC_BLIND)
    blind_legacy = _dirs_from(LEGACY_BLIND)  # {id: dir}（raw 解析）
    flip2 = _dirs_from(FLIP_2ND)             # {id: dir}（直接字段）
    remote = _dirs_from(REMOTE_JSONL, key="llm_bias")
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    picks = []  # (id, decision, evidence)
    db = _db_rw()
    try:
        # ── xc 549 ──
        for qid, bias in db.execute(
                "SELECT id, bias FROM jev_review_queue WHERE"
                " review_type='human_cross_disagree' AND status='pending'"
                " ORDER BY id").fetchall():
            nid = qid.split(":", 1)[1]
            b = blind_xc.get(qid) or blind_xc.get(nid)
            r = remote.get(nid)
            if b is None:
                continue  # 盲读 error/未覆盖 → 留人工
            if (b == r and b in ("bull", "bear") and b != bias):
                dec = "wrong"
            else:
                dec = "uncertain"
            ev = ("判据1:远端llm_bias=%s(qwen/R1-32B) | 判据2:异族盲读=%s"
                  "(deepseek-v4-flash@8796) | 差异点:主源%s vs 判据1=%s/判据2=%s | "
                  "主源定位:%s" % (r, b, bias, r, b, qid))
            picks.append((qid, dec, ev))
        # ── legacy 200 ──
        for qid, bias, note in db.execute(
                "SELECT id, bias, note FROM jev_review_queue WHERE"
                " review_type='legacy_manual_queue' AND status='pending'"
                " ORDER BY id").fetchall():
            m = re.search(r"legacy_preclass=(\w+)", note or "")
            tag = m.group(1) if m else None
            if tag == "agree":
                b = blind_legacy.get(qid)
                dec = "correct"
                ev = ("判据1:异族盲读=%s(deepseek-v4-flash@8796)与主源同向 | "
                      "差异点:无(维持) | 主源定位:%s" % (b, qid))
            elif tag == "flip":
                b1 = blind_legacy.get(qid)
                b2 = flip2.get(qid)
                if (b1 == b2 and b1 in ("bull", "bear") and b1 != bias):
                    dec = "wrong"
                else:
                    dec = "uncertain"
                ev = ("判据1:异族盲读=%s(deepseek-v4-flash@8796) | 判据2:第二票=%s"
                      "(glm-5.3@8796) | 差异点:主源%s vs 判据1=%s/判据2=%s | "
                      "主源定位:%s" % (b1, b2, bias, b1, b2, qid))
            elif tag == "neutral_drift":
                b = blind_legacy.get(qid)
                dec = "uncertain"
                ev = ("判据1:异族盲读=%s(deepseek-v4-flash@8796)边界漂移 | "
                      "差异点:主源%s vs 盲读%s | 主源定位:%s" % (b, bias, b, qid))
            else:  # error / 无标记 → 留人工
                continue
            picks.append((qid, dec, ev))
        if dry:
            print("dry-run picks=%d %s" % (len(picks),
                  dict(Counter(p[1] for p in picks))))
            return
        ids = [p[0] for p in picks]
        bak_rows = db.execute(
            "SELECT * FROM jev_review_queue WHERE id IN (%s)" %
            ",".join("?" * len(ids)), ids).fetchall()
        cols = [c[1] for c in db.execute(
            "PRAGMA table_info(jev_review_queue)").fetchall()]
        WORK.mkdir(parents=True, exist_ok=True)
        bak = WORK / ("backup_consume_%s.json" % time.strftime("%Y%m%d_%H%M%S"))
        bak.write_text(json.dumps(
            [dict(zip(cols, r)) for r in bak_rows], ensure_ascii=False, indent=1),
            encoding="utf-8")
        print("备份 %d 行 -> %s" % (len(bak_rows), bak.name))
        wrong_ids = []
        for qid, dec, ev in picks:
            db.execute(
                "UPDATE jev_review_queue SET status='resolved', decision=?,"
                " reviewer=?, reviewed_at=?, note=? WHERE id=? AND status='pending'",
                (dec, REVIEWER, now, " | consume=%s | %s" % (dec, ev), qid))
            if dec == "wrong":
                wrong_ids.append(qid)
        db.commit()
        # wrong 累计进回写待批清单（追加）
        wb_path = WORK.parent / "wp2_pilot" / "writeback_pending.json"
        wb = json.loads(wb_path.read_text(encoding="utf-8")) if wb_path.exists() else {
            "wrong_ids": []}
        wb["wrong_ids"] = sorted(set(wb.get("wrong_ids") or []) | set(wrong_ids))
        wb["updated_at"] = now
        wb["note"] = "wrong 只标记不回写，回写主源须 A0 单独报批"
        wb_path.write_text(json.dumps(wb, ensure_ascii=False, indent=1),
                           encoding="utf-8")
        # 后置核对
        check = Counter()
        for qid in ids:
            row = db.execute("SELECT status, decision FROM jev_review_queue"
                             " WHERE id=?", (qid,)).fetchone()
            check[(row[0], row[1])] += 1
        print("落库 %d 条，后置核对: %s" % (len(ids), dict(check)))
        print("本轮 wrong %d 条，回写待批清单累计 %d 条" % (
            len(wrong_ids), len(wb["wrong_ids"])))
    finally:
        db.close()


if __name__ == "__main__":
    main()
