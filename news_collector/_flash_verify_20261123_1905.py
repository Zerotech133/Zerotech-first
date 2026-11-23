# -*- coding: utf-8 -*-
# 复核 2026-11-23 19:05 轮 flash 增量
import json, os, io, sys

FLASH = r"C:/aios/data/flash"
TODAY = os.path.join(FLASH, "flash_20261123.jsonl")
PREV = os.path.join(FLASH, "flash_20261122.jsonl")
BASE = 235  # 执行前行数

def load(p):
    rows = []
    with open(p, "r", encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                rows.append(json.loads(ln))
            except Exception as e:
                rows.append({"__bad__": str(e), "__raw__": ln[:80]})
    return rows

today = load(TODAY)
prev = load(PREV)
prev_c = set(r.get("content") for r in prev)
head_c = set(r.get("content") for r in today[:BASE])

print("TODAY_ROWS=%d BASE=%d DELTA=%d" % (len(today), BASE, len(today) - BASE))
bad = [r for r in today if "__bad__" in r]
print("BAD=%d" % len(bad))
for b in bad[:5]:
    print("  BAD:", b)

new = today[BASE:]
print("TAIL_SLICE=%d" % len(new))
echo_prev = 0
echo_head = 0
for i, r in enumerate(new, start=BASE + 1):
    c = r.get("content", "")
    ip = c in prev_c
    ih = c in head_c
    if ip:
        echo_prev += 1
    if ih:
        echo_head += 1
    print("  [%d] ts=%s in_prev=%s in_head=%s title_len=%d len=%d | %s" % (
        i, r.get("ts"), ip, ih, len(r.get("title") or ""), len(c), c[:60].replace("\n", " ")))
print("PREV_ECHO_ROWS=%d HEAD_ECHO_ROWS=%d" % (echo_prev, echo_head))

cs = [r.get("content") for r in today]
ts = [r.get("ts") for r in today]
print("CONTENT_UNIQ=%d/%d" % (len(set(cs)), len(cs)))
print("TS_UNIQ=%d/%d" % (len(set(ts)), len(ts)))
from collections import Counter
dupts = {k: v for k, v in Counter(ts).items() if v > 1}
print("DUP_TS=%s" % dupts)
dup_c = {k: v for k, v in Counter(cs).items() if v > 1}
print("DUP_CONTENT_COUNT=%d" % len(dup_c))
keysets = set(tuple(sorted(r.keys())) for r in today if "__bad__" not in r)
print("FIELDSETS=%s" % (keysets,))
empty_t = sum(1 for r in today if not (r.get("title") or "").strip())
print("EMPTY_TITLE=%d/%d" % (empty_t, len(today)))
new_ts = [r.get("ts") for r in new]
print("NEW_TS_MIN=%s NEW_TS_MAX=%s" % (min(new_ts), max(new_ts)))
print("PREV_ROWS=%d" % len(prev))
