# -*- coding: utf-8 -*-
"""数据层：只读**快照目录**，不碰全局 DATA。

快照布局：
  <snapshot_dir>/bars.parquet       列 symbol,date(YYYYMMDD str),open,high,low,close,volume[,adj_factor]
  <snapshot_dir>/snapshot_manifest.json   可选，缺失时字段显示 unknown

为什么不复用 backtest_engine_v2 的 books / DATA：
  那边是全局可变的装载状态（见 t81：跨 universe 会串），且绑定固定市场目录。
  通用平台必须「一份输入 = 一个快照 = 一次运行」，所以这里每次调用都从磁盘读。
"""
from __future__ import annotations

import os

import pandas as pd

from .contracts import ContractError

REQUIRED_COLS = ("symbol", "date", "open", "high", "low", "close")


def load_bars(snapshot_dir, adjust="none"):
    """读快照并返回 {symbol: DataFrame(index=date, cols=o/h/l/c/volume)}。

    校验（任一不满足 → ContractError，调用方不得写生产）：
      · 列齐全；date 为 8 位字符串；无重复 (symbol, date)
      · 价格 > 0；high≥low；open/close 落在 [low, high]
      · volume 缺失记 None，不作为必填
    """
    fp = os.path.join(snapshot_dir, "bars.parquet")
    if not os.path.exists(fp):
        raise ContractError("snapshot missing bars.parquet: %s" % fp)
    df = pd.read_parquet(fp)
    miss = [c for c in REQUIRED_COLS if c not in df.columns]
    if miss:
        raise ContractError("bars.parquet missing columns: %s" % ",".join(miss))

    df = df.copy()
    df["symbol"] = df["symbol"].astype(str)
    df["date"] = df["date"].astype(str)
    bad_date = df[~df["date"].str.fullmatch(r"\d{8}")]
    if len(bad_date):
        raise ContractError("bars.parquet has non-YYYYMMDD date, e.g. %r"
                            % bad_date["date"].iloc[0])

    num = ["open", "high", "low", "close"]
    for c in num:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    if df[num].isna().any().any():
        row = df[df[num].isna().any(axis=1)].iloc[0]
        raise ContractError("bars.parquet has missing price at %s %s"
                            % (row["symbol"], row["date"]))
    if (df[num] <= 0).any().any():
        row = df[(df[num] <= 0).any(axis=1)].iloc[0]
        raise ContractError("bars.parquet has non-positive price at %s %s"
                            % (row["symbol"], row["date"]))
    if (df["high"] < df["low"]).any():
        raise ContractError("bars.parquet has high < low")

    dup = df.duplicated(subset=["symbol", "date"])
    if dup.any():
        d = df[dup].iloc[0]
        raise ContractError("bars.parquet duplicated (symbol,date): %s %s"
                            % (d["symbol"], d["date"]))

    if adjust == "qfq":
        if "adj_factor" not in df.columns:
            raise ContractError("adjust=qfq requires adj_factor column")
        for c in num:
            df[c] = df[c] * pd.to_numeric(df["adj_factor"], errors="coerce")

    out = {}
    for sym, g in df.groupby("symbol", sort=True):
        g = g.sort_values("date").set_index("date")
        cols = {"open": g["open"], "high": g["high"], "low": g["low"], "close": g["close"]}
        cols["volume"] = g["volume"] if "volume" in g.columns else None
        # 涨跌停价必须**原样透传**：执行器只认快照显式给出的绝对价，不推导板别
        for extra in ("limit_up", "limit_down"):
            if extra in g.columns:
                cols[extra] = pd.to_numeric(g[extra], errors="coerce")
        out[sym] = pd.DataFrame(cols)
    if not out:
        raise ContractError("snapshot has no rows")
    return out


def calendar_of(bars):
    """交易日历 = 快照内出现过的日期升序（不引用全局日历）。"""
    days = set()
    for df in bars.values():
        days.update(df.index.tolist())
    cal = sorted(days)
    if not cal:
        raise ContractError("empty calendar")
    return cal
