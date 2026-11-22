# -*- coding: utf-8 -*-
"""验证 market_scan 真的带形态出信号：直接跑 scan_stock，与账本读到的值对比。

只抽少数票（不跑全市场），确认「扫描路径 = 落盘值」这件事，而不是相信补算脚本。
"""
import json
import os

import market_scan as MS

SIG = "data/sig_events/sig_events_market_v3_20251111_20261111.json"
j = json.load(open(SIG, encoding="utf-8"))
ev3 = [e for e in j["events"] if e["type"] == "3买"]

# 抽 6 只票（覆盖不同月份），整只票全窗扫描，便于逐条比对
pick = [ev3[i] for i in (0, 200, 400, 600, 800, 1100)]
codes = sorted({e["stock"] for e in pick})
print("抽检", codes)

import pandas as pd

cal = pd.read_parquet(os.path.join(MS.DATA, "000001_SZ.parquet"),
                      columns=["trade_date"])["trade_date"].astype(str).tolist()
d0, d1 = "20251111", "20261111"
prior = [d for d in cal if d < d0]
init_day = prior[-1]
win = [d for d in cal if d0 <= d <= d1]

bad = 0
n = 0
for code in codes:
    got = MS.scan_stock((code, d0, d1, init_day, win))
    got3 = {str(e["day"]): e for e in got if e["type"] == "3买"}
    ref3 = {str(e["day"]): e for e in ev3 if e["stock"] == code}
    for day, r in ref3.items():
        n += 1
        g = got3.get(day)
        if g is None:
            print("  %s %s 扫描未产出（fresh 判定不同？）" % (code, day))
            bad += 1
            continue
        if "form" not in g:
            print("  %s %s 扫描结果缺 form 字段" % (code, day))
            bad += 1
            continue
        d1_ = {k: v for k, v in g["form"].items()}
        d2_ = {k: v for k, v in r["form"].items()}
        if d1_ != d2_:
            diff = {k: (d1_.get(k), d2_.get(k)) for k in set(d1_) | set(d2_)
                    if d1_.get(k) != d2_.get(k)}
            print("  %s %s 形态不一致 %s" % (code, day, diff))
            bad += 1
        elif g["chart"] != r["chart"]:
            print("  %s %s 图数据不一致" % (code, day))
            bad += 1

print("\n抽检 %d 条，不一致 %d 条" % (n, bad))
