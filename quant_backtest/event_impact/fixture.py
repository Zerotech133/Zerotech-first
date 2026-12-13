# -*- coding: utf-8 -*-
"""合成快照 + 合成事件夹具（**只写到调用方给的目录**，不碰仓内数据目录）。

覆盖曹操 t92 的四类边界：
  B1 收盘后发布（18:00 → T0 = 次日）
  B2 开盘前发布（08:00 → T0 = 当日）
  B3 published_at=unknown + granularity=date_only（只做研究）
  B4 时钟倒挂（first_seen_at < published_at → 剔除）
另含：周末发布、UTC 表示、缺 bar 标的、单标的快照（无对照组）。
"""
from __future__ import annotations

import hashlib
import json
import math
import os

import pandas as pd

SYMBOLS = ["600000.SH", "600036.SH", "000001.SZ", "000002.SZ", "300750.SZ",
           "601318.SH", "600519.SH", "002594.SZ", "688981.SH", "601888.SH",
           "000651.SZ", "600276.SH"]


def trading_days(n, start="20250602"):
    d = pd.Timestamp(start)
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
        d += pd.Timedelta(days=1)
    return out


def make_snapshot(path, n_days=130, symbols=None, suspend=None, start="20250102"):
    """写 bars.parquet + snapshot_manifest.json。suspend=(symbol, day) 令该日 close=NaN。"""
    symbols = symbols or SYMBOLS
    days = trading_days(n_days, start=start)
    rows = []
    for si, sym in enumerate(symbols):
        base = 10.0 + si
        for i, d in enumerate(days):
            px = base * (1 + 0.12 * math.sin(i / 7.0 + si) + 0.03 * i / n_days)
            close = round(px, 4)
            if suspend and suspend[0] == sym and suspend[1] == d:
                close = float("nan")
            rows.append({"symbol": sym, "date": d, "open": round(px * 1.002, 4),
                         "high": round(px * 1.01, 4), "low": round(px * 0.99, 4),
                         "close": close, "volume": 1000 + i})
    df = pd.DataFrame(rows)
    os.makedirs(path, exist_ok=True)
    fp = os.path.join(path, "bars.parquet")
    df.to_parquet(fp, index=False)
    man = {"snapshot_id": os.path.basename(os.path.normpath(path)),
           "bar_count": int(df["close"].notna().sum()),
           "sha256": hashlib.sha256(open(fp, "rb").read()).hexdigest(),
           "created_at": "2026-12-13 00:00:00", "calendar_days": len(days)}
    json.dump(man, open(os.path.join(path, "snapshot_manifest.json"), "w",
                        encoding="utf-8"), ensure_ascii=False)
    return {"path": path, "days": days, "symbols": list(symbols),
            "sha256": man["sha256"]}


def make_events(days):
    """20 条合成事件（8 条主用 + 12 条填充），覆盖四类边界。"""
    d5, d6, d7 = days[1], days[2], days[3]   # 2025-01-03(五) / 01-06(一) / 01-07(二)
    ev = [
        # B1 收盘后发布 18:00 → T0 = 次日
        {"event_id": "evt:synthetic:600000.SH:%s:b1" % d5, "source": "synthetic",
         "source_version": "fixture/1", "event_type": "earnings_forecast",
         "symbol": "600000.SH", "timezone": "Asia/Shanghai",
         "published_at": "%sT18:00:00+08:00" % _iso(d5),
         "first_seen_at": "%sT18:05:00+08:00" % _iso(d5)},
        # B2 开盘前发布 08:00 → T0 = 当日
        {"event_id": "evt:synthetic:600036.SH:%s:b2" % d6, "source": "synthetic",
         "source_version": "fixture/1", "event_type": "tp_upgrade",
         "symbol": "600036.SH", "timezone": "Asia/Shanghai",
         "published_at": "%sT08:00:00+08:00" % _iso(d6),
         "first_seen_at": "%sT08:03:00+08:00" % _iso(d6)},
        # B3 published_at 未知（date_only）
        {"event_id": "evt:synthetic:000001.SZ:%s:b3" % d6, "source": "synthetic",
         "source_version": "fixture/1", "event_type": "news_hot",
         "symbol": "000001.SZ", "timezone": "Asia/Shanghai",
         "published_at": "unknown", "granularity": "date_only",
         "provenance": {"raw_date": d6},
         "first_seen_at": "%sT10:00:00+08:00" % _iso(d6)},
        # B4 时钟倒挂 → 剔除
        {"event_id": "evt:synthetic:000002.SZ:%s:b4" % d7, "source": "synthetic",
         "source_version": "fixture/1", "event_type": "suspend",
         "symbol": "000002.SZ", "timezone": "Asia/Shanghai",
         "published_at": "%sT18:00:00+08:00" % _iso(d7),
         "first_seen_at": "%sT17:00:00+08:00" % _iso(d7)},
        # 盘中 10:00 发布 → T0 = 次日
        {"event_id": "evt:synthetic:300750.SZ:%s:intraday" % d7, "source": "synthetic",
         "source_version": "fixture/1", "event_type": "block_discount",
         "symbol": "300750.SZ", "timezone": "Asia/Shanghai",
         "published_at": "%sT10:00:00+08:00" % _iso(d7),
         "first_seen_at": "%sT10:01:00+08:00" % _iso(d7)},
        # 同一时刻用 UTC 表示（等价性对照）
        {"event_id": "evt:synthetic:601318.SH:%s:utc" % d7, "source": "synthetic",
         "source_version": "fixture/1", "event_type": "news_hot",
         "symbol": "601318.SH", "timezone": "Asia/Shanghai",
         "published_at": "%sT10:00:00Z" % _iso(d7),
         "first_seen_at": "%sT10:01:00Z" % _iso(d7)},
        # 周末（下一个非交易日）→ T0 = 下一个交易日
        {"event_id": "evt:synthetic:600519.SH:weekend", "source": "synthetic",
         "source_version": "fixture/1", "event_type": "news_hot",
         "symbol": "600519.SH", "timezone": "Asia/Shanghai",
         "published_at": "%sT12:00:00+08:00" % _iso(days[4]),
         "first_seen_at": "%sT12:01:00+08:00" % _iso(days[4])},
        # 缺 bar 的标的（快照里没有）→ returns unknown
        {"event_id": "evt:synthetic:999999.SZ:%s:nobar" % d6, "source": "synthetic",
         "source_version": "fixture/1", "event_type": "news_hot",
         "symbol": "999999.SZ", "timezone": "Asia/Shanghai",
         "published_at": "%sT18:00:00+08:00" % _iso(d6),
         "first_seen_at": "%sT18:01:00+08:00" % _iso(d6)},
    ]
    # 填充到 20 条（同一批标的、不同日）
    for i in range(12):
        day = days[8 + i]
        sym = SYMBOLS[i % len(SYMBOLS)]
        ev.append({"event_id": "evt:synthetic:%s:%s:f%02d" % (sym, day, i),
                   "source": "synthetic", "source_version": "fixture/1",
                   "event_type": "news_hot", "symbol": sym, "timezone": "Asia/Shanghai",
                   "published_at": "%sT18:00:00+08:00" % _iso(day),
                   "first_seen_at": "%sT18:02:00+08:00" % _iso(day)})
    return ev


def _iso(day):
    return "%s-%s-%s" % (day[:4], day[4:6], day[6:])
if __name__ == "__main__":          # python -m event_impact.fixture <目标目录>
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else None
    if not out:
        raise SystemExit("用法: python -m event_impact.fixture <目标目录>")
    s = make_snapshot(os.path.join(out, "snapshot"))
    evs = make_events(s["days"])
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "events.jsonl"), "w", encoding="utf-8") as fh:
        for e in evs:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    json.dump({"n_events": len(evs), "n_days": len(s["days"]),
               "n_symbols": len(s["symbols"]), "snapshot_sha256": s["sha256"],
               "generator": "event_impact/fixture.py",
               "generator_sha256": hashlib.sha256(open(__file__, "rb").read()).hexdigest()},
              open(os.path.join(out, "fixture_meta.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("fixture written:", out, "events=%d days=%d symbols=%d"
          % (len(evs), len(s["days"]), len(s["symbols"])))