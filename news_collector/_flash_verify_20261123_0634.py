import json, os, collections

BASE = 33
P = r'C:/aios/data/flash/flash_20261123.jsonl'
P22 = r'C:/aios/data/flash/flash_20261122.jsonl'

def load(p):
    rows = []
    with open(p, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                rows.append({'__bad__': True, 'raw': line})
    return rows

cur = load(P)
prev = load(P22)
prev_c = set(r.get('content') for r in prev)
head_c = set(r.get('content') for r in cur[:BASE])

bad = sum(1 for r in cur if r.get('__bad__'))
fields = collections.Counter()
for r in cur:
    if not r.get('__bad__'):
        fields[tuple(sorted(r.keys()))] += 1

cont = [r.get('content') for r in cur if not r.get('__bad__')]
ts = [r.get('ts') for r in cur if not r.get('__bad__')]
dup_c = len(cont) - len(set(cont))
dup_ts = len(ts) - len(set(ts))
empty_title = sum(1 for r in cur if not r.get('__bad__') and not r.get('title'))

print('cur_rows=%d prev_rows=%d delta=%d' % (len(cur), len(prev), len(cur) - BASE))
print('bad=%d dup_content=%d dup_ts=%d empty_title=%d' % (bad, dup_c, dup_ts, empty_title))
print('fields=%s' % dict(fields))
print('ts_max=%s' % (max(ts) if ts else None))

tail = cur[BASE:]
print('--- tail %d rows ---' % len(tail))
in_prev_cnt = 0
for i, r in enumerate(tail, start=BASE + 1):
    c = r.get('content', '')
    ip = c in prev_c
    ih = c in head_c
    if ip:
        in_prev_cnt += 1
    print('%d|in_prev=%s|in_head=%s|ts=%s|title=%s|len=%d|%s' % (
        i, ip, ih, r.get('ts'), (r.get('title') or '<EMPTY>')[:20], len(c), c[:60].replace('\n', ' ')))
print('PREV_ECHO_ROWS=%d  REAL_NEW=%d' % (in_prev_cnt, len(tail)))

# 同秒多行检查（全文件）
by_ts = collections.defaultdict(list)
for r in cur:
    if not r.get('__bad__'):
        by_ts[r.get('ts')].append(len(r.get('content', '')))
for t, ls in by_ts.items():
    if len(ls) > 1:
        print('DUP_TS %s -> lens=%s' % (t, ls))
