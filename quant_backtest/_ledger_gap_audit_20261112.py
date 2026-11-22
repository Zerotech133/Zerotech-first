# -*- coding: utf-8 -*-
"""账本口径体检：dt（结构日）与 day（首次扫出日）间隔对次日收益的影响。

背景：601238.SH 20261027 的三买，dt=20260202（结构日），结构中枢 7.72/7.70，
而选择日收盘 4.88 —— 价格已比买点低 37%。该"三买"在展示日早已失效。
本脚本按 gap 分桶统计次日收益，判断 day 归位是否让昨日黄花进入账本。
"""
import json
import os
import sys
from collections import defaultdict

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding="utf-8")

SIG = os.path.join(HERE, "data", "sig_events",
                   "sig_events_market_v3_20251111_20261111.json")
ASH = os.path.join(HERE, "data", "ashare")


def main():
    j = json.load(open(SIG, encoding="utf-8"))
    ev = [e for e in j["events"] if e.get("type") == "3买" and e.get("score")]
    cal = pd.read_parquet(os.path.join(ASH, "000001_SZ.parquet"),
                          columns=["trade_date"])["trade_date"].astype(str).tolist()
    nxt = {cal[i]: cal[i + 1] for i in range(len(cal) - 1)}
    px = {}
    for s in {e["stock"] for e in ev}:
        fp = os.path.join(ASH, s.replace(".", "_") + ".parquet")
        if os.path.exists(fp):
            b = pd.read_parquet(fp, columns=["trade_date", "open", "close"])
            b["trade_date"] = b["trade_date"].astype(str)
            px[s] = dict(zip(b["trade_date"], zip(b["open"].astype(float),
                                                  b["close"].astype(float))))
    buckets = defaultdict(list)
    for e in ev:
        d2 = nxt.get(str(e["day"]))
        if not d2:
            continue
        oc = (px.get(e["stock"]) or {}).get(d2)
        if not oc or not oc[0]:
            continue
        r = (oc[1] / oc[0] - 1) * 100
        g = (pd.Timestamp(str(e["day"])) - pd.Timestamp(str(e["dt"]))).days
        k = ("≤7天" if g <= 7 else "8-14天" if g <= 14 else "15-34天" if g <= 34
             else "35-104天" if g <= 104 else ">104天")
        buckets[k].append(r)
    order = ["≤7天", "8-14天", "15-34天", "35-104天", ">104天"]
    print("三买 %d 条，按 dt→day 间隔分桶，次日开盘买→收盘：" % len(ev))
    print("%-10s %6s %9s %9s %8s" % ("间隔桶", "笔数", "均值%", "胜率%", "中位%"))
    allr = []
    for k in order:
        v = buckets.get(k) or []
        if not v:
            continue
        allr += v
        win = 100 * sum(1 for x in v if x > 0) / len(v)
        print("%-10s %6d %9.3f %9.1f %8.3f" % (
            k, len(v), sum(v) / len(v), win, sorted(v)[len(v) // 2]))
    if allr:
        win = 100 * sum(1 for x in allr if x > 0) / len(allr)
        print("%-10s %6d %9.3f %9.1f %8.3f" % (
            "全样本", len(allr), sum(allr) / len(allr), win,
            sorted(allr)[len(allr) // 2]))
    # 极端案例：gap>104 天里价格已远低于结构日的比例
    far = 0
    tot = 0
    for e in ev:
        g = (pd.Timestamp(str(e["day"])) - pd.Timestamp(str(e["dt"]))).days
        if g <= 104:
            continue
        oc = (px.get(e["stock"]) or {}).get(str(e["day"]))
        if not oc or not e.get("price"):
            continue
        tot += 1
        if oc[1] / e["price"] - 1 < -0.10:
            far += 1
    print("\ngap>104天样本中，选择日收盘低于结构日买点 10%% 以上的：%d/%d = %.1f%%"
          % (far, tot, 100 * far / tot if tot else 0))


if __name__ == "__main__":
    main()
