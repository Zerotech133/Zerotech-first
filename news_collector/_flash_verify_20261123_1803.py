# -*- coding: utf-8 -*-
"""flash 增量复核：18:03 轮（BASE=215 尾切片 + in_prev/in_head 双判）"""
import json, os, sys

F23 = r"C:/aios/data/flash/flash_20261123.jsonl"
F22 = r"C:/aios/data/flash/flash_20261122.jsonl"
BASE = 215


def load(p):
    rows = []
    with open(p, "r", encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                rows.append(json.loads(ln))
            except Exception:
                rows.append({"_bad": ln})
    return rows


cur = load(F23)
prev = load(F22)
print("cur_rows=%d prev_rows(11-22)=%d base=%d delta=%d" % (len(cur), len(prev), BASE, len(cur) - BASE))

bad = [r for r in cur if "_bad" in r]
print("bad=%d" % len(bad))

contents = [r.get("content", "") for r in cur]
print("content_unique=%d/%d" % (len(set(contents)), len(contents)))
ts = [r.get("ts", "") for r in cur]
print("ts_unique=%d/%d" % (len(set(ts)), len(ts)))
dup_ts = sorted({t for t in ts if ts.count(t) > 1})
print("dup_ts=%s" % dup_ts)

empty_title = [i + 1 for i, r in enumerate(cur) if not (r.get("title") or "").strip()]
print("empty_title=%d/%d rows=%s" % (len(empty_title), len(cur), empty_title))

keysets = {}
for r in cur:
    k = tuple(sorted(k for k in r.keys() if k != "_bad"))
    keysets[k] = keysets.get(k, 0) + 1
print("keysets=%s" % keysets)

prev_c = set(r.get("content", "") for r in prev)
head_c = set(contents[:BASE])
tail = cur[BASE:]
print("--- tail %d rows ---" % len(tail))
new_cnt = 0
for i, r in enumerate(tail, start=BASE + 1):
    c = r.get("content", "")
    in_prev = c in prev_c
    in_head = c in head_c
    if not in_prev:
        new_cnt += 1
    print("%3d ts=%s in_prev=%s in_head=%s tlen=%d | %s" % (
        i, r.get("ts", ""), in_prev, in_head, len((r.get("title") or "")), c[:60].replace("\n", " ")))
print("PREV_ECHO_ROWS=%d" % sum(1 for r in cur if r.get("content", "") in prev_c))
print("REAL_NEW_ROWS=%d" % new_cnt)
print("ts_max=%s" % (max(ts) if ts else ""))
