import json, os, datetime
D = r"C:\aios\data\aknews"
codes = [l.strip() for l in open("_codes_registry974.txt", encoding="utf-8") if l.strip()][:14]
print("registry_head=", codes[:6])
for c in codes:
    p = os.path.join(D, c + ".jsonl")
    if not os.path.exists(p):
        print(c, "MISSING")
        continue
    n = 0
    c21 = 0
    with open(p, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            n += 1
            try:
                o = json.loads(line)
            except Exception:
                continue
            ts = str(o.get("ts") or "")
            if ts[:10] == "2026-11-21":
                c21 += 1
    mt = datetime.datetime.fromtimestamp(os.path.getmtime(p)).strftime("%H:%M:%S")
    print(c, "lines=", n, "rows_1121=", c21, "mtime=", mt)
