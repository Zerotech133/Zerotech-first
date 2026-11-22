# -*- coding: utf-8 -*-
"""Read-only verification for aknews dataset. Writes nothing.

Reports: file count, total lines, empty files, rows dated today,
global latest ts, stale-file profile (latest < yesterday) with
quota-saturation flag (rows == 10 means window saturated, not failure).
"""
import json
import os
import collections
import datetime

D = r"C:\aios\data\aknews"

now = datetime.datetime.now()
today = now.date().isoformat()
yesterday = (now.date() - datetime.timedelta(days=1)).isoformat()

files = [f for f in os.listdir(D) if f.endswith(".jsonl")]
total = 0
by_date = collections.Counter()
latest = ""
latest_code = ""
empty = []
max_by_file = {}
n_by_file = {}

for fn in files:
    p = os.path.join(D, fn)
    n = 0
    mx = ""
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
            ts = str(o.get("ts") or o.get("time") or o.get("datetime") or "")
            if ts:
                by_date[ts[:10]] += 1
                if ts > mx:
                    mx = ts
                if ts > latest:
                    latest = ts
                    latest_code = fn.replace(".jsonl", "")
    n_by_file[fn] = n
    max_by_file[fn] = mx
    if n == 0:
        empty.append(fn)

stale = [(fn, max_by_file[fn], n_by_file[fn]) for fn in files
         if max_by_file[fn] and max_by_file[fn][:10] < yesterday]
stale_sat = [x for x in stale if x[2] == 10]

print("FILES=", len(files))
print("TOTAL_LINES=", total)
print("EMPTY_FILES=", len(empty))
print("TODAY=", today, "TODAY_ROWS=", by_date.get(today, 0))
print("YESTERDAY_ROWS=", by_date.get(yesterday, 0))
print("LATEST_TS=", latest, "CODE=", latest_code)
print("TOP_DATES=", by_date.most_common(8))
print("STALE_LT_YESTERDAY=", len(stale), "OF_WHICH_ROWS_10=", len(stale_sat))
print("STALE_SAMPLE=", sorted(stale, key=lambda x: x[1])[:8])
