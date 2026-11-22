import json, io
p = r"C:/aios/data/flash/flash_20261121.jsonl"
rows = []
with io.open(p, encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if line:
            rows.append(json.loads(line))
seg = rows[107:]
print("new_rows =", len(seg))
for i, r in enumerate(seg, 1):
    print(i, r.get("ts"), "|", (r.get("title") or "<EMPTY>"), "|", len(r.get("content") or ""), "chars")
