# -*- coding: utf-8 -*-
r"""从首刷落盘档留存的 anchor_hits 反推当时词表，定位 v2-disk 复原失败的原因。"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

SRC = Path(r"C:/项目/知识库/30_知识单元")
DISK = SRC / "_reclass_v2_20261120"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from unit_classify import anchor_stats, is_finance_anchored  # noqa: E402


def load(p):
    with p.open("r", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def main():
    old_cnt, cur_cnt = Counter(), Counter()
    mismatch, fd = 0, 0
    samples = []
    for p in sorted(DISK.glob("*_v2.jsonl")):
        for r in load(p):
            c = r.get("claim") or ""
            st = anchor_stats(c, "v2")
            old = set(r.get("anchor_hits") or [])
            cur = set(st["anchor_hits"])
            # anchor_hits 只留前 8 个，按同一截断规则比较
            old_cnt.update(old)
            cur_cnt.update(cur)
            f_now = is_finance_anchored(c, st, "v2")
            if f_now != (r.get("unit_domain") == "finance"):
                mismatch += 1
                if len(samples) < 8:
                    samples.append((sorted(cur - old), sorted(old - cur), c[:70]))
    print("v2 当前判定 vs 首刷落盘：不一致", mismatch)
    print("当前命中比落盘多出的词（top 20）：")
    for w, n in (cur_cnt - old_cnt).most_common(20):
        print(f"  {w:<10} +{n}")
    print("落盘命中比当前多出的词（top 10）：")
    for w, n in (old_cnt - cur_cnt).most_common(10):
        print(f"  {w:<10} -{n}")
    print("样例（当前多出 / 落盘多出 / claim）：")
    for x in samples:
        print(" ", x)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
