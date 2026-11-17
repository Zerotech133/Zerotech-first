# -*- coding: utf-8 -*-
"""aknews/research 两新源 → news.db news 表接入（JEV 下游激活，2026-11-18）。

背景：CR-20261116-03 落地后 aknews/research 只有采集无消费（零下游）。
JEV 证据链的单一数据总线 = news.db news 表（12 个 api_jev_* 全部从
`jev/stocks/source/title/ts` 读）——按 jev_feed.py 同构约定把两源行
入库即完成接入，下游 pushed/digested/摘要/判读管线零改动：
- jev 留 NULL，由 JevNight（按 jev IS NULL 取全量）自动判读富化；
- pushed=0（实证 xd_news 1.9 万行从未被 push 管线外发，同型安全）。

约定与 jev_feed 一致：
- 水位存 runs 表 kind=jev_feed_ak，detail.wm 记各源 ts 水位；
- 每轮回退 1 天重叠 + INSERT OR IGNORE 幂等去重（id 稳定 md5）；
- 单轮截断（拉满 cap）水位=最后已处理行 ts，不跳过未处理区间；
- 源级失败（目录缺失/不可读）→ runs.ok=0、FEED FAILED、rc=1；
- 清单脏码/坏时间戳超过容忍线 → rc=1（fail-loud，不静默吞）。

用法：cd news_collector && python jev_feed_ak.py [--cap 500] [--dryrun]
"""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "news.db")
FEED_KIND = "jev_feed_ak"
OVERLAP_DAYS = 1          # 与 jev_feed 同口径：水位回退重叠
DIRTY_TOL = 0.05          # 坏行容忍线：超过 5% 判失败（防静默吞）

AKNEWS_DIR = os.path.join(os.path.dirname(HERE), "data", "aknews")
RESEARCH_DIR = os.path.join(os.path.dirname(HERE), "data", "research")

CODE6_RE = re.compile(r"^\d{6}$")


def suffix_of(code6):
    """6 位码 → 交易所后缀（与采集器市场口径一致）。"""
    if code6[0] == "6":
        return ".SH"
    if code6[0] in ("0", "3"):
        return ".SZ"
    if code6[0] in ("4", "8") or code6.startswith("92"):
        return ".BJ"
    return ""


def norm_ts(raw):
    """发布时间 → '%Y-%m-%d %H:%M:%S'；research 是日期型。"""
    s = (raw or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s + " 00:00:00"
    if re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?$", s):
        return s if len(s) == 19 else s + ":00"
    return None


def row_id(kind, code6, title, url_or_key):
    h = hashlib.md5((code6 + "|" + (title or "") + "|" + (url_or_key or ""))
                    .encode("utf-8")).hexdigest()[:12]
    return "ak:%s:%s" % (kind, h)


def load_watermark(db):
    con = sqlite3.connect(db)
    try:
        r = con.execute("select detail from runs where kind=? "
                        "order by id desc limit 1", (FEED_KIND,)).fetchone()
    finally:
        con.close()
    if not r:
        return {}
    try:
        return (json.loads(r[0]) or {}).get("wm") or {}
    except Exception:
        return {}


def _wm_floor(wm_str):
    """水位字符串 → 比较下界（回退 1 天重叠）。None → 全量。"""
    if not wm_str:
        return None
    try:
        dt = datetime.strptime(wm_str[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return (dt - timedelta(days=OVERLAP_DAYS)).strftime("%Y-%m-%d %H:%M:%S")


def collect_source(dirpath, kind, floor):
    """扫目录 → 候选行升序表 [(ts, id, dict)]。坏行计入 bad。"""
    rows, bad = [], 0
    if not os.path.isdir(dirpath):
        raise FileNotFoundError(dirpath)
    for fn in os.listdir(dirpath):
        code6 = fn[:-6]
        if not fn.endswith(".jsonl") or not CODE6_RE.match(code6):
            bad += 1
            continue
        with open(os.path.join(dirpath, fn), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    bad += 1
                    continue
                ts = norm_ts(r.get("ts"))
                if not ts or not r.get("title"):
                    bad += 1
                    continue
                if floor and ts <= floor:
                    continue
                key = r.get("url") or r.get("pdf") or ts
                rows.append((ts, row_id(kind, code6, r.get("title"), key),
                             code6, r))
    rows.sort(key=lambda x: (x[0], x[1]))
    return rows, bad


def insert_rows(con, kind, rows):
    """INSERT OR IGNORE 幂等入库，返回实插行数。"""
    sql = ("INSERT OR IGNORE INTO news"
           "(id, source, ts, title, content, hit, digested, created_at,"
           " stocks, attempt, origin_kind) "
           "VALUES (?,?,?,?,?,0,0,?,?,0,?)")
    n = 0
    for ts, rid, code6, r in rows:
        stocks = json.dumps([code6 + suffix_of(code6)], ensure_ascii=False)
        if kind == "aknews":
            content = (r.get("content") or "")[:2000]
        else:
            # research：org/rating 拼进正文（该源无 content 字段，正文留证据语义）
            sep = " " if (r.get("org") or r.get("rating")) else ""
            content = "研报：%s（%s）%s%s" % (
                r.get("org") or "", r.get("rating") or "", sep,
                (r.get("content") or "")[:1500])
        cur = con.execute(sql, (rid, kind, ts, r.get("title"), content,
                                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                stocks, "akshare_" + kind))
        n += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    return n


def run_round(db, cap, dryrun=False):
    """一轮接入。返回 (rc, detail)。截断的水位=最后已处理行 ts。"""
    wm = load_watermark(db)
    detail = {"wm_before": dict(wm), "src": {}, "errors": []}
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    try:
        for kind, dirpath in (("aknews", AKNEWS_DIR), ("research", RESEARCH_DIR)):
            try:
                rows, bad = collect_source(dirpath, kind, _wm_floor(wm.get(kind)))
            except Exception as e:
                detail["errors"].append({"source": kind, "stage": "scan",
                                         "error": str(e)[:120]})
                detail["src"][kind] = {"inserted": 0, "candidates": 0}
                continue
            take = rows[:cap]
            rest = len(rows) - len(take)
            if dryrun:
                detail["src"][kind] = {"candidates": len(rows), "would_insert": len(take),
                                       "bad": bad, "truncated": rest > 0}
                continue
            inserted = insert_rows(con, kind, take)
            con.commit()
            # 水位：截断 → 最后已处理行 ts；未截断 → 候选最大 ts（含已存在行）
            if rest > 0 and take:
                new_wm = take[-1][0]
            elif rows:
                new_wm = rows[-1][0]
            else:
                new_wm = wm.get(kind)      # 空轮保持旧水位
            wm[kind] = new_wm or wm.get(kind)
            detail["src"][kind] = {"candidates": len(rows), "inserted": inserted,
                                   "bad": bad, "truncated": rest > 0}
            if rows and bad > DIRTY_TOL * (len(rows) + bad):
                detail["errors"].append({"source": kind, "stage": "scan",
                                         "error": "bad rows %d > 5%%" % bad})
        detail["wm"] = dict(wm)
        ok = 0 if detail["errors"] else 1
        if dryrun:
            return 0, detail
        con.execute("insert into runs(kind, ts, ok, new_count, push_count, detail)"
                    " values (?,?,?,?,?,?)",
                    (FEED_KIND, datetime.now().strftime("%Y-%m-%d %H:%M"),
                     ok, sum(v.get("inserted", 0) for v in detail["src"].values()),
                     0, json.dumps(detail, ensure_ascii=False)))
        con.commit()
        return (0 if ok else 1), detail
    finally:
        con.close()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--cap", type=int, default=500)
    ap.add_argument("--dryrun", action="store_true")
    a = ap.parse_args(argv)
    rc, detail = run_round(DB, a.cap, a.dryrun)
    print(json.dumps(detail, ensure_ascii=False, indent=1))
    if detail.get("errors"):
        print("FEED FAILED: %s" % detail["errors"])
    else:
        print("FEED OK (dryrun=%s)" % a.dryrun)
    return rc


if __name__ == "__main__":
    sys.exit(main())
