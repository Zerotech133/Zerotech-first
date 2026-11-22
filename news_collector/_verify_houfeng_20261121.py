# -*- coding: utf-8 -*-
import os, json, re

HERE = os.path.dirname(os.path.abspath(__file__))
HQ = HERE
DATA = os.path.join(os.path.dirname(HERE), "data")

qpath = os.path.join(HQ, "target_queue_houfeng.json")
wpath = os.path.join(HQ, "houfeng_watchlist.json")

q = json.load(open(qpath, encoding="utf-8"))
w = json.load(open(wpath, encoding="utf-8"))

def cp(s):
    return ",".join(str(ord(c)) for c in str(s))

print("=== target_queue_houfeng.json ===")
print("generated_at:", q.get("generated_at"))
print("total:", q.get("total"), "len(all):", len(q.get("all") or []),
      "len(actionable):", len(q.get("actionable") or []),
      "len(candidate_pool):", len(q.get("candidate_pool") or []))
print("candidate_pool_signal_date:", repr(q.get("candidate_pool_signal_date")))
print("signal_date codepoints:", cp(q.get("candidate_pool_signal_date")))
v = q.get("xq_include_candidates")
print("xq_include_candidates repr:", repr(v), "type:", type(v).__name__)
print("xq_include_candidates codepoints:", cp(v))

# raw byte scan of the switch value from the file itself (not via parsed object)
raw = open(qpath, "rb").read().decode("utf-8")
m = re.search(r'"xq_include_candidates"\s*:\s*(true|false)', raw, re.I)
print("raw switch token:", repr(m.group(1)) if m else "NOT FOUND",
      "codepoints:", cp(m.group(1)) if m else "-")

print()
print("=== houfeng_watchlist.json ===")
print("asof:", w.get("asof"), "signal_date:", repr(w.get("signal_date")))
print("signal_date codepoints:", cp(w.get("signal_date")))
print("picks:", len(w.get("picks") or []), "collected_ashare:", len(w.get("collected_ashare") or []))
bd = w.get("breakdown") or {}
print("breakdown SZ/SH/BJ:", len(bd.get("SZ") or []), len(bd.get("SH") or []), len(bd.get("BJ") or []))
cpm = w.get("candidate_pool") or {}
print("candidate_pool n:", cpm.get("n_candidates"), "gold_checks_passed:", cpm.get("gold_checks_passed"),
      "net_new_vs_picks:", cpm.get("net_new_vs_picks"))
print("xq_queue_status:", cpm.get("xq_queue_status"))

print()
print("=== cumulative landing under C:/aios/data ===")
for name in ("irm", "sse", "taoguba"):
    d = os.path.join(DATA, name)
    files = [f for f in os.listdir(d) if f.endswith(".jsonl")] if os.path.isdir(d) else []
    lines = 0
    for f in files:
        try:
            with open(os.path.join(d, f), "rb") as fh:
                lines += sum(1 for _ in fh)
        except Exception:
            pass
    print("%-8s files=%d lines=%d" % (name, len(files), lines))
