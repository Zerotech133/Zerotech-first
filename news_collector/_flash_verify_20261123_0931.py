# -*- coding: utf-8 -*-
"""flash 增量复核：BASE 尾切片 + 跨前日文件 content 去重双判"""
import json, os, io

BASE = 59
CUR = r"C:/aios/data/flash/flash_20261123.jsonl"
PREV = r"C:/aios/data/flash/flash_20261122.jsonl"


def load(p):
    rows = []
    bad = 0
    with io.open(p, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                bad += 1
    return rows, bad


cur, bad = load(CUR)
prev, _ = load(PREV)
print("CUR rows=%d bad=%d" % (len(cur), bad))
print("PREV rows=%d" % len(prev))

prev_c = set(r.get("content", "") for r in prev)
head_c = set(r.get("content", "") for r in cur[:BASE])

delta = len(cur) - BASE
print("delta=%d" % delta)

tail = cur[BASE:]
print("tail=%d" % len(tail))
new = []
for i, r in enumerate(tail):
    in_prev = r.get("content", "") in prev_c
    in_head = r.get("content", "") in head_c
    if not in_prev and not in_head:
        new.append(r)
    print("  [%d] ts=%s in_prev=%s in_head=%s title_len=%d len=%d | %s"
          % (BASE + i + 1, r.get("ts"), in_prev, in_head,
             len(r.get("title") or ""), len(r.get("content") or ""),
             (r.get("title") or r.get("content") or "")[:40].replace("\n", " ")))

echo_rows = sum(1 for r in cur if r.get("content", "") in prev_c)
print("PREV_ECHO_ROWS=%d" % echo_rows)
print("REAL_NEW=%d" % len(new))

# 全文件一致性
cs = [r.get("content", "") for r in cur]
ts = [r.get("ts", "") for r in cur]
print("content_unique=%d/%d" % (len(set(cs)), len(cs)))
print("ts_unique=%d/%d" % (len(set(ts)), len(ts)))
print("empty_title=%d/%d" % (sum(1 for r in cur if not (r.get("title") or "")), len(cur)))
print("fieldsets=%s" % set(tuple(sorted(r.keys())) for r in cur))
print("ts_min=%s ts_max=%s" % (min(ts), max(ts)))
print("--- REAL NEW DETAIL ---")
for r in new:
    print("TS=%s | TITLE=%-40s | %s" % (r.get("ts"), (r.get("title") or "<EMPTY>")[:40], (r.get("content") or "")[:70].replace("\n", " ")))
