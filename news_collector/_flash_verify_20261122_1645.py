# -*- coding: utf-8 -*-
import io, json, os

BASE = 72
P22 = r"C:/aios/data/flash/flash_20261122.jsonl"
P21 = r"C:/aios/data/flash/flash_20261121.jsonl"


def load(p):
    rows = []
    with io.open(p, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                rows.append(json.loads(ln))
            except Exception:
                rows.append({"bad": True, "raw": ln})
    return rows


r22 = load(P22)
r21 = load(P21)
prev_contents = set(r.get("content") for r in r21)
prev_contents |= set(r.get("content") for r in r22[:BASE])

tail = r22[BASE:]
print("lines_22=%d base=%d delta=%d lines_21=%d" % (len(r22), BASE, len(r22) - BASE, len(r21)))

bad = sum(1 for r in r22 if r.get("bad"))
print("bad=%d" % bad)

c_all = [r.get("content") for r in r22]
t_all = [r.get("ts") for r in r22]
print("content_unique=%d/%d" % (len(set(c_all)), len(c_all)))
print("ts_unique=%d/%d" % (len(set(t_all)), len(t_all)))
dupts = [t for t in set(t_all) if t_all.count(t) > 1]
for t in sorted(dupts):
    print("  DUP_TS %s x%d" % (t, t_all.count(t)))
    for r in r22:
        if r.get("ts") == t:
            print("     len=%d title=%r" % (len(r.get("content") or ""), (r.get("title") or "")[:30]))

print("empty_title=%d/%d" % (sum(1 for r in r22 if not (r.get("title") or "").strip()), len(r22)))
print("fieldsets=%s" % sorted(set(tuple(sorted(r.keys())) for r in r22)))
print("ts_min=%s ts_max=%s" % (min(t_all), max(t_all)))

print("--- tail rows (in_prev check) ---")
new_cnt = 0
for i, r in enumerate(tail, start=BASE + 1):
    inp = r.get("content") in prev_contents
    if not inp:
        new_cnt += 1
    print("idx=%d in_prev=%s ts=%s len=%d title=%r" % (
        i, inp, r.get("ts"), len(r.get("content") or ""), (r.get("title") or "")[:24]))
print("tail_new=%d tail_total=%d" % (new_cnt, len(tail)))

backfill = sum(1 for r in r22 if r.get("content") in set(x.get("content") for x in r21))
print("backfill_dup_with_21=%d/%d" % (backfill, len(r22)))
