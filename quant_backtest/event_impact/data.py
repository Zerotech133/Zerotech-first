# -*- coding: utf-8 -*-
"""快照读取：只吃调用方给的目录（不动仓内真实价格目录）。"""
from __future__ import annotations

import hashlib
import json
import os

import pandas as pd

from .contracts import UNKNOWN


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_snapshot(snapshot_dir):
    """返回 dict：bars{symbol: {date: close}} / calendar[sorted] / meta。

    数据契约：`bars.parquet` 必有 `symbol,date,close`（close 为 NaN 视作缺失）。
    """
    if not os.path.isdir(snapshot_dir):
        raise FileNotFoundError("snapshot_dir not found: %r" % snapshot_dir)
    fp = os.path.join(snapshot_dir, "bars.parquet")
    if not os.path.exists(fp):
        raise FileNotFoundError("bars.parquet not found in %r" % snapshot_dir)

    df = pd.read_parquet(fp, columns=["symbol", "date", "close"])
    df = df.dropna(subset=["close"])
    df["date"] = df["date"].astype(str)
    bars = {}
    for sym, g in df.groupby("symbol"):
        bars[str(sym)] = {str(d): float(c) for d, c in zip(g["date"], g["close"])}
    calendar = sorted({d for m in bars.values() for d in m})

    man = {}
    mfp = os.path.join(snapshot_dir, "snapshot_manifest.json")
    if os.path.exists(mfp):
        try:
            man = json.load(open(mfp, encoding="utf-8"))
        except Exception:
            man = {}
    meta = {
        "path": os.path.abspath(snapshot_dir),
        "sha256": man.get("sha256") or sha256_file(fp),
        "source": "manifest" if man.get("sha256") else "computed",
        "bar_count": man.get("bar_count", len(df)),
        "snapshot_id": man.get("snapshot_id", UNKNOWN),
        "symbols": sorted(bars),
        "n_symbols": len(bars),
        "n_sessions": len(calendar),
    }
    return {"bars": bars, "calendar": calendar, "meta": meta}


def snapshot_calendar(snapshot_dir):
    """冻结快照日历（升序 'YYYYMMDD' 列表）。

    2026-12-13 t93（关羽 t94）：桥要 signal_date 推导用的日历，由本 loader 提供，
    避免「桥与数据层各自解析同一份快照」导致口径分裂。
    """
    return load_snapshot(snapshot_dir)["calendar"]
