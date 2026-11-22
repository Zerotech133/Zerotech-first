# -*- coding: utf-8 -*-
"""P0 只读探针：用 A7 硬闸的 norm() 在现行 19,738 单元里回查断言 quote。

不写任何产物，只报三件事：
  1. 2,642 条断言的 quote 在现行单元里的匹配分布（唯一 / 多处 / 无）
  2. 无匹配样例（判断是真断链还是归一化口径差异）
  3. target.text 分布（验证 P1「any 补个股」的前提是否成立）
"""
from __future__ import annotations

import collections
import glob
import json
import sys

sys.path.insert(0, r"C:/项目/老田的AI助手/tools/kb_corpus")
from assertion_extract import norm  # noqa: E402  A7 硬闸原样复用

ASSERTIONS = r"C:/项目/知识库/95_KG/_assertions/_merged_all_20261106_v12_final.jsonl"
UNITS_GLOB = r"C:/项目/知识库/30_知识单元/*_units_effective.jsonl"


def load_units():
    units = []
    for p in glob.glob(UNITS_GLOB):
        if ".bak" in p:
            continue
        for line in open(p, encoding="utf-8"):
            if not line.strip():
                continue
            d = json.loads(line)
            c = d.get("claim") or ""
            if not c:
                continue
            units.append({
                "unit_id": d["unit_id"],
                "project": d.get("project_id") or "",
                "norm": norm(c),
                "claim": c,
            })
    return units


def main():
    rows = [json.loads(l) for l in open(ASSERTIONS, encoding="utf-8") if l.strip()]
    units = load_units()
    print("断言", len(rows), "现行单元", len(units), flush=True)

    # 按项目分组，回查时只扫同项目单元（quote 里带项目语境，跨项目同句概率低；
    # 但为不漏，项目名从断言 unit_id 前缀取——现行单元 project_id 需核对是否一致）
    by_proj = collections.defaultdict(list)
    for u in units:
        # 现行 unit_id 形如 learn_laomu_notes_0001，项目名 = 去 learn_ 后去掉末段序号
        parts = u["unit_id"].split("_")
        proj = "_".join(parts[1:-1]) if len(parts) >= 3 else (parts[1] if len(parts) > 1 else "")
        u["proj"] = proj
        by_proj[proj].append(u)
    print("现行项目数", len(by_proj), "top", collections.Counter(
        {k: len(v) for k, v in by_proj.items()}).most_common(5), flush=True)

    hits = collections.Counter()
    nohit, multi = [], []
    miss_target = collections.Counter()
    for i, a in enumerate(rows):
        ev = a.get("evidence") or {}
        q = norm(ev.get("quote") or "")
        old_uid = ev.get("unit_id") or ""
        old_proj = "_".join(old_uid.split("_")[1:-1]) if old_uid.startswith("learn_") else ""
        pool = by_proj.get(old_proj, [])
        found = [u["unit_id"] for u in pool if q and q in u["norm"]]
        if not found:
            # 兜底：全库扫一次，确认不是项目名映射错
            found = [u["unit_id"] for u in units if q and q in u["norm"]]
            hits["全库兜底命中" if found else "无"] += 1
        else:
            hits["唯一" if len(found) == 1 else "多处"] += 1
        if not found and len(nohit) < 15:
            nohit.append({"aid": a["assertion_id"], "proj": old_proj,
                          "q": (ev.get("quote") or "")[:110]})
        if len(found) > 1 and len(multi) < 5:
            multi.append({"aid": a["assertion_id"], "n": len(found), "first": found[:3]})
        t = a.get("target") or {}
        miss_target[str(t.get("scope")) + "/" + str(t.get("text") or "")[:22]] += 1

    print("=== 回查分布 ===", dict(hits), flush=True)
    print("=== 无匹配样例 ===")
    for x in nohit:
        print(" ", x["aid"], x["proj"], "|", x["q"])
    print("=== 多处匹配样例 ===")
    for x in multi:
        print(" ", x)
    print("=== target scope/text top25 ===")
    for k, v in miss_target.most_common(25):
        print(" ", v, k)


if __name__ == "__main__":
    main()
