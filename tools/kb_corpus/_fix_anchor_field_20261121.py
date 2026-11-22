# -*- coding: utf-8 -*-
"""补丁：P0 新档的 legacy_unit_id/anchor_status 同步写进 evidence。

与 P0b 抽取器写的位置对齐（evidence.legacy_unit_id），顶层字段保留兼容。
原 v12_final 不动；只改今天生成的 anchored 新档。
"""
from __future__ import annotations

import json
from pathlib import Path

P = Path(r"C:/项目/知识库/95_KG/_assertions/_merged_all_20261121_anchored.jsonl")
TMP = P.with_suffix(".jsonl.tmp")


def main():
    rows = [json.loads(l) for l in open(P, encoding="utf-8") if l.strip()]
    assert len(rows) == 2642, len(rows)
    n = 0
    for d in rows:
        ev = d.get("evidence") or {}
        if "legacy_unit_id" in ev:
            continue
        ev["legacy_unit_id"] = d.get("legacy_unit_id")
        ev["anchor_status"] = d.get("anchor_status")
        d["evidence"] = ev
        n += 1
    with TMP.open("w", encoding="utf-8", newline="\n") as f:
        for d in rows:
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    # 写盘后复核再替换
    check = [json.loads(l) for l in open(TMP, encoding="utf-8") if l.strip()]
    assert len(check) == 2642
    assert all(d["evidence"].get("legacy_unit_id") == d.get("legacy_unit_id") for d in check)
    assert all((d.get("evidence") or {}).get("unit_id") for d in check)
    TMP.replace(P)
    print(f"FIELD_FIX_OK {n}/{len(rows)} 条 evidence 补齐双 id")


if __name__ == "__main__":
    main()
