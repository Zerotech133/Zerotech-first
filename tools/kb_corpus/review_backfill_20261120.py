# -*- coding: utf-8 -*-
"""人工判定回填工具（2026-11-20）：把两批待判清单做成可填、可校验、可合并。

背景
--------------------------------------------------------------------
  用户建议：先让人把「第 6 轮 51 条」与「v2.1 救回 166 条」的 verdict_manual
  填了，再决定是否跑完剩余 1,923 条。实测两份载体现状不同：
    round6  : scan_units_round6_20261120.csv  —— 已有 verdict_manual/note 列，全空
    v21diff : v2_to_v21_diff_20261120.csv     —— **没有 verdict_manual 列**，无从填起
  本工具不改这两份原始清单，另出可填表 + 回填判定档。

三个模式
--------------------------------------------------------------------
  --prepare              生成两份可填表（目标已存在则拒覆盖，除非 --force）
  --status               查看填写进度与取值分布（只读）
  --collect              校验判词 -> 合并判定档 -> 出统计（人判 vs 机器一致率 / 救回收益率）
  --rank                 给 166 条差分按误放风险排序（高危先判，不必平铺全判）
  --rank-fill            生成「按风险排序 + 自带 verdict_manual 列」的合并可填表（人判高危只开这一份）
  --status / --collect   两处可填表按 unit_id 合并：都填且冲突则报错，不静默覆盖

判词域（两批统一，便于统计）
--------------------------------------------------------------------
  keep       放行：认可该条应进入交易技术复核批 / 认可 v2.1 救回正确
  drop       剥离：认为是误放，不该进交易技术批
  cta        转 CTA 话术批（不构成交易技术知识）
  uncertain  拿不准，需二次判（计入未定，不算一致也不算收益）

  note 为自由文本。四值之外一律判非法，不静默落库。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

KB = Path(r"C:/项目/知识库")
REVIEW = KB / "80_复核"

SRC = {
    "round6": REVIEW / "scan_units_round6_20261120.csv",
    "v21diff": REVIEW / "v2_to_v21_diff_20261120.csv",
}
ID_COL = {"round6": "id", "v21diff": "unit_id"}
OUT_NAME = {
    "round6": "review_round6_verdict_20261120.csv",
    "v21diff": "review_v21diff_verdict_20261120.csv",
}
VCOL = "verdict_manual"
NCOL = "note"
VERDICTS = ("keep", "drop", "cta", "uncertain")
VERDICT_CN = {
    "keep": "放行（该进交易技术批 / 认可救回）",
    "drop": "剥离（误放 / 不该进）",
    "cta": "转 CTA 话术批",
    "uncertain": "拿不准，需二次判",
}
GUIDE_NAME = "review_verdict_guide_20261120.md"
VERDICT_JSONL = "manual_verdict_20261120.jsonl"
SUMMARY_JSON = "manual_verdict_summary_20261120.json"
RANK_NAME = "v21diff_priority_20261120.csv"
# 合并视图：按风险排序 + 自带可填列。人判高危 75 条只需打开这一份，同一行填，不用跨表查。
RANK_FILL_NAME = "review_v21diff_ranked_20261120.csv"

# 误放风险词：通用财经词在新闻里高频，靠它救回最可疑；缠论结构词相对可信。
HIGH_RISK = ("市场", "主力", "拉升", "回测", "多头", "空头", "多空")
MED_RISK = ("笔", "级别")          # 缠论术语但歧义高，上一版报告已点名
LOW_RISK = ("中枢", "线段", "K线", "均线", "盘整", "走势", "趋势", "背驰")


def read_csv(p: Path) -> list[dict]:
    with p.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(p: Path, rows: list[dict], fields: list[str]) -> None:
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def guide_text() -> str:
    lines = [
        "# 人工判定填写说明（2026-11-20）",
        "",
        "两批共 217 条，id 零重叠；只需在 `verdict_manual` 列填值，`note` 可留空。",
        "**不要改 id / unit_id / claim_head 列**，回填按 id 精确 join。",
        "",
        "| 判词 | 含义 |",
        "|---|---|",
    ]
    for k in VERDICTS:
        lines.append(f"| `{k}` | {VERDICT_CN[k]} |")
    lines += [
        "",
        "## 两批的判词含义略有不同",
        "",
        "- `review_round6_verdict_20261120.csv`（51 条）：判这条**是否该进交易技术复核批**。"
        "机器已给 `suggested`，填完统计一致率；`cta` 表示转话术批。",
        "- `review_v21diff_ranked_20261120.csv`（**推荐填这份**，166 条）：按误放风险降序、"
        "同一行就带 `verdict_manual` 列。先判最上面的高危 75 条即可覆盖主要风险，"
        "**不用**再拿 unit_id 去 `review_v21diff_verdict.csv` 里逐条找行。"
        "判这条是 v2.1 把它从剥离救回**是否正确**：`keep`=救对了，`drop`=误放。"
        "回填会把它与原 `review_v21diff_verdict.csv` 按 unit_id 合并；两处都填且判词冲突会直接报错，"
        "不会静默二选一。",
        "",
        "## 回填",
        "",
        "```bash",
        "python tools/kb_corpus/review_backfill_20261120.py --status",
        "python tools/kb_corpus/review_backfill_20261120.py --collect",
        "```",
        "",
        "回填产出 `manual_verdict_20261120.jsonl`（逐条判定档，可 join 主档）与 "
        "`manual_verdict_summary_20261120.json`（一致率 / 救回收益率）。",
        "未填的条目不写判定档，会在汇总里单列；判词非法则整批拒绝、不落库。",
        "",
    ]
    return "\n".join(lines)


def prepare(review_dir: Path, force: bool) -> int:
    targets = {k: review_dir / OUT_NAME[k] for k in SRC}
    existing = [str(p) for p in targets.values() if p.exists()]
    if existing and not force:
        print("[拒绝] 可填表已存在，为避免覆盖人工填写内容，请换目录或 --force：", file=sys.stderr)
        for p in existing:
            print("  " + p, file=sys.stderr)
        return 2

    review_dir.mkdir(parents=True, exist_ok=True)
    counts = {}
    for batch, src in SRC.items():
        if not src.is_file():
            print(f"[错误] 源清单缺失：{src}", file=sys.stderr)
            return 3
        rows = read_csv(src)
        cols = list(rows[0].keys())
        # 统一判词列放到末尾；round6 原有两列保持在原位不动，只确保存在
        for c in (VCOL, NCOL):
            if c not in cols:
                cols.append(c)
        for r in rows:
            r.setdefault(VCOL, "")
            r.setdefault(NCOL, "")
        write_csv(targets[batch], rows, cols)
        counts[batch] = len(rows)
        print(f"→ {targets[batch]}（{len(rows)} 条，可填列 {VCOL}/{NCOL}）")

    guide = review_dir / GUIDE_NAME
    guide.write_text(guide_text(), encoding="utf-8")
    print(f"→ {guide}")
    print("当前已填：" + "，".join(f"{b} 0/{counts[b]}" for b in SRC) + "（原始清单未改）")
    return 0


def rank_fill(review_dir: Path, force: bool) -> int:
    """按风险排序 + 自带 verdict_manual/note 列的合并可填表。

    人判高危 75 条只需打开这一份：风险最高的排在最前，同一行就是可填列，
    不必拿 priority.csv 的 unit_id 去 verdict.csv 里逐条找行（实测两份顺序完全不同）。
    --status/--collect 会把它与 review_v21diff_verdict.csv 按 unit_id 合并。
    """
    p = review_dir / RANK_FILL_NAME
    if p.exists() and not force:
        print(f"[拒绝] 合并可填表已存在，为避免覆盖人工填写，请 --force 或换目录：{p}", file=sys.stderr)
        return 2
    rank_p = review_dir / RANK_NAME
    if not rank_p.is_file():
        print(f"[错误] 缺风险排序表 {rank_p}，先跑 --rank", file=sys.stderr)
        return 3
    rows = read_csv(rank_p)
    cols = ["unit_id", "project", "risk_tier", "risk_score", "risk_words", VCOL, NCOL,
            "v2_score", "v21_score", "v2_hits", "v21_hits", "claim_head"]
    for r in rows:
        r.setdefault(VCOL, "")
        r.setdefault(NCOL, "")
    write_csv(p, rows, cols)
    print(f"→ {p}（{len(rows)} 条，按风险降序，同一行可直接填 {VCOL}）")
    return 0


def load_review(review_dir: Path) -> tuple[dict[str, list[dict]], list[str]]:
    out, errs = {}, []
    for batch in SRC:
        p = review_dir / OUT_NAME[batch]
        if not p.is_file():
            errs.append(f"可填表缺失：{p}（先跑 --prepare）")
            continue
        rows = read_csv(p)
        idc = ID_COL[batch]
        if idc not in (rows[0] if rows else {}):
            errs.append(f"{p.name} 缺 id 列 {idc}")
            continue
        out[batch] = rows

    # 合并视图回填：把 ranked 表里填过的判词按 unit_id 并进 v21diff 主表。
    # 两处都填且不一致 -> 报冲突，绝不静默二选一（否则人填了 ranked 却没进统计）。
    rp = review_dir / RANK_FILL_NAME
    if "v21diff" in out and rp.is_file():
        ranked = read_csv(rp)
        base = {r["unit_id"]: r for r in out["v21diff"]}
        merged, conflict, injected = 0, [], 0
        for r in ranked:
            uid = r.get("unit_id", "")
            v = (r.get(VCOL) or "").strip()
            n = (r.get(NCOL) or "").strip()
            if not v and not n:
                continue
            b = base.get(uid)
            if b is None:
                errs.append(f"合并视图有未知 unit_id：{uid}")
                continue
            bv = (b.get(VCOL) or "").strip()
            if v and bv and v != bv:
                conflict.append(f"{uid}: verdict 表={bv} / 风险表={v}")
                continue
            if v and not bv:
                b[VCOL] = v
                injected += 1
            if n and not (b.get(NCOL) or "").strip():
                b[NCOL] = n
            merged += 1
        if conflict:
            errs.append(f"两处判词冲突 {len(conflict)} 条（请先统一）：" + " ; ".join(conflict[:5]))
        if injected:
            print(f"[合并] 从 {rp.name} 注入 {injected} 条人工判定到 v21diff 主表（共触及 {merged} 行）", flush=True)
    return out, errs


def status(review_dir: Path) -> int:
    data, errs = load_review(review_dir)
    for e in errs:
        print("[错误] " + e, file=sys.stderr)
    if errs:
        return 3
    for batch in SRC:
        rows = data[batch]
        filled = [r for r in rows if (r.get(VCOL) or "").strip()]
        dist = Counter((r[VCOL] or "").strip() for r in rows)
        print(f"{batch:<8} 已填 {len(filled)}/{len(rows)}  分布 "
              + " ".join(f"{k or '(空)'}={v}" for k, v in dist.most_common()))
        bad = [r for r in rows if (r.get(VCOL) or "").strip() and r[VCOL].strip() not in VERDICTS]
        if bad:
            print(f"  [异常] 非法判词 {len(bad)} 条："
                  + ", ".join(str(r.get(ID_COL[batch])) for r in bad[:5]))
    return 0


def collect(review_dir: Path) -> int:
    data, errs = load_review(review_dir)
    for e in errs:
        print("[错误] " + e, file=sys.stderr)
    if errs:
        return 3

    illegal: list[tuple[str, str, str]] = []
    for batch, rows in data.items():
        idc = ID_COL[batch]
        for r in rows:
            v = (r.get(VCOL) or "").strip()
            if v and v not in VERDICTS:
                illegal.append((batch, str(r.get(idc)), v))
    if illegal:
        print(f"[拒绝] 非法判词 {len(illegal)} 条，整批不落库：", file=sys.stderr)
        for b, i, v in illegal[:20]:
            print(f"  {b} {i} -> {v!r}", file=sys.stderr)
        return 4

    verdicts, summary = [], {}
    for batch, rows in data.items():
        idc = ID_COL[batch]
        filled = [r for r in rows if (r.get(VCOL) or "").strip()]
        dist = Counter(r[VCOL].strip() for r in filled)
        entry = {"total": len(rows), "filled": len(filled), "unfilled": len(rows) - len(filled),
                 "verdict_dist": dict(dist)}
        if batch == "round6":
            agree = sum(1 for r in filled if r[VCOL].strip() == (r.get("suggested") or "").strip())
            # 宽松一致：人判非 drop 且机器非 drop（把 cta 视作不想剥离）
            loose = sum(1 for r in filled
                        if (r[VCOL].strip() != "drop") != ((r.get("suggested") or "").strip() == "drop"))
            entry["machine_agreement_strict"] = agree
            entry["machine_agreement_loose"] = loose
            entry["agreement_rate"] = round(agree / len(filled), 4) if filled else None
        else:
            decided = dist["keep"] + dist["drop"]
            entry["rescue_confirmed"] = dist["keep"]
            entry["rescue_rejected"] = dist["drop"]
            entry["rescue_precision"] = round(dist["keep"] / decided, 4) if decided else None
        summary[batch] = entry

        for r in filled:
            verdicts.append({
                "batch": batch,
                "unit_id": r[idc],
                "verdict": r[VCOL].strip(),
                "note": (r.get(NCOL) or "").strip(),
                "project": r.get("project", ""),
                "claim_head": r.get("claim_head", ""),
                "machine_suggested": (r.get("suggested") or "").strip() if batch == "round6" else "finance(v2.1)",
                "collected_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            })

    if not verdicts:
        print("[拒绝] 两份可填表都还没有任何人工判定，不生成空判定档", file=sys.stderr)
        return 5

    jp = review_dir / VERDICT_JSONL
    with jp.open("w", encoding="utf-8") as f:
        for v in verdicts:
            f.write(json.dumps(v, ensure_ascii=False) + "\n")

    summary["note"] = ("round6 一致率仅对已填条目计算；v21diff rescue_precision = keep/(keep+drop)，"
                       "uncertain 不计入分子分母。两批 id 零重叠。")
    sp = review_dir / SUMMARY_JSON
    sp.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"→ {jp}（{len(verdicts)} 条人工判定）")
    print(f"→ {sp}")
    for b in SRC:
        print(f"  {b}: {json.dumps(summary[b], ensure_ascii=False)}")
    return 0


def rank(review_dir: Path) -> int:
    """给 166 条差分按误放风险排序，让人先判最可疑的，不必平铺全判。"""
    src = SRC["v21diff"]
    if not src.is_file():
        print(f"[错误] 源清单缺失：{src}", file=sys.stderr)
        return 3
    rows = read_csv(src)
    hi, md, lo = set(HIGH_RISK), set(MED_RISK), set(LOW_RISK)
    for r in rows:
        hits = set((r.get("v21_hits") or "").split("|")) - {""}
        h, m, l = hits & hi, hits & md, hits & lo
        r["risk_score"] = len(h) * 2 + len(m) - len(l)
        r["risk_words"] = "|".join(sorted(h | m))
        r["risk_tier"] = "high" if r["risk_score"] >= 2 else ("mid" if r["risk_score"] == 1 else "low")
    rows.sort(key=lambda r: (-r["risk_score"], r["unit_id"]))
    cols = ["unit_id", "project", "risk_tier", "risk_score", "risk_words",
            "v2_score", "v21_score", "v2_hits", "v21_hits", "claim_head"]
    out = review_dir / RANK_NAME
    write_csv(out, rows, cols)
    dist = Counter(r["risk_tier"] for r in rows)
    print(f"→ {out}（{len(rows)} 条，按误放风险降序）")
    print("  风险层：" + " ".join(f"{k}={dist[k]}" for k in ("high", "mid", "low")))
    print("  词表：高危 " + "|".join(HIGH_RISK) + " / 歧义 " + "|".join(MED_RISK)
          + " / 可信结构词 " + "|".join(LOW_RISK))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--prepare", action="store_true", help="生成可填表")
    g.add_argument("--status", action="store_true", help="查看填写进度")
    g.add_argument("--collect", action="store_true", help="校验并回填判定档")
    g.add_argument("--rank", action="store_true", help="给 166 条差分按误放风险排序")
    g.add_argument("--rank-fill", action="store_true", help="生成按风险排序且自带可填列的合并视图")
    ap.add_argument("--review-dir", default=str(REVIEW), help="可填表目录，默认 80_复核")
    ap.add_argument("--force", action="store_true", help="--prepare/--rank-fill 时允许覆盖（会覆盖人工填写！）")
    args = ap.parse_args(argv)
    d = Path(args.review_dir)
    if args.prepare:
        return prepare(d, args.force)
    if args.status:
        return status(d)
    if args.rank:
        return rank(d)
    if args.rank_fill:
        return rank_fill(d, args.force)
    return collect(d)


if __name__ == "__main__":
    sys.exit(main())
