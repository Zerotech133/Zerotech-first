# -*- coding: utf-8 -*-
"""2026-11-16 盘后数据体检：七类覆盖 + 两融口径（复用 _gen_daily_h5 的 scan_datasets/margin_status）。"""
import os, sys, json, datetime
import pandas as pd

HERE = r"C:/项目/zerobound-kg/factor_proto"
sys.path.insert(0, HERE)
from _gen_daily_h5 import scan_datasets, margin_status, DATA  # noqa

TODAY = "20261116"
PREV = "20261113"  # 上一交易日

sb = pd.read_parquet(os.path.join(DATA, "stock_basic_full.parquet"))
stocks = set(sb["ts_code"].astype(str))

out = {}
# 1) 七类覆盖：分别看今日(11-16)与上一交易日(11-13)
for tag, asof in (("today_%s" % TODAY, TODAY), ("prev_%s" % PREV, PREV)):
    rows = scan_datasets(asof, stocks)
    out[tag] = [
        {"id": r["id"], "name": r["name"], "n": r["n"], "median": r["prev_median"],
         "pct": (round(100.0 * r["n"] / r["prev_median"]) if r["prev_median"] else None),
         "ok": r["ok"], "by_ex": r["by_ex"], "reason": r["reason"]}
        for r in rows
    ]

# 2) 两融专项：文件落盘时间 + 最新数据日
p = os.path.join(DATA, "margin_detail_delta.parquet")
mt = datetime.datetime.fromtimestamp(os.path.getmtime(p))
df = pd.read_parquet(p, columns=["ts_code", "trade_date"])
df = df[df["ts_code"].isin(stocks)].copy()
df["_d"] = df["trade_date"].astype(str).str[:8]
days = sorted(df["_d"].unique())[-8:]
recent = []
for d in days:
    sub = df[df["_d"] == d]
    vc = sub["ts_code"].str[-2:].value_counts()
    recent.append({"date": d, "n": int(len(sub)),
                   "SH": int(vc.get("SH", 0)), "SZ": int(vc.get("SZ", 0)), "BJ": int(vc.get("BJ", 0))})
out["margin_file"] = {
    "mtime": mt.strftime("%Y-%m-%d %H:%M:%S"),
    "before_0900_today": mt.strftime("%Y%m%d%H%M") <= TODAY + "0900",
    "recent": recent,
}

# 3) report 数据包
rp = sorted(f for f in os.listdir(DATA) if f.startswith("report_") and f.endswith(".json"))
out["report_packs"] = rp[-3:]

print(json.dumps(out, ensure_ascii=False, indent=1))
