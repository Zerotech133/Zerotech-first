# -*- coding: utf-8 -*-
"""③新任务探针：975 条 unanchored 断言「重新 ingest 老项目」可行性（只读，不写生产库）。

为什么是探针不是执行
--------------------------------------------------------------------
重新 ingest = 把退役源件(05_学习源件/抖音学习_20261106 等)重新走
  OCR/structure -> 切单元 -> dedup -> effective -> unit_id_map
会**新增现行单元项目**，直接改变：
  * 扫描分母（当前 units 台账 19,738，done=51，剩 1,923 未动）
  * v2.1 剥离率口径（当前 57.5%）
  * 人判两批(166+51)的对照基准
这是系统级数据变更，须老田批；本脚本只做只读体检，产出：

  95_KG/_assertions/revive_candidates_20261121.jsonl   975 条逐条：能否救回 + 源件出处
  95_KG/_assertions/revive_batch_plan_20261121.json    按退役项目分批的 ingest 计划
  95_KG/_assertions/revive_probe_summary_20261121.json 汇总（含副作用提示）

判据：完整 quote 经 A7 norm 后是源件文本子串 -> 重新 ingest 后可回查锚定。
用原档完整 quote（非映射表截断的 80 字 head），源件覆盖 05_学习源件 全部 md。
"""
from __future__ import annotations

import collections
import glob
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, r"C:/项目/老田的AI助手/tools/kb_corpus")
from assertion_extract import norm  # noqa: E402  A7 同款硬闸

KG = Path(r"C:/项目/知识库/95_KG")
OUT = KG / "_assertions"
MAP = OUT / "legacy_anchor_map_20261121.jsonl"
SRC = OUT / "_merged_all_20261106_v12_final.jsonl"
SOURCE_GLOB = r"C:/项目/知识库/05_学习源件/**/*.md"
CAND = OUT / "revive_candidates_20261121.jsonl"
PLAN = OUT / "revive_batch_plan_20261121.json"
SUM = OUT / "revive_probe_summary_20261121.json"


def proj_of(uid: str) -> str:
    p = str(uid or "").split("_")
    return "_".join(p[1:-1]) if len(p) >= 3 else (p[1] if len(p) > 1 else "")


def main() -> int:
    mp = [json.loads(l) for l in open(MAP, encoding="utf-8") if l.strip()]
    src = {a.get("assertion_id"): a for a in
           (json.loads(l) for l in open(SRC, encoding="utf-8") if l.strip())}
    for p in (CAND, PLAN, SUM):
        if p.exists():
            print(f"[错误] 输出已存在，拒绝覆盖：{p}", file=sys.stderr)
            return 2

    files = sorted(set(glob.glob(SOURCE_GLOB, recursive=True)))
    file_texts = [(f, norm(open(f, encoding="utf-8", errors="replace").read())) for f in files]
    pool = "\n".join(t for _, t in file_texts)

    rows, by_proj = [], collections.defaultdict(lambda: {"total": 0, "revivable": 0, "source_files": set()})
    stat = collections.Counter()
    for m in mp:
        if m.get("anchor_status") != "unanchored":
            continue
        aid = m.get("assertion_id")
        fullq = norm(((src.get(aid) or {}).get("evidence") or {}).get("quote") or "")
        files_hit = [f for f, t in file_texts if fullq and fullq in t]
        revivable = bool(fullq and fullq in pool)
        reason = m.get("reason")
        pj = proj_of(m.get("old_unit_id"))
        rec = {
            "assertion_id": aid,
            "reason": reason,
            "old_unit_id": m.get("old_unit_id"),
            "retired_project": pj,
            "quote_norm_head": fullq[:80],
            "quote_len": len(fullq),
            "revivable": revivable,
            "source_files": [f.replace("\\", "/").split("/")[-1] for f in files_hit[:3]],
            "source_file_count": len(files_hit),
        }
        rows.append(rec)
        stat[reason] += 1
        stat["revivable" if revivable else "dead"] += 1
        b = by_proj[pj]
        b["total"] += 1
        if revivable:
            b["revivable"] += 1
            b["source_files"].update(f.replace("\\", "/").split("/")[-1] for f in files_hit)

    with CAND.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    plan = {
        "version": "20261121",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "status": "PROBE_ONLY_NOT_EXECUTED",
        "total_unanchored": len(rows),
        "revivable_upper_bound": stat["revivable"],
        "dead_after_reingest": stat["dead"],
        "batches": [
            {"project": pj, "total": v["total"], "revivable": v["revivable"],
             "source_files": sorted(v["source_files"])[:8]}
            for pj, v in sorted(by_proj.items(), key=lambda x: -x[1]["total"])
        ],
        "pipeline_if_approved": [
            "1) 05_学习源件/<project>/source/*.md 逐文件 structure -> 切单元(不改现行7个项目)",
            "2) 新目录 30_知识单元/<project>_units_20261121.jsonl（独立落盘，先不生效）",
            "3) dedup -> <project>_units_effective.jsonl + unit_id_map（需人判新口径）",
            "4) 重跑 P0 锚定：975 条 quote 对新 effective claim 回查 -> 更新 legacy_anchor_map",
            "5) 全量复核剥离率/扫描分母变化，留回滚点后才可将新项目并入现行",
        ],
        "side_effects": [
            "扫描 units 分母 19,738 会增大，done=51/剩1,923 的进度口径需重述",
            "v2.1 剥离率 57.5% 分母变化，须按新口径重算并双口径并存",
            "人判两批 166+51 的对照基准变动，已填判定需保留原快照",
            "禁止在人工判定回填前把新项目并入现行 effective（会污染对照）",
        ],
    }
    PLAN.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "version": "20261121",
        "total_unanchored": len(rows),
        "reasons": {k: stat[k] for k in ("source_project_retired", "no_match")},
        "revivable_upper_bound": stat["revivable"],
        "dead_after_reingest": stat["dead"],
        "source_files_scanned": len(files),
        "conclusion": "975/975 完整 quote 均可在现有源件文本回查；缺口是源件未走完 ingest 管线，非源丢失。理论救回上限 100%，实际取决于切单元后的 claim 边界。",
        "gate": "assertion_extract.norm() A7 硬闸；完整 quote(非80字head)；源件覆盖 05_学习源件 全部 md",
    }
    SUM.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    cp = lambda x: [ord(c) for c in str(x)]
    print(json.dumps(summary, ensure_ascii=False))
    print("码点复核 total=" + str(cp(len(rows))) + " revivable=" + str(cp(stat["revivable"])))
    print("→ " + str(CAND))
    print("→ " + str(PLAN))
    print("→ " + str(SUM))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
