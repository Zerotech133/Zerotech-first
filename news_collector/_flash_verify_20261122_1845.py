# -*- coding: utf-8 -*-
# flash verify round 2026-11-22 18:45  (BASE=94, tail slice + cross-day dedup)
import io, json, os

CUR = r'C:/aios/data/flash/flash_20261122.jsonl'
PREV = r'C:/aios/data/flash/flash_20261121.jsonl'
BASE = 94

def load(p):
    rows = []
    with io.open(p, encoding='utf-8') as f:
        for ln in f:
            ln = ln.strip()
            if ln:
                rows.append(json.loads(ln))
    return rows

cur = load(CUR)
prev = load(PREV) if os.path.exists(PREV) else []
prev_contents = set(r.get('content', '') for r in prev)
prev_titles = set(r.get('title', '') for r in prev)

print('CUR_LINES', len(cur))
print('DELTA', len(cur) - BASE)
print('PREV_LINES', len(prev))

# field set
keys = set()
for r in cur:
    keys |= set(r.keys())
print('FIELDSET', sorted(keys))

bad = 0
for r in cur:
    if not isinstance(r.get('content'), str) or not r.get('content').strip():
        bad += 1
print('bad', bad)

cs = [r.get('content', '') for r in cur]
ts = [r.get('ts', '') for r in cur]
print('content_uniq', len(set(cs)), '/', len(cs))
print('ts_uniq', len(set(ts)), '/', len(ts))
from collections import Counter
dupts = [k for k, v in Counter(ts).items() if v > 1]
print('dup_ts', dupts)
empty_title = [r.get('ts') for r in cur if not (r.get('title') or '').strip()]
print('empty_title_count', len(empty_title), '/', len(cur), empty_title)

print('ts_min', min(ts) if ts else None)
print('ts_max', max(ts) if ts else None)

# tail slice check
tail = cur[BASE:]
print('--- TAIL SLICE', len(tail), 'rows ---')
for i, r in enumerate(tail, start=BASE + 1):
    c = r.get('content', '')
    t = r.get('ts', '')
    in_prev = c in prev_contents
    # also in_head: duplicate of earlier rows in same file (identical content)
    print('%d | %s | len=%d | title=%s | in_prev=%s | %s' % (
        i, t, len(c), (r.get('title') or '<EMPTY>')[:22], in_prev, c[:56].replace('\n', ' ')))

# daily-file baseline dedupe (rows before BASE)
head_contents = set(r.get('content', '') for r in cur[:BASE])
real_new = [r for r in tail if r.get('content', '') not in prev_contents and r.get('content', '') not in head_contents]
print('REAL_NEW (not in prev-day, not in head)', len(real_new))
for r in real_new:
    print('  NEW %s | %d chars | %s' % (r.get('ts'), len(r.get('content', '')), (r.get('title') or '<EMPTY>')))
print('PREV_ECHO_ROWS', len(tail) - len(real_new))
