# -*- coding: utf-8 -*-
"""本次 aknews 日扫落盘复核（只读）：总行数、今日 ts 分布、605179 状态。"""
import glob, json, os, collections

D = r"C:\aios\data\aknews"
files = sorted(glob.glob(os.path.join(D, "*.jsonl")))
tot = 0
today = 0
latest = ""
stat_605179 = None
for f in files:
    with open(f, encoding="utf-8") as fh:
        n = 0
        last = ""
        for ln in fh:
            ln = ln.strip()
            if not ln:
                continue
            n += 1
            try:
                o = json.loads(ln)
            except Exception:
                continue
            ts = str(o.get("ts") or "")
            if ts >= "2026-11-18":
                today += 1
            if ts > last:
                last = ts
    tot += n
    if last > latest:
        latest = last
    if os.path.basename(f) == "605179.jsonl":
        stat_605179 = (n, last)

print("files=%d lines=%d today_rows=%d latest_ts=%s" % (len(files), tot, today, latest))
print("605179: rows=%s last_ts=%s" % stat_605179)
