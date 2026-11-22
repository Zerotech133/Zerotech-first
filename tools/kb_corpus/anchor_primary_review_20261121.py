# -*- coding: utf-8 -*-
"""754 条 anchored_ambiguous 主锚人工择一工具（2026-11-21）。

背景
--------------------------------------------------------------------
P0 锚定里 754 条断言的 quote 命中多个现行单元（全是跨项目），
机械取 `found[0]` 作主锚（legacy_unit_id）。典型形态：
  「视频号学习_8博主_XXXX」分篇单元  vs  「视频号学习_全部文案_20261108_XXXXX」全量单元。
这是粒度二选一，不能由程序定，需人择一。

本工具不替人填，只做三件事：
  --prepare  重新用 A7 硬闸(norm 子串)算全量候选（不截断到 8），出可填表
  --status   只读看填写进度与取值分布
  --collect  校验判词 -> 生成逐条判定档 + 汇总；空表自锁、非法整批拒、冲突拒

纪律（与 review_backfill_20261120.py 一致）
--------------------------------------------------------------------
  * primary_choice 必须精确等于某候选 unit_id，否则整批拒（rc=4）
  * 无任何填写时拒绝生成空判定档（rc=5）
  * 同一 assertion_id 二次填写取值冲突 -> 整批拒（rc=3）
  * 目标可填表已存在则拒覆盖（rc=2，除非 --force）
  * 不触碰 166+51 两批 verdict，不触碰扫描台账 done=51
"""
from __future__ import annotations

import argparse
import collections
import csv
import glob
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, r"C:/项目/老田的AI助手/tools/kb_corpus")
from assertion_extract import norm  # noqa: E402  A7 同款硬闸

OUT = Path(r"C:/项目/知识库/95_KG/_assertions")
REVIEW = Path(r"C:/项目/知识库/80_复核")
SRC = OUT / "_merged_all_20261106_v12_final.jsonl"
MAP = OUT / "legacy_anchor_map_20261121.jsonl"
UNITS_GLOB = r"C:/项目/知识库/30_知识单元/*_units_effective.jsonl"

FILL_NAME = "review_anchor_primary_20261121.csv"
GUIDE_NAME = "review_anchor_primary_guide_20261121.md"
VERDICT_JSONL = "manual_anchor_primary_20261121.jsonl"
SUMMARY_JSON = "manual_anchor_primary_summary_20261121.json"
CHOICE = "primary_choice"
NOTE = "note"
MAX_SHOW = 20  # 可填表候选展示上限（防单元格过长）；校验用全量集合，不受此限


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
            if c:
                units.append({"unit_id": d["unit_id"], "norm": norm(c), "claim": c})
    return units


def candidates_for(quote_norm: str, units) -> list[dict]:
    """A7 硬闸全量回查：quote 归一化后是 claim 子串即候选，按 unit_id 稳定排序。"""
    if not quote_norm:
        return []
    hit = [u for u in units if quote_norm in u["norm"]]
    hit.sort(key=lambda u: u["unit_id"])
    return [{"unit_id": u["unit_id"],
             "claim_head": u["claim"][:60].replace("\n", " ").replace("|", "/")}
            for u in hit]


def fmt_candidates(cands: list[dict]) -> str:
    parts = []
    for i, c in enumerate(cands[:MAX_SHOW]):
        parts.append(f"{i + 1}) {c['unit_id']} || {c['claim_head']}")
    if len(cands) > MAX_SHOW:
        parts.append(f"...另有 {len(cands) - MAX_SHOW} 个候选(完整集合用于校验,未展示)")
    return " ; ".join(parts)


def guide_text(n: int) -> str:
    return "\n".join([
        "# 主锚人工择一填写说明（2026-11-21）",
        "",
        f"共 {n} 条断言，quote 命中多个现行单元，程序机械取了第一个作主锚，需你定夺。",
        "",
        "## 怎么填",
        "",
        f"只在 `{CHOICE}` 列填**一个候选 unit_id**（必须与 `candidates` 里列出的 unit_id 完全一致，",
        "建议从单元格复制）。`note` 可留空。",
        "**不要改 assertion_id / machine_primary / candidates 列**——回填按 assertion_id 精确 join，",
        "候选集合在校验时按原档重算，改表里的候选文本无效。",
        "",
        "典型选择：同一句缠论话术被切成「8博主」分篇单元 vs「全部文案」全量单元，",
        "你决定这条断言的主锚挂哪一侧；机器默认挂在排序靠前的那个，不代表推荐。",
        "",
        "## 纪律",
        "",
        "- 不填即视为未判，不生成判定档（空表自锁）。",
        "- 填了但值不在候选集合内 -> 整批拒，不落库。",
        "- 本表与 166+51 两批 verdict、扫描台账完全独立，互不影响。",
        "",
        "## 回填命令",
        "",
        "```bash",
        "python tools/kb_corpus/anchor_primary_review_20261121.py --status",
        "python tools/kb_corpus/anchor_primary_review_20261121.py --collect",
        "```",
        "",
    ])


def prepare(review_dir: Path, force: bool) -> int:
    fill = review_dir / FILL_NAME
    guide = review_dir / GUIDE_NAME
    if not MAP.is_file() or not SRC.is_file():
        print("[错误] 缺 P0 映射或原档", file=sys.stderr)
        return 3
    existing = [str(p) for p in (fill, guide) if p.exists()]
    if existing and not force:
        print("[拒绝] 目标已存在，避免覆盖人工填写，请 --force 或换目录：", file=sys.stderr)
        for p in existing:
            print("  " + p, file=sys.stderr)
        return 2

    amp = [json.loads(l) for l in open(MAP, encoding="utf-8") if l.strip()]
    amb = [m for m in amp if m.get("anchor_status") == "anchored_ambiguous"]
    src = {a.get("assertion_id"): a for a in
           (json.loads(l) for l in open(SRC, encoding="utf-8") if l.strip())}
    units = load_units()

    review_dir.mkdir(parents=True, exist_ok=True)
    fields = ["assertion_id", "quote_norm", "old_unit_id", "machine_primary",
              "cand_count", "candidates", CHOICE, NOTE]
    rows, cand_map = [], {}
    truncated = 0
    for m in amb:
        aid = m.get("assertion_id")
        q = norm(((src.get(aid) or {}).get("evidence") or {}).get("quote") or "")
        if not q:
            q = m.get("quote_norm_head") or ""  # 兜底：原档 quote 缺失时退回映射表头
        cands = candidates_for(q, units)
        if not cands:
            # 映射表记了候选但现场重算为空（单元库变动）-> 用映射 alternatives 兜底
            cands = [{"unit_id": u, "claim_head": ""} for u in (m.get("alternatives") or [])]
        cand_map[aid] = [c["unit_id"] for c in cands]
        if m.get("candidate_count", 0) > len(m.get("alternatives") or []):
            truncated += 1
        rows.append({
            "assertion_id": aid,
            "quote_norm": q[:160],
            "old_unit_id": m.get("old_unit_id") or "",
            "machine_primary": m.get("legacy_unit_id") or "",
            "cand_count": len(cands),
            "candidates": fmt_candidates(cands),
            CHOICE: "",
            NOTE: "",
        })
    with fill.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    guide.write_text(guide_text(len(rows)), encoding="utf-8")
    # 候选全集另存 json，供 --collect 精确校验（可填表展示可能被 MAX_SHOW 截断）
    cjson = review_dir / "anchor_primary_candidates_20261121.json"
    cjson.write_text(json.dumps(cand_map, ensure_ascii=False), encoding="utf-8")
    cp = lambda x: [ord(c) for c in str(x)]
    print(f"→ {fill}（{len(rows)} 条）")
    print(f"→ {guide}")
    print(f"→ {cjson}（候选全集，用于校验）")
    print("计数码点复核 total=" + str(cp(len(rows))) + " truncated=" + str(cp(truncated)))
    print("  注：映射表候选被截断到 8 的 " + str(truncated) + " 条，本表已按 A7 硬闸从单元库全量重算")
    return 0


def read_fill(review_dir: Path):
    fill = review_dir / FILL_NAME
    cjson = review_dir / "anchor_primary_candidates_20261121.json"
    if not fill.is_file() or not cjson.is_file():
        return None, None, ["可填表或候选全集缺失（先跑 --prepare）：" + str(fill)]
    with fill.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    cand_map = json.loads(cjson.read_text(encoding="utf-8"))
    return rows, cand_map, []


def status(review_dir: Path) -> int:
    rows, cand_map, errs = read_fill(review_dir)
    for e in errs:
        print("[错误] " + e, file=sys.stderr)
    if errs:
        return 3
    filled = [r for r in rows if (r.get(CHOICE) or "").strip()]
    illegal = [r for r in rows if (r.get(CHOICE) or "").strip()
               and r[CHOICE].strip() not in cand_map.get(r["assertion_id"], [])]
    changed = [r for r in filled if r[CHOICE].strip() != r.get("machine_primary")]
    print(f"已填 {len(filled)}/{len(rows)}  改主锚 {len(changed)}  非法 {len(illegal)}")
    if illegal:
        print("  [异常] 非法选择不在候选内：" + ", ".join(r["assertion_id"] for r in illegal[:5]))
    return 0


def collect(review_dir: Path) -> int:
    rows, cand_map, errs = read_fill(review_dir)
    for e in errs:
        print("[错误] " + e, file=sys.stderr)
    if errs:
        return 3

    illegal = []
    picked = {}
    for r in rows:
        aid = r["assertion_id"]
        v = (r.get(CHOICE) or "").strip()
        if not v:
            continue
        if v not in cand_map.get(aid, []):
            illegal.append((aid, v))
            continue
        if aid in picked and picked[aid] != v:
            errs.append(f"结论冲突 {aid}: {picked[aid]} vs {v}")
            continue
        picked[aid] = v
    if illegal:
        print(f"[拒绝] 非法选择 {len(illegal)} 条（不在候选集合内），整批不落库：", file=sys.stderr)
        for aid, v in illegal[:20]:
            print(f"  {aid} -> {v!r}", file=sys.stderr)
        return 4
    if errs:
        for e in errs:
            print("[拒绝] " + e, file=sys.stderr)
        return 3
    if not picked:
        print("[拒绝] 还没有任何人工选择，不生成空判定档", file=sys.stderr)
        return 5

    ts = datetime.now().astimezone().isoformat(timespec="seconds")
    jp = review_dir / VERDICT_JSONL
    changed = 0
    with jp.open("w", encoding="utf-8") as f:
        for r in rows:
            aid = r["assertion_id"]
            if aid not in picked:
                continue
            ch = picked[aid]
            if ch != r.get("machine_primary"):
                changed += 1
            f.write(json.dumps({
                "assertion_id": aid,
                "machine_primary": r.get("machine_primary"),
                "primary_unit_id": ch,
                "changed_from_machine": ch != r.get("machine_primary"),
                "note": (r.get(NOTE) or "").strip(),
                "collected_at": ts,
            }, ensure_ascii=False) + "\n")

    dist = collections.Counter()
    for r in rows:
        if r["assertion_id"] in picked:
            dist["changed" if picked[r["assertion_id"]] != r.get("machine_primary") else "same"] += 1
    summary = {
        "version": "20261121",
        "total": len(rows),
        "filled": len(picked),
        "unfilled": len(rows) - len(picked),
        "changed_from_machine": changed,
        "same_as_machine": len(picked) - changed,
        "changed_rate": round(changed / len(picked), 4) if picked else None,
        "note": "机器主锚=候选排序第一个，非推荐；changed 表示人改了主锚。空表自锁/非法整批拒/冲突拒。",
        "collected_at": ts,
    }
    sp = review_dir / SUMMARY_JSON
    sp.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"→ {jp}（{len(picked)} 条人工判定）")
    print(f"→ {sp}")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--prepare", action="store_true", help="重算全量候选并出可填表")
    g.add_argument("--status", action="store_true", help="只读看填写进度")
    g.add_argument("--collect", action="store_true", help="校验并生成判定档")
    ap.add_argument("--review-dir", default=str(REVIEW), help="可填表目录，默认 80_复核")
    ap.add_argument("--force", action="store_true", help="--prepare 时允许覆盖（会覆盖人工填写！）")
    args = ap.parse_args(argv)
    d = Path(args.review_dir)
    if args.prepare:
        return prepare(d, args.force)
    if args.status:
        return status(d)
    return collect(d)


if __name__ == "__main__":
    sys.exit(main())
