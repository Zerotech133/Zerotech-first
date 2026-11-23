# -*- coding: utf-8 -*-
"""flash 增量复核 · BASE=195 尾切片 + in_prev/in_head 双判"""
import json, io, os

BASE = 195
CUR = r"C:/aios/data/flash/flash_20261123.jsonl"
PREV = r"C:/aios/data/flash/flash_20261122.jsonl"

def load(p):
    rows = []
    with io.open(p, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception as e:
                rows.append({"__bad__": str(e), "__raw__": line[:80]})
    return rows

cur = load(CUR)
prev = load(PREV)
print("cur_rows=%d prev_rows=%d" % (len(cur), len(prev)))
print("delta=%d" % (len(cur) - BASE))

prev_contents = set(r.get("content", "") for r in prev if "content" in r)
head_contents = set(r.get("content", "") for r in cur[:BASE] if "content" in r)

tail = cur[BASE:]
print("tail_len=%d" % len(tail))
print("PREV_ECHO_ROWS=%d" % sum(1 for r in cur if r.get("content", "") in prev_contents))

for i, r in enumerate(tail, 1):
    c = r.get("content", "")
    t = r.get("title", "")
    ts = r.get("ts", "")
    print("[%02d] ts=%s len=%d title=%s in_prev=%s in_head=%s | %s" % (
        i, ts, len(c), ("<%d>" % len(t)) if t else "EMPTY",
        c in prev_contents, c in head_contents, c[:60].replace("\n", " ")))

# 完整性
bad = sum(1 for r in cur if "__bad__" in r)
contents = [r.get("content", "") for r in cur]
ts_list = [r.get("ts", "") for r in cur]
uniq_c = len(set(contents))
uniq_t = len(set(ts_list))
empty_title = sum(1 for r in cur if not r.get("title"))
empty_title_tail = sum(1 for r in tail if not r.get("title"))
empty_content = sum(1 for r in cur if not r.get("content"))
keysets = set()
for r in cur:
    keysets.add(tuple(sorted(k for k in r.keys() if not k.startswith("__"))))
print("----")
print("bad=%d content_uniq=%d/%d ts_uniq=%d/%d empty_title=%d/%d (tail %d/%d) empty_content=%d" % (
    bad, uniq_c, len(cur), uniq_t, len(cur), empty_title, len(cur), empty_title_tail, len(tail), empty_content))
print("keysets=%s" % (keysets,))
print("ts_max=%s" % (max(ts_list) if ts_list else "NA"))
# 同秒双推明细
from collections import Counter
dup = [(k, v) for k, v in Counter(ts_list).items() if v > 1]
print("dup_ts=%s" % dup)
