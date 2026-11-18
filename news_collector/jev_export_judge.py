# -*- coding: utf-8 -*-
"""jev_export_judge.py — 导出 jev 待判读行快照（按 id），供远端 GPU 批量判读。

背景（台账 §25-9.12 + 老田 2026-11-18 批准三步走）：
  本机 JevNight 产能 ~1300/h，回补积压 3.3 万+ 行需跨两夜；远端 10.8.0.4
  (2×RTX 4070 Ti SUPER) 走 LM Studio API 批量判读，先 1000 行对照试跑。

约定（对齐 jev_feed 幂等纪律）：
- 只导 jev IS NULL 的行；id 稳定（与 jev_feed_ak 同一 id 空间）；
- 判读输入 = title[:100] + stocks 关联码（与 news_ai.jev_judge_one_local
  同构，不用 content——本地链路即如此）；
- 排序 ts desc（最新优先），--limit 控制批量；
- 只读导出：不改库、不标记行（回填走 jev_backfill_results.py，单写者=
  本机回填程序）；与 JevNight/实时管线重叠时回填幂等跳过，不冲突；
- runs 记账 kind=jev_export_judge，detail 记快照路径与行数。

用法:
  python jev_export_judge.py --limit 1000            # 试跑导出
  python jev_export_judge.py --dryrun --limit 1000   # 只报数不落盘
"""

import json
import os
import re
import sqlite3
import sys
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "news.db")
OUT_DIR = os.path.join(HERE, "data", "jev_judge")
KIND = "jev_export_judge"
CODE6_RE = re.compile(r"\d{6}")


def parse_stocks(raw):
    """stocks 列 → 6 位码列表。容忍 NULL/JSON 失败（返回空表）。"""
    if not raw:
        return []
    try:
        arr = json.loads(raw)
    except Exception:
        return []
    out = []
    if isinstance(arr, list):
        for s in arr:
            m = CODE6_RE.search(str(s))
            if m:
                out.append(m.group(0))
    return out


def export_rows(db, limit, sources=None):
    """取 jev IS NULL 行，ts desc。返回 dict 列表。"""
    con = sqlite3.connect(db)
    try:
        sql = ("select id, source, ts, title, stocks from news "
               "where jev is null")
        args = []
        if sources:
            sql += " and source in (%s)" % ",".join("?" * len(sources))
            args = list(sources)
        sql += " order by ts desc limit ?"
        # limit<=0 视为全量（SQLite LIMIT -1 = 不设上限），供日更全量消化
        args.append(limit if limit and limit > 0 else -1)
        rows = con.execute(sql, args).fetchall()
    finally:
        con.close()
    out = []
    for rid, src, ts, title, stocks in rows:
        out.append({
            "id": rid,
            "source": src,
            "ts": ts,
            "title": (title or "").strip(),
            "stocks": parse_stocks(stocks),
        })
    return out


def record_run(db, ok, rows, detail):
    con = sqlite3.connect(db)
    try:
        con.execute(
            "insert into runs(kind, ts, ok, new_count, push_count, detail)"
            " values (?,?,?,?,?,?)",
            (KIND, datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
             ok, rows, 0, json.dumps(detail, ensure_ascii=False)))
        con.commit()
    finally:
        con.close()


def main():
    ap = __import__("argparse").ArgumentParser(
        description="export jev-pending rows for remote GPU judging")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--limit", type=int, default=1000)
    ap.add_argument("--source", action="append",
                    help="可重复；缺省=全部源")
    ap.add_argument("--out", default=None,
                    help="快照路径（缺省 data/jev_judge/export_<stamp>.jsonl）")
    ap.add_argument("--dryrun", action="store_true")
    a = ap.parse_args()

    rows = export_rows(a.db, a.limit,
                       tuple(a.source) if a.source else None)
    empty_title = sum(1 for r in rows if not r["title"])
    detail = {"limit": a.limit, "rows": len(rows),
              "empty_title": empty_title, "sources": a.source or "all",
              "dryrun": bool(a.dryrun)}
    if a.dryrun:
        print(json.dumps(detail, ensure_ascii=False))
        return 0
    if not rows:
        print(json.dumps(detail, ensure_ascii=False))
        return 0  # 无待判读，非失败
    os.makedirs(OUT_DIR, exist_ok=True)
    out = a.out or os.path.join(
        OUT_DIR, "export_%s.jsonl"
        % datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    detail["path"] = out
    record_run(a.db, True, len(rows), detail)
    print(json.dumps(detail, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
