# -*- coding: utf-8 -*-
"""628 / 82 模式「判读同质性」全量分析（2026-11-21）。

目的：回答质量报告「628 条 / 83.3% 集中度，优先复核再批量判」——
用全量（非 3 条样本）统计候选单元 claim 是否逐字相同，判断批量判词是否安全。

边界：只读。不写任何判词列、不动人判表/台账/现行库/主图/stage。
产物：anchor_pattern_homogeneity_20261121.jsonl + .md（独立文件，防覆盖 rc=2）。
"""
import json, glob, sys, collections, os

sys.path.insert(0, r"C:/项目/老田的AI助手/tools/kb_corpus")
from assertion_extract import norm

CAND = r"C:/项目/知识库/80_复核/anchor_primary_candidates_20261121.json"
UNIT_GLOB = r"C:/项目/知识库/30_知识单元/*_units_effective.jsonl"
OUT = r"C:/项目/知识库/80_复核/anchor_pattern_homogeneity_20261121.jsonl"
SUM = r"C:/项目/知识库/80_复核/anchor_pattern_homogeneity_20261121.md"

for p in (OUT, SUM):
    if os.path.exists(p):
        print("REFUSE_OVERWRITE rc=2:", p, file=sys.stderr)
        sys.exit(2)


def proj(uid):
    q = str(uid or "").split("_")
    return "_".join(q[1:-1]) if len(q) >= 3 else (q[1] if len(q) > 1 else "")


# 单元 claim 索引（现行 effective，只读）
units = {}
for f in sorted(glob.glob(UNIT_GLOB)):
    with open(f, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                u = json.loads(line)
            except Exception:
                continue
            uid = u.get("unit_id")
            if uid:
                units[uid] = u.get("claim") or ""

P1 = "视频号学习_8博主"
P2 = "视频号学习_全部文案_20261108"
P3 = "视频号学习_第二期"
P4 = "微信公众号_缠论108课_20261110"


def which_pattern(cands):
    ps = set(proj(u) for u in cands)
    if ps == {P1, P2}:
        return "P1_628"
    if ps == {P2}:
        return "P2_82"
    if ps == {P2, P3}:
        return "P3_37"
    if ps == {P1, P2, P4}:
        return "P4_7"
    return "OTHER"


cm = json.load(open(CAND, encoding="utf-8"))
rows = []
stat = collections.defaultdict(collections.Counter)
for aid, cands in cm.items():
    pat = which_pattern(cands)
    claims = [norm(units.get(u, "")) for u in cands]
    nonempty = [c for c in claims if c]
    same = len(set(nonempty)) <= 1 if nonempty else False
    miss = sum(1 for u in cands if u not in units)
    stat[pat]["n"] += 1
    stat[pat]["same_Y" if same else "same_N"] += 1
    if miss:
        stat[pat]["missing_unit"] += 1
    stat[pat]["cand_%d" % min(len(cands), 5)] += 1
    rows.append({
        "assertion_id": aid,
        "pattern": pat,
        "candidate_count": len(cands),
        "claim_same_text": "Y" if same else "N",
        "distinct_claims": len(set(nonempty)),
        "missing_units": miss,
        "machine_primary": cands[0],
        "machine_primary_project": proj(cands[0]),
    })

with open(OUT, "w", encoding="utf-8") as f:
    for r in rows:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")

# 码点复核（防串味）
def cp(s):
    return [ord(c) for c in str(s)]

lines = [
    "# 主锚模式判读同质性全量分析（2026-11-21）",
    "",
    "- 目的：核对质量报告『628 条 / 83.3% 集中度，优先复核再批量判』——用**全量**（非 3 条样本）统计候选 claim 是否逐字相同。",
    "- 方法：对每个候选 unit_id 取现行 effective 单元 claim，经 `assertion_extract.norm()` 归一，去重计数；全部相同=Y（纯粒度/归属二选一），有差异=N（同项目多版本或原文/转录）。",
    "- 边界：只读分析。**未写任何判词列**，未碰人判四批 / 台账 / 现行库 / 主图 / revive stage。",
    "",
    "## 全量结果",
    "",
    "| 模式 | 条数 | claim 同文 Y | claim 异文 N | 缺单元 | 批量判安全性 |",
    "|---|---|---|---|---|---|",
]
label = {
    "P1_628": "8博主｜全部文案",
    "P2_82": "全部文案（项目内）",
    "P3_37": "全部文案｜第二期",
    "P4_7": "缠论108课｜8博主｜全部文案",
}
for pat in ("P1_628", "P2_82", "P3_37", "P4_7", "OTHER"):
    s = stat.get(pat)
    if not s or not s["n"]:
        continue
    safe = "同文占多数，批量判信息损失小" if s["same_Y"] > s["same_N"] else "异文占多数，需 per_row 逐条"
    lines.append("| %s | %d | %d | %d | %d | %s |" % (
        label.get(pat, pat), s["n"], s["same_Y"], s["same_N"], s["missing_unit"], safe))

lines += [
    "",
    "## 结论（信息性，不替人判）",
    "",
    "- 若某模式 Y 占绝大多数：批量判只决定『挂哪个项目』，claim 文本一样，**批量判安全**，可按模式表一行覆盖。",
    "- 若某模式 N 占多数（如同项目多转录版本 / 原文 vs 转录）：项目级判词区分不了单元，**该模式需 per_row**，具体 unit_id 到逐条表选。",
    "- 本报告只给分布，不写 `primary_project` / `primary_choice`——判词仍由人填。",
    "",
    "## 码点复核（防输出串味）",
    "",
]
for pat in ("P1_628", "P2_82", "P3_37", "P4_7"):
    s = stat.get(pat)
    if s and s["n"]:
        lines.append("- %s n=%s same_Y=%s same_N=%s" % (
            pat, cp(s["n"]), cp(s["same_Y"]), cp(s["same_N"])))

open(SUM, "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("HOMOGENEITY_OK rows=%d" % len(rows))
for pat in ("P1_628", "P2_82", "P3_37", "P4_7", "OTHER"):
    s = stat.get(pat)
    if s and s["n"]:
        print(" ", label.get(pat, pat), "n=%d Y=%d N=%d miss=%d" % (
            s["n"], s["same_Y"], s["same_N"], s["missing_unit"]))
