# -*- coding: utf-8 -*-
r"""词表缺口实验：被拦的"人判 pass"里，哪些交易术语根本没被计入锚点。

不改 `unit_classify` 的任何常量——只在这里模拟"若把这些词加进中锚点，拦截率与召回怎么变"。
结论供决策：要不要出 v2.1 词表（改词表会让已剥离的 12,790 条口径变化，属需批准动作）。

⚠ 口径提示（2026-11-20 补）：本脚本 `gate()` 的短文分支用 `score >= max(5, 6) = 6`，
比正式门槛（非行情强锚点一个即过 / 否则 5 分）**偏严**，所以这里算出的"救回 274"高于
正式实现的 232（7,434 拟合口径）。**本脚本数字保留原貌以存档，不再作为交付口径**；
以 `_fit_gate_20261120.py --wordlist v2.1` 与 `_verify_v21_20261120.py` 为准。

做法：
  1. 7,434 条判定 → 门拦住但人判 pass 的 3,588 条 = 候选词的正样本
  2. 门放行的 3,707 条 = 参照组（这些本来就过，加词只会让它们更过，不影响召回）
  3. 候选词逐个统计在正样本里的命中数；只收"当前词表完全没覆盖"的词
  4. 模拟：把高命中候选词按中锚点（2 分）加入，重算拦截率与 off_domain 召回

用法：python tools/kb_corpus/_calib_wordlist_20261120.py
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from unit_classify import (ANCHOR_MARKET, ANCHOR_MID, ANCHOR_STRONG,  # noqa: E402
                           ANCHOR_WEAK, anchor_stats)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

UNIT_DIR = Path(r"C:/项目/知识库/30_知识单元")
PID = "视频号学习_全部文案_20261108"
OLD_DRAFT = UNIT_DIR / f"{PID}_units_draft.jsonl.bak-20261108-1748"
VERDICTS = [(UNIT_DIR / f"{PID}_tier2_review_verdicts.jsonl"),
            (UNIT_DIR / f"{PID}_tier3_M_review_verdicts.jsonl")]

# 候选：缠论/量学/盘口/资金 的核心术语，但当前词表没覆盖。
# 只收"独立成词、不会在宏观稿里随口出现"的；走势/笔/段这类泛词故意不单收，
# 单独放在 COMBINE 里测"与中枢同现才算"的方案。
CANDIDATES = [
    "背驰段", "级别", "走势类型", "笔", "线段", "三卖", "三买点", "多空", "多头", "空头",
    "破净", "净资产", "市盈", "市净", "换手板", "回撤", "胜率", "盈亏比", "趋势线",
    "支撑位", "压力位", "破位", "假突破", "洗盘", "吸筹", "出货", "拉升", "砸盘",
    "低吸", "高抛", "做T", "分时", "竞价", "封单", "开板", "首板", "空间板",
    "情绪周期", "补涨", "退潮", "分歧", "溢价", "北向", "融资融券", "龙虎榜",
    "机构资金", "量能", "持仓成本", "仓位管理", "止盈止损", "大盘指数",
]

COMBINE = ["走势", "级别", "笔", "段"]      # 泛词：只在同段出现 中枢/背驰 时才加分


def load_jsonl(p):
    with p.open("r", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def covered(word: str) -> bool:
    for rx in (ANCHOR_STRONG, ANCHOR_MID, ANCHOR_WEAK, ANCHOR_MARKET):
        if rx.search(word):
            return True
    return False


def gate(claim, st, extra_mid=(), min_score=6, comb=False):
    """模拟加词后的门槛：extra_mid 按中锚点 2 分计。"""
    s_hits = set(ANCHOR_STRONG.findall(claim))
    m_hits = set(ANCHOR_MID.findall(claim)) - s_hits
    w_hits = set(ANCHOR_WEAK.findall(claim))
    bonus = {w for w in extra_mid if w in claim} - s_hits - m_hits
    score = 3 * len(s_hits) + 2 * len(m_hits) + len(w_hits) + 2 * len(bonus)
    if comb:
        ctx = ("中枢" in claim) or ("背驰" in claim) or ("缠论" in claim)
        extra = {w for w in COMBINE if w in claim} - s_hits - m_hits
        if ctx:
            score += 2 * len(extra)
            bonus = bonus | extra
    if len(s_hits) < 1:
        return False
    if len(claim) >= 120:
        return score >= min_score
    strong = {h for h in s_hits if not ANCHOR_MARKET.fullmatch(h)}
    return bool(strong) or score >= max(5, min_score)


def main() -> int:
    old = {r["unit_id"]: (r.get("claim") or "") for r in load_jsonl(OLD_DRAFT) if r.get("unit_id")}
    rows = []
    for p in VERDICTS:
        for v in load_jsonl(p):
            c = old.get(v.get("unit_id"))
            if c:
                rows.append((c, v.get("action"), v.get("reason")))
    blocked_pass = [c for c, a, r in rows if not gate(c, anchor_stats(c)) and a != "reject"]
    allowed_pass = [c for c, a, r in rows if gate(c, anchor_stats(c)) and a != "reject"]
    pos = [c for c, a, r in rows if r == "off_domain"]
    print(f"7,434 口径：拦下且人判 pass {len(blocked_pass)} / 放行且 pass {len(allowed_pass)} / off_domain {len(pos)}")

    print("\n候选词命中（拦下的正样本里 / 放行的参照组里 / 是否已被词表覆盖）：")
    hits = []
    for w in CANDIDATES:
        b = sum(1 for c in blocked_pass if w in c)
        a = sum(1 for c in allowed_pass if w in c)
        cv = covered(w)
        hits.append((b, a, w, cv))
    hits.sort(reverse=True)
    print(f"{'词':<8}{'拦住集':>7}{'放行集':>7}{'已覆盖':>7}")
    for b, a, w, cv in hits[:18]:
        print(f"{w:<8}{b:>7}{a:>7}{'是' if cv else '否':>6}")
    free = [w for b, a, w, cv in hits if not cv and b >= 30]
    print(f"\n未覆盖且命中 >=30 的词 {len(free)} 个：{'/'.join(free)}")

    print("\n模拟（阈值仍 6 分，强锚点 >=1 不变）：")
    base_block = sum(1 for c, a, r in rows if not gate(c, anchor_stats(c)))
    base_rec = sum(1 for c in pos if not gate(c, anchor_stats(c)))
    print(f"{'方案':<26}{'拦截量':>8}{'拦截率':>9}{'召回':>10}")
    print(f"{'现状（v2）':<26}{base_block:>8}{base_block / len(rows) * 100:>8.1f}%"
          f"{base_rec:>7}/{len(pos)}")
    for label, extra, comb in (
            ("+中锚点候选词", tuple(free), False),
            ("+中锚点候选词+泛词同现", tuple(free), True),
            ("仅泛词同现（不加候选词）", (), True)):
        blk = sum(1 for c, a, r in rows if not gate(c, anchor_stats(c), extra, 6, comb))
        rec = sum(1 for c in pos if not gate(c, anchor_stats(c), extra, 6, comb))
        print(f"{label:<26}{blk:>8}{blk / len(rows) * 100:>8.1f}%{rec:>7}/{len(pos)}")

    # 仍被拦的、加词后也没救回来的，抽 8 条看是什么
    rescued = 0
    still = []
    for c, a, r in rows:
        if a == "reject":
            continue
        before = gate(c, anchor_stats(c))                        # True = 放行
        after = gate(c, anchor_stats(c), tuple(free), 6, True)
        if (not before) and after:
            rescued += 1
        elif (not before) and (not after):
            still.append(c)
    print(f"\n加词后从拦变放行：{rescued} 条；仍被拦 {len(still)} 条，样例：")
    for c in still[:8]:
        print("  -", c[:80])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
