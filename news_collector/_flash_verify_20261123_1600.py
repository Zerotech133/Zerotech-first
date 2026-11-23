# -*- coding: utf-8 -*-
"""flash 增量复核：BASE=175 尾切片 + in_prev/in_head 双判"""
import json, os

FLASH = r"C:/aios/data/flash"
TODAY = os.path.join(FLASH, "flash_20261123.jsonl")
PREV = os.path.join(FLASH, "flash_20261122.jsonl")
BASE = 175

def load(p):
    rows = []
    with open(p, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                rows.append({"__bad__": line[:80]})
    return rows

cur = load(TODAY)
prev = load(PREV)
cur_c = [r.get("content", "") for r in cur]
prev_c = set(r.get("content", "") for r in prev)
head_c = set(cur_c[:BASE])

print("prev_file_lines=%d" % len(prev))
print("cur_lines=%d" % len(cur))
print("delta=%d" % (len(cur) - BASE))

bad = sum(1 for r in cur if "__bad__" in r)
print("bad_json=%d" % bad)
print("content_unique=%d/%d" % (len(set(cur_c)), len(cur_c)))
ts_list = [r.get("ts", "") for r in cur]
dup_ts = {}
for t in ts_list:
    dup_ts[t] = dup_ts.get(t, 0) + 1
dups = {k: v for k, v in dup_ts.items() if v > 1}
print("ts_unique=%d/%d" % (len(set(ts_list)), len(ts_list)))
print("dup_ts_pairs=%d %s" % (len(dups), sorted(dups.items())))
empty_title = sum(1 for r in cur if not r.get("title"))
print("empty_title=%d/%d" % (empty_title, len(cur)))
fields = set()
for r in cur:
    fields |= set(r.keys())
print("fields=%s" % sorted(fields))
print("ts_max=%s" % max(ts_list))
print("--- new tail slice (rows after BASE) ---")
new_rows = cur[BASE:]
n_prev = n_head = 0
for i, r in enumerate(new_rows, start=BASE + 1):
    c = r.get("content", "")
    ip = c in prev_c
    ih = c in head_c
    if ip: n_prev += 1
    if ih: n_head += 1
    print("%d | ts=%s | len=%d | title=%d | in_prev=%s | in_head=%s | %s"
          % (i, r.get("ts"), len(c), len(r.get("title") or ""), ip, ih, c[:70]))
print("PREV_ECHO_ROWS=%d HEAD_ECHO_ROWS=%d NEW_REAL=%d"
      % (n_prev, n_head, len(new_rows) - n_head))
