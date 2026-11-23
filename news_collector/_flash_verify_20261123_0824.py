import json, os, collections

BASE = 39
TODAY = r'C:/aios/data/flash/flash_20261123.jsonl'
PREV = r'C:/aios/data/flash/flash_20261122.jsonl'

def load(p):
    rows = []
    with open(p, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows

today = load(TODAY)
prev = load(PREV)
prev_contents = set(r.get('content', '') for r in prev)

print('TODAY_LINES', len(today))
print('PREV_LINES', len(prev))
print('DELTA', len(today) - BASE)

new = today[BASE:]
print('NEW_ROWS', len(new))

cnt = collections.Counter(r.get('content', '') for r in today)
print('CONTENT_UNIQUE', sum(1 for k, v in cnt.items() if v == 1), '/', len(cnt))
dups = [(k[:40], v) for k, v in cnt.items() if v > 1]
print('CONTENT_DUP_PAIRS', len(dups))

tsc = collections.Counter(r.get('ts', '') for r in today)
print('TS_UNIQUE', len(tsc), '/', len(today))
tsdups = [(k, v) for k, v in tsc.items() if v > 1]
print('TS_DUP_TS', sorted(tsdups))

bad = [r for r in today if not r.get('ts') or not r.get('content')]
print('BAD_ROWS', len(bad))

empty_title = sum(1 for r in today if not r.get('title'))
print('EMPTY_TITLE', empty_title, '/', len(today))
print('FIELDSETS', set(tuple(sorted(r.keys())) for r in today))

print('--- NEW ROWS DETAIL ---')
real = 0
echo = 0
for r in new:
    in_prev = r.get('content', '') in prev_contents
    # echo within today's earlier rows
    earlier = [x.get('content', '') for x in today[:BASE]] + [x.get('content', '') for x in new[:new.index(r)]]
    in_head = r.get('content', '') in earlier
    if in_prev or in_head:
        echo += 1
    else:
        real += 1
    print('|', r.get('ts'), '|', 'len=%d' % len(r.get('content', '')), '|', 'T' if r.get('title') else 'EMPTY_T', '|',
          'in_prev=%s in_head=%s' % (in_prev, in_head), '|', (r.get('title') or '')[:30], '|', r.get('content', '')[:60])

print('REAL_NEW', real, 'ECHO', echo)
print('TS_MAX_NEW', max((r.get('ts', '') for r in new), default=None))
print('TS_MIN_NEW', min((r.get('ts', '') for r in new), default=None))
