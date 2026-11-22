# -*- coding: utf-8 -*-
"""本次 aknews 日扫落盘复核（只读）：总行数、今日 ts 分布、605179 追平状态、空文件。"""
import glob, json, os

D = r"C:\aios\data\aknews"
TODAY = "2026-11-19"
files = sorted(glob.glob(os.path.join(D, "*.jsonl")))
tot = 0
today = 0
latest = ""
empty = []
lag = []
stat = {}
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
            if ts.startswith(TODAY):
                today += 1
            if ts > last:
                last = ts
    tot += n
    if n == 0:
        empty.append(os.path.basename(f))
    if last > latest:
        latest = last
    if last < "2026-11-18":
        lag.append((os.path.basename(f), n, last))
    b = os.path.basename(f)
    if b in ("605179.jsonl",):
        stat[b] = (n, last)

print("files=%d lines=%d today_rows=%d latest_ts=%s empty=%d lag_before_1118=%d"
      % (len(files), tot, today, latest, len(empty), len(lag)))
print("spot=%s" % stat)
if lag:
    print("lag_list(top10)=")
    for x in sorted(lag, key=lambda y: y[2])[:10]:
        print("  %s rows=%d last=%s" % x)
