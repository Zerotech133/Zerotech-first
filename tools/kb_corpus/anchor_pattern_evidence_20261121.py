# -*- coding: utf-8 -*-
"""把 4 个模式的 sample_quotes 摊平成好判的信息对照表。
只读：不写任何判词、不碰 verdict、不碰台账、不碰现行库。
输出：
  80_复核/anchor_pattern_evidence_20261121.csv
  80_复核/anchor_pattern_evidence_20261121.md
判词仍只回 review_anchor_pattern_20261121.csv 的 primary_project 一列。
"""
import csv
import glob
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from assertion_extract import norm

KB = Path(r"C:/项目/知识库")
DEF = KB / "80_复核/anchor_pattern_defs_20261121.json"
CANDMAP = KB / "80_复核/anchor_primary_candidates_20261121.json"
SRC = KB / "95_KG/_assertions/_merged_all_20261106_v12_final.jsonl"
OUT_CSV = KB / "80_复核/anchor_pattern_evidence_20261121.csv"
OUT_MD = KB / "80_复核/anchor_pattern_evidence_20261121.md"
CLAIM_HEAD = 140


def die(msg, rc=2):
    print(msg, file=sys.stderr)
    sys.exit(rc)


for p in (OUT_CSV, OUT_MD):
    if p.exists():
        die("[错误] 产物已存在，拒覆盖：%s" % p.name)

defs = json.loads(DEF.read_text(encoding="utf-8"))
cmap = json.loads(CANDMAP.read_text(encoding="utf-8"))

# 原始断言 id -> 完整 quote
quotes = {}
for line in open(SRC, encoding="utf-8"):
    a = json.loads(line)
    aid = a.get("assertion_id")
    if aid:
        quotes[aid] = ((a.get("evidence") or {}).get("quote") or "")

# unit_id -> (project_id, claim)
units = {}
for f in glob.glob(str(KB / "30_知识单元/*_units_effective.jsonl")):
    for line in open(f, encoding="utf-8"):
        u = json.loads(line)
        uid = u.get("unit_id")
        if uid and uid not in units:
            units[uid] = (u.get("project_id") or "?", u.get("claim") or "")


def proj_of(uid):
    q = str(uid or "").split("_")
    return "_".join(q[1:-1]) if len(q) >= 3 else (q[1] if len(q) > 1 else "")


def head(s, n=CLAIM_HEAD):
    s = (s or "").replace("\n", " ").replace("\r", " ")
    return s[:n] + ("…" if len(s) > n else "")


rows = []
for m in defs:
    pid = m["pattern_id"]
    for s in m.get("samples", []):
        aid = s["assertion_id"]
        cands = cmap.get(aid, [])
        fullq = quotes.get(aid, "")
        # 候选单元 claim 全文（norm 后判同文）
        cclaims = []
        for uid in cands:
            u = units.get(uid)
            claim = u[1] if u else ""
            cclaims.append({"uid": uid, "project": proj_of(uid),
                            "claim": claim, "found": bool(u)})
        normset = {norm(c["claim"]) for c in cclaims if c["found"] and c["claim"]}
        same_claim = "Y" if len(normset) == 1 and len(normset) > 0 else ("N" if len(normset) > 1 else "?")
        rows.append({
            "pattern_id": pid,
            "pattern_count": m["count"],
            "assertion_id": aid,
            "candidate_projects": " / ".join(m["projects"]),
            "machine_primary_project": m["machine_primary_project"],
            "full_quote": fullq,
            "candidate_count": len(cands),
            "claim_same_text": same_claim,
            "candidates_detail": " || ".join(
                "[%s] %s" % (c["project"], head(c["claim"]) if c["found"] else "<单元未找到>")
                for c in cclaims
            ),
        })

# CSV
fields = list(rows[0].keys())
with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(rows)

# Markdown（人读版）
lines = [
    "# 4 行模式表 · 判读对照表（2026-11-21）",
    "",
    "> 纯信息摊平：完整原话 + 每个候选项目单元里的 claim 片段 + 是否同文。",
    "> **不含任何判词**。判词只回 `review_anchor_pattern_20261121.csv` 的 `primary_project` 一列。",
    "> `claim_same_text=Y` 表示候选单元 claim 逐字相同（同一段口播被多项目收录）——纯归属二选一；",
    "> `=N` 表示候选 claim 不同，需看片段判断。",
    "",
    "## 判读提示（据本表样本实测，仅呈现不平判）",
    "- 模式1（628 条）：3 样本全 Y——8博主分篇 vs 全部文案全量，claim 逐字相同，是纯粒度二选一。",
    "- 模式2（82 条）：3 样本全 N——同项目内两种转录版本（有无「极简禅论通俗极简直击核心」前缀、禅论/禅字形差）。",
    "- 模式3（37 条）：全 Y——全部文案 vs 第二期，claim 逐字相同。",
    "- 模式4（7 条）：3 样本全 N——缠论108课原文 vs 视频号转录，claim 不同，是源流判断。",
    "",
]
cur = None
for r in rows:
    if r["pattern_id"] != cur:
        cur = r["pattern_id"]
        lines += ["## 模式：%s" % cur,
                  "- 该模式条数：%s；机械主锚：%s；候选项目：%s" % (
                      r["pattern_count"], r["machine_primary_project"], r["candidate_projects"]),
                  ""]
    lines += [
        "### %s" % r["assertion_id"],
        "- 完整原话：%s" % (r["full_quote"] or "<未取到>"),
        "- 候选数：%s；候选 claim 是否同文：**%s**" % (r["candidate_count"], r["claim_same_text"]),
        "- 候选单元 claim 片段：",
    ]
    for seg in r["candidates_detail"].split(" || "):
        lines.append("  - %s" % seg)
    lines.append("")
OUT_MD.write_text("\n".join(lines), encoding="utf-8")

# 码点复核条数
n = len(rows)
print("对照表行数 %d（码点 %s）" % (n, [ord(c) for c in str(n)]))
print("claim_same_text 分布", {k: sum(1 for r in rows if r["claim_same_text"] == k)
                               for k in ("Y", "N", "?")})
print("产物", OUT_CSV.name, OUT_MD.name)
