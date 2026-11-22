# -*- coding: utf-8 -*-
"""2026-11-22 11:23 轮复核脚本（一次性）"""
import json, os, re

D = r"C:/aios/data/flash"
f22 = os.path.join(D, "flash_20261122.jsonl")
f21 = os.path.join(D, "flash_20261121.jsonl")

def load(p):
    rows, bad = [], 0
    with open(p, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                bad += 1
    return rows, bad

r21, bad21 = load(f21)
r22, bad22 = load(f22)
c21 = {r.get("content") for r in r21}

# 基线：上轮已复核 32 行（memory.md 第 82 轮记录 10:19 前=32 行）
base = 32
new_rows = r22[base:]
print("baseline=", base, "now22=", len(r22), "delta=", len(r22) - base)
print("bad21=", bad21, "bad22=", bad22)

not_in_21 = [r for r in r22 if r.get("content") not in c21]
print("rows_not_in_1121=", len(not_in_21))

c22_all = [r.get("content") for r in r22]
print("content_unique_all=", len(set(c22_all)), "/", len(c22_all))
ts_all = [r.get("ts") for r in r22]
print("ts_unique_all=", len(set(ts_all)), "/", len(ts_all))

empty_title = sum(1 for r in r22 if not r.get("title"))
print("empty_title=", empty_title, "/", len(r22))

fields = set()
for r in r22:
    fields |= set(r.keys())
print("fields=", sorted(fields))

print("--- delta rows detail ---")
for r in new_rows:
    dup_content = c22_all.count(r.get("content"))
    dup_ts = ts_all.count(r.get("ts"))
    in21 = r.get("content") in c21
    print("ts=", r.get("ts"), "| title=", (r.get("title") or "")[:40],
          "| content_len=", len(r.get("content") or ""),
          "| dup_content=", dup_content, "| dup_ts=", dup_ts, "| in_1121=", in21)

print("--- 1121 file lines=", len(r21))
print("--- ts_max=", max((r.get("ts") or "") for r in r22))

# 日志最后 3 行
lg = r"C:/aios/news_collector/_flash_daily.log"
with open(lg, "rb") as fh:
    data = fh.read()[-4000:]
for ln in data.decode("utf-8", errors="replace").splitlines()[-3:]:
    print("LOG|", ln)
