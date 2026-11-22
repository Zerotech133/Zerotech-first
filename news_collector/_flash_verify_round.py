# -*- coding: utf-8 -*-
"""只读复核 flash 当日文件：行数/唯一性/字段集/空 title/ts 区间。不写任何数据。"""
import json
import os
import datetime

D = r"C:\aios\data\flash"
today = datetime.date.today().strftime("%Y%m%d")
p = os.path.join(D, "flash_" + today + ".jsonl")

rows = []
bad = 0
with open(p, "r", encoding="utf-8") as fh:
    for line in fh:
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            bad += 1

n = len(rows)
contents = set()
tss = set()
fields = set()
empty_title = 0
for o in rows:
    fields |= set(o.keys())
    c = o.get("content") or ""
    t = o.get("ts") or ""
    contents.add(c)
    tss.add(t)
    if not (o.get("title") or "").strip():
        empty_title += 1

srt = sorted([o.get("ts") or "" for o in rows])
print("FILE=", os.path.basename(p))
print("ROWS=", n)
print("BAD_JSON=", bad)
print("UNIQ_CONTENT=", len(contents))
print("UNIQ_TS=", len(tss))
print("FIELDS=", sorted(fields))
print("EMPTY_TITLE=", empty_title, "PCT=", round(100.0 * empty_title / n, 1) if n else 0)
print("TS_MIN=", srt[0] if srt else "")
print("TS_MAX=", srt[-1] if srt else "")
print("LAST5=", srt[-5:])
