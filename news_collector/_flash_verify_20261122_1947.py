# -*- coding: utf-8 -*-
"""flash 增量复核 2026-11-22 19:47 轮（第 92 轮）
口径：BASE=执行前行数；尾切片逐行核 in_prev(vs 11-21 文件) / in_head(vs 本日前 BASE 行)
铁律：跨日首轮回填会造成行数差虚高，真实增量必须按 content 去重判定。
"""
import io, os, json, datetime

TODAY = r'C:/aios/data/flash/flash_20261122.jsonl'
PREV = r'C:/aios/data/flash/flash_20261121.jsonl'
BASE = 107

def load(p):
    rows = []
    if not os.path.exists(p):
        return rows
    with io.open(p, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                rows.append({'__bad__': line[:80]})
    return rows

cur = load(TODAY)
prev = load(PREV)
head = cur[:BASE]
tail = cur[BASE:]

prev_contents = set(r.get('content', '') for r in prev)
head_contents = set(r.get('content', '') for r in head)

print('BASE_LINES', BASE)
print('NOW_LINES', len(cur))
print('DELTA', len(cur) - BASE)
print('BAD_JSON', sum(1 for r in cur if '__bad__' in r))
print('PREV_LINES', len(prev))
print('PREV_ECHO_ROWS', sum(1 for r in cur if r.get('content', '') in prev_contents))
print('CONTENT_UNIQ', len(set(r.get('content', '') for r in cur)), '/', len(cur))
ts_list = [r.get('ts', '') for r in cur]
print('TS_UNIQ', len(set(ts_list)), '/', len(cur))
dup_ts = sorted(set(t for t in ts_list if ts_list.count(t) > 1))
print('DUP_TS', dup_ts)
print('EMPTY_TITLE', sum(1 for r in cur if not r.get('title')))
print('FIELDSETS', sorted(set(tuple(sorted(r.keys())) for r in cur)))
print('TS_MAX', max(ts_list) if ts_list else 'NA')
print('--- TAIL ---')
for i, r in enumerate(tail, start=BASE + 1):
    c = r.get('content', '')
    print(i, r.get('ts'), '| in_prev=%s in_head=%s | title=%d字 | content=%d字 | %s'
          % (c in prev_contents, c in head_contents,
             len(r.get('title') or ''), len(c), (r.get('title') or '(空)')[:40]))
print('--- END ---')
print('REAL_NEW_HEADS', sum(1 for r in tail if r.get('content', '') not in prev_contents and r.get('content', '') not in head_contents))
