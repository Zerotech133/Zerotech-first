# -*- coding: utf-8 -*-
"""第 96 轮复核：BASE=130 尾切片 + in_prev/in_head 双判"""
import json, os

CUR = r'C:/aios/data/flash/flash_20261122.jsonl'
PREV = r'C:/aios/data/flash/flash_20261121.jsonl'
BASE = 130

def load(p):
    rows = []
    if not os.path.exists(p):
        return rows
    with open(p, encoding='utf-8') as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                rows.append(json.loads(ln))
            except Exception:
                rows.append({'_bad': ln})
    return rows

cur = load(CUR)
prev = load(PREV)
prev_c = set(r.get('content') for r in prev)
head_c = set(r.get('content') for r in cur[:BASE])

print('cur_rows', len(cur), 'prev_rows', len(prev))
print('delta', len(cur) - BASE)

bad = sum(1 for r in cur if '_bad' in r)
contents = [r.get('content') for r in cur]
ts = [r.get('ts') for r in cur]
print('bad', bad)
print('content_unique', len(set(contents)), '/', len(contents))
print('ts_unique', len(set(ts)), '/', len(ts))
empty_title = sum(1 for r in cur if not (r.get('title') or '').strip())
print('empty_title', empty_title, '/', len(cur))
print('fieldsets', set(tuple(sorted(r.keys())) for r in cur if '_bad' not in r))
print('ts_max', max(ts) if ts else None)
echo = sum(1 for r in cur if r.get('content') in prev_c)
print('PREV_ECHO_ROWS', echo)

tail = cur[BASE:]
print('--- tail', len(tail), '---')
real = 0
for i, r in enumerate(tail, start=BASE + 1):
    c = r.get('content') or ''
    in_prev = c in prev_c
    in_head = c in head_c
    if not in_prev:
        real += 1
    print(i, r.get('ts'), 'len=%d' % len(c), 'title_len=%d' % len((r.get('title') or '')),
          'in_prev=%s in_head=%s' % (in_prev, in_head), repr(c[:38]))
print('REAL_NEW_vs_prev', real)

from collections import Counter
dup_ts = {k: v for k, v in Counter(ts).items() if v > 1}
print('dup_ts_pairs', dup_ts)
