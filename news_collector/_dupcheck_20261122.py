import json, os, collections
D = r"C:\aios\data\aknews"
dups = []
for fn in sorted(os.listdir(D)):
    if not fn.endswith(".jsonl"):
        continue
    urls = collections.Counter()
    n = 0
    with open(os.path.join(D, fn), "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            n += 1
            try:
                o = json.loads(line)
            except Exception:
                urls["<BADJSON>"] += 1
                continue
            urls[str(o.get("url") or "")] += 1
    d = {u: c for u, c in urls.items() if c > 1}
    if d:
        dups.append((fn, n, d))
print("FILES_WITH_DUP=", len(dups))
for fn, n, d in dups[:10]:
    print(fn, "lines=", n, "dups=", list(d.items())[:3])
