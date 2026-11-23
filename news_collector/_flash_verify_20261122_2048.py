# -*- coding: utf-8 -*-
"""flash 增量复核（第 93 轮，2026-11-22 20:48）— 沿用 _flash_verify_20261122_1947.py 口径
BASE = 113（上一轮台账行数）；尾切片逐行判 in_prev（vs 11-21 文件）/ in_head（vs 本日既有前 113 行）
"""
import json, os, sys

TODAY = r"C:/aios/data/flash/flash_20261122.jsonl"
PREV  = r"C:/aios/data/flash/flash_20261121.jsonl"
BASE = 113

def load(fp):
    rows = []
    with open(fp, "r", encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                rows.append(json.loads(ln))
            except Exception:
                rows.append({"_bad": True})
    return rows

today = load(TODAY)
prev  = load(PREV) if os.path.exists(PREV) else []

n = len(today)
print("today_rows=", n, "prev_rows=", len(prev))
tail = today[BASE:]
print("tail_rows=", len(tail))

prev_contents = set(r.get("content", "") for r in prev if not r.get("_bad"))
head_contents = set(r.get("content", "") for r in today[:BASE] if not r.get("_bad"))

bad = sum(1 for r in today if r.get("_bad"))
empty_title = sum(1 for r in today if not r.get("_bad") and not r.get("title"))
print("bad=", bad, "empty_title=", empty_title, "/", n)

new_real = 0
for r in tail:
    c = r.get("content", "")
    in_prev = c in prev_contents
    in_head = c in head_contents
    flag = "REAL_NEW" if (not in_prev and not in_head) else ("HEAD_DUP" if in_head else "PREV_ECHO")
    if flag == "REAL_NEW":
        new_real += 1
    t = r.get("ts", "")
    ti = r.get("title") or ""
    print(f"[{flag}] ts={t} title_len={len(ti)} len={len(c)} in_prev={in_prev} in_head={in_head} :: {c[:60]}")

# 全文件唯一性
contents = [r.get("content", "") for r in today if not r.get("_bad")]
tss = [r.get("ts", "") for r in today if not r.get("_bad")]
print("content_unique=", len(set(contents)), "/", len(contents))
print("ts_unique=", len(set(tss)), "/", len(tss))
# 同秒对
from collections import Counter
dup_ts = {k: v for k, v in Counter(tss).items() if v > 1}
print("dup_ts_pairs=", dup_ts)
# ts_max
print("ts_max=", max(tss) if tss else None)
print("REAL_NEW_COUNT=", new_real)
