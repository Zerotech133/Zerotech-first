# -*- coding: utf-8 -*-
"""定位首刷 v2 的历史口径：词表(当前/disk) × 门槛(统一6/长短分档) 四组合对落盘标签。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SRC = Path(r"C:/项目/知识库/30_知识单元")
DISK = SRC / "_reclass_v2_20261120"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from unit_classify import (ANCHOR_MIN_SCORE, anchor_stats, is_finance_anchored,  # noqa: E402
                           ANCHOR_STRONG, ANCHOR_MARKET)


def load(p):
    with p.open("r", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def uniform(claim, st, strong=True):
    if strong and st["anchor_strong"] < 1:
        return False
    return st["anchor_score"] >= ANCHOR_MIN_SCORE


def main():
    recs = []
    for p in sorted(DISK.glob("*_v2.jsonl")):
        for r in load(p):
            recs.append((r.get("claim") or "", r.get("unit_domain") == "finance"))
    print("n =", len(recs))
    for wl in ("v2", "v2-disk"):
        for gname, fn in (("统一6+strong>=1", lambda c, s: uniform(c, s, True)),
                          ("统一6无strong", lambda c, s: uniform(c, s, False)),
                          ("长短分档", lambda c, s: is_finance_anchored(c, s, wl))):
            bad = fin = 0
            for c, label in recs:
                s = anchor_stats(c, wl)
                g = fn(c, s)
                fin += g
                bad += (g != label)
            print(f"{wl:<8}{gname:<18} 放行 {fin:>6}  不一致 {bad:>6}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
