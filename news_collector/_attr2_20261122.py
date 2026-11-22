import json, os, datetime
D = r"C:\aios\data\aknews"
bad = 0
for fn in os.listdir(D):
    if not fn.endswith(".jsonl"):
        continue
    with open(os.path.join(D, fn), encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                json.loads(line)
            except Exception:
                bad += 1
print("BADJSON_LINES=", bad)
for c in ("605179", "002788", "002768", "000931"):
    p = os.path.join(D, c + ".jsonl")
    if not os.path.exists(p):
        print(c, "MISSING"); continue
    rows = []
    with open(p, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            rows.append(str(o.get("ts") or ""))
    print(c, "lines=", len(rows), "latest=", max(rows) if rows else "-")
