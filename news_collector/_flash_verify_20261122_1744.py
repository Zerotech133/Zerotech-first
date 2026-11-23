# -*- coding: utf-8 -*-
"""flash 增量复核：环 90（2026-11-22 17:44 轮）"""
import json, os, collections

FLASH = "C:/aios/data/flash"
CUR = os.path.join(FLASH, "flash_20261122.jsonl")
PREV = os.path.join(FLASH, "flash_20261121.jsonl")
BASE = 85  # 执行前今日文件行数

def load(p):
    rows = []
    bad = 0
    with open(p, "r", encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                rows.append(json.loads(ln))
            except Exception:
                bad += 1
    return rows, bad

cur, bad = load(CUR)
prev, _ = load(PREV)

print("cur_lines=%d  prev_lines=%d  bad=%d" % (len(cur), len(prev), bad))

# content / ts 唯一性
c_cnt = collections.Counter(r.get("content", "") for r in cur)
t_cnt = collections.Counter(r.get("ts", "") for r in cur)
dup_c = {k: v for k, v in c_cnt.items() if v > 1}
dup_t = {k: v for k, v in t_cnt.items() if v > 1}
print("content_unique=%d  ts_unique=%d" % (len(c_cnt), len(t_cnt)))
print("dup_content_pairs=%d  dup_ts_pairs=%d" % (len(dup_c), len(dup_t)))
for k, v in list(dup_t.items())[:6]:
    print("  DUP_TS %s x%d" % (k, v))

# 字段集与空 title
keysets = set(frozenset(r.keys()) for r in cur)
print("keysets=%s" % ([sorted(k) for k in keysets],))
empty_title = [i for i, r in enumerate(cur) if not str(r.get("title", "")).strip()]
print("empty_title=%d/%d  idx=%s" % (len(empty_title), len(cur), empty_title))

# ts 范围
ts_all = [r.get("ts", "") for r in cur if r.get("ts")]
print("ts_min=%s  ts_max=%s" % (min(ts_all), max(ts_all)))

# 尾切片逐条判是否为新（不在 prev、也不在前 BASE 行）
prev_set = set(r.get("content", "") for r in prev)
head_set = set(r.get("content", "") for r in cur[:BASE])
new_rows = cur[BASE:]
print("\n--- tail slice (BASE=%d, delta=%d) ---" % (BASE, len(new_rows)))
for i, r in enumerate(new_rows):
    c = r.get("content", "")
    print("[%d] ts=%s len=%d in_prev=%s in_head=%s title=%s"
          % (BASE + i + 1, r.get("ts"), len(c), c in prev_set, c in head_set,
             (r.get("title") or "")[:28]))
    print("    %s" % c[:70].replace("\n", " "))

print("\nnew_in_prev=%d / %d" % (sum(1 for r in new_rows if r.get("content", "") in prev_set), len(new_rows)))
print("blocked_json_exists=%s" % os.path.exists(os.path.join(FLASH, "_blocked.json")))
