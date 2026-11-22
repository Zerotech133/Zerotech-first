# -*- coding: utf-8 -*-
r"""探针：7,434 条人工判定能不能 join 到 claim；34,466 条旧段档还剩什么。

只读，不写任何文件（除 stdout）。目的有三个：
  1. 判定档的 unit_id 属于哪个命名空间 —— 与旧段档 / blogger map 是否同一批 id
  2. 判定档能拿到 claim 的比例（拿不到就无法拟合，硬凑无意义）
  3. 旧段档的 video_key 长什么样 —— 若它是"日期占位"，拿它算 pit 就是造假时点

用法：python tools/kb_corpus/_probe_join_20261120.py
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

UNIT_DIR = Path(r"C:/项目/知识库/30_知识单元")
PID = "视频号学习_全部文案_20261108"
OLD_DRAFT = UNIT_DIR / f"{PID}_units_draft.jsonl.bak-20261108-1748"
CUR = UNIT_DIR / f"{PID}_units_effective.jsonl"
BLOGGER = UNIT_DIR / f"{PID}_unit_blogger_map.jsonl"
VERDICTS = [
    UNIT_DIR / f"{PID}_tier2_review_verdicts.jsonl",
    UNIT_DIR / f"{PID}_tier3_M_review_verdicts.jsonl",
    UNIT_DIR / f"{PID}_tier3_T1_review_verdicts.jsonl",
    UNIT_DIR / f"{PID}_tier3_T2_review_verdicts.jsonl",
    UNIT_DIR / f"{PID}_tier3_T3_review_verdicts.jsonl",
]


def load_jsonl(p: Path) -> list:
    rows = []
    with p.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def norm(s: str) -> str:
    return "".join((s or "").split())


def main() -> int:
    print("=" * 70)
    # ---------------- 判定档
    per_file = {}
    all_v = []
    for p in VERDICTS:
        rows = load_jsonl(p)
        per_file[p.name.replace(PID + "_", "")] = len(rows)
        all_v.extend(rows)
    print("判定档行数：")
    for k, v in per_file.items():
        print(f"  {k:<40} {v:>6}")
    print(f"  {'合计':<40} {len(all_v):>6}")
    print(f"判定档字段：{sorted(all_v[0].keys())}")
    print(f"action 分布：{Counter(r.get('action') for r in all_v).most_common()}")
    print(f"reason 分布：{Counter(r.get('reason') for r in all_v).most_common(10)}")
    vids = {r.get("unit_id") for r in all_v}
    print(f"判定档 unique unit_id：{len(vids)}")

    # ---------------- 旧段档
    old = load_jsonl(OLD_DRAFT)
    old_ids = {r.get("unit_id") for r in old}
    print("-" * 70)
    print(f"旧段档行数 {len(old)}，unique id {len(old_ids)}")
    print(f"旧段档字段：{sorted(old[0].keys())}")
    vk = [str(r.get("video_key") or "") for r in old]
    print(f"video_key unique：{len(set(vk))}")
    print(f"video_key 样例：{sorted(set(vk))[:6]} ... {sorted(set(vk))[-3:]}")
    vk_re = re.compile(r"^\d{8}_\d{4}$")
    bad_vk = [k for k in set(vk) if not vk_re.match(k)]
    print(f"形如 YYYYMMDD_HHMM 的 key：{len(set(vk)) - len(bad_vk)} / {len(set(vk))}；不像的 {len(bad_vk)} 例：{bad_vk[:5]}")
    # 每个 key 下有多少 unit（判断"占位日期"重复程度）
    per_key = Counter(vk)
    print(f"每 key 条数 top5：{per_key.most_common(5)}")

    # ---------------- 交集
    print("-" * 70)
    print(f"判定档 id ∩ 旧段档 id = {len(vids & old_ids)} / {len(vids)}")
    blogger = load_jsonl(BLOGGER)
    b_ids = {r.get("unit_id") for r in blogger}
    print(f"判定档 id ∩ blogger_map id = {len(vids & b_ids)} / {len(vids)}")
    print(f"旧段档 id ∩ blogger_map id = {len(old_ids & b_ids)} / {len(old_ids)}")

    # ---------------- claim 可取性
    old_claim = {r["unit_id"]: (r.get("claim") or "") for r in old if r.get("unit_id")}
    got = sum(1 for i in vids if old_claim.get(i))
    print(f"判定档能从旧段档取到非空 claim：{got} / {len(vids)}")
    # 判定档 reason=off_domain 的 claim 头（抽查机器当初为什么放进 M/T）
    off = [i for i in vids if old_claim.get(i)][:0]

    # ---------------- 现行单元档
    cur = load_jsonl(CUR)
    print("-" * 70)
    print(f"现行单元档行数 {len(cur)}，字段：{sorted(cur[0].keys())}")
    cur_norm = {norm(r.get("claim")) for r in cur}
    old_norm = {norm(r.get("claim")) for r in old if r.get("claim")}
    print(f"现行 claim 归一化后 unique {len(cur_norm)}；旧段档 {len(old_norm)}")
    print(f"现行 claim 能在旧段档里找到同文：{len(cur_norm & old_norm)} / {len(cur_norm)}")

    # 现行单元 → 旧段档 video_key（按归一化 claim 匹配，一对多取首个）
    vk_by_claim = {}
    for r in old:
        k = norm(r.get("claim"))
        if k and k not in vk_by_claim:
            vk_by_claim[k] = r.get("video_key")
    hit = sum(1 for r in cur if norm(r.get("claim")) in vk_by_claim)
    print(f"现行单元可按 claim 反查旧段档 video_key：{hit} / {len(cur)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
