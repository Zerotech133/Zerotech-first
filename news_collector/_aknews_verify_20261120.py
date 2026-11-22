# -*- coding: utf-8 -*-
"""只读复核：aknews 落盘总量/今日行数/latest ts/失败痕迹。不写任何数据。"""
import json
import os
import collections
import datetime

D = r"C:\aios\data\aknews"
today = "2026-11-20"

files = [f for f in os.listdir(D) if f.endswith(".jsonl")]
total = 0
by_date = collections.Counter()
latest = ""
latest_code = ""
empty = []

for fn in files:
    p = os.path.join(D, fn)
    n = 0
    with open(p, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            n += 1
            total += 1
            try:
                o = json.loads(line)
            except Exception:
                continue
            ts = o.get("ts") or o.get("time") or o.get("datetime") or ""
            if ts:
                by_date[str(ts)[:10]] += 1
                if str(ts) > latest:
                    latest = str(ts)
                    latest_code = fn.replace(".jsonl", "")
    if n == 0:
        empty.append(fn)

print("FILES=", len(files))
print("TOTAL_LINES=", total)
print("EMPTY_FILES=", len(empty))
print("TODAY_ROWS=", by_date.get(today, 0))
print("LATEST_TS=", latest, "CODE=", latest_code)
print("TOP_DATES=", by_date.most_common(6))
