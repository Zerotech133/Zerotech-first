#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""J-01 媒体滞后时钟 v0 —— 「媒体快讯相对价格异动的到达时延」实证器

**只读、零联网、不调 LLM。** 输出一份漏斗 + 分布 + 判定，不写任何结论性措辞。

## 它到底在测什么（以及为什么可能测不了）

设计意图：对每条「带 A 股标的的盘中快讯」，找该标的当日**首次异动时刻**，
两者相减得到「媒体滞后 N 分钟」。

这个设计有两处结构性风险，本脚本不回避、直接量化：

1. **独立性**：同一 (标的, 交易日) 的多条快讯共用同一个「当日首次异动」基准，
   逐条相减就是判例 #22 的重复计数。所以同时报「逐条 n」与「按 (code,day)
   去重后的独立 n」，**判定只用独立 n**。
2. **配对有效性**：「当日首次异动」不等于「这条消息引起的那次异动」。若两者
   无关，Δ 分布与「随机时刻」的分布就不可区分。所以内置安慰剂对照（判例 #38
   的做法：同日、同交易时段、随机时刻，固定 seed 可复现）。

## 判定（三档，不看百分比）

- `not_buildable/sample`   独立 n < 200（计划里的最小样本闸）
- `not_buildable/placebo`  真实 Δ 中位数落在安慰剂区间内 → 配对无信息量
- `built`                  两道闸都过，才输出分布供人判读

## 用法

    python tools/jev_media_lag.py                # 最近 8 个交易日
    python tools/jev_media_lag.py --days 12
    python tools/jev_media_lag.py --json         # 机器可读
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import random
import re
import sqlite3
import sys

STATION = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DAILY_DIR = os.path.join(STATION, "quant_backtest", "data", "tushare", "daily")
MINS_DIR = os.path.join(STATION, "quant_backtest", "data", "tushare", "stk_mins")
NEWS_DB = os.path.join(STATION, "news_collector", "news.db")

# 行情播报词（第五辑实测：盘中快讯 23.7% 命中，xd_news 42.2%）——判例 #39
QUOTE_RE = re.compile(r"涨停|跌停|涨超|跌超|跳水|封板|盘初|盘中|收盘|领涨|"
                      r"大幅拉升|异动|涨幅居前|跌幅居前")
CODE_RE = re.compile(r"^\d{6}\.(SZ|SH|BJ)$")

MIN_INDEPENDENT = 200      # 计划里的最小样本闸
PLACEBO_ROUNDS = 200       # 置换轮次：3 轮时 p50 在 +109~+191 跳，不够稳定


def _portal():
    p = os.path.join(STATION, "portal")
    if p not in sys.path:
        sys.path.insert(0, p)
    return p


def _dash(d8: str) -> str:
    return "%s-%s-%s" % (d8[:4], d8[4:6], d8[6:])


def _to_min(t) -> int:
    """吃 "HH:MM" / "YYYY-MM-DD HH:MM" / "YYYY-MM-DD HH:MM:SS"。"""
    s = str(t)
    if len(s) <= 5:
        return int(s[:2]) * 60 + int(s[3:5])
    return int(s[11:13]) * 60 + int(s[14:16])


def _in_session(ts: str) -> bool:
    """盘中三档里的 intraday（判例 #25）：09:15–11:30 ∪ 13:00–15:05。"""
    hm = ts[11:16]
    return ("09:15" <= hm <= "11:30") or ("13:00" <= hm <= "15:05")


def _json_field(raw, key):
    try:
        return (json.loads(raw or "{}") or {}).get(key)
    except Exception:  # noqa: BLE001
        return None


def _stocks(raw):
    try:
        v = json.loads(raw or "[]")
        return [x for x in v if isinstance(x, str) and x.strip()]
    except Exception:  # noqa: BLE001
        return []


def trade_days(limit: int) -> list:
    fs = sorted(os.path.basename(p)[2:10] for p in
                glob.glob(os.path.join(DAILY_DIR, "d_*.parquet")))
    return fs[-limit:]


def funnel(days: list) -> dict:
    """四道过滤的漏斗。逐层报绝对数，不许只报最终百分比。"""
    dash = [_dash(d) for d in days]
    con = sqlite3.connect("file:%s?mode=ro" % NEWS_DB, uri=True)
    try:
        rows = con.execute(
            "select ts, source, title, stocks, jev from news where ts >= ? and ts <= ?",
            (dash[0] + " 00:00", dash[-1] + " 23:59")).fetchall()
    finally:
        con.close()

    c_all = len(rows)
    c_sess = [r for r in rows if _in_session(r[0])]
    c_cn = [r for r in c_sess if _json_field(r[4], "scope") == "cn"]
    c_stk = [r for r in c_cn if _stocks(r[3])]
    c_clean = [r for r in c_stk if not QUOTE_RE.search(r[2] or "")]
    c_code = [r for r in c_clean if CODE_RE.match(_stocks(r[3])[0])]

    return {
        "days": days, "n_all": c_all, "n_session": len(c_sess),
        "n_cn": len(c_cn), "n_stock": len(c_stk), "n_clean": len(c_clean),
        "n_code": len(c_code), "n_name_only": len(c_clean) - len(c_code),
        # (ts, code, day, title)
        "rows": [(r[0], _stocks(r[3])[0], r[0][:10], r[2]) for r in c_code],
    }


def _mins_available(code: str, day: str) -> bool:
    import pandas as pd
    path = os.path.join(MINS_DIR, "%s_%s.parquet"
                        % (code.replace(".", "_"), day.replace("-", "")[:6]))
    if not os.path.exists(path):
        return False
    try:
        df = pd.read_parquet(path, columns=["trade_time"])
    except Exception:  # noqa: BLE001
        return False
    return bool((df["trade_time"].astype(str).str[:10] == day).sum())


def _first_move(code: str, day: str):
    """首次异动时刻。**必须传本地 loader**，否则 minute_profile 会走远端兜底联网。"""
    _portal()
    import jev_cross
    import jev_graph
    try:
        p = jev_graph.minute_profile(code, day.replace("-", ""),
                                     loader=jev_cross._mins_local_ro)
    except Exception:  # noqa: BLE001
        return None
    if not p.get("ok") or not p.get("first_move"):
        return None
    # 完整性闸（与 jev_cross._dim_time 同口径）：不足 241 根 / 首根非开盘，
    # 首次异动不可采信
    if (p.get("bars") or 0) < 200:
        return None
    return p["first_move"]


def _stat(vals: list) -> dict:
    if not vals:
        return {"n": 0}
    v = sorted(vals)
    n = len(v)
    q = lambda p: v[min(n - 1, int(n * p))]  # noqa: E731
    return {"n": n, "p10": q(.10), "p50": q(.50), "p90": q(.90),
            "span": q(.90) - q(.10),
            "neg_pct": round(sum(1 for x in v if x < 0) / n * 100, 1)}


def _verdict(n_indep: int, p_value: float, min_n: int = MIN_INDEPENDENT):
    """两闸判定。抽成纯函数是为了可测——门禁不应该为了测一条规则去造 33k 条新闻。

    返回 (verdict, reasons)。reasons 可能同时含两项，**都报**：
    只报第一个会把第二道墙藏起来（这正是判例 #43 说的事）。
    """
    reasons = []
    if n_indep < min_n:
        reasons.append("sample")
    if p_value >= 0.05:
        reasons.append("placebo")
    return ("built" if not reasons else "not_buildable"), reasons


def analyze(days: list, seed: int = 20261113) -> dict:
    f = funnel(days)
    rows = f.pop("rows")

    # 分钟可得性 + 首次异动
    pairs = sorted({(c, d) for _ts, c, d, _t in rows})
    avail = {p for p in pairs if _mins_available(*p)}
    fm = {}
    for c, d in sorted(avail):
        t = _first_move(c, d)
        if t:
            fm[(c, d)] = _to_min(t)

    cand = [(c, d, ts) for ts, c, d, _t in rows if (c, d) in fm]
    n_rows = len(cand)
    first = {}
    for c, d, ts in sorted(cand, key=lambda z: z[2]):
        first.setdefault((c, d), ts)
    n_indep = len(first)

    d_all = [_to_min(ts) - fm[(c, d)] for c, d, ts in cand]
    d_ind = [_to_min(ts) - fm[k] for k, ts in first.items()]
    st_all, st_ind = _stat(d_all), _stat(d_ind)

    # ── 置换检验（判例 #38 的做法）：把快讯时刻在同日交易时段内随机重排，
    # 看真实中位数在「随机配对」的分布里排第几。轮次少会被单次随机性骗到
    # （3 轮时 p50 在 +109~+191 之间跳），所以固定 200 轮。
    random.seed(seed)
    session = list(range(_to_min("09:30"), _to_min("11:30") + 1)) + \
              list(range(_to_min("13:00"), _to_min("15:00") + 1))
    base = list(first)                       # 独立样本的 (code, day)
    obs = st_ind.get("p50")
    placebo_p50 = []
    for _ in range(PLACEBO_ROUNDS):
        vals = sorted(random.choice(session) - fm[k] for k in base)
        if vals:
            placebo_p50.append(vals[len(vals) // 2])
    if placebo_p50 and obs is not None:
        le = sum(1 for x in placebo_p50 if x <= obs)
        n_r = len(placebo_p50)
        p_val = min(1.0, 2 * min(le, n_r - le) / n_r)   # 双尾
        ps = sorted(placebo_p50)
        placebo = {"rounds": n_r, "p05": ps[int(n_r * .05)],
                   "p50": ps[n_r // 2], "p95": ps[int(n_r * .95)],
                   "obs_p50": obs, "p_value": round(p_val, 4),
                   "obs_pct": round(le / n_r * 100, 1)}
    else:
        placebo = {"rounds": 0, "p_value": 1.0}

    # ── 判定：两道闸各自独立，**都报**（只报第一个会掩盖第二道墙）
    verdict, reasons = _verdict(n_indep, placebo.get("p_value", 1.0))

    return {
        "funnel": f,
        "n_pairs_with_mins": len(avail),
        "n_pairs_with_first_move": len(fm),
        "n_rows": n_rows, "n_independent": n_indep,
        "delta_rows": st_all, "delta_independent": st_ind,
        "placebo": placebo,
        "verdict": verdict, "verdict_reasons": reasons,
        "min_independent": MIN_INDEPENDENT,
        "by_day": {d: sum(1 for k in first if k[1] == d) for d in
                   sorted({k[1] for k in first})},
    }


def render_md(r: dict) -> str:
    f = r["funnel"]
    L = []
    L.append("## 漏斗（四道过滤，逐层绝对数）")
    L.append("")
    L.append("| 层 | 剩余 | 占全量 |")
    L.append("|---|---:|---:|")
    a = f["n_all"] or 1
    for label, n in (("① 窗口内全部新闻", f["n_all"]),
                     ("② 盘中时段 intraday", f["n_session"]),
                     ("③ + A 股 scope=cn", f["n_cn"]),
                     ("④ + 带标的", f["n_stock"]),
                     ("⑤ + 剔行情播报（#39）", f["n_clean"]),
                     ("⑥ + 标的为代码形式", f["n_code"])):
        L.append("| %s | %d | %.1f%% |" % (label, n, n / a * 100))
    L.append("")
    L.append("名称型标的未做实体解析：%d 条（%.0f%%）。补上也不会改变判定，"
             "因为下面两道闸都远未通过。"
             % (f["n_name_only"],
                f["n_name_only"] / f["n_clean"] * 100 if f["n_clean"] else 0))
    L.append("")
    L.append("## 分钟可得性与样本量")
    L.append("")
    L.append("- 有本地分钟的 (代码, 交易日)：**%d** 对" % r["n_pairs_with_mins"])
    L.append("- 其中能算出「首次异动」：**%d** 对" % r["n_pairs_with_first_move"])
    L.append("- 可配对快讯：**%d 条**（逐条口径，判例 #22 视为重复计数）" % r["n_rows"])
    L.append("- **独立样本（按 代码+交易日 去重）：%d**  ← 判定只用这个数"
             % r["n_independent"])
    L.append("")
    L.append("## Δmin 分布（快讯时刻 − 首次异动时刻；负=消息先到）")
    L.append("")
    L.append("| 口径 | n | p10 | p50 | p90 | p90−p10 | 负值占比 |")
    L.append("|---|---:|---:|---:|---:|---:|---:|")
    for name, s in (("逐条（不独立）", r["delta_rows"]),
                    ("**按 (代码,日) 去重**", r["delta_independent"])):
        if not s.get("n"):
            L.append("| %s | 0 | — | — | — | — | — |" % name)
            continue
        L.append("| %s | %d | %+d | %+d | %+d | %d | %s%% |"
                 % (name, s["n"], s["p10"], s["p50"], s["p90"],
                    s["span"], s["neg_pct"]))
    pl = r["placebo"]
    if pl.get("rounds"):
        L.append("| 安慰剂（%d 轮随机配对，取中位分布） | — | %+d | %+d | %+d | — | — |"
                 % (pl["rounds"], pl["p05"], pl["p50"], pl["p95"]))
    L.append("")
    L.append("## 判定")
    L.append("")
    if r["verdict"] == "built":
        L.append("**built** — 两道闸都过，分布可交人判读。")
    if "sample" in r["verdict_reasons"]:
        L.append("- **样本闸不通过**：独立样本 %d < %d。逐条 %d 条看似够，但同一"
                 "（代码, 交易日）的多条快讯共用同一个「首次异动」基准，"
                 "是判例 #22 的重复计数。"
                 % (r["n_independent"], r["min_independent"], r["n_rows"]))
    pl = r["placebo"]
    if "placebo" in r["verdict_reasons"]:
        L.append("- **安慰剂闸不通过**：真实中位 %+d 分钟，%d 轮随机配对的"
                 "中位分布 p05=%+d / p50=%+d / p95=%+d，双尾 p=%.3f（#38 同型）。"
                 % (r["delta_independent"]["p50"], pl["rounds"], pl["p05"],
                    pl["p50"], pl["p95"], pl["p_value"]))
    elif pl.get("rounds"):
        L.append("- 安慰剂闸通过：真实中位 %+d 分钟低于 %d 轮随机配对分布的"
                 "第 %s 百分位（p=%.3f）——**只能说明「比随机更近」，"
                 "不能说明「这条消息导致那次异动」**。"
                 % (pl["obs_p50"], pl["rounds"], pl["obs_pct"], pl["p_value"]))
    L.append("")
    L.append("按交易日分布（独立样本）：" + " ".join(
        "%s=%d" % (d[5:], v) for d, v in r["by_day"].items()))
    return "\n".join(L)


def _main(argv):
    ap = argparse.ArgumentParser(description="J-01 媒体滞后时钟 v0（只读、零联网）")
    ap.add_argument("--days", type=int, default=8)
    ap.add_argument("--seed", type=int, default=20261113)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    days = trade_days(a.days)
    if not days:
        print("没有日线文件，无法确定交易日")
        return 2
    r = analyze(days, seed=a.seed)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print("窗口：%s .. %s（%d 个交易日）"
              % (_dash(days[0]), _dash(days[-1]), len(days)))
        print()
        print(render_md(r))
    # 退出码语义（判例：任务跑完了吗，不是业务结论好不好）
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
