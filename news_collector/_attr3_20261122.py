import json, os, collections
D = r"C:\aios\data\aknews"
no_ts = 0
cnt = collections.Counter()
for fn in os.listdir(D):
    if not fn.endswith(".jsonl"):
        continue
    with open(os.path.join(D, fn), encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            ts = str(o.get("ts") or "")
            if not ts:
                no_ts += 1
            cnt[ts[:10]] += 1
print("ROWS_NO_TS=", no_ts)
print("D1120=", cnt.get("2026-11-20"), "D1121=", cnt.get("2026-11-21"), "D1122=", cnt.get("2026-11-22"))
print("TOTAL=", sum(cnt.values()))
