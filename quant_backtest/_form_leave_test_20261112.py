# -*- coding: utf-8 -*-
"""形态分桶检验：展示日（day）的日线结构状态，能否预测次日收益。

动机：账本里 523 条"三买"，按 day 当日自算结构分三类：
  up   = 中枢之后向上离开   in = 仍在中枢内震荡   down = 已向下破位
若 up 组显著优于 in/down，说明「形态是否还成立」本身是有效过滤条件——
这正是老田说的"缠论讲的是形态，不是因子"的可检验版本。
"""
import json
import os
import sys

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8")
import ledger_form as LF  # noqa: E402

SIG = os.path.join(HERE, "data", "sig_events",
                   "sig_events_market_v3_20251111_20261111.json")
ASH = os.path.join(HERE, "data", "ashare")


def tstat(v):
    n = len(v)
    if n < 3:
        return 0.0
    m = sum(v) / n
    var = sum((x - m) ** 2 for x in v) / (n - 1)
    return m / (var / n) ** 0.5 if var > 0 else 0.0


def main():
    j = json.load(open(SIG, encoding="utf-8"))
    ev = [e for e in j["events"] if e.get("type") == "3买" and e.get("score")]
    cal = pd.read_parquet(os.path.join(ASH, "000001_SZ.parquet"),
                          columns=["trade_date"])["trade_date"].astype(str).tolist()
    nxt = {cal[i]: cal[i + 1] for i in range(len(cal) - 1)}
    bars, px = {}, {}
    for s in {e["stock"] for e in ev}:
        fp = os.path.join(ASH, s.replace(".", "_") + ".parquet")
        if os.path.exists(fp):
            bars[s] = LF.bars_of(fp)
            b = pd.read_parquet(fp, columns=["trade_date", "open", "close"])
            b["trade_date"] = b["trade_date"].astype(str)
            px[s] = dict(zip(b["trade_date"], zip(b["open"].astype(float),
                                                  b["close"].astype(float))))
    buckets = {}
    skipped = 0
    for e in ev:
        d2 = nxt.get(str(e["day"]))
        oc = (px.get(e["stock"]) or {}).get(d2) if d2 else None
        if not oc or not oc[0]:
            skipped += 1
            continue
        fm = LF.form_of(bars.get(e["stock"]) or [], e["day"], e.get("price"),
                        e.get("zg"), e.get("zd"), e.get("dt"))
        key = fm.get("leave") if fm.get("ok") else "noform"
        r = (oc[1] / oc[0] - 1) * 100
        buckets.setdefault(key, []).append(r)
    print("三买 %d 条（跳过无次日数据 %d）" % (len(ev), skipped))
    print("%-8s %6s %9s %9s %8s %7s" % ("当日形态", "笔数", "均值%", "中位%", "胜率%", "t"))
    for k in ("up", "in", "down", "noform"):
        v = buckets.get(k) or []
        if not v:
            continue
        win = 100 * sum(1 for x in v if x > 0) / len(v)
        print("%-8s %6d %9.3f %9.3f %8.1f %7.2f" % (
            {"up": "向上离开", "in": "箱内震荡", "down": "向下破位",
             "noform": "无结构"}[k], len(v), sum(v) / len(v),
            sorted(v)[len(v) // 2], win, tstat(v)))
    # 交叉：向上离开 × 贴沿(pos<=3)
    print("\n向上离开组内再按位置分层：")
    sub = {}
    for e in ev:
        d2 = nxt.get(str(e["day"]))
        oc = (px.get(e["stock"]) or {}).get(d2) if d2 else None
        if not oc or not oc[0]:
            continue
        fm = LF.form_of(bars.get(e["stock"]) or [], e["day"], e.get("price"),
                        e.get("zg"), e.get("zd"), e.get("dt"))
        if not fm.get("ok") or fm.get("leave") != "up" or fm.get("pos") is None:
            continue
        p = fm["pos"]
        k = "pos≤0" if p <= 0 else "0~3" if p <= 3 else "3~8" if p <= 8 else ">8"
        sub.setdefault(k, []).append((oc[1] / oc[0] - 1) * 100)
    for k in ("pos≤0", "0~3", "3~8", ">8"):
        v = sub.get(k) or []
        if v:
            print("  %-6s %4d 笔  均值%8.3f  中位%8.3f  t=%5.2f" % (
                k, len(v), sum(v) / len(v), sorted(v)[len(v) // 2], tstat(v)))


if __name__ == "__main__":
    main()
