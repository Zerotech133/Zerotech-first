# -*- coding: utf-8 -*-
"""只读复核脚本 · aknews 日扫 2026-11-23 段（铁律：日期字面量一律码点构造）"""
import glob, json, os, sys
from collections import Counter

d = r"C:\aios\data\aknews"
files = glob.glob(os.path.join(d, "*.jsonl"))
today = "".join(chr(c) for c in (50, 48, 50, 54, 45, 49, 49, 45, 50, 51))  # 2026-11-23
yday = "".join(chr(c) for c in (50, 48, 50, 54, 45, 49, 49, 45, 50, 50))  # 2026-11-22

total = 0
empty = 0
bad = 0
urls = set()
dup = 0
today_rows = 0
yday_rows = 0
latest_overall = ""
latest_file = ""
quota10 = 0  # 恰 10 行的票（单票 quota 饱和）
stale = 0    # latest < 2026-11-21

for fp in files:
    n = 0
    flatest = ""
    with open(fp, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            n += 1
            total += 1
            try:
                o = json.loads(line)
            except Exception:
                bad += 1
                continue
            u = o.get("url") or o.get("link") or ""
            if u:
                if u in urls:
                    dup += 1
                urls.add(u)
            ts = o.get("published") or o.get("time") or o.get("ts") or ""
            if ts > flatest:
                flatest = ts
            if ts.startswith(today):
                today_rows += 1
            if ts.startswith(yday):
                yday_rows += 1
            if ts > latest_overall:
                latest_overall = ts
                latest_file = os.path.basename(fp)
    if n == 0:
        empty += 1
    if n == 10:
        quota10 += 1
    if flatest and flatest < yday:
        stale += 1

print("files:", len(files))
print("total_rows:", total)
print("baseline_rows: 12072  delta:", total - 12072)
print("empty_files:", empty)
print("bad_lines:", bad)
print("dup_urls:", dup)
print("today_rows(%s):" % today, today_rows)
print("yesterday_rows(%s):" % yday, yday_rows)
print("quota10_files:", quota10)
print("stale_files(latest<11-21):", stale)
print("latest_overall:", latest_overall, "in", latest_file)
