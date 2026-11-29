# -*- coding: utf-8 -*-
"""陆股通（沪深股通，北向）持股明细：按股票维度的持股序列。

数据源：tushare `hk_hold`（本网关 XT 通道，按 ts_code 查询返回 A 股北向持股）。
原任务 K-STOCK-ANALYSIS-NORTH-20261104 的 P2.9 工作分支/worktree 已清失，
口径按 2026-11-29 live 实测重新认定（读数见 D-20261129-006 交付）：

实测字段（2026-11-29）：code / trade_date / ts_code / name / vol / ratio / exchange
- vol 单位 = **股**（非万手）：茅台 2026-09-30 vol=55,263,682，ratio=4.42，
  55,263,682 / 1.25e9 ≈ 4.4% 自洽 → 按「股」解析；
- ratio = 陆股通持股占该股流通盘（%）；
- 频率口径变化：2024-08-17 前为交易日逐日，2024-09-30 起为**季末点**
  （20240930 … 20260930）；截至 2026-11-29 最新点 = 20260930（非日频！）；
- 覆盖：茅台 20160629 起 2388 点；ST美克(600337.SH) 20160629 起 2388 点
  （最新 28,163 股，占比 0.0%）；平安银行 20161205 起 2256 点。
- 注意：`hk_hold(trade_date=…)` 在近期日期返回的是**南向**（HK 股）序列，
  北向必须按 ts_code（A 股代码）查询，勿混用。

纪律（沿用 extras 约定）：
- 读路径 = analysis.sync 本地缓存（by_code/hk_hold/<code>.parquet），缺失返回 None，不阻断主流程；
- 网络拉取只走显式 CLI：`python -m analysis.northbound --code 600337.SH --fetch`
  （或 `python -m analysis.sync --codes 600337.SH`，hk_hold 已注册进 CODE_SPECS）。
"""
import argparse
import json
import os
import time

import pandas as pd

from . import config, sync


TABLE = "hk_hold"
SOURCE = "tushare hk_hold（沪深股通持股，按 ts_code 查询）"
_QE = ("0331", "0630", "0930", "1231")


def _ymd(d):
    return str(d).replace("-", "")


def _cache_path(code):
    return os.path.join(sync.BY_CODE, TABLE, code.replace(".", "_") + ".parquet")


def load(code):
    """读本地缓存（升序）；无缓存/空/损坏返回 None。纯本地，不发网络请求。

    防御：同接口按日查询返回的是**南向**（.HK）序列、列名完全相同，
    因此必须按本股 ts_code 过滤，异代码行一律剔除。
    """
    p = _cache_path(code)
    if not os.path.exists(p):
        return None
    try:
        df = pd.read_parquet(p)
    except Exception:
        return None
    if df is None or not len(df):
        return None
    if "trade_date" not in df.columns or "vol" not in df.columns:
        return None  # 字段口径不符（非北向 A 股序列），拒绝使用
    if "ts_code" in df.columns:
        df = df[df["ts_code"].astype(str) == str(code)]
        if not len(df):
            return None
    return df.sort_values("trade_date").reset_index(drop=True)


def fetch_code(code, as_of=None):
    """在线拉全量历史并 upsert 到 sync 缓存。仅显式 CLI 调用。返回 {code, rows, latest_date}。"""
    r = sync._ts_call(TABLE, {"ts_code": code})
    fields = r.get("fields") or []
    items = r.get("items") or []
    df = pd.DataFrame(items, columns=fields) if fields else pd.DataFrame()
    if len(df):
        df["trade_date"] = df["trade_date"].astype(str)
        n = sync._upsert(df, _cache_path(code), ["trade_date", "ts_code"])
    else:
        n = 0
    meta = sync._meta()
    meta.setdefault(TABLE, {})["last_sync"] = time.strftime("%F %T")
    meta[TABLE]["rows"] = int(meta[TABLE].get("rows", 0)) + n
    sync._save_meta(meta)
    latest = str(df["trade_date"].max()) if len(df) else None
    return {"code": code, "rows": int(n), "latest_date": latest}


def _cadence(dates):
    """节奏判定：看最近 6 个观测点——全/多为季末点→quarter，否则按日间隔→daily。"""
    tail = list(dict.fromkeys(dates))[-6:]  # 保持升序
    if not tail:
        return "unknown"
    qe = sum(1 for d in tail if d[4:8] in _QE)
    if qe / len(tail) >= 0.5:
        return "quarter"
    try:
        import datetime as dt
        ds = [dt.date(int(d[:4]), int(d[4:6]), int(d[6:8])) for d in tail]
        gaps = [(b - a).days for a, b in zip(ds, ds[1:])]
        if gaps and sum(1 for g in gaps if g <= 10) / len(gaps) >= 0.5:
            return "daily"
    except Exception:
        pass
    return "irregular"


def build(snap):
    """extras 口径：构建「陆股通持股」展示块。无数据返回 None（不阻断主流程）。

    输入 snap 至少含 {code, as_of}；若 snapshot 已挂 raw["northbound"] 则优先用之。
    """
    code = snap["code"]
    ymd = _ymd(snap.get("as_of") or time.strftime("%Y-%m-%d"))
    df = (snap.get("raw") or {}).get("northbound")
    if df is None or not len(df):
        df = load(code)
    if df is None or not len(df):
        return None

    df = df.copy()
    df["trade_date"] = df["trade_date"].astype(str)
    df = df[df["trade_date"] <= ymd].sort_values("trade_date").reset_index(drop=True)
    if not len(df):
        return None

    last = df.iloc[-1]
    prev = df.iloc[-2] if len(df) >= 2 else None
    vol_gu = float(pd.to_numeric(last.get("vol"), errors="coerce") or 0.0)
    ratio = float(last["ratio"]) if "ratio" in df.columns and pd.notna(last.get("ratio")) else None
    chg = vol_gu - float(pd.to_numeric(prev.get("vol"), errors="coerce") or 0.0) if prev is not None else None

    out = {
        "as_of": str(last["trade_date"]),
        "cadence": _cadence(list(df["trade_date"])),
        "vol_gu": vol_gu,
        "vol_wan_gu": round(vol_gu / 1e4, 2),
        "ratio_of_float_pct": ratio,
        "delta_last_wan_gu": round(chg / 1e4, 2) if chg is not None else None,
        "trend_wan_gu": [{"date": str(r["trade_date"]),
                          "vol_wan_gu": round(float(pd.to_numeric(r.get("vol"), errors="coerce") or 0.0) / 1e4, 2)}
                         for _, r in df.tail(8).iterrows()],
        "coverage": {"first_date": str(df["trade_date"].iloc[0]),
                     "last_date": str(df["trade_date"].iloc[-1]),
                     "points": int(len(df))},
        "source": SOURCE,
    }
    return out


def attach_domain(snap, code=None):
    """snapshot 挂 domains.northbound + raw（缺失不阻断；不进 DOMAINS，不动覆盖率分母）。"""
    code = code or snap["code"]
    ymd = _ymd(snap.get("as_of") or "")
    df = load(code)
    if df is not None:
        df = df.copy()
        df["trade_date"] = df["trade_date"].astype(str)
        df = df[df["trade_date"] <= ymd].sort_values("trade_date")
    snap["raw"]["northbound"] = df
    d = {"as_of": str(df["trade_date"].astype(str).max())[:10] if df is not None and len(df) else None,
         "rows": 0 if df is None else int(len(df)), "source": "hk_hold sync 缓存",
         "status": "ok" if df is not None and len(df) else "missing"}
    if d["rows"] == 0:
        d["missing_reason"] = "陆股通持股未同步（python -m analysis.northbound --code %s --fetch）" % code
    snap["domains"]["northbound"] = d
    return snap


def main():
    ap = argparse.ArgumentParser(description="陆股通（沪深股通）持股明细：拉取 + 读数")
    ap.add_argument("--code", required=True, help="如 600337.SH")
    ap.add_argument("--as-of", default=None, help="as-of 日 YYYY-MM-DD（默认今天）")
    ap.add_argument("--fetch", action="store_true", help="在线拉取并写 sync 缓存（默认只读缓存）")
    a = ap.parse_args()
    if a.fetch:
        print(json.dumps(fetch_code(a.code, a.as_of), ensure_ascii=False), flush=True)
    snap = {"code": a.code, "as_of": a.as_of or time.strftime("%Y-%m-%d")}
    out = build(snap)
    if out is None:
        print(json.dumps({"ok": False, "reason": "无本地缓存数据（先 --fetch）"}, ensure_ascii=False))
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
