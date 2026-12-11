#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
WP3 legacy 200 隔离预分类（INTEL0-PR-20261211-01，老田回贴授权「可随时开工」）。

对 legacy_manual_queue 200 条（2026-11-07 入队，积压 33 天）做机器预分类：
  ① replay：8796 INTEL0 通道（deepseek-v4-flash，与主源异族）第三方盲读，
     逐条落 JSONL（幂等：已判 id 跳过）——判据与 jev_flip_replay.py 同源；
  ② annotate：盲读方向 vs 行内 bias 对照分档，只追加 note 标记
     （legacy_preclass=agree|flip|neutral_drift|error:<盲读方向>），status 不动。

纪律：只标注不改 status/decision/reviewed_at；主源 news.jev 不碰；
     写库前先备份 legacy 200 行到 work/legacy_preclass/backup_*.json。

用法：python jev_legacy_preclass.py replay [--limit N]
      python jev_legacy_preclass.py annotate [--dry-run]
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

from hq_cloud_think import call_cloud  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def _default_db() -> Path:
    """JEV_DB 覆盖 → 本仓 news_collector/news.db → 主仓（worktree 无数据文件时回落）。"""
    env = os.environ.get("JEV_DB", "").strip()
    if env:
        return Path(env)
    local = REPO / "news_collector" / "news.db"
    if local.exists():
        return local
    return Path(r"C:\aios") / "news_collector" / "news.db"


DB = _default_db()
WORK = Path(__file__).resolve().parent / "work" / "legacy_preclass"
JSONL = WORK / "preclass_full.jsonl"

SYSTEM = "你是独立的第三方判定席，只输出要求的一行 JSON，不解释。"
OPPOSITE = {"bull": "bear", "bear": "bull"}


def _load_rows():
    db = sqlite3.connect("file:%s?mode=ro" % DB.as_posix(), uri=True)
    try:
        return db.execute(
            "SELECT id, bias, title, original_jev, note FROM jev_review_queue"
            " WHERE review_type='legacy_manual_queue' AND status='pending'"
            " ORDER BY id").fetchall()
    finally:
        db.close()


def _parse_dir(raw: str):
    m = re.search(r'\{[^{}]*"dir"[^{}]*\}', raw or "")
    if not m:
        return None
    try:
        return json.loads(m.group(0)).get("dir")
    except ValueError:
        return None


def replay(limit=None):
    WORK.mkdir(parents=True, exist_ok=True)
    done_ids = set()
    if JSONL.exists():
        for line in open(JSONL, encoding="utf-8"):
            try:
                done_ids.add(json.loads(line)["id"])
            except (ValueError, KeyError):
                pass
    rows = [r for r in _load_rows() if r[0] not in done_ids]
    if limit:
        rows = rows[:limit]
    print("replay 目标 %d 条（已判 %d），输出 %s" % (len(rows), len(done_ids), JSONL.name))
    ok = fail = 0
    t0 = time.time()
    with open(JSONL, "a", encoding="utf-8") as f:
        for i, (qid, bias, title, jev, _note) in enumerate(rows):
            reason = ""
            try:
                reason = (json.loads(jev or "{}").get("reason") or "")[:200]
            except ValueError:
                pass
            user = (
                "第三方盲读裁定。一条新闻的标题与主源判定如下：\n"
                "标题: %s\n主源AI判定: %s（理由: %s）\n"
                "该条历史原因挂起未复核，现补做独立盲读。"
                "请你不看任何一方立场，独立判定该新闻对相关商品/标的的方向影响，"
                "只输出一行 JSON: {\"dir\": \"bull|bear|neutral\", \"why\": \"<=30字\"}"
            ) % ((title or "")[:200], bias or "(无)", reason or "(无)")
            try:
                res = call_cloud({"agent": "INTEL0", "system": SYSTEM,
                                  "purpose": "legacy_preclass_replay", "user": user})
                f.write(json.dumps({"id": qid, "raw": res["text"][:300],
                                    "binding": res.get("binding"),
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
                    i + 1, len(rows), ok, fail, time.time() - t0), flush=True)
    print("replay 完成: ok=%d fail=%d -> %s" % (ok, fail, JSONL))


def annotate(dry=False):
    blind = {}
    for line in open(JSONL, encoding="utf-8"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if "error" in r:
            blind[r["id"]] = ("error", None)
        else:
            blind[r["id"]] = ("ok", _parse_dir(r.get("raw")))
    rows = _load_rows()
    todo = [r for r in rows if "legacy_preclass=" not in (r[4] or "")]
    print("annotate 目标 %d / %d 条" % (len(todo), len(rows)))
    if not dry:
        WORK.mkdir(parents=True, exist_ok=True)
        bak = WORK / ("backup_legacy_%s.json" % time.strftime("%Y%m%d_%H%M%S"))
        bak.write_text(json.dumps(
            [{"id": r[0], "bias": r[1], "note": r[4]} for r in rows],
            ensure_ascii=False, indent=1), encoding="utf-8")
        print("备份 -> %s" % bak.name)
    db = sqlite3.connect(str(DB))
    from collections import Counter
    tags = Counter()
    try:
        for qid, bias, _title, _jev, note in todo:
            state, bdir = blind.get(qid, ("error", None))
            if state == "error" or bdir is None:
                tag = "error"
            elif bdir == bias:
                tag = "agree"
            elif OPPOSITE.get(bias) == bdir:
                tag = "flip"
            else:  # 一方 neutral 的边界漂移
                tag = "neutral_drift"
            tags[tag] += 1
            new_note = (note or "").rstrip() + " | legacy_preclass=%s:%s" % (
                tag, bdir or "none")
            if not dry:
                db.execute("UPDATE jev_review_queue SET note=? WHERE id=?",
                           (new_note, qid))
        if not dry:
            db.commit()
    finally:
        db.close()
    print("分档分布: %s%s" % (dict(tags), "（dry-run 未写库）" if dry else ""))
    # 后置核对
    if not dry:
        check = Counter()
        for _qid, _bias, _t, _j, note in _load_rows():
            m = re.search(r"legacy_preclass=(\w+)", note or "")
            if m:
                check[m.group(1)] += 1
        total = sum(check.values())
        print("后置核对: 已标注 %d / %d，分布 %s" % (
            total, len(rows), dict(check)))
        assert total == len(todo), "标注数 %d != 目标 %d" % (total, len(todo))


def main():
    argv = sys.argv[1:]
    action = argv[0] if argv else "replay"
    if action == "replay":
        limit = int(argv[argv.index("--limit") + 1]) if "--limit" in argv else None
        replay(limit)
    elif action == "annotate":
        annotate(dry="--dry-run" in argv)
    else:
        raise SystemExit("用法: jev_legacy_preclass.py replay|annotate [--dry-run]")


if __name__ == "__main__":
    main()
