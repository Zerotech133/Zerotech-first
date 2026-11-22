# -*- coding: utf-8 -*-
# 复核 flash 20261122 第 57 轮（14:39 触发）新增行：尾切片 + 跨文件去重
import json

CUR = 'C:/aios/data/flash/flash_20261122.jsonl'
PREV = 'C:/aios/data/flash/flash_20261121.jsonl'
BASE = 53  # 本轮执行前 11-22 文件行数


def load(p):
    rows = []
    with open(p, 'rb') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line.decode('utf-8')))
    return rows


cur = load(CUR)
prev = load(PREV)
print('cur_rows=%d  prev_rows=%d  base=%d  delta=%d' % (len(cur), len(prev), BASE, len(cur) - BASE))

tail = cur[BASE:]
print('tail_len=%d' % len(tail))
prevset = set(r.get('content', '') for r in prev)
for r in tail:
    ts = r.get('ts', '')
    title = (r.get('title') or '').strip()
    content = r.get('content', '')
    print('---')
    print('ts=%s' % ts)
    print('title_len=%d content_len=%d in_prev=%s' % (len(title), len(content), content in prevset))
    print('title=%s' % title)
    print('content_head=%s' % content[:160].replace('\n', ' '))

# 全文件一致性
cont = [r.get('content', '') for r in cur]
tss = [r.get('ts', '') for r in cur]
dupts = sorted(set(t for t in tss if tss.count(t) > 1))
print('===')
print('content_unique=%d/%d' % (len(set(cont)), len(cont)))
print('ts_unique=%d/%d' % (len(set(tss)), len(tss)))
print('dup_ts=%s' % dupts)
print('empty_title=%d/%d' % (sum(1 for r in cur if not (r.get('title') or '').strip()), len(cur)))
print('fieldsets=%s' % set(frozenset(r.keys()) for r in cur))
print('ts_max=%s' % max(tss))
print('ts_min=%s' % min(tss))
