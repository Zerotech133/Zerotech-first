# -*- coding: utf-8 -*-
"""远端异议样本三方交叉分析（INTEL0 第一份交叉情报）。

背景（2026-12-11）：
  远端 DeepSeek-R1-32B 复核 10,424 条，与主源分歧 6,317 条（60.6%）。
  其中 93.9% 是「主源有方向 → 远端转中性」，真翻转仅 149 条。
  问题：这批分歧里，到底谁对？——用本地判据体系做第三方仲裁：
    T = jev_title_fact.title_direction(title)      标题事实方向
    C = jev_chain_consistency.analyze(reason, bias) 主源链条自洽性
    R = 远端 llm_bias（异议方）
  三方投票分类（★纪律：正确性看同向率，机器判不了的高危子集必须人工）：
    B 类·主源有理   : T 与主源同向 或 主源链条自洽 → 远端漏读
    A 类·远端有理信号: T 无法判定 且 主源链条有问题 → 主源方向存疑
    X 类·高危人工   : T 与主源反向（双方各有依据）→ 机器错误率约 50%，
                      一律送人工队列，不出自动结论
  ★只读库；不改主源、不改 jev_remote_review_log（结论只落文件）。

用法：
  python jev_disagree_cross_analysis.py [--out <输出目录>]
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

from jev_title_fact import title_direction          # noqa: E402
from jev_chain_consistency import analyze           # noqa: E402

DB = Path(r"C:/aios/news_collector/news.db")
RULE = "jev-remote-batch-ingest/v1"

# C 判据 level → 主源链条健康语义（按 jev_chain_consistency 语义归类）
CHAIN_BAD_LEVELS = {"L0", "L1"}  # 矛盾类：结论位与 bias 矛盾 / 前提自相矛盾
CHAIN_UNKNOWN = {"L_unknown"}


def classify(t_dir, main_bias, chain_level):
    """三方交叉 → (类别, 依据)。类别 ∈ B/A/X/U。"""
    # X 优先：标题事实与主源反向 —— 双方各自有依据，机器仲裁错误率 ~50%
    if t_dir is not None and t_dir != main_bias and main_bias in ("bull", "bear"):
        return "X", "T(%s)与主源(%s)反向，双方各有依据" % (t_dir, main_bias)
    # B：标题事实与主源同向
    if t_dir is not None and t_dir == main_bias:
        return "B", "T 标题事实与主源同向(%s)" % main_bias
    # 链条维度
    if chain_level in CHAIN_BAD_LEVELS:
        # 链条有问题 + 标题无事实 → 远端转中性可能是对的（主源方向存疑）
        if t_dir is None:
            return "A", "T 无事实信号 + 主源链条异常(%s)" % chain_level
        # 链条有问题但标题同向 → 信号打架，人工
        return "X", "T 同向但主源链条异常(%s)，信号打架" % chain_level
    if chain_level in CHAIN_UNKNOWN:
        if t_dir is None:
            return "U", "T 无信号 + 主源空链条(reason 缺失)"
        if t_dir == main_bias:
            return "B", "T 同向(链条 reason 缺失不计)"
        return "U", "T 无同向信号 + 主源空链条"
    # 链条自洽但标题无事实：主源 reason 自洽，远端无标题依据 → 倾向 B 但置信低
    if t_dir is None:
        return "B", "主源链条自洽 + T 无反向事实 → 远端漏读(低置信)"
    return "U", "未覆盖组合"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(TOOLS / "work" / "disagree_cross"))
    args = ap.parse_args()
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(r"file:%s?mode=ro" % DB.as_posix(), uri=True)
    cur = con.cursor()
    rows = cur.execute(
        "SELECT r.id, r.main_bias, r.llm_bias, r.llm_conf, r.main_conf, "
        "       n.title, n.jev "
        "FROM jev_remote_review_log r LEFT JOIN news n ON n.id = r.id "
        "WHERE r.agree=0 AND r.rule=?", (RULE,)).fetchall()
    con.close()
    print("disagree 样本: %d 条" % len(rows))

    stat = collections.Counter()
    cat_rows = []
    level_stat = collections.Counter()
    for rid, mb, rb, rc, mc, title, jev_s in rows:
        reason, jbias = "", mb
        if jev_s:
            try:
                j = json.loads(jev_s)
                reason = j.get("reason") or ""
                jbias = j.get("bias") or mb
            except ValueError:
                pass
        t_dir, t_basis = title_direction(title)
        try:
            chain = analyze(reason, jbias)
            level = chain.get("level")
        except Exception:
            level = "L_unknown"
        level_stat[level] += 1
        cat, why = classify(t_dir, jbias, level)
        stat[cat] += 1
        cat_rows.append({
            "id": rid, "main_bias": mb, "llm_bias": rb, "llm_conf": rc,
            "main_conf": mc, "t_dir": t_dir, "t_basis": t_basis,
            "chain_level": level, "chain_kind": (chain or {}).get("kind"),
            "cat": cat, "why": why, "title": (title or "")[:100],
        })

    # 明细落盘
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    detail = outdir / ("disagree_cross_detail_%s.jsonl" % stamp)
    with open(detail, "w", encoding="utf-8") as f:
        for r in cat_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    total = len(rows)
    print()
    print("=== C 判据（主源链条）level 分布 ===")
    for k, v in level_stat.most_common():
        print("  %-10s : %d (%.1f%%)" % (k, v, 100.0 * v / total))
    print()
    print("=== 三方交叉分类 ===")
    labels = {
        "B": "B·主源有理（远端漏读）",
        "A": "A·远端有理信号（主源方向存疑）",
        "X": "X·高危人工（信号打架/反向）",
        "U": "U·证据不足（T 无信号且链条缺失）",
    }
    for k in ("B", "A", "X", "U"):
        v = stat.get(k, 0)
        print("  %-24s: %6d (%.1f%%)" % (labels[k], v, 100.0 * v / total))
    print()
    print("明细 -> %s" % detail)

    # 各类抽样 3 条供人工快审
    print("\n=== 抽样（每类 3 条）===")
    for k in ("A", "X", "B"):
        samples = [r for r in cat_rows if r["cat"] == k][:3]
        print("--- %s ---" % labels[k])
        for s in samples:
            print("  [%s] %s | 主源:%s 远端:%s T:%s" % (
                s["id"][:28], s["title"][:44], s["main_bias"], s["llm_bias"], s["t_dir"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
