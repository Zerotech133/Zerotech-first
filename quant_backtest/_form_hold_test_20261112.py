# -*- coding: utf-8 -*-
"""形态分桶 × 多日持有：确认「贴沿最差 / 破位最好」是真信号还是次日噪声。

次日单日口径下（_form_leave_test_20261112.py）：
  上破沿 473 笔 -0.135% t=-0.88 | 箱内 365 笔 -0.279% t=-2.32 | 下破位 324 笔 +0.242% t=+2.42
  上破沿内贴沿(0~3%) 123 笔 -0.565% t=-2.94
单日噪声大，本脚本按 1/3/5/10 日持有重算，看方向是否稳定。
口径：T+1 开盘买 → T+1+N 收盘卖，零成本。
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
HOLDS = (1, 3, 5, 10)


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
    idx = {d: i for i, d in enumerate(cal)}
    bars, px = {}, {}
    for s in {e["stock"] for e in ev}:
        fp = os.path.join(ASH, s.replace(".", "_") + ".parquet")
        if os.path.exists(fp):
            bars[s] = LF.bars_of(fp)
            b = pd.read_parquet(fp, columns=["trade_date", "open", "close"])
            b["trade_date"] = b["trade_date"].astype(str)
            px[s] = dict(zip(b["trade_date"], zip(b["open"].astype(float),
                                                  b["close"].astype(float))))
    rows = []
    for e in ev:
        i0 = idx.get(str(e["day"]))
        if i0 is None or i0 + 1 >= len(cal):
            continue
        d2 = cal[i0 + 1]
        oc = (px.get(e["stock"]) or {}).get(d2)
        if not oc or not oc[0]:
            continue
        fm = LF.form_of(bars.get(e["stock"]) or [], e["day"], e.get("price"),
                        e.get("zg"), e.get("zd"), e.get("dt"))
        if not fm.get("ok"):
            continue
        rets = {}
        for h in HOLDS:
            j2 = min(i0 + 1 + h, len(cal) - 1)
            c = (px.get(e["stock"]) or {}).get(cal[j2])
            if c and c[0]:
                rets[h] = (c[1] / oc[0] - 1) * 100
        rows.append({"leave": fm["leave"], "pos": fm.get("pos"), "rets": rets})
    print("样本 %d 条（三买，有次日开盘价）\n" % len(rows))

    def show(title, sel):
        sub = [r for r in rows if sel(r)]
        if len(sub) < 20:
            print("%-22s 笔数不足 %d" % (title, len(sub)))
            return
        out = "%-22s %5d 笔" % (title, len(sub))
        for h in HOLDS:
            v = [r["rets"][h] for r in sub if h in r["rets"]]
            if len(v) >= 20:
                out += "  %dd:%+.2f%%(t%+.1f)" % (h, sum(v) / len(v), tstat(v))
        print(out)

    print("【按当日形态】")
    show("上破沿(离开段)", lambda r: r["leave"] == "up")
    show("箱内震荡", lambda r: r["leave"] == "in")
    show("下破位", lambda r: r["leave"] == "down")
    print("\n【上破沿内按贴沿程度】")
    show("贴上沿 pos≤1%", lambda r: r["leave"] == "up" and r["pos"] is not None and r["pos"] <= 1)
    show("1~3%", lambda r: r["leave"] == "up" and r["pos"] is not None and 1 < r["pos"] <= 3)
    show("3~8%", lambda r: r["leave"] == "up" and r["pos"] is not None and 3 < r["pos"] <= 8)
    show(">8%", lambda r: r["leave"] == "up" and r["pos"] is not None and r["pos"] > 8)
    print("\n【全样本】")
    show("全部三买", lambda r: True)


if __name__ == "__main__":
    main()
