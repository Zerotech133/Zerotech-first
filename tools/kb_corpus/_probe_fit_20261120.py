# -*- coding: utf-8 -*-
r"""探针 2：现行单元 → 旧段档 的 (file,line) 桥；以及 7,434 条人工判定的粗拟合。

只读。回答两个问题：
  1. 现行 11,335 条能不能按 (evidence.file, evidence.line) 精确落到旧段档的 video_key
     —— claim 匹配只有 21%，因为现行档被重新切过；位置可能更稳
  2. 人工 reject/off_domain 的记录，v2 门槛抓得住多少；人判 pass 的，门槛误杀多少
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from unit_classify import anchor_stats, is_finance_anchored  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

UNIT_DIR = Path(r"C:/项目/知识库/30_知识单元")
PID = "视频号学习_全部文案_20261108"
OLD_DRAFT = UNIT_DIR / f"{PID}_units_draft.jsonl.bak-20261108-1748"
CUR = UNIT_DIR / f"{PID}_units_effective.jsonl"
TIER2 = UNIT_DIR / f"{PID}_tier2_review_verdicts.jsonl"
TIER3M = UNIT_DIR / f"{PID}_tier3_M_review_verdicts.jsonl"


def load_jsonl(p):
    with p.open("r", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def ev_key(rec):
    ev = rec.get("evidence") or {}
    if not isinstance(ev, dict):
        return None
    f, ln = ev.get("file"), ev.get("line")
    if not isinstance(ln, int) or isinstance(ln, bool):
        return None
    return (str(f or ""), ln)


def main() -> int:
    old = load_jsonl(OLD_DRAFT)
    cur = load_jsonl(CUR)
    old_by_pos = {}
    for r in old:
        k = ev_key(r)
        if k:
            old_by_pos.setdefault(k, r)      # 同行多段时取首条，下面统计歧义
    multi = Counter(ev_key(r) for r in old if ev_key(r))
    print(f"旧段档 (file,line) 唯一键 {len(old_by_pos)} / 行 {len(old)}；"
          f"同键多行 {sum(1 for v in multi.values() if v > 1)} 处，最多 {max(multi.values())} 行")

    exact = 0
    miss = []
    for r in cur:
        k = ev_key(r)
        if k and k in old_by_pos:
            exact += 1
        else:
            miss.append(k)
    print(f"现行单元按 (file,line) 精确命中旧段档：{exact} / {len(cur)} ({exact/len(cur)*100:.1f}%)")
    print(f"未命中样例：{miss[:5]}")

    # 行区间归属：没精确命中的，用旧段档同文件的相邻行（±120 行）兜底，看能覆盖多少
    by_file = {}
    for r in old:
        k = ev_key(r)
        if k:
            by_file.setdefault(k[0], []).append(k[1])
    for f in by_file:
        by_file[f].sort()
    import bisect
    near = 0
    for k in miss:
        if not k:
            continue
        lines = by_file.get(k[0])
        if not lines:
            continue
        i = bisect.bisect_left(lines, k[1])
        cand = [lines[j] for j in (i - 1, i) if 0 <= j < len(lines)]
        if cand and min(abs(x - k[1]) for x in cand) <= 120:
            near += 1
    print(f"未命中里能靠 ±120 行邻域兜底：{near} / {len(miss)}")
    print(f"→ 预计可落 video_key 上限：{exact + near} / {len(cur)} "
          f"({(exact + near)/len(cur)*100:.1f}%)")

    # ---------------- 粗拟合
    print("=" * 70)
    old_claim = {r["unit_id"]: (r.get("claim") or "") for r in old if r.get("unit_id")}
    for label, files in (("7,434（tier2+tier3_M）", [TIER2, TIER3M]),
                         ("14,956（全部判定档）", [TIER2, TIER3M,
                                                 UNIT_DIR / f"{PID}_tier3_T1_review_verdicts.jsonl",
                                                 UNIT_DIR / f"{PID}_tier3_T2_review_verdicts.jsonl",
                                                 UNIT_DIR / f"{PID}_tier3_T3_review_verdicts.jsonl"])):
        rows = []
        for p in files:
            rows.extend(load_jsonl(p))
        tab = Counter()
        for r in rows:
            claim = old_claim.get(r.get("unit_id")) or ""
            st = anchor_stats(claim)
            gate = is_finance_anchored(claim, st)
            act = r.get("action")
            reason = r.get("reason")
            human_block = (act == "reject")
            tab[(gate, human_block)] += 1
            if human_block:
                tab[("block_reason", reason)] += 1
        print(f"\n[{label}] n={len(rows)}")
        tp = tab[(False, True)]     # 门槛拦 + 人判该拦
        fn = tab[(True, True)]      # 门槛放 + 人判该拦  ← 漏
        fp = tab[(False, False)]    # 门槛拦 + 人判可留  ← 误杀
        tn = tab[(True, False)]
        print(f"  门槛拦 & 人判 reject : {tp}")
        print(f"  门槛放 & 人判 reject : {fn}   ← 漏放（假阴性）")
        print(f"  门槛拦 & 人判非 reject: {fp}  ← 误杀（假阳性）")
        print(f"  门槛放 & 人判非 reject: {tn}")
        if tp + fn:
            print(f"  对 reject 的召回：{tp}/{tp+fn} = {tp/(tp+fn)*100:.1f}%")
        if tp + fp:
            print(f"  门槛拦的精确率：{tp}/{tp+fp} = {tp/(tp+fp)*100:.1f}%")
        print("  reject 的 reason 分布：" + str(
            [(k[1], v) for k, v in tab.items() if k[0] == "block_reason"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
