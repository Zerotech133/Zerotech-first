# -*- coding: utf-8 -*-
"""jev_backfill_results.py — 远端判读结果按 id 回填本机 news.db。

幂等纪律（与 jev_feed 同款）：
- 单写者原则：回填只填 jev IS NULL 的行（WHERE id=? AND jev IS NULL），
  绝不覆盖 JevNight/实时管线的既有判读；重复回填自动跳过（幂等）；
- id 对齐：结果行 id 必须命中库内行（id 稳定 md5，与 jev_feed_ak 同空间）；
- 坏行 >5% fail-loud：整个事务回滚、rc=1、不落半批（防静默吞）；
- runs 记账 kind=jev_backfill，detail 记 updated/skipped/bad/missing。

结果行契约（jev_remote_judge.py 产物）:
  {"id": "...", "jev": {...组装后 dict...}, "model": "qwen2.5-7b-instruct"}

用法:
  python jev_backfill_results.py --in data/jev_judge/results_X.jsonl
  python jev_backfill_results.py --in ... --dryrun
"""

import json
import os
import sys
import sqlite3
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "news.db")
KIND = "jev_backfill"
DIRTY_TOL = 0.05          # 坏行容忍线：>5% 整体回滚（对齐 jev_feed_ak）

# jev dict 必备键（news_ai.jev_judge_one_local 组装产物的核心子集）
REQUIRED_KEYS = ("bias", "conf", "scope", "event_type", "impact",
                 "companies")


def validate_row(obj):
    """单行校验 → (id, jev_json_str, model) 或 raise ValueError。"""
    if not isinstance(obj, dict):
        raise ValueError("not an object")
    rid = obj.get("id")
    jev = obj.get("jev")
    if not rid or not isinstance(jev, dict):
        raise ValueError("missing id/jev")
    for k in REQUIRED_KEYS:
        if k not in jev:
            raise ValueError("jev missing key %s" % k)
    if jev.get("bias") not in ("bull", "bear", "neutral"):
        raise ValueError("bias enum FAIL: %r" % jev.get("bias"))
    model = str(obj.get("model") or "remote")
    return rid, json.dumps(jev, ensure_ascii=False), model


def backfill(db, in_path, dryrun=False):
    """回填。返回 (rc, detail)。坏行>5% → 回滚 rc=1。"""
    ok_rows, bad = [], 0
    total = 0
    with open(in_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            total += 1
            try:
                ok_rows.append(validate_row(json.loads(line)))
            except Exception:
                bad += 1
    if total == 0:
        return 1, {"error": "empty input", "in": in_path}
    dirty_ratio = bad / float(total)
    detail = {"in": in_path, "total": total, "bad": bad,
              "dirty_ratio": round(dirty_ratio, 4), "dryrun": bool(dryrun)}
    if dirty_ratio > DIRTY_TOL:
        detail["error"] = "dirty_ratio %.3f > %.2f, rollback" % (
            dirty_ratio, DIRTY_TOL)
        return 1, detail

    con = sqlite3.connect(db)
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    updated = skipped_judged = missing = 0
    try:
        cur = con.cursor()
        for rid, jev_json, model in ok_rows:
            # 命中且仍为 NULL 才填（单写者；已判读=幂等跳过）
            cur.execute(
                "update news set jev=?, model=?, judged_at=? "
                "where id=? and jev is null", (jev_json, model, now, rid))
            if cur.rowcount == 1:
                updated += 1
            else:
                # 区分「已判读」与「id 不在库」
                r = cur.execute("select jev from news where id=?",
                                (rid,)).fetchone()
                if r is None:
                    missing += 1
                else:
                    skipped_judged += 1
        detail.update({"updated": updated,
                       "skipped_judged": skipped_judged,
                       "missing": missing})
        if dryrun:
            con.rollback()
            detail["dryrun"] = True
            return 0, detail
        con.commit()
    except Exception as e:
        con.rollback()
        detail["error"] = "db FAIL %s" % str(e)[:120]
        return 1, detail
    finally:
        con.close()

    # runs 记账
    con = sqlite3.connect(db)
    try:
        con.execute("insert into runs(kind, ts, ok, new_count, push_count,"
                    " detail) values (?,?,?,?,?,?)",
                    (KIND, now[:16], 1, updated, 0,
                     json.dumps(detail, ensure_ascii=False)))
        con.commit()
    finally:
        con.close()
    return 0, detail


def main():
    ap = __import__("argparse").ArgumentParser(
        description="backfill remote judge results into news.db")
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--db", default=DB)
    ap.add_argument("--dryrun", action="store_true")
    a = ap.parse_args()
    rc, d = backfill(a.db, a.inp, a.dryrun)
    print(json.dumps(d, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main())
