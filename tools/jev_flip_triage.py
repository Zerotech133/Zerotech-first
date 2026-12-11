#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
2026-12-11 INTEL0：fc 1,389 按异族盲读重放统计分流（老田「按你的计划实施」授权）。

依据 replay_full.jsonl（deepseek-v4-flash 第三方盲读，与远端 qwen/R1 异族），
给 jev_review_queue 的 remote_flip_conflict 行 note 追加分流标记（**只改 note，
不动 status/review_type/主源**，消费方按标记批量处置）：

- hard_flip（盲读方向与主源相反，实测 75）：留人工，最高优先；
- boundary_bull_neutral（主源 bull、盲读 neutral，实测 261）：留人工，
  这批处于方向边界——正是远端双判采样抖动的根源；
- replay_error（盲读失败，实测 18）：留人工重放或直接人工判；
- auto_keep（其余，实测 1,035）：盲读与主源一致或仅边界漂移，
  建议批量维持主源（消费方可按此标记一次性 resolve）。

安全纪律：写库前备份 queue 表（jsonl→vault）；只 UPDATE fc 行的 note；
幂等（含标记即跳过）；写后逐类核对 count，不信任退出码。

用法：python jev_flip_triage.py            # 执行
      python jev_flip_triage.py --dry-run  # 预检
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
NOW = time.strftime("%Y-%m-%d %H:%M:%S")

EXPECT = {"hard_flip": 75, "boundary_bull_neutral": 261,
          "replay_error": 18, "auto_keep": 1035}


def parse_dir(raw: str):
    """与统计口径一致的盲读方向解析（JSON 可能被包裹在正文里）。"""
    m = re.search(r'\{[^{}]*"dir"[^{}]*\}', raw or "")
    if not m:
        return None
    try:
        return json.loads(m.group(0)).get("dir")
    except ValueError:
        return None


def load_replay():
    """返回 {fc_id: (blind_dir|None, is_error)}。"""
    out = {}
    for line in open(REPLAY, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        o = json.loads(line)
        if "error" in o:
            out[o["id"]] = (None, True)
        else:
            out[o["id"]] = (parse_dir(o.get("raw")), False)
    return out


def classify(main_bias, blind, is_error):
    if is_error or blind is None:
        return "replay_error"
    if main_bias in ("bull", "bear") and blind in ("bull", "bear") \
            and main_bias != blind:
        return "hard_flip"
    if main_bias == "bull" and blind == "neutral":
        return "boundary_bull_neutral"
    return "auto_keep"


def tag_note(tag, blind, main_bias):
    if tag == "hard_flip":
        return " |hard_flip(盲读%s 主源%s,最高优先人工)" % (blind, main_bias)
    if tag == "boundary_bull_neutral":
        return " |boundary_bull_neutral(主源bull盲读neutral,方向边界人工)"
    if tag == "replay_error":
        return " |replay_error(盲读失败,重放或人工)"
    return " |auto_keep(盲读%s,建议批量维持主源)" % (blind or "??")


def main():
    dry = "--dry-run" in sys.argv
    replay = load_replay()
    conn = sqlite3.connect(str(DB))
    conn.execute("PRAGMA busy_timeout=5000")
    cur = conn.cursor()
    rows = cur.execute(
        "SELECT id, bias, note FROM jev_review_queue"
        " WHERE review_type=?", [RT]).fetchall()
    print("fc 行: %d / 重放记录: %d" % (len(rows), len(replay)))

    plan = {}
    for qid, bias, note in rows:
        blind, is_err = replay.get(qid, (None, True))
        tag = classify(bias, blind, is_err)
        mark = tag_note(tag, blind, bias)
        if note and mark.strip() in note:
            continue  # 幂等：已带标记跳过
        plan[qid] = mark
    dist = {}
    for qid, bias, _note in rows:
        blind, is_err = replay.get(qid, (None, True))
        dist[classify(bias, blind, is_err)] = dist.get(
            classify(bias, blind, is_err), 0) + 1
    print("分类分布: %s（期望 %s）" % (dist, EXPECT))
    print("待写标记: %d 条（其余为幂等已标）" % len(plan))
    if dry:
        print("(dry-run，不写库)")
        return

    assert dist == EXPECT, "分类分布与授权口径不符: %s" % dist

    if plan:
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
    for qid, mark in plan.items():
        cur.execute(
            "UPDATE jev_review_queue SET note = note || ?"
            " WHERE id=? AND review_type=?", (mark, qid, RT))
        upd += cur.rowcount
    conn.commit()

    # 写后逐类核对（LIKE 用参数传，绕开 % 格式化坑）
    checks = {"hard_flip": 0, "boundary_bull_neutral": 0,
              "replay_error": 0, "auto_keep": 0}
    for k in checks:
        checks[k] = cur.execute(
            "SELECT COUNT(*) FROM jev_review_queue"
            " WHERE review_type=? AND note LIKE ?",
            [RT, "%" + k + "%"]).fetchone()[0]
    print("落库: UPDATE %d 行；后置核对 %s" % (upd, checks))
    ok = checks == EXPECT
    print("OK" if ok else "!! 存在缺口，须核查")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
