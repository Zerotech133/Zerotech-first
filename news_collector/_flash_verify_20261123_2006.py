# -*- coding: utf-8 -*-
# 2026-11-23 20:06 轮复核：BASE=255 尾切片 + in_prev / in_head 双判
import json, os, collections

BASE = 255
F = r'C:/aios/data/flash/flash_20261123.jsonl'
PREV = r'C:/aios/data/flash/flash_20261122.jsonl'

rows = []
bad = 0
with open(F, 'r', encoding='utf-8', errors='replace') as fh:
    for i, line in enumerate(fh, 1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            bad += 1

total = len(rows)
prev_c = set()
if os.path.exists(PREV):
    with open(PREV, 'r', encoding='utf-8', errors='replace') as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except Exception:
                continue
            prev_c.add(o.get('content', ''))

head_c = set(r.get('content', '') for r in rows[:BASE])
contents = [r.get('content', '') for r in rows]
ts = [r.get('ts', '') for r in rows]
c_dup = sum(v - 1 for v in collections.Counter(contents).values() if v > 1)
ts_dup = sum(v - 1 for v in collections.Counter(ts).values() if v > 1)
ts_dup_keys = [k for k, v in collections.Counter(ts).items() if v > 1]
empty_title = sum(1 for r in rows if not (r.get('title') or '').strip())
fields = collections.Counter(tuple(sorted(r.keys())) for r in rows)

tail = rows[BASE:]
new_rows = []
for idx, r in enumerate(tail, BASE + 1):
    c = r.get('content', '')
    new_rows.append((idx, r.get('ts', ''), bool(r.get('title')), len(c),
                     c not in prev_c, c not in head_c, c[:40]))

print('TOTAL_ROWS', total)
print('DELTA', total - BASE)
print('BAD', bad)
print('CONTENT_DUP', c_dup)
print('TS_DUP', ts_dup, ts_dup_keys)
print('EMPTY_TITLE', empty_title, '/', total)
print('FIELDSETS', dict(fields))
print('TS_MAX', max(ts) if ts else None)
prev_echo = sum(1 for _, _, _, _, in_prev, _, _ in
                [(i, t, ti, l, a, b, c) for i, t, ti, l, a, b, c in new_rows] if not in_prev)
print('PREV_ECHO_ROWS', prev_echo)
print('--- TAIL ---')
for idx, t, has_title, ln, in_prev, in_head, head in new_rows:
    print(f'{idx}\t{t}\ttitle={int(has_title)}\tlen={ln}\tin_prev={in_prev}\tin_head={in_head}\t{head}')
