# -*- coding: utf-8 -*-
"""2026-11-23 10:43 轮复核：BASE=79 尾切片 + in_prev/in_head 双判（vs 11-22 文件 136 行）"""
import json, os, io

CUR = r"C:/aios/data/flash/flash_20261123.jsonl"
PREV = r"C:/aios/data/flash/flash_20261122.jsonl"
BASE = 79

def load(p):
    rows, bad = [], 0
    with io.open(p, "r", encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                rows.append(json.loads(ln))
            except Exception:
                bad += 1
    return rows, bad

cur, bad_cur = load(CUR)
prev, bad_prev = load(PREV)
prev_contents = set(r.get("content", "") for r in prev)
prev_ts = set(r.get("ts", "") for r in prev)

n = len(cur)
print("CUR_LINES=", n, "BASE=", BASE, "DELTA=", n - BASE)
print("BAD_CUR=", bad_cur, "BAD_PREV=", bad_prev)
print("BLOCKED_EXISTS=", os.path.exists(r"C:/aios/news_collector/_blocked.json"))

# prev echo rows (backfill duplicates in cur that came from prev file)
echo = sum(1 for r in cur if r.get("content") in prev_contents)
print("PREV_ECHO_ROWS=", echo)

tail = cur[BASE:]
print("TAIL_COUNT=", len(tail))
uniq_c, uniq_t = len(set(r.get("content") for r in tail)), len(set(r.get("ts") for r in tail))
print("TAIL_UNIQ_CONTENT=", uniq_c, "TAIL_UNIQ_TS=", uniq_t)

empty_title = sum(1 for r in cur if not r.get("title"))
tail_empty_title = sum(1 for r in tail if not r.get("title"))
print("EMPTY_TITLE_TOTAL=", empty_title, "EMPTY_TITLE_TAIL=", tail_empty_title)

new_events = 0
for r in tail:
    in_prev = r.get("content") in prev_contents
    if not in_prev:
        new_events += 1
    t = r.get("ts", "")
    c = r.get("content", "")
    ti = r.get("title", "") or ""
    print(("NEW " if not in_prev else "ECHO") + " | ts=" + t + " | in_prev_ts=" + str(t in prev_ts) + " | title_len=" + str(len(ti)) + " | len=" + str(len(c)) + " | " + c[:60].replace("\n", " "))

fields = set()
for r in cur:
    fields.update(r.keys())
print("FIELDSET=", sorted(fields))
print("TS_MAX=", max(r.get("ts", "") for r in cur) if cur else "")
