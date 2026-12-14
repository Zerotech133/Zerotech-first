# -*- coding: utf-8 -*-
"""快照读取：只吃调用方给的目录（不动仓内真实价格目录）。"""
from __future__ import annotations

import hashlib
import json
import os
import sys

import pandas as pd

from .contracts import ContractError, UNKNOWN

# 2026-12-14 t118（P0-1）：快照身份与通用链（general_bt）同标准 —— **复用**它的清单比对，
# 不在这里自写第二套。general_bt 提供 declared/actual/sha_mismatch 三态与 assert_manifest_consistent。
try:                                                   # 包内相对导入（正常情况）
    from ..general_bt import contracts as _gbc
except Exception:                                      # noqa: BLE001 — 允许直接以 quant_backtest 为根导入
    _sys_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _sys_root not in sys.path:
        sys.path.insert(0, _sys_root)
    from general_bt import contracts as _gbc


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

    # 2026-12-14 t118（P0-1）：用 general_bt 的清单比对，**声明值必须与文件实测值一致**；
    # 不一致（改了 bars 没改 manifest）→ ContractError(snapshot_manifest_sha_mismatch)。
    snap_meta = _gbc.load_manifest(snapshot_dir)
    try:
        _gbc.assert_manifest_consistent(snap_meta)
    except _gbc.ContractError as exc:
        # 消息原样透传（含 snapshot_manifest_sha_mismatch），只统一成事件侧的错误类型，
        # 否则调用方 catch event_impact.ContractError 会漏掉 general_bt 的同名类。
        raise ContractError(str(exc)) from exc
    meta = {
        "path": os.path.abspath(snapshot_dir),
        # sha256 = 实测值（有声明且一致时两者相同）；同时保留 declared/actual 供审计
        "sha256": snap_meta["sha256"],
        "declared_sha256": snap_meta.get("declared_sha256", UNKNOWN),
        "actual_sha256": snap_meta.get("actual_sha256", UNKNOWN),
        "sha_mismatch": snap_meta.get("sha_mismatch"),
        "reproducible": snap_meta.get("reproducible", False),
        "reproducibility_note": snap_meta.get("reproducibility_note", ""),
        "source": "manifest" if snap_meta.get("declared_sha256", UNKNOWN) != UNKNOWN else "computed",
        "bar_count": snap_meta.get("bar_count", UNKNOWN) if snap_meta.get("bar_count", UNKNOWN) != UNKNOWN else len(df),
        "snapshot_id": snap_meta.get("snapshot_id", UNKNOWN),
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
