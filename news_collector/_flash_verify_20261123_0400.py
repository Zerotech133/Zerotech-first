import json, io, os

D = "C:/aios/data/flash"
CUR = os.path.join(D, "flash_20261123.jsonl")
PRV = os.path.join(D, "flash_20261122.jsonl")
BASE = 28  # 上一轮（02:58）执行后的行数

def load(p):
    rows = []
    with io.open(p, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows

cur = load(CUR)
prv = load(PRV)
print("cur_lines=%d" % len(cur))
print("prv_lines=%d" % len(prv))
print("delta=%d" % (len(cur) - BASE))

contents = [r.get("content", "") for r in cur]
tss = [r.get("ts", "") for r in cur]
print("content_unique=%d/%d" % (len(set(contents)), len(contents)))
print("ts_unique=%d/%d" % (len(set(tss)), len(tss)))

bad = [i for i, r in enumerate(cur) if not r.get("content") or not r.get("ts")]
print("bad=%d" % len(bad))

empty_title = sum(1 for r in cur if not r.get("title"))
print("empty_title=%d/%d" % (empty_title, len(cur)))

fields = set()
for r in cur:
    fields |= set(r.keys())
print("fields=%s" % sorted(fields))

prv_set = set(r.get("content", "") for r in prv)
prv_ts = set(r.get("ts", "") for r in prv)

print("--- new tail rows (idx>=%d) ---" % BASE)
for i in range(BASE, len(cur)):
    r = cur[i]
    c = r.get("content", "")
    print("%d| in_prev=%s | ts=%s | tlen=%d | clen=%d | title=%s | %s" % (
        i, c in prv_set, r.get("ts", ""), len(r.get("title") or ""), len(c),
        (r.get("title") or "")[:40], c[:90].replace("\n", " ")))

echo = sum(1 for r in cur if r.get("content", "") in prv_set)
print("PREV_ECHO_ROWS=%d" % echo)
print("ts_max=%s" % (max(tss) if tss else "NA"))
