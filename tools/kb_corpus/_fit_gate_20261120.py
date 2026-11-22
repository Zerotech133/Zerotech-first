# -*- coding: utf-8 -*-
r"""用 7,434 条人工判定拟合 v2 锚点门槛（2026-11-20）。

先把"能不能 join"这件事查清（上一轮报告说"一条都 join 不上"，只对了一半）：
    判定档 unit_id（内容哈希） ∩ 旧段档 unit_id = 14,956 / 14,956  → 100%
    旧段档 unit_id ∩ blogger_map unit_id      = 34,291 / 34,291  → 100%
结论：join 一直是可以的，缺的只是"用哪张表"——旧段档
`..._units_draft.jsonl.bak-20261108-1748`（34,466 行，含 claim + video_key）。
真正 join 不上的是**现行单元档**（11,335 条 legacy 序号 id），它已被重新切分，
与判定批不是同一批文本。所以拟合只能在"段"这一层做，结论不能直接搬到"单元"层。

标签怎么用（这是本脚本最要紧的取舍）
------------------------------------
`action=pass` **不等于**"属于交易技术域"。tier3_M 复核问的是"这段能不能当知识单元"，
人可以因为"讲得完整"给 pass，同时内容是科技博主讲 Agent。把 pass 当负样本算
"门槛误杀率"，得到的是个假指标。
所以：
  · 域相关的**正样本**（该拦）= `reject` 且 `reason=off_domain`
  · 其余 reject 原因（hype / cta_only / garbled / lyrics / fragment / single_line /
    promo / time_sensitive）与域无关，单独列，不混进召回率
  · 精确率**不报**：拦下来的那批没有域标签，报出来就是编。改用两个可核的侧面：
      (a) 拦下来但人判 pass 的，构成是什么（按博主 / 按长度分档）
      (b) 阈值扫描：门槛每抬 1 分，拦住多少、召回掉多少 —— 给决策曲线，不给单一结论

用法：
  python tools/kb_corpus/_fit_gate_20261120.py            # 只打印
  python tools/kb_corpus/_fit_gate_20261120.py --write    # 落 summary + 两张分歧清单
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from unit_classify import (ANCHOR_MARKET, ANCHOR_STRONG, anchor_stats,  # noqa: E402
                           is_finance_anchored)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

UNIT_DIR = Path(r"C:/项目/知识库/30_知识单元")
OUT_DIR = Path(r"C:/项目/知识库/80_复核/gate_fit_20261120")
PID = "视频号学习_全部文案_20261108"
OLD_DRAFT = UNIT_DIR / f"{PID}_units_draft.jsonl.bak-20261108-1748"
BLOGGER = UNIT_DIR / f"{PID}_unit_blogger_map.jsonl"
VERDICT_FILES = [
    ("tier2", UNIT_DIR / f"{PID}_tier2_review_verdicts.jsonl"),
    ("tier3_M", UNIT_DIR / f"{PID}_tier3_M_review_verdicts.jsonl"),
    ("tier3_T1", UNIT_DIR / f"{PID}_tier3_T1_review_verdicts.jsonl"),
    ("tier3_T2", UNIT_DIR / f"{PID}_tier3_T2_review_verdicts.jsonl"),
    ("tier3_T3", UNIT_DIR / f"{PID}_tier3_T3_review_verdicts.jsonl"),
]
DOMAIN_REASONS = {"off_domain"}
FIT_TIERS = ("tier2", "tier3_M")     # 上一轮报告里的 7,434


def load_jsonl(p: Path) -> list:
    with p.open("r", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def gate_at(claim: str, st: dict, min_score: int, min_strong: int = 1) -> bool:
    """与 is_finance_anchored 同构，只把阈值参数化，供扫描用。

    短文档保留"技术类强锚点一个即过"，因为那一档的设计理由与分数无关
    （书籍层概念句只有 30–80 字，压分等于把整本书判非金融）。
    """
    if st["anchor_strong"] < min_strong:
        return False
    if len(claim) >= 120:
        return st["anchor_score"] >= min_score
    strong = set(ANCHOR_STRONG.findall(claim))
    if strong - set(ANCHOR_MARKET.findall(claim)):
        return True
    return st["anchor_score"] >= max(5, min_score)


def bucket(n: int) -> str:
    if n < 120:
        return "<120"
    if n < 300:
        return "120-299"
    if n < 600:
        return "300-599"
    return ">=600"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--wordlist", default="v2", choices=("v2", "v2.1"),
                    help="词表版本；v2.1 = 12 个中锚点词扩表，阈值不变")
    ap.add_argument("--out-dir", default=str(OUT_DIR), help="清单输出目录")
    ap.add_argument("--suffix", default="20261120", help="输出文件名后缀，避免覆盖 v2 结果")
    args = ap.parse_args(argv)
    print(f"词表版本：{args.wordlist}")

    old = {r["unit_id"]: r for r in load_jsonl(OLD_DRAFT) if r.get("unit_id")}
    blogger = {r["unit_id"]: r.get("blogger_name") for r in load_jsonl(BLOGGER) if r.get("unit_id")}
    print(f"旧段档 {len(old)} 条 claim；blogger 映射 {len(blogger)} 条")

    rows = []
    for tier, path in VERDICT_FILES:
        for v in load_jsonl(path):
            uid = v.get("unit_id")
            rec = old.get(uid)
            if rec is None:
                continue
            claim = rec.get("claim") or ""
            st = anchor_stats(claim, args.wordlist)
            rows.append({
                "tier": tier, "unit_id": uid, "blogger": blogger.get(uid) or "(未归属)",
                "chars": len(claim), "bucket": bucket(len(claim)),
                "action": v.get("action"), "reason": v.get("reason"),
                "anchor_score": st["anchor_score"], "anchor_strong": st["anchor_strong"],
                "hits": "|".join(st["anchor_hits"]),
                "gate": is_finance_anchored(claim, st, args.wordlist),
                "claim_head": claim[:100].replace("\n", " "),
            })
    print(f"可 join 的判定行 {len(rows)} / 判定档合计 {sum(len(load_jsonl(p)) for _, p in VERDICT_FILES)}")

    def conf(sub):
        tp = sum(1 for r in sub if not r["gate"] and r["reason"] in DOMAIN_REASONS)
        fn = sum(1 for r in sub if r["gate"] and r["reason"] in DOMAIN_REASONS)
        rej = sum(1 for r in sub if r["action"] == "reject")
        blocked = sum(1 for r in sub if not r["gate"])
        blocked_pass = sum(1 for r in sub if not r["gate"] and r["action"] != "reject")
        return tp, fn, rej, blocked, blocked_pass

    print("=" * 78)
    for label, sub in (("7,434（tier2 + tier3_M）", [r for r in rows if r["tier"] in FIT_TIERS]),
                       ("14,956（全部判定档）", rows)):
        tp, fn, rej, blocked, blocked_pass = conf(sub)
        print(f"\n[{label}] n={len(sub)}")
        print(f"  人判 reject 合计 {rej}，其中 off_domain {tp + fn}")
        print(f"  门槛对 off_domain 的召回：{tp}/{tp + fn}"
              + (f" = {tp / (tp + fn) * 100:.1f}%" if tp + fn else "（无正样本）"))
        print(f"  门槛拦下 {blocked} 条（{blocked / len(sub) * 100:.1f}%），"
              f"其中人判非 reject {blocked_pass} 条")
        by_reason = Counter((r["reason"], r["gate"]) for r in sub if r["action"] == "reject")
        print("  reject 按原因 × 门槛放行：")
        for (reason, g), c in sorted(by_reason.items(), key=lambda kv: -kv[1]):
            print(f"    {reason:<16}{'放行' if g else '拦住'}  {c}")

    # ---------------- 拦下但人判 pass 的构成
    print("=" * 78)
    sub = [r for r in rows if r["tier"] in FIT_TIERS and not r["gate"] and r["action"] != "reject"]
    print(f"拦下但人判 pass：{len(sub)} 条，按博主：")
    for b, c in Counter(r["blogger"] for r in sub).most_common():
        tot = sum(1 for r in rows if r["tier"] in FIT_TIERS and r["blogger"] == b)
        print(f"  {b:<18}{c:>5} / {tot:<5} = {c / tot * 100:5.1f}%")
    print("按长度分档：")
    for b, c in Counter(r["bucket"] for r in sub).most_common():
        tot = sum(1 for r in rows if r["tier"] in FIT_TIERS and r["bucket"] == b)
        print(f"  {b:<10}{c:>5} / {tot:<5} = {c / tot * 100:5.1f}%")

    # ---------------- 阈值扫描
    print("=" * 78)
    print("阈值扫描（7,434 口径）：门槛分数 → 拦截量 / off_domain 召回")
    print(f"{'min_score':>10}{'拦住':>8}{'拦截率':>9}{'召回':>11}{'漏放':>7}")
    n_fit = sum(1 for r in rows if r["tier"] in FIT_TIERS)
    pos_fit = sum(1 for r in rows if r["tier"] in FIT_TIERS and r["reason"] in DOMAIN_REASONS)
    for ms in range(3, 11):
        blocked = hit = 0
        for r in rows:
            if r["tier"] not in FIT_TIERS:
                continue
            claim = old[r["unit_id"]].get("claim") or ""
            g = gate_at(claim, anchor_stats(claim, args.wordlist), ms)
            if not g:
                blocked += 1
                if r["reason"] in DOMAIN_REASONS:
                    hit += 1
        print(f"{ms:>10}{blocked:>8}{blocked / n_fit * 100:>8.1f}%"
              f"{hit:>7}/{pos_fit:<3}{pos_fit - hit:>6}")

    # ---------------- 漏放明细
    miss = [r for r in rows if r["gate"] and r["reason"] in DOMAIN_REASONS]
    print("=" * 78)
    print(f"门槛放行但人判 off_domain：{len(miss)} 条")
    for r in miss[:10]:
        print(f"  [{r['tier']}] score={r['anchor_score']} hits={r['hits']} | {r['claim_head'][:70]}")

    if args.write:
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        cols = ["tier", "unit_id", "blogger", "chars", "bucket", "action", "reason",
                "anchor_score", "anchor_strong", "hits", "claim_head"]
        for name, sub2 in ((f"disagree_blocked_pass_{args.suffix}.csv",
                            [r for r in rows if r["tier"] in FIT_TIERS and not r["gate"]
                             and r["action"] != "reject"]),
                           (f"disagree_pass_offdomain_{args.suffix}.csv", miss)):
            with (out_dir / name).open("w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
                w.writeheader()
                w.writerows(sub2)
            print(f"→ {out_dir / name}（{len(sub2)} 行）")
        summary = {
            "joined": len(rows),
            "fit_tiers": list(FIT_TIERS),
            "wordlist": args.wordlist,
            "note": "pass 不等于金融域；精确率不报，只报 off_domain 召回与拦截构成",
        }
        (out_dir / f"summary_{args.suffix}.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
