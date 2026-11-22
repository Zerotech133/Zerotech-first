# -*- coding: utf-8 -*-
"""flash 增量采集复核（第 68 轮，2026-11-21 17:34）
口径：读落盘 jsonl 计数，不采信控制台打印。
"""
import os, json, collections

LOG = r"C:\aios\news_collector\_flash_daily.log"
DATA = r"C:\aios\data\flash"

# 1) 日志尾部
b = open(LOG, "rb").read()
lines = [x for x in b.split(b"\n") if x.strip()]
print("==== log tail (last 3) ====")
for l in lines[-3:]:
    print(l.decode("utf-8", "replace"))

# 2) 当日文件
fn = os.path.join(DATA, "flash_20261121.jsonl")
print("==== file ====", fn, "exists=", os.path.exists(fn))
rows = []
bad = 0
with open(fn, "r", encoding="utf-8") as f:
    for ln in f:
        ln = ln.strip()
        if not ln:
            continue
        try:
            rows.append(json.loads(ln))
        except Exception:
            bad += 1
print("total_rows=", len(rows), "bad=", bad)

# 3) 唯一性与字段
contents = [r.get("content", "") for r in rows]
tss = [r.get("ts", "") for r in rows]
fields = set()
for r in rows:
    fields |= set(r.keys())
print("fields=", sorted(fields))
print("content_unique=", len(set(contents)), "/", len(contents))
print("ts_unique=", len(set(tss)), "/", len(tss))
dup_ts = [(k, v) for k, v in collections.Counter(tss).items() if v > 1]
print("dup_ts=", sorted(dup_ts))

title_empty = sum(1 for r in rows if not r.get("title"))
print("empty_title=", title_empty, "/", len(rows),
      "=%.1f%%" % (100.0 * title_empty / len(rows) if rows else 0))

print("ts_min=", min(tss) if tss else None, "ts_max=", max(tss) if tss else None)

# 4) meta 侧车（若有）
for name in ("_flash_state.json", "_blocked.json"):
    p = os.path.join(r"C:\aios\news_collector", name)
    print(name, "exists=", os.path.exists(p))

# 5) 前一日文件定格
prev = os.path.join(DATA, "flash_20261120.jsonl")
if os.path.exists(prev):
    n = sum(1 for ln in open(prev, "r", encoding="utf-8") if ln.strip())
    print("flash_20261120 rows=", n)

# 6) 尾部 10 条摘要
print("==== last 10 rows ====")
for r in rows[-10:]:
    t = (r.get("title") or "")[:40]
    c = (r.get("content") or "").replace("\n", " ")[:60]
    print(r.get("ts"), "| title:", t, "| content:", c)
