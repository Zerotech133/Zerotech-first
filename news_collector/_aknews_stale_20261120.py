# -*- coding: utf-8 -*-
"""只读：逐票 latest ts，找出滞后票（latest < 2026-11-19）。"""
import json
import os

D = r"C:\aios\data\aknews"
rows = {}
for fn in os.listdir(D):
    if not fn.endswith(".jsonl"):
        continue
    code = fn.replace(".jsonl", "")
    latest = ""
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
                continue
            ts = str(o.get("ts") or "")
            if ts > latest:
                latest = ts
    rows[code] = (n, latest)

for c in ("605179", "002768", "002788"):
    if c in rows:
        print("CHECK", c, "rows=", rows[c][0], "latest=", rows[c][1])

stale = [(c, n, t) for c, (n, t) in rows.items() if t < "2026-11-19"]
stale.sort(key=lambda x: x[2])
print("STALE_COUNT(<2026-11-19)=", len(stale))
for c, n, t in stale[:15]:
    print("  STALE", c, "rows=", n, "latest=", t)
