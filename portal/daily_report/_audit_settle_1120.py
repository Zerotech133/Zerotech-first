# -*- coding: utf-8 -*-
"""核对当日（20261120）到期项：cohorts/*/maturities 推算 vs settlements.jsonl 实落。只读。"""
import json, glob, os, collections

BASE = os.path.dirname(os.path.abspath(__file__))
TODAY = "20261120"

rows = []
for p in sorted(glob.glob(os.path.join(BASE, "cohorts", "*.json"))):
    name = os.path.basename(p)
    if not name.startswith("cohort_"):
        continue
    try:
        d = json.load(open(p, encoding="utf-8"))
    except Exception as e:
        rows.append((name, "PARSE_ERR", str(e)))
        continue
    asof = d.get("asof") or name.split("_")[1]
    pool = d.get("pool") or ""
    mat = d.get("maturities") or {}
    for k, v in mat.items():
        rows.append((f"{asof}/{pool}", k, v))

print("cohort_files=%d  maturity_entries=%d" % (
    len([1 for p in glob.glob(os.path.join(BASE, "cohorts", "cohort_*.json"))]), len(rows)))

due = [r for r in rows if len(r) == 3 and str(r[2]) == TODAY]
print("\n== due today (%s): %d ==" % (TODAY, len(due)))
for r in sorted(due, key=lambda x: (str(x[0]), str(x[1]))):
    print("  cohort=%-24s m=%-3s mat=%s" % (r[0], r[1], r[2]))

# 汇总每个到期日的条数（用于看是否整体滞后）
cnt = collections.Counter(str(r[2]) for r in rows if len(r) == 3)
print("\n== maturities 分布 (到期日: 条数) ==")
for k in sorted(cnt):
    print("  %s : %d" % (k, cnt[k]))

sp = os.path.join(BASE, "cohorts", "settlements.jsonl")
lines = [l for l in open(sp, encoding="utf-8").read().splitlines() if l.strip()]
print("\n== settlements.jsonl 行数 = %d ==" % len(lines))
mc = collections.Counter()
today_rows = []
for l in lines:
    try:
        o = json.loads(l)
    except Exception:
        continue
    m = str(o.get("m") or o.get("asof_m") or "")
    mc[m] += 1
    if m == TODAY:
        today_rows.append(o)
print("m=%s 结算条数 = %d" % (TODAY, len(today_rows)))
for o in today_rows:
    print("  ", json.dumps(o, ensure_ascii=False))

print("\n== 近期到期日 settlements 覆盖 ==")
for k in sorted(mc)[-8:]:
    print("  m=%s : %d 条" % (k, mc[k]))
