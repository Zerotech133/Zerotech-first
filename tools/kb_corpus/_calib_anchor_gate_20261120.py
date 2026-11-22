# -*- coding: utf-8 -*-
r"""金融锚点词硬门槛 —— 阈值标定探针（2026-11-20）。

背景
----
现有领域闸（units_v2.is_trading_domain）是「强词任一 OR 弱词>=2」的二值判定，
单个「涨停」「选股」就能放行 —— 这就是每批人工复核里 `off_domain` 的来源：
tier3_M 复核 6854 条，reject 100 条中 64 条是 off_domain（64%）。

本探针不写库、不改任何档，只做一件事：拿人工已下的判定当标注集，
量出「锚点计分门槛」在不同阈值下能捞回多少 off_domain、误伤多少 pass。

标注集
------
  labels : 30_知识单元/视频号学习_全部文案_20261108_tier3_M_review_verdicts.jsonl
           （+ tier2 verdicts），action ∈ {pass, revise, reject}，reject.reason=off_domain 为正例
  claims : 30_知识单元/视频号学习_全部文案_20261108_units_effective.jsonl

用法
----
  python tools/kb_corpus/_calib_anchor_gate_20261120.py            # 打印阈值表
  python tools/kb_corpus/_calib_anchor_gate_20261120.py --dump 12  # 附带 12 条误判样例
"""
from __future__ import annotations

import argparse
import io
import json
import re
from collections import Counter
from pathlib import Path

KB = Path(r"C:\项目\知识库")
UNITS = KB / "30_知识单元" / "视频号学习_全部文案_20261108_units_effective.jsonl"
V_M = KB / "30_知识单元" / "视频号学习_全部文案_20261108_tier3_M_review_verdicts.jsonl"
V_T2 = KB / "30_知识单元" / "视频号学习_全部文案_20261108_tier2_review_verdicts.jsonl"
# 复核台账用的是内容寻址哈希 id（sha1 前 10 位），单元档用的是 legacy 序号 id。
# 两侧必须经 _unit_id_map.jsonl 对表，直接拿 unit_id 做键会 0 命中。
ID_MAP = KB / "35_知识提炼" / "_unit_id_map.jsonl"

# 三档锚点。strong=3 / mid=2 / weak=1；同一词在一条 claim 里只计一次。
STRONG = (
    "缠论|缠中说禅|中枢|背驰|线段|分型|盘整|一买|二买|三买|一类买点|二类买点|三类买点|"
    "买点|卖点|止损|止盈|止损位|止盈位|仓位|加仓|减仓|建仓|清仓|持仓|空仓|满仓|"
    "涨停板|涨停|跌停|打板|连板|游资|主力|庄家|量价|量能|换手率|量比|委比|盘口|挂单|内外盘|"
    "均线系统|均线|波浪理论|江恩|道氏|MACD|KDJ|布林带|RSI|金叉|死叉|"
    "回测|阿尔法|贝塔|对冲|因子|择时|程序化交易|量化交易|"
    "期权|期货|可转债|打新|周线|日线|月线|季线|筹码|短拆|换股|抛出|接回|"
    # 2026-11-20 调整：这五个词在噪声里几乎不出现，但在真实技术段里常是唯一锚点
    #（「三根均线定趋势」「五天成交量对比」）。放在 mid 档会让整段因无强词被误拦。
    "成交量|放量|缩量|选股|换手"
)
MID = (
    "K线|成交额|振幅|"
    "题材股|龙头股|龙头|价值投资|趋势交易|"
    "市盈率|估值|基本面|财报|年报|季报|ETF|"
    "仓位管理|止损纪律|做多|做空|"
    "股票|大盘|指数|板块|个股|上证|深证|创业板|科创板|北交所|基金|投资|理财|市场"
)

R_STRONG = re.compile(r"(%s)" % STRONG)
R_MID = re.compile(r"(%s)" % MID)

# 硬门槛默认值（分布体检用）。
#   v1 闸「强词任一即放行」= 单点「涨停」能过；硬门槛要求「总分 >= 6 且 至少 1 个强锚点」：
#   单个强词(3) + 一个弱词(1) 只有 4 分，进不来；两个独立概念同时出现才够 6 分。
#   分布体检（见下）里 8 博主放行率以此从 41.6% → 见实测。
MIN_SCORE = 6
MIN_STRONG = 1
MIN_DISTINCT = 2
# 广告/引导话术：人工判 cta_only / promo 的那类。命中即直接判 off_domain（不进计分）。
CTA = re.compile(r"(点个?赞|点赞关注|关注我|加微信|扫码|进群|私信|评论区|领取|福利|"
                 r"免费领|下单|购买|课程报名|公众号|星球|小黄车|橱窗)")


def score(text: str):
    s_hits = set(R_STRONG.findall(text))
    m_hits = set(R_MID.findall(text)) - s_hits
    w_hits = set(re.findall(r"(涨|跌|交易|行情|牛市|熊市)", text))
    n_strong = len(s_hits)
    sc = 3 * n_strong + 2 * len(m_hits) + 1 * len(w_hits)
    return sc, n_strong, n_strong + len(m_hits) + len(w_hits), s_hits


def load_claims(path: Path) -> dict:
    out = {}
    with io.open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            d = json.loads(line)
            uid = d.get("unit_id")
            if uid:
                # claim + evidence 一起看：单看 claim 会漏「前文交代过领域」的段
                out[uid] = _text(d.get("claim")) + " " + _text(d.get("evidence"))
    return out


def _text(v) -> str:
    """evidence 可能是 str，也可能是 dict（含 file/line）。统一取可读文本。"""
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        return " ".join(str(x) for x in v.values() if isinstance(x, (str, int)))
    return ""


def load_labels() -> dict:
    lab = {}
    for p in (V_T2, V_M):
        if not p.is_file():
            continue
        with io.open(p, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                d = json.loads(line)
                uid = d.get("unit_id")
                if not uid:
                    continue
                act = d.get("action")
                reason = (d.get("reason") or "").strip()
                lab[uid] = ("off" if (act == "reject" and reason == "off_domain")
                            else ("cta" if act == "reject" else act))
    return lab


def gate(claim: str, min_score: int, min_strong: int, min_distinct: int) -> bool:
    """True = 放行（判为金融域）。

    ★ CTA 话术**不再否决领域**：一条 18 分的技术段里出现一句「点个关注」，
      否决它等于把最该留的段删掉。CTA 是独立缺陷，用 cta_hit 单独标，
      由清理清单按 cta_only 单独处理。
    """
    sc, ns, nd, _ = score(claim)
    return sc >= min_score and ns >= min_strong and nd >= min_distinct


def load_id_map() -> dict:
    """哈希 unit_id → legacy_unit_id。"""
    out = {}
    if not ID_MAP.is_file():
        return out
    with io.open(ID_MAP, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            d = json.loads(line)
            new, old = d.get("unit_id"), d.get("legacy_unit_id")
            if isinstance(new, str) and isinstance(old, str) and new and old:
                out[new] = old
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", type=int, default=0, help="打印 N 条误判样例")
    args = ap.parse_args(argv)

    claims = load_claims(UNITS)
    labels = load_labels()
    idmap = load_id_map()
    print(f"id 迁移表：{len(idmap)} 条映射；单元档 {len(claims)} 条 claim")

    pairs, no_claim = [], 0
    for u, v in labels.items():
        legacy = idmap.get(u, u)
        c = claims.get(legacy) or claims.get(u)
        if c is None:
            no_claim += 1
            continue
        pairs.append((u, c, v))
    print(f"标注集：{len(labels)} 条人工判定，能对上 claim {len(pairs)} 条，"
          f"对不上 {no_claim} 条（单元档已不含该段）")
    print("分布：", dict(Counter(v for _, _, v in pairs)))
    print()

    if not pairs:
        print("⚠ 标注集不可 join —— 复核台账的 unit_id 是内容哈希，单元档是 legacy 序号，")
        print("  而 _unit_id_map.jsonl 只有北斗股术 108 条映射，覆盖不到 视频号学习_全部文案_20261108。")
        print("  因此本轮不做阈值拟合（没有金标准就不能报准确率），改跑分布体检。")
        print()
        return dist()

    return evaluate(args, pairs)


def dist() -> int:
    """无金标准时的分布体检：各档得分在真实存量上的命中率与样例。"""
    for p in sorted(KB.glob("30_知识单元/*_units_effective.jsonl")):
        rows, buckets = 0, Counter()
        kept, dropped = [], []
        with io.open(p, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                d = json.loads(line)
                c = _text(d.get("claim")) + " " + _text(d.get("evidence"))
                if not c.strip():
                    continue
                rows += 1
                sc, ns, nd, hits = score(c)
                buckets[min(sc // 3, 6)] += 1
                ok = (sc >= MIN_SCORE and ns >= MIN_STRONG and nd >= MIN_DISTINCT)
                (kept if ok else dropped).append((sc, ns, list(hits)[:3], c[:70]))
        if not rows:
            continue
        print(f"{p.name[:46]:48s} n={rows:<6d} 放行 {len(kept):<6d} ({len(kept)/rows*100:.1f}%) "
              f"拦住 {len(dropped)}")
        print(f"   得分分档(每 3 分一档) : {dict(sorted(buckets.items()))}")
        print("   被拦样例：")
        for sc, ns, hits, c in dropped[:3]:
            print(f"     score={sc:<3d} 强词={ns} {hits} | {c}")
        print()
    return 0


def evaluate(args, pairs) -> int:
    # 现行闸（v1 二值）作对照
    base = [1 if R_STRONG.search(c) or len(R_MID.findall(c)) >= 2 else 0 for _, c, _ in pairs]
    off_idx = [i for i, (_, _, v) in enumerate(pairs) if v == "off"]
    pass_idx = [i for i, (_, _, v) in enumerate(pairs) if v == "pass"]
    hit = sum(base[i] for i in off_idx)
    fp = sum(1 for i in pass_idx if not base[i])
    print("现行闸（强词任一 或 弱词>=2）：")
    print(f"  off_domain {len(off_idx)} 条中仍放行 {hit} 条（漏拦率 {hit/len(off_idx)*100:.0f}%）"
          f"，pass {len(pass_idx)} 条中误拦 {fp} 条")
    print()

    print("候选门槛（score>=S 且 强词>=K 且 不同词数>=D）：")
    print(f"  {'S':>3} {'K':>2} {'D':>2} | {'拦下off':>8} {'漏拦率':>7} {'误伤pass':>9} {'误伤率':>7}")
    rows = []
    for S in (3, 4, 5, 6, 7, 8):
        for K in (1, 2):
            for D in (1, 2):
                caught = sum(1 for i in off_idx if not gate(pairs[i][1], S, K, D))
                fps = sum(1 for i in pass_idx if not gate(pairs[i][1], S, K, D))
                rows.append((S, K, D, caught, fps))
                print(f"  {S:>3} {K:>2} {D:>2} | {caught:>8} "
                      f"{caught/len(off_idx)*100:>6.0f}% {fps:>9} {fps/len(pass_idx)*100:>6.1f}%")

    if args.dump:
        S, K, D = 4, 1, 2
        print(f"\n样例（S>={S} K>={K} D>={D}）：")
        n = 0
        for u, c, v in pairs:
            if gate(c, S, K, D):
                continue
            if v == "pass" and n < args.dump:
                sc, ns, nd, hits = score(c)
                print(f"  [误伤] {u} score={sc} strong={ns} 强词={list(hits)[:4]} | {c[:70]}")
                n += 1
        n = 0
        for u, c, v in pairs:
            if gate(c, S, K, D) and v == "off" and n < args.dump:
                sc, ns, nd, hits = score(c)
                print(f"  [漏拦] {u} score={sc} strong={ns} 强词={list(hits)[:4]} | {c[:70]}")
                n += 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
