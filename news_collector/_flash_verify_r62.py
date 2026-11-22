import json, io, sys, collections
p = r"C:/aios/data/flash/flash_20261121.jsonl"
rows = []
bad = 0
with io.open(p, encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            bad += 1
n = len(rows)
keys = collections.Counter()
for r in rows:
    keys[frozenset(r.keys())] += 1
ts = [r.get("ts") for r in rows]
content = [r.get("content") for r in rows]
titles = [r.get("title") for r in rows]
empty_title = sum(1 for t in titles if not (t or "").strip())
dup_ts = [k for k, v in collections.Counter(ts).items() if v > 1]
dup_c = [k for k, v in collections.Counter(content).items() if v > 1]
print("rows =", n)
print("bad  =", bad)
print("keysets =", dict(keys))
print("ts_unique =", len(set(ts)), "of", n)
print("content_unique =", len(set(content)), "of", n)
print("empty_title =", empty_title, "ratio = %.1f%%" % (100.0 * empty_title / n if n else 0))
print("dup_ts =", dup_ts)
print("dup_content_count =", len(dup_c))
print("ts_min =", min(t for t in ts if t))
print("ts_max =", max(t for t in ts if t))
print("--- last 10 rows ---")
for r in rows[-10:]:
    print(r.get("ts"), "|", (r.get("title") or "<EMPTY>")[:40], "|", len(r.get("content") or ""), "chars")
