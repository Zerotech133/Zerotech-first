# -*- coding: utf-8 -*-
"""③第一步：975 条退役断言「重新 ingest」stage 试切（2026-11-21）。

执行边界（老田五要素已批，但并入现行须再确认）
--------------------------------------------------------------------
  * 只读 05_学习源件；复用 units_v2 机械切分器（粒度确定，不重新发明）
  * 产物只写独立 stage 目录 30_知识单元/_revive_stage_20261121/，带 stage_only=true
  * 不写现行 7 个 *_units_effective.jsonl；不动主图/v10；不动扫描台账与人判三批
  * 对 975 条 quote 在 stage 单元上重跑 A7 回查，给"实际救回数"（探针理论上限 100%）

产物
--------------------------------------------------------------------
  30_知识单元/_revive_stage_20261121/<src_pid>_units.jsonl   逐项目试切单元
  30_知识单元/_revive_stage_20261121/_a7_rematch_20261121.jsonl  975 条回查结果
  30_知识单元/_revive_stage_20261121/_stage_summary_20261121.json
"""
from __future__ import annotations

import collections
import glob
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, r"C:/项目/老田的AI助手/tools/kb_corpus")
from assertion_extract import norm  # noqa: E402
import units_v2  # noqa: E402  机械切分器

KB = Path(r"C:/项目/知识库")
STAGE = KB / "30_知识单元" / "_revive_stage_20261121"
CAND = KB / "95_KG/_assertions/revive_candidates_20261121.jsonl"
MAP = KB / "95_KG/_assertions/legacy_anchor_map_20261121.jsonl"
SRC = KB / "95_KG/_assertions/_merged_all_20261106_v12_final.jsonl"
REMATCH = STAGE / "_a7_rematch_20261121.jsonl"
SUMMARY = STAGE / "_stage_summary_20261121.json"

# 975 条按项目线分组 -> 对应源件 md（显式列出，避免 glob 误纳其它项目）
SRC_FILES = {
    "周期之外": [r"C:/项目/知识库/05_学习源件/抖音学习_20261106/source/周期之外.md"],
    "乔木缠论ROEE": [r"C:/项目/知识库/05_学习源件/视频号学习_8博主/source/20261103_乔木缠论ROEE.md",
                 r"C:/项目/知识库/05_学习源件/视频号学习_全部文案_20261108/source/视频号文案_29_乔木缠论ROEE.md"],
    "量化投资邢不行啊": [r"C:/项目/知识库/05_学习源件/抖音学习_20261106/source/量化投资邢不行啊.md"],
    "缠话股今": [r"C:/项目/知识库/05_学习源件/抖音学习_20261106/source/缠话股今.md",
              r"C:/项目/知识库/05_学习源件/视频号学习_全部文案_20261108/source/视频号文案_56_缠话股今.md"],
    "XAUNOVA": [r"C:/项目/知识库/05_学习源件/抖音学习_20261106/source/XAUNOVA.md"],
    "爱死磕-康康": [r"C:/项目/知识库/05_学习源件/视频号学习_8博主/source/20261103_爱死磕-康康.md",
               r"C:/项目/知识库/05_学习源件/视频号学习_全部文案_20261108/source/视频号文案_64_爱死磕-康康.md"],
    "缠话股今讲武堂": [r"C:/项目/知识库/05_学习源件/抖音学习_20261106/source/缠话股今讲武堂.md",
                r"C:/项目/知识库/05_学习源件/视频号学习_全部文案_20261108/source/视频号文案_27_缠话股今讲武堂.md"],
    "cash猫4415": [r"C:/项目/知识库/05_学习源件/视频号学习_8博主/source/20261103_cash猫4415.md",
               r"C:/项目/知识库/05_学习源件/视频号学习_全部文案_20261108/source/视频号文案_67_cash猫4415.md"],
    "Constant量化": [r"C:/项目/知识库/05_学习源件/抖音学习_20261106/source/Constant量化.md"],
    "视频号学习_北斗股术1688": [r"C:/项目/知识库/05_学习源件/视频号学习_北斗股术1688/source/视频号学习_北斗股术1688.md"],
}


def main() -> int:
    mp = [json.loads(l) for l in open(MAP, encoding="utf-8") if l.strip()]
    src = {a.get("assertion_id"): a for a in
           (json.loads(l) for l in open(SRC, encoding="utf-8") if l.strip())}
    cand = [json.loads(l) for l in open(CAND, encoding="utf-8") if l.strip()]
    if REMATCH.exists() or SUMMARY.exists():
        print("[错误] stage 产物已存在，拒覆盖（换目录或手工清理 stage）", file=sys.stderr)
        return 2

    STAGE.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().astimezone().isoformat(timespec="seconds")
    # 1) 逐项目试切
    all_units, per_proj = [], {}
    for pid, files in SRC_FILES.items():
        exist = [f for f in files if Path(f).is_file()]
        if not exist:
            per_proj[pid] = {"units": 0, "error": "no_source_file", "files": files}
            print(f"[警告] {pid}: 源件缺失，跳过", file=sys.stderr)
            continue
        videos = []
        for f in exist:
            videos.extend(units_v2.parse_md(Path(f).read_text(encoding="utf-8", errors="replace")))
        units, stat = units_v2.build_units(videos, pid)
        for u in units:
            u["stage_only"] = True
            u["stage_batch"] = "20261121"
        out = STAGE / (pid.replace("/", "_") + "_units.jsonl")
        with out.open("w", encoding="utf-8", newline="\n") as fo:
            for u in units:
                fo.write(json.dumps(u, ensure_ascii=False) + "\n")
        all_units.extend(units)
        per_proj[pid] = {"units": len(units), "videos": stat["videos"], "files": exist,
                         "integrity_delta": stat["unit_chars"] - stat["source_chars"] + stat["dropped"],
                         "out": out.name}
        print(f"  {pid}: {stat['videos']} 视频 -> {len(units)} 段 (delta={per_proj[pid]['integrity_delta']})", flush=True)

    # 2) A7 回查：975 条 quote 在 stage 单元 claim 上精确子串
    unit_claims = [(u["unit_id"], norm(u.get("claim") or "")) for u in all_units]
    by_id = {m["assertion_id"]: m for m in mp}
    stat = collections.Counter()
    with REMATCH.open("w", encoding="utf-8", newline="\n") as f:
        for c in cand:
            aid = c["assertion_id"]
            q = norm(((src.get(aid) or {}).get("evidence") or {}).get("quote") or "")
            hits = [uid for uid, cl in unit_claims if q and q in cl]
            stat["total"] += 1
            stat["rematched" if hits else "still_unmatched"] += 1
            f.write(json.dumps({
                "assertion_id": aid,
                "reason": c.get("reason"),
                "retired_project": c.get("retired_project"),
                "stage_hit_count": len(hits),
                "stage_primary": hits[0] if hits else None,
                "stage_alternatives": hits[:8],
                "rematched": bool(hits),
            }, ensure_ascii=False) + "\n")

    summary = {
        "version": "20261121",
        "status": "STAGE_ONLY_NOT_MERGED",
        "generated_at": ts,
        "scope": "revive_stage",
        "gate": "assertion_extract.norm() A7 硬闸；完整 quote 子串；stage 单元来自 units_v2 机械切分",
        "total_unanchored": stat["total"],
        "rematched": stat["rematched"],
        "still_unmatched": stat["still_unmatched"],
        "rematch_rate": round(stat["rematched"] / stat["total"], 4) if stat["total"] else None,
        "stage_units": len(all_units),
        "per_project": per_proj,
        "side_effects": "零：现行 7 个 effective / 主图 / v10 / 扫描台账 / 人判三批均未改动",
        "next_gate": "人判三批回填 + 扫描台账收口后，才单独确认是否并入现行",
    }
    SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    cp = lambda x: [ord(c) for c in str(x)]
    print(json.dumps({k: summary[k] for k in ("total_unanchored", "rematched", "still_unmatched", "rematch_rate", "stage_units")}, ensure_ascii=False))
    print("码点复核 total=" + str(cp(stat["total"])) + " rematched=" + str(cp(stat["rematched"])))
    print("→ " + str(SUMMARY))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
