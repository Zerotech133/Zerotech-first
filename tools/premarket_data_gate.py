# -*- coding: utf-8 -*-
"""盘前数据闸门（premarket data gate）—— 每日 07:30 的第一道判据门。

为什么存在：没有数据就不能选股，没有齐备/新鲜的数据，当天的模拟交易与观察
都是失衡的。本脚本把「数据齐不齐、新不新鲜、哪些上游没通」变成可判定的回执，
而不是出问题后才做的一次性审计。

红线（零系统级动作）：
- 所有 DB 访问均为 SELECT；不写 v2_bar_daily、不改配置/产物、不启停服务、
  不碰 Docker、不注册计划任务、不 git add/commit/push。
- 唯一写动作：把体检回执写到 deliverables/data_gate/ 自身目录。
- 三态 PASS / FAIL / PENDING；PENDING 单列，只要存在 PENDING 就不许宣告 READY。
- 所有判据必须「真正评估过」才算数；不可达/不可解析一律 PENDING，不编数字。

用法：
  python premarket_data_gate.py                  # 全量体检 + 落盘回执
  python premarket_data_gate.py --no-signals     # 跳过 _collect_signals（PG 慢时）
  python premarket_data_gate.py --mirror-sample 300
  python premarket_data_gate.py --no-remote      # 跳过 C12/C13（转 PENDING，不假绿）
  # C14 策略源快照层（strong/weak/chanlun/qpzm/ninedim + 盘前快照对齐）为纯本地只读，
  # 不受 --no-remote 影响；分钟定价源只作信息项，不进判据（07:30 恒未产生）。
  python premarket_data_gate.py --json           # stdout 只输出 JSON
  python premarket_data_gate.py --self-test      # 纯判据 falsifier，不连库

退出码：0=READY / 1=DEGRADED / 2=BLOCK / 3=INCOMPLETE / 4=脚本自身异常
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import statistics
import traceback
from datetime import date, datetime, timedelta, timezone

QB = "C:/aios/quant_backtest"
sys.path.insert(0, QB)

REPORT_DIR = QB + "/deliverables/data_gate"
WATCH_CFG = "C:/aios/news_collector/news_config.json"
SIGNALS_HTML = QB + "/reports/signals.html"
LOCAL_DIRS = {
    "US": QB + "/data/us",
    "HK": QB + "/data/hk",
    "CRYPTO": QB + "/data/crypto",
}
MARKETS = ("CN", "US", "HK", "CRYPTO")

# C12 远端 xtcloud 源（TDX-Trading 数据查询接口）。
# 表映射只覆盖远端实有的三张日线表；CRYPTO 在远端 181 张表里没有对应表，
# 走 binance 独立链路，不纳入 C12/C13，避免把「不适用」写成「采集停摆」。
XT_SYS_PATH = "C:/aios/tools"
XT_TABLES = {"CN": "ts_daily", "US": "ts_us_daily", "HK": "ts_hk_daily"}
XT_MARKETS = ("CN", "US", "HK")
# C13 本仓 data/tdx 仓（tdx_sync.py 从远端拉的分片 parquet）
TDX_DIRS = {m: QB + "/data/tdx/" + t for m, t in XT_TABLES.items()}
MAX_TDX_FILES = 6  # 只读按文件名倒序的尾部若干分片；part_NNNN 递增，尾部=最新

# 工程容忍阈值（不是各市场交易日历；待补各自日历后收紧，属待拍板项）
MAX_LAG_DAYS = {"US": 4, "HK": 4, "CRYPTO": 2}
MAX_WRITE_STALE_HOURS = 36
SHRINK_RATIO = 0.50
PARTIAL_DAY_RATIO = 0.95
# 远端源自身滞后的容忍窗口：美股与 A 股有时差，远端晚一日到数属正常。
REMOTE_MAX_LAG_DAYS = 3

# C14 选股/盘前策略源快照层。判「数据基准日」而非文件 mtime ——
# mtime 只答文件何时被写，答不了数据到哪天（本仓「很新且很残缺」判例）。
# 与 build_todays_picks.py 的 load_* 逐源对齐；阈值沿用其 STALE_LAG_DAILY /
# MAX_LAG_DAYS（weak 是周扫，容忍 10 自然日；其余日扫 4 日）。
STRATEGY_SOURCES = {
    "strong": {"path": QB + "/reports/strong_latest.json", "kind": "json",
               "keys": ("basis", "date", "asof", "trade_date"), "max_lag": 4},
    "weak": {"path": "C:/aios/reports/weak_scan_*.csv", "kind": "glob_name",
             "keys": (), "max_lag": 10},
    "chanlun": {"path": QB + "/data/chanlun_pool.jsonl", "kind": "jsonl_tail",
                "keys": ("detect_date",), "max_lag": 4},
    "qpzm": {"path": QB + "/reports/rps_latest.json", "kind": "json",
             "keys": ("latest", "trade_date", "date"), "max_lag": 4},
    "ninedim": {"path": QB + "/data/nine_dim_scores.json", "kind": "json",
                "keys": ("trade_date", "date", "latest"), "max_lag": 4},
}
PREMARKET_SNAPSHOT = QB + "/reports/premarket_latest.json"
# 成交定价分钟源只作信息项，不进 checks：07:30 时当日分片必然尚未产生，
# 做成判据会让闸门天天 INCOMPLETE，反而毁掉 READY 语义（2026-11-16 P0 复盘）。
MINUTE_ROOT = QB + "/data/tdx/ts_rt_min_roll"

PASS, FAIL, PENDING = "PASS", "FAIL", "PENDING"


# --------------------------------------------------------------------------
# 工具
# --------------------------------------------------------------------------
def _d8(v):
    """日期归一成 YYYYMMDD 字符串，不写字面日期。"""
    if v is None:
        return None
    return str(v).replace("-", "").replace("/", "")[:8]


def _parse_ts(v):
    """created_at 可能是 datetime / 字符串（timestamptz）。统一成 aware UTC。"""
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo is not None else v.replace(tzinfo=timezone.utc)
    s = str(v).strip()
    try:
        dt = datetime.fromisoformat(s.replace(" ", "T"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S.%f%z", "%Y-%m-%d %H:%M:%S%z",
                "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(s[:32], fmt)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def _hours_since(ts, now):
    dt = _parse_ts(ts)
    if dt is None or now is None:
        return None
    return (now - dt.astimezone(timezone.utc)).total_seconds() / 3600.0


def _lag_days(asof8, base8):
    if not asof8 or not base8:
        return None
    try:
        a = datetime.strptime(asof8, "%Y%m%d").date()
        b = datetime.strptime(base8, "%Y%m%d").date()
        return (b - a).days
    except Exception:
        return None


def _expected_cn_asof():
    """盘前 07:30：今天即便开市也尚未收盘，应到数据日 = 最近一个已收盘交易日。"""
    try:
        import paper_trade as pt
    except Exception as e:
        return None, "import paper_trade failed: %r" % (e,)
    d = date.today() - timedelta(days=1)
    for _ in range(12):
        try:
            r = pt.is_trading_day(d.strftime("%Y%m%d"))
            ok = r[0] if isinstance(r, (tuple, list)) else bool(r)
            src = r[1] if isinstance(r, (tuple, list)) and len(r) > 1 else "trade_cal"
            if ok:
                return d.strftime("%Y%m%d"), str(src)
        except Exception:
            pass
        d -= timedelta(days=1)
    return None, "no trading day within 12 calendar days"


def _xt_remote_asof():
    """C12: real trade_date max from remote /api/data/table/<table>.

    FIX 2026-11-17: NEVER assume server row ordering. Measured on
    ts_us_daily: limit=20 -> max 20200205, limit=200 -> max 20201203
    (ASCENDING dates, order_fallback=True). A fixed head-20 probe therefore
    produced a false C12_XT_REMOTE_US FAIL (lag 2476) and a wrong
    collect_stop attribution. Now: narrow start_date window + large limit
    + max(dates), plus a second probe from the day after the first max to
    defeat limit truncation. Missing data -> reachable=False -> PENDING,
    never a guessed date and never a false red.
    """
    import datetime as _dtx
    try:
        if XT_SYS_PATH not in sys.path:
            sys.path.insert(0, XT_SYS_PATH)
        from xtcloud_client import XtCloud
    except Exception as e:
        return {m: {"table": XT_TABLES[m], "reachable": False, "asof": None,
                    "n_rows": 0, "error": "client_import: %r" % (e,)}
                for m in XT_MARKETS}

    c = XtCloud(timeout=8, retries=0)
    win_days = 6
    win_limit = 5000
    win = (_dtx.date.today() - _dtx.timedelta(days=win_days)).strftime("%Y%m%d")
    out = {}
    for m, tbl in XT_TABLES.items():
        rec = {"table": tbl, "reachable": False, "asof": None,
               "n_rows": 0, "error": None, "window_start": win,
               "window_limit": win_limit, "order_fallback": False,
               "second_probe_asof": None}
        try:
            j = c.table(tbl, limit=win_limit, start_date=win)
            rec["order_fallback"] = bool(j.get("order_fallback"))
            cols = j.get("columns") or []
            rows = j.get("rows") or []
            di = next((i for i, x in enumerate(cols)
                       if str(x).lower() in ("trade_date", "date", "dt", "day")), None)
            if di is None:
                rec["error"] = "no_date_column: %r" % (cols[:12],)
                out[m] = rec
                continue
            vals = [_d8(r[di]) for r in rows
                    if len(r) > di and r[di] is not None]
            vals = [v for v in vals if v and len(v) == 8 and v.isdigit()]
            if not vals:
                rec["error"] = "empty_rows_in_window"
                out[m] = rec
                continue
            asof = max(vals)
            rec["n_rows"] = len(rows)
            nxt = (_dtx.date(int(asof[0:4]), int(asof[4:6]), int(asof[6:8]))
                   + _dtx.timedelta(days=1)).strftime("%Y%m%d")
            j2 = c.table(tbl, limit=win_limit, start_date=nxt)
            c2 = j2.get("columns") or []
            r2 = j2.get("rows") or []
            d2 = next((i for i, x in enumerate(c2)
                      if str(x).lower() in ("trade_date", "date", "dt", "day")), None)
            if d2 is not None:
                v2 = [_d8(r[d2]) for r in r2
                      if len(r) > d2 and r[d2] is not None]
                v2 = [v for v in v2 if v and len(v) == 8 and v.isdigit()]
                if v2:
                    rec["second_probe_asof"] = max(v2)
                    if max(v2) > asof:
                        asof = max(v2)
            rec["asof"] = asof
            rec["reachable"] = True
        except Exception as e:
            rec["error"] = repr(e)
        out[m] = rec
    return out


def _tdx_local_asof():
    """C13：读本仓 data/tdx/<表> 尾部若干分片的 trade_date 上限。

    分片按 part_NNNN 递增写入，尾部即最新；取尾部窗口的 max 作 asof
    （不是全仓扫描，跑批时长可控）。本机 pyarrow 的 Statistics 没有
    has_max，必须读日期列；窗口大小写进回执，判据可审计。
    """
    try:
        import pyarrow.parquet as pq
    except Exception as e:
        return {m: {"dir": TDX_DIRS[m], "exists": False, "asof": None,
                    "n_files": 0, "n_bad": 0, "files_read": 0,
                    "error": "pyarrow: %r" % (e,)} for m in XT_MARKETS}
    out = {}
    for m, d in TDX_DIRS.items():
        rec = {"dir": d, "exists": os.path.isdir(d), "asof": None,
               "n_files": 0, "n_bad": 0, "files_read": 0, "error": None}
        if not rec["exists"]:
            out[m] = rec
            continue
        try:
            fs = sorted(f for f in os.listdir(d) if f.lower().endswith(".parquet"))
        except Exception as e:
            rec["error"] = repr(e)
            out[m] = rec
            continue
        rec["n_files"] = len(fs)
        window = fs[-MAX_TDX_FILES:]
        rec["window"] = len(window)
        for fn in window:
            try:
                pf = pq.ParquetFile(os.path.join(d, fn))
                cols = list(pf.schema_arrow.names)
                dc = next((x for x in ("trade_date", "date", "dt", "day")
                           if x in cols), None)
                if dc is None:
                    rec["n_bad"] += 1
                    continue
                vals = [str(x).replace("-", "")[:8]
                        for x in pf.read(columns=[dc]).column(dc).to_pylist()
                        if x is not None]
                vals = [v for v in vals if len(v) == 8 and v.isdigit()]
                if not vals:
                    rec["n_bad"] += 1
                    continue
                a = max(vals)
                rec["files_read"] += 1
                if rec["asof"] is None or a > rec["asof"]:
                    rec["asof"] = a
            except Exception:
                rec["n_bad"] += 1
        out[m] = rec
    return out


def _strategy_sources_asof():
    """C14：只读五策略源的数据基准日 + 盘前快照对齐 + 分钟定价源信息项。

    取数口径与 build_todays_picks.py 的 load_* 对齐：
      strong=strong_latest.basis/date、weak=weak_scan_<YYYYMMDD>.csv 末片、
      chanlun=chanlun_pool.jsonl 末行 detect_date、qpzm=rps_latest.latest、
      ninedim=nine_dim_scores.trade_date。
    任何源缺文件/无日期字段 → evaluated=False，由 evaluate() 转 PENDING，
    绝不拿 mtime 冒充数据日，也绝不编数字。
    """
    import glob
    import re

    def d8ok(v):
        s = _d8(v)
        return s if s and len(s) == 8 and s.isdigit() else None

    out = {"sources": {}, "snapshot": {}, "minute": {}}
    for sid, cfg in STRATEGY_SOURCES.items():
        rec = {"path": cfg["path"], "exists": False, "asof": None,
               "asof_from": None, "mtime": None, "error": None,
               "max_lag": cfg["max_lag"], "evaluated": False}
        try:
            kind = cfg["kind"]
            if kind == "glob_name":
                fs = sorted(glob.glob(cfg["path"]))
                if not fs:
                    rec["error"] = "no_snapshot_files"
                else:
                    f = fs[-1]
                    m = re.search(r"(\d{8})\.csv$", os.path.basename(f))
                    rec["exists"] = True
                    rec["file"] = os.path.basename(f)
                    rec["mtime"] = os.path.getmtime(f)
                    rec["asof"] = m.group(1) if m else None
                    rec["asof_from"] = "filename" if m else None
                    if not m:
                        rec["error"] = "date_not_in_filename"
            elif kind == "json":
                if not os.path.exists(cfg["path"]):
                    rec["error"] = "missing_file"
                else:
                    d = json.loads(open(cfg["path"], "rb").read().decode("utf-8-sig"))
                    rec["exists"] = True
                    rec["mtime"] = os.path.getmtime(cfg["path"])
                    if isinstance(d, dict):
                        for k in cfg["keys"]:
                            a = d8ok(d.get(k))
                            if a:
                                rec["asof"] = a
                                rec["asof_from"] = k
                                break
                    if not rec["asof"]:
                        rec["error"] = "no_date_field"
            elif kind == "jsonl_tail":
                if not os.path.exists(cfg["path"]):
                    rec["error"] = "missing_file"
                else:
                    rec["exists"] = True
                    rec["mtime"] = os.path.getmtime(cfg["path"])
                    with open(cfg["path"], "rb") as fh:
                        last = fh.readlines()[-1]
                    d = json.loads(last.decode("utf-8-sig"))
                    for k in cfg["keys"]:
                        a = d8ok(d.get(k))
                        if a:
                            rec["asof"] = a
                            rec["asof_from"] = k
                            break
                    if not rec["asof"]:
                        rec["error"] = "no_date_field"
        except Exception as e:
            rec["error"] = repr(e)[:160]
        rec["evaluated"] = bool(rec["asof"])
        out["sources"][sid] = rec

    # 盘前情绪快照日（弱市三闸 _weak_market_state 的生效条件）
    try:
        if os.path.exists(PREMARKET_SNAPSHOT):
            d = json.loads(open(PREMARKET_SNAPSHOT, "rb").read().decode("utf-8-sig"))
            a = d8ok(d.get("trade_date")) or d8ok(str(d.get("ts") or "")[:10])
            out["snapshot"] = {"exists": True, "asof": a, "ts": d.get("ts"),
                               "overall": d.get("overall"), "prob": d.get("prob"),
                               "mtime": os.path.getmtime(PREMARKET_SNAPSHOT),
                               "error": None if a else "no_date_field"}
        else:
            out["snapshot"] = {"exists": False, "asof": None, "error": "missing_file"}
    except Exception as e:
        out["snapshot"] = {"exists": True, "asof": None, "error": repr(e)[:160]}

    # 分钟定价源：仅信息项（不进 checks，理由见常量注释）
    try:
        day8 = date.today().strftime("%Y%m%d")
        d = os.path.join(MINUTE_ROOT, "d_" + day8)
        fs = sorted(glob.glob(os.path.join(d, "part_*.parquet")))
        out["minute"] = {
            "day": day8, "dir_exists": os.path.isdir(d), "n_files": len(fs),
            "first_part": os.path.basename(fs[0]) if fs else None,
            "first_mtime": (datetime.fromtimestamp(os.path.getmtime(fs[0])).isoformat()
                            if fs else None),
            "decision_time": "09:35:00",
            "note": "09:35 后须单独复核首片 mtime 是否早于 decision_time",
        }
    except Exception as e:
        out["minute"] = {"error": repr(e)[:160]}
    return out


# --------------------------------------------------------------------------
# 采集（只读）
# --------------------------------------------------------------------------
def collect(args):
    snap = {
        "checked_at": datetime.now().astimezone().isoformat(),
        "now_utc": datetime.now(timezone.utc).isoformat(),
        "pg_reachable": False,
        "markets": {},
        "mirror": {},
        "xt_remote": {},
        "tdx_local": {},
        "strategy_sources": {},
        "watchlist": {"n": None, "missing": [], "unmapped": []},
        "signals_rows": None,
        "product": {"exists": False, "three_strings": False},
        "errors": [],
    }

    # C1 交易日历基准
    snap["expected_cn_asof"], snap["cal_source"] = _expected_cn_asof()

    # C2 PG 连通 + 各市场 asof / created_at / 行数 / 逐日序列
    try:
        import data_loader as dl
        r = dl._query_direct("SELECT 1 AS ok", None)
        snap["pg_reachable"] = bool(r)
        sql = ("SELECT market, max(trade_date) AS mx, max(created_at) AS ca, "
               "count(*) AS n, count(DISTINCT symbol) AS nsym "
               "FROM v2_bar_daily GROUP BY market ORDER BY market")
        r = dl._query_direct(sql, None)
        rows = r[1] if isinstance(r, tuple) and len(r) == 2 else r
        for row in rows:
            m = str(row[0])
            snap["markets"][m] = {
                "asof": _d8(row[1]),
                "created_at": str(row[2]),
                "rows": int(row[3]),
                "symbols": int(row[4]),
                "recent": [],
            }
        # 近三周逐日行数（相对区间，不写字面日期）
        for m in list(snap["markets"].keys()):
            try:
                sql2 = ("SELECT trade_date, count(*) AS n FROM v2_bar_daily "
                        "WHERE market=%s AND trade_date >= ("
                        "  SELECT max(trade_date) - INTERVAL '21 days' "
                        "  FROM v2_bar_daily WHERE market=%s) "
                        "GROUP BY trade_date ORDER BY trade_date")
                r2 = dl._query_direct(sql2, (m, m))
                rr = r2[1] if isinstance(r2, tuple) and len(r2) == 2 else r2
                snap["markets"][m]["recent"] = [(_d8(x[0]), int(x[1])) for x in rr]
            except Exception as e:
                snap["errors"].append("recent[%s]: %r" % (m, e))
    except Exception as e:
        snap["errors"].append("pg: %r" % (e,))

    # C8 本地镜像 asof（直接读 trade_date 列取 max；本机 pyarrow 无 has_max）
    try:
        import pyarrow.parquet as pq
        for m, d in LOCAL_DIRS.items():
            # 判据口径（2026-11-16 自纠）：不能拿「全市场 max asof」当每个文件
            # 的基准——PG 里本就有长期停更/退市标的，逐文件比会把它们误判成
            # 「镜像落后」。正确判据是「本地镜像最大值 vs PG 最大值」：
            # 落后 = 上游补了库但没跑 export_us_hk；超前 = 双源口径污染。
            rec = {"dir": d, "exists": os.path.isdir(d), "n_files": 0,
                   "n_with_asof": 0, "n_long_stale": 0, "n_bad": 0,
                   "local_max_asof": None, "evaluated": False}
            if not rec["exists"]:
                snap["mirror"][m] = rec
                continue
            files = [f for f in os.listdir(d) if f.lower().endswith(".parquet")]
            rec["n_files"] = len(files)
            if args.mirror_sample and args.mirror_sample > 0:
                files = files[: args.mirror_sample]
                rec["sampled"] = True
            pg_asof = snap["markets"].get(m, {}).get("asof")
            for fn in files:
                try:
                    pf = pq.ParquetFile(os.path.join(d, fn))
                    cols = list(pf.schema_arrow.names)
                    dc = next((c for c in ("trade_date", "date", "dt", "day", "timestamp")
                               if c in cols), None)
                    if dc is None:
                        rec["n_bad"] += 1
                        continue
                    vals = [str(x).replace("-", "")[:8]
                            for x in pf.read(columns=[dc]).column(dc).to_pylist()
                            if x is not None]
                    if not vals:
                        rec["n_bad"] += 1
                        continue
                    rec["n_with_asof"] += 1
                    a = max(vals)
                    if rec["local_max_asof"] is None or a > rec["local_max_asof"]:
                        rec["local_max_asof"] = a
                    if pg_asof and a < pg_asof:
                        rec["n_long_stale"] += 1  # 信息项：长期停更票，不是镜像落后
                except Exception:
                    rec["n_bad"] += 1
            rec["evaluated"] = rec["n_with_asof"] > 0 and pg_asof is not None
            snap["mirror"][m] = rec
    except Exception as e:
        snap["errors"].append("mirror: %r" % (e,))

    # C10 watchlist 覆盖（按目录真实命名映射）
    try:
        cfg = json.load(open(WATCH_CFG, encoding="utf-8"))
        wl = cfg.get("watchlist") if isinstance(cfg, dict) else cfg
        codes = [str(x.get("code") if isinstance(x, dict) else x) for x in wl]
        snap["watchlist"]["n"] = len(codes)
        for c in codes:
            low = c.lower()
            if low.startswith("rt_hk"):
                p = os.path.join(QB, "data/hk", c[5:] + ".parquet")
            elif low.startswith("gb_"):
                p = os.path.join(QB, "data/us", c[3:].upper() + ".parquet")
            elif "/" in c:
                b, q = c.split("/", 1)
                p = os.path.join(QB, "data/crypto", b.upper() + "_" + q.upper() + ".parquet")
            elif len(c) >= 8 and low[:2] in ("sh", "sz", "bj"):
                p = os.path.join(QB, "data/ashare", c[2:] + "_" + c[:2].upper() + ".parquet")
            else:
                snap["watchlist"]["unmapped"].append(c)
                continue
            if not os.path.exists(p):
                snap["watchlist"]["missing"].append(c)
    except Exception as e:
        snap["errors"].append("watchlist: %r" % (e,))

    # C9 结论槽供给（只读；runner._collect_signals 不落盘，上轮已实证）
    if not args.no_signals and snap["pg_reachable"]:
        try:
            import runner
            snap["signals_rows"] = len(runner._collect_signals())
        except Exception as e:
            snap["errors"].append("signals: %r" % (e,))

    # C11 产物结论槽（沿用 verify_chanlun_uplift.py 的 plaintext 三串口径）
    try:
        if os.path.exists(SIGNALS_HTML):
            b = open(SIGNALS_HTML, "rb").read()
            txt = b.decode("utf-8", errors="replace")
            snap["product"] = {
                "exists": True, "size": len(b), "mtime": os.path.getmtime(SIGNALS_HTML),
                "three_strings": all(k in txt for k in ("逐行核对", "数据日", "共振")),
            }
    except Exception as e:
        snap["errors"].append("product: %r" % (e,))

    # C12 远端 xtcloud 源 / C13 本仓 data/tdx 仓（均为只读；失败各自 PENDING）
    if not args.no_remote:
        try:
            snap["xt_remote"] = _xt_remote_asof()
        except Exception as e:
            snap["errors"].append("xt_remote: %r" % (e,))
        try:
            snap["tdx_local"] = _tdx_local_asof()
        except Exception as e:
            snap["errors"].append("tdx_local: %r" % (e,))

    # C14 策略源快照层（纯本地只读；不受 --no-remote 影响）
    try:
        snap["strategy_sources"] = _strategy_sources_asof()
    except Exception as e:
        snap["errors"].append("strategy_sources: %r" % (e,))

    return snap


# --------------------------------------------------------------------------
# 判定（纯函数，供 falsifier 注入构造快照）
# --------------------------------------------------------------------------
def evaluate(snap):
    checks = []
    upstream_down = {}

    def add(cid, state, detail, **ev):
        checks.append({"id": cid, "state": state, "detail": detail, "evidence": ev})

    # C1 日历基准
    if snap.get("expected_cn_asof"):
        add("C1_CAL", PASS, "盘前应到数据日已算出",
            expected=snap["expected_cn_asof"], source=snap.get("cal_source"))
    else:
        add("C1_CAL", PENDING, "交易日历不可判定", reason=snap.get("cal_source"))

    # C2 PG 连通（不可达 = PENDING，不假红也不假绿）
    if snap.get("pg_reachable"):
        add("C2_PG_REACH", PASS, "v2_bar_daily 可读")
    else:
        add("C2_PG_REACH", PENDING, "数据库不可达（可能是重启窗口），本轮不许宣告通过")

    mk = snap.get("markets") or {}
    base = snap.get("expected_cn_asof")
    now = _parse_ts(snap.get("now_utc"))

    # C3 CN 主链
    cn = mk.get("CN") or {}
    if not base or not cn.get("asof"):
        add("C3_CN_ASOF", PENDING, "CN 数据日或日历基准缺失")
    elif cn["asof"] == base:
        add("C3_CN_ASOF", PASS, "CN 已到盘前应到数据日", asof=cn["asof"], expected=base)
    elif cn["asof"] < base:
        add("C3_CN_ASOF", FAIL, "CN 主链数据落后", asof=cn["asof"], expected=base)
    else:
        # ★2026-11-16 盘中补跑实证：C1 基准是「07:30 盘前应到数据日」，
        # 盘中外部回灌后 CN 会出现当日数据（asof > base）。这既不是落后、
        # 也不能算盘前口径下的通过 —— 如实 PENDING，不许假绿也不许假红。
        add("C3_CN_ASOF", PENDING,
            "CN 数据日超前盘前基准（多见于盘中补跑/基准时点差异），本轮未评估；不许判成落后",
            asof=cn["asof"], expected=base, ahead_of_basis=True)

    # C4 上游写入新鲜度（硬判据：created_at 不受各市场日历口径影响）
    for m in ("US", "HK", "CRYPTO"):
        rec = mk.get(m)
        if not rec or not rec.get("created_at"):
            add("C4_WRITE_" + m, PENDING, "上游写入时刻不可得")
            continue
        h = _hours_since(rec["created_at"], now)
        if h is None:
            add("C4_WRITE_" + m, PENDING, "created_at 无法解析")
            continue
        if h > MAX_WRITE_STALE_HOURS:
            # 口径：created_at 来自消费层 v2_bar_daily，不等于「源头采集停摆」。
            # 是否采集停摆由 C12 + 根因分层裁决，此处只陈述消费层事实。
            add("C4_WRITE_" + m, FAIL, "消费层超容忍窗口无新写入（根因待 C12 裁决）",
                stale_hours=round(h, 1), threshold_hours=MAX_WRITE_STALE_HOURS,
                last_write=rec["created_at"])
            upstream_down.setdefault(m, []).append(
                "消费层 v2_bar_daily %.1f 小时未写入（阈值 %dh）" % (h, MAX_WRITE_STALE_HOURS))
        else:
            add("C4_WRITE_" + m, PASS, "消费层写入新鲜", stale_hours=round(h, 1))

    # C5 海外数据日落后（辅助证据；阈值为自然日代理，非各市场日历）
    for m in ("US", "HK", "CRYPTO"):
        rec = mk.get(m)
        if not rec or not rec.get("asof") or not base:
            add("C5_LAG_" + m, PENDING, "数据日或基准不可得")
            continue
        lag = _lag_days(rec["asof"], base)
        if lag is None:
            add("C5_LAG_" + m, PENDING, "落后天数无法计算")
            continue
        thr = MAX_LAG_DAYS[m]
        if lag > thr:
            add("C5_LAG_" + m, FAIL, "数据日落后超阈值", asof=rec["asof"],
                expected_base=base, lag_days=lag, threshold_days=thr)
            upstream_down.setdefault(m, []).append(
                "数据日 %s 落后基准 %s 共 %d 天（阈值 %d）" % (rec["asof"], base, lag, thr))
        else:
            add("C5_LAG_" + m, PASS, "数据日在容忍窗口", asof=rec["asof"], lag_days=lag)

    # C6 shrink / C7 半截写入
    for m in MARKETS:
        recent = (mk.get(m) or {}).get("recent") or []
        nums = [n for _, n in recent if isinstance(n, (int, float))]
        if len(nums) < 4:
            add("C6_SHRINK_" + m, PENDING, "逐日行数样本不足，无法评估 shrink")
            add("C7_PARTIAL_" + m, PENDING, "逐日行数样本不足，无法评估半截写入")
            continue
        last = nums[-1]
        med = statistics.median(nums[:-1]) or 1
        ratio = last / med
        if ratio < SHRINK_RATIO:
            add("C6_SHRINK_" + m, FAIL, "很新且很残缺", last_rows=last,
                median_rows=med, ratio=round(ratio, 3))
            upstream_down.setdefault(m, []).append(
                "末日行数 %d / 中位 %d = %.2f，判 shrink" % (last, med, ratio))
        else:
            add("C6_SHRINK_" + m, PASS, "无 shrink", ratio=round(ratio, 3))
        prev = nums[-2] or 1
        pratio = last / prev
        if pratio < PARTIAL_DAY_RATIO:
            add("C7_PARTIAL_" + m, FAIL, "末日是半截写入", last_rows=last,
                prev_rows=prev, ratio=round(pratio, 3))
            upstream_down.setdefault(m, []).append(
                "末日 %d 行 / 前一日 %d 行 = %.2f，疑半截写入" % (last, prev, pratio))
        else:
            add("C7_PARTIAL_" + m, PASS, "末日行数完整", ratio=round(pratio, 3))

    # C8 本地镜像追平（比「本地最大 asof」与「PG 最大 asof」，不逐文件比）
    for m, rec in (snap.get("mirror") or {}).items():
        pg_asof = (mk.get(m) or {}).get("asof")
        if not rec.get("evaluated") or not pg_asof:
            add("C8_MIRROR_" + m, PENDING, "镜像或 PG 基准不可得，未评估")
            continue
        lm = rec.get("local_max_asof")
        if lm is None:
            add("C8_MIRROR_" + m, PENDING, "本地镜像 asof 不可得")
        elif rec.get("n_bad", 0) > 0:
            add("C8_MIRROR_" + m, FAIL, "本地镜像有损坏/无日期列文件",
                bad=rec.get("n_bad"), files=rec.get("n_files"))
        elif lm < pg_asof:
            add("C8_MIRROR_" + m, FAIL,
                "本地镜像落后消费层：v2_bar_daily 已有新数据，但没跑 export_us_hk 导出",
                local_max=lm, pg_max=pg_asof, long_stale=rec.get("n_long_stale"))
            upstream_down.setdefault(m, []).append(
                "本地镜像 %s 落后 PG %s，需重跑 export_us_hk --market %s" % (lm, pg_asof, m))
        elif lm > pg_asof:
            add("C8_MIRROR_" + m, FAIL, "镜像超前：疑双源口径污染",
                local_max=lm, pg_max=pg_asof)
            upstream_down.setdefault(m, []).append(
                "本地镜像 %s 超前 PG %s，疑绕过统一供给层写入" % (lm, pg_asof))
        else:
            add("C8_MIRROR_" + m, PASS, "镜像与 PG 追平", local_max=lm,
                pg_max=pg_asof, long_stale=rec.get("n_long_stale"))

    # C9 结论槽供给
    sr = snap.get("signals_rows")
    if sr is None:
        add("C9_SIGNAL_FEED", PENDING, "未跑 _collect_signals，结论槽供给未评估")
    elif sr == 0:
        add("C9_SIGNAL_FEED", FAIL, "结论槽空集：数据链路缺判定，不是 UI bug")
    else:
        add("C9_SIGNAL_FEED", PASS, "信号集非空", rows=sr)

    # C10 watchlist 覆盖
    wl = snap.get("watchlist") or {}
    if wl.get("n") is None:
        add("C10_WATCHLIST", PENDING, "watchlist 不可读")
    elif wl.get("missing") or wl.get("unmapped"):
        add("C10_WATCHLIST", FAIL, "watchlist 有缺数据/未映射标的",
            missing=wl.get("missing")[:8], unmapped=wl.get("unmapped")[:8])
    else:
        add("C10_WATCHLIST", PASS, "watchlist 全部有数据", n=wl.get("n"))

    # C11 产物结论槽（16:00 才刷，不命中只报 PENDING，不假红）
    prod = snap.get("product") or {}
    if not prod.get("exists"):
        add("C11_PRODUCT", PENDING, "signals.html 不存在")
    elif prod.get("three_strings"):
        add("C11_PRODUCT", PASS, "结论槽三串命中", size=prod.get("size"))
    else:
        add("C11_PRODUCT", PENDING, "结论槽三串未命中（可能等 16:00 产物刷新）")

    # C12 远端 xtcloud 源自身新鲜度（实调取数，不采信 status.latest）
    xr = snap.get("xt_remote") or {}
    for m in XT_MARKETS:
        rec = xr.get(m)
        if not rec or not rec.get("reachable") or not rec.get("asof"):
            add("C12_XT_REMOTE_" + m, PENDING,
                "远端源未评估：接口不可达/无日期列/取数失败，不许推断",
                table=XT_TABLES[m], error=(rec or {}).get("error"))
            continue
        lag = _lag_days(rec["asof"], base)
        if lag is None:
            add("C12_XT_REMOTE_" + m, PENDING, "远端 asof 与基准无法比较",
                asof=rec["asof"], expected_base=base)
        elif lag > REMOTE_MAX_LAG_DAYS:
            add("C12_XT_REMOTE_" + m, FAIL, "采集停摆：远端源自身已落后",
                asof=rec["asof"], expected_base=base, lag_days=lag,
                threshold_days=REMOTE_MAX_LAG_DAYS, table=rec.get("table"))
        else:
            add("C12_XT_REMOTE_" + m, PASS, "远端采集源新鲜",
                asof=rec["asof"], lag_days=lag, table=rec.get("table"),
                n_rows=rec.get("n_rows"))

    # C13 本仓 data/tdx 仓是否追平远端（tdx_sync 同步链路）
    tl = snap.get("tdx_local") or {}
    for m in XT_MARKETS:
        rec = tl.get(m)
        r_asof = (xr.get(m) or {}).get("asof")
        if not rec or not rec.get("exists") or not rec.get("asof"):
            add("C13_TDX_LOCAL_" + m, PENDING,
                "本仓 tdx 分片未评估：目录不存在/无可读日期列",
                dir=TDX_DIRS[m], error=(rec or {}).get("error"))
            continue
        l_asof = rec["asof"]
        if rec.get("n_bad", 0) > 0:
            add("C13_TDX_LOCAL_" + m, FAIL, "本仓 tdx 分片有损坏/无日期列文件",
                n_bad=rec["n_bad"], n_files=rec["n_files"])
        elif not r_asof:
            add("C13_TDX_LOCAL_" + m, PENDING,
                "远端 asof 不可得（不可达/无日期列），本仓无法判定追平——不许假绿",
                local_asof=l_asof, remote_asof=r_asof,
                window=rec.get("window"), n_files=rec["n_files"])
        elif r_asof and l_asof < r_asof:
            add("C13_TDX_LOCAL_" + m, FAIL, "本仓 tdx 同步断链：本地落后远端",
                local_asof=l_asof, remote_asof=r_asof,
                window=rec.get("window"), n_files=rec["n_files"])
        else:
            add("C13_TDX_LOCAL_" + m, PASS, "本仓 tdx 仓追平远端",
                local_asof=l_asof, remote_asof=r_asof,
                window=rec.get("window"), n_files=rec["n_files"])

    # C14 选股/盘前策略源快照层（五源逐条判，不许合并成一句「上游没通」）
    ss = snap.get("strategy_sources") or {}
    src = ss.get("sources") or {}
    for sid, cfg in STRATEGY_SOURCES.items():
        cid = "C14_SRC_" + sid.upper()
        rec = src.get(sid) or {}
        if not rec.get("evaluated") or not rec.get("asof"):
            add(cid, PENDING, "策略源快照不可读/无基准日，未评估（不许假绿）",
                error=rec.get("error"), path=cfg["path"])
            continue
        lag = _lag_days(rec["asof"], base)
        if lag is None:
            add(cid, PENDING, "策略源基准日无法与日历基准比较，未评估",
                asof=rec["asof"])
        elif lag > cfg["max_lag"]:
            add(cid, FAIL,
                "策略源停更：数据基准落后日历基准 %d 天（阈值 %d），该源不进清单"
                % (lag, cfg["max_lag"]),
                asof=rec["asof"], lag_days=lag, from_field=rec.get("asof_from"),
                path=cfg["path"])
            upstream_down.setdefault("strategy_sources", []).append(
                "%s 基准 %s 落后 %d 天（阈值 %d）→ 需上游刷新" %
                (sid, rec["asof"], lag, cfg["max_lag"]))
        else:
            add(cid, PASS, "策略源新鲜", asof=rec["asof"], lag_days=lag,
                from_field=rec.get("asof_from"))

    # 盘前快照日 vs 行情湖基准日：错位时 build_todays_picks 的弱势日三闸
    # _weak_market_state() 返回 None → fail-open 失效（2026-11-16 实证）。
    pms = ss.get("snapshot") or {}
    if not pms.get("asof") or not base:
        add("C14_SNAP_ALIGN", PENDING, "盘前快照/日历基准不可得，未评估",
            error=pms.get("error"))
    elif pms["asof"] != base:
        add("C14_SNAP_ALIGN", FAIL,
            "盘前快照日与行情湖基准日错位：此刻重跑选股会让弱势日三闸 fail-open 失效",
            snapshot_day=pms["asof"], lake_basis=base,
            overall=pms.get("overall"), prob=pms.get("prob"))
        upstream_down.setdefault("strategy_sources", []).append(
            "premarket_latest 快照日 %s != 湖基准 %s → 此刻不得重跑 build_todays_picks"
            % (pms["asof"], base))
    else:
        add("C14_SNAP_ALIGN", PASS, "盘前快照日与行情湖基准日一致", day=base)

    # 根因分层：按「层」判，不按市场一刀切。
    #   collect_stop      远端源自身落后基准（C12 FAIL）→ 需上游 owner
    #   sync_break        消费层 asof < 远端 asof → 源头有数据没喂进 v2_bar_daily（本侧可修）
    #   mirror_export_break 消费层已追平，但本地 data/us|hk|crypto 镜像落后 → 缺 export_us_hk
    #   independent_chain 远端无此市场表（CRYPTO），走自有采集链路
    #   undetermined      远端不可达/未评估，不许猜
    # ★判据自纠（2026-11-16）：旧版把「远端 asof <= 消费层 asof」一律判 collect_stop，
    #   但两者持平时恰恰是已追平，此时剩下的 C8 FAIL 是本地镜像未导出，不是采集停摆。
    consumer_fail_prefix = ("C4_WRITE_", "C5_LAG_", "C6_SHRINK_",
                            "C7_PARTIAL_", "C8_MIRROR_")
    by_cause = {}
    cause_by_market = {}
    for m in MARKETS:
        hit = [c["id"] for c in checks
               if c["state"] == FAIL
               and any(c["id"].startswith(p + m) for p in consumer_fail_prefix)]
        if not hit:
            continue
        pg_asof = (mk.get(m) or {}).get("asof")
        rr = xr.get(m) or {}
        ll = tl.get(m) or {}
        mirror_fail = ("C8_MIRROR_" + m) in hit
        remote_fail = ("C12_XT_REMOTE_" + m) in [c["id"] for c in checks
                                                 if c["state"] == FAIL]
        layers = []

        if m not in XT_MARKETS:
            cause = "independent_chain"
            note = ("远端 xtcloud 无此市场表，走独立链路（如 crypto_sync/binance），"
                    "需单独排查；C12/C13 不适用，不许据此判采集停摆")
            if mirror_fail:
                layers.append("mirror_export_break")
                note += "；本地镜像落后消费层，需重跑 export_us_hk --market %s" % m
        elif not rr.get("reachable") or not rr.get("asof"):
            cause, note = "undetermined", "远端源未评估，不允许判定根因"
        elif remote_fail:
            cause = "collect_stop"
            note = ("采集停摆：远端源自身 %s 已落后基准 %s（C12 报红），需上游 owner 修采集"
                    % (rr["asof"], base))
            layers.append("collect_stop")
        elif pg_asof and rr["asof"] > pg_asof:
            cause = "sync_break"
            note = ("同步断链：远端已到 %s、消费层仍停 %s；"
                    "数据在源头和本仓 tdx 仓都有，缺的是喂进 v2_bar_daily 的同步"
                    % (rr["asof"], pg_asof))
            layers.append("sync_break")
        elif mirror_fail:
            # 消费层已追平远端，剩下的红只剩本地镜像没导出
            cause = "mirror_export_break"
            note = ("消费层已追平远端（%s），但本地 data/%s 镜像落后，"
                    "缺的是 export_us_hk 导出；不是采集停摆、也不是同步断链"
                    % (pg_asof, m.lower()))
            layers.append("mirror_export_break")
        else:
            cause, note = "undetermined", "消费层有红但无法归到已知层，不许猜根因"

        if ll.get("asof") and rr.get("asof") and ll["asof"] < rr["asof"]:
            layers.append("tdx_local_break")
            note += "；本仓 data/tdx 仓 %s 也落后远端 %s" % (ll["asof"], rr["asof"])

        by_cause.setdefault(cause, []).append(m)
        for lay in set(layers):
            if lay != cause:
                by_cause.setdefault(lay, []).append(m)
        cause_by_market[m] = {
            "cause": cause, "layers": sorted(set(layers)), "note": note,
            "pg_asof": pg_asof,
            "remote_asof": rr.get("asof"),
            "tdx_asof": ll.get("asof"),
            "consumer_fail_ids": hit,
        }

    states = [c["state"] for c in checks]
    n_fail, n_pend = states.count(FAIL), states.count(PENDING)
    by_id = {c["id"]: c["state"] for c in checks}

    core_bad = (by_id.get("C2_PG_REACH") == PENDING
                or by_id.get("C1_CAL") == PENDING
                or by_id.get("C3_CN_ASOF") in (FAIL, PENDING))
    if core_bad:
        verdict = "BLOCK"
    elif n_fail:
        verdict = "DEGRADED"
    elif n_pend:
        verdict = "INCOMPLETE"
    else:
        verdict = "READY"

    return {
        "verdict": verdict,
        "pass": states.count(PASS),
        "fail": n_fail,
        "pending": n_pend,
        "pending_ids": [c["id"] for c in checks if c["state"] == PENDING],
        "fail_ids": [c["id"] for c in checks if c["state"] == FAIL],
        "upstream_down": upstream_down,
        "root_cause": {
            "by_cause": by_cause,
            "by_market": cause_by_market,
            "legend": {
                "collect_stop": "采集停摆：远端源头自身落后基准（C12 报红），需上游 owner 修复",
                "sync_break": "同步断链：远端有更新数据但消费层 v2_bar_daily 没收到（本侧可修）",
                "mirror_export_break": "本地镜像未导出：消费层已追平，但 data/us|hk|crypto 落后，缺 export_us_hk",
                "independent_chain": "独立链路：远端无此市场表，走自有采集（如 crypto_sync），需单独排查",
                "tdx_local_break": "本仓 data/tdx 分片落后远端，tdx_sync 同步滞后",
                "undetermined": "未判定：远端源不可达或未评估，不许猜根因",
            },
        },
        "checks": checks,
        "expected_cn_asof": base,
        "note": ("PENDING 单列；存在 PENDING 即不允许宣告 READY。DEGRADED 时当日模拟盘/观察的结论须带数据降级标记。"
                 " C4/C5 只描述消费层 v2_bar_daily 事实，根因以 root_cause 分层为准："
                 "采集停摆(collect_stop) / 同步断链(sync_break) / 本地镜像未导出(mirror_export_break)"
                 " / 独立链路(independent_chain) / 未判定(undetermined) 分开报，"
                 "不许合并成笼统的「上游停摆」。C12 实调远端取数，不采信 /api/data/status 的 latest。"
                 " C14 逐源判「数据基准日」而非 mtime，把策略源停更（需上游刷新）与"
                 "盘前快照日错位（此刻重跑选股会让弱市三闸 fail-open）分开报；"
                 "分钟定价源时序只作信息项，09:35 后须单独复核首片 mtime 是否早于决策时刻。"),
    }


RC = {"READY": 0, "DEGRADED": 1, "BLOCK": 2, "INCOMPLETE": 3}


# --------------------------------------------------------------------------
# falsifier：构造快照证伪判据（不连库、不读生产数据）
# --------------------------------------------------------------------------
def self_test():
    now = datetime.now(timezone.utc)
    today = date.today()
    base = (today - timedelta(days=3)).strftime("%Y%m%d")
    fresh = now.isoformat()
    stale = (now - timedelta(hours=200)).isoformat()

    def base_snap():
        mk = {}
        for m in MARKETS:
            rows = [(str(i), 1000) for i in range(1, 11)]
            mk[m] = {"asof": base, "created_at": fresh, "rows": 10000,
                     "symbols": 1000, "recent": rows}
        return {
            "now_utc": now.isoformat(), "expected_cn_asof": base,
            "cal_source": "fixture", "pg_reachable": True, "markets": mk,
            "mirror": {m: {"evaluated": True, "n_bad": 0,
                           "local_max_asof": base, "n_long_stale": 0,
                           "n_files": 1000} for m in ("US", "HK", "CRYPTO")},
            "xt_remote": {m: {"table": XT_TABLES[m], "reachable": True,
                              "asof": base, "n_rows": 20, "error": None}
                          for m in XT_MARKETS},
            "tdx_local": {m: {"dir": TDX_DIRS[m], "exists": True,
                              "asof": base, "n_files": 30, "n_bad": 0,
                              "files_read": 6, "window": 6, "error": None}
                          for m in XT_MARKETS},
            "strategy_sources": {
                "sources": {sid: {"path": cfg["path"], "exists": True,
                                  "asof": base, "asof_from": "fixture",
                                  "mtime": None, "error": None,
                                  "max_lag": cfg["max_lag"], "evaluated": True}
                            for sid, cfg in STRATEGY_SOURCES.items()},
                "snapshot": {"exists": True, "asof": base, "error": None},
                "minute": {},
            },
            "watchlist": {"n": 58, "missing": [], "unmapped": []},
            "signals_rows": 58,
            "product": {"exists": True, "three_strings": True, "size": 1},
            "errors": [],
        }

    cases = []

    def case(name, mutate, want_verdict, want_ids, extra=None):
        """extra(r) → bool：用于断言根因分层等结构化结论，而不只看 verdict。"""
        s = base_snap()
        mutate(s)
        r = evaluate(s)
        ok = (r["verdict"] == want_verdict
              and all(any(i in f for f in r["fail_ids"]) for i in want_ids)
              and (extra(r) if extra else True))
        cases.append({"case": name, "ok": ok, "verdict": r["verdict"],
                      "want": want_verdict, "fail_ids": r["fail_ids"][:12],
                      "extra_ok": bool(extra(r)) if extra else None})

    case("healthy_all_pass", lambda s: None, "READY", [])

    def _upstream(s):
        for m in ("US", "HK", "CRYPTO"):
            s["markets"][m]["created_at"] = stale
    case("upstream_dead_200h", _upstream, "DEGRADED", ["C4_WRITE_US"])

    def _lag(s):
        old = (today - timedelta(days=12)).strftime("%Y%m%d")
        for m in ("US", "HK", "CRYPTO"):
            s["markets"][m]["asof"] = old
    case("overseas_asof_lag", _lag, "DEGRADED", ["C5_LAG_US"])

    def _shrink(s):
        s["markets"]["HK"]["recent"][-1] = ("d", 100)
    case("shrink_25pct", _shrink, "DEGRADED", ["C6_SHRINK_HK"])

    def _partial(s):
        s["markets"]["HK"]["recent"][-1] = ("d", 800)
    case("partial_day", _partial, "DEGRADED", ["C7_PARTIAL_HK"])

    def _pgdown(s):
        s["pg_reachable"] = False
        s["markets"] = {}
    case("pg_down", _pgdown, "BLOCK", [])

    def _cnstale(s):
        s["markets"]["CN"]["asof"] = (today - timedelta(days=12)).strftime("%Y%m%d")
    case("cn_main_chain_stale", _cnstale, "BLOCK", [])

    def _empty(s):
        s["signals_rows"] = 0
    case("empty_signal_feed", _empty, "DEGRADED", ["C9_SIGNAL_FEED"])

    def _pending(s):
        s["signals_rows"] = None
    case("pending_not_fake_green", _pending, "INCOMPLETE", [])

    # C8 判据自纠后的双向证伪：落后/超前必须报红，长期停更票不得误报
    def _mirror_behind(s):
        s["mirror"]["US"]["local_max_asof"] = (today - timedelta(days=9)).strftime("%Y%m%d")
    case("mirror_behind_after_pg_topup", _mirror_behind, "DEGRADED", ["C8_MIRROR_US"])

    def _mirror_ahead(s):
        s["mirror"]["US"]["local_max_asof"] = (today - timedelta(days=1)).strftime("%Y%m%d")
    case("mirror_ahead_dual_source", _mirror_ahead, "DEGRADED", ["C8_MIRROR_US"])

    def _long_stale_only(s):
        s["mirror"]["US"]["n_long_stale"] = 172
    case("long_stale_symbols_not_false_red", _long_stale_only, "READY", [])

    old12 = (today - timedelta(days=12)).strftime("%Y%m%d")

    # ---- C12/C13 + 根因分层（2026-11-16 新增）----
    def _consumer_stale(s, m):
        s["markets"][m]["asof"] = old12
        s["markets"][m]["created_at"] = stale
        if m in s["mirror"]:
            s["mirror"][m]["local_max_asof"] = old12

    def _sync_break(s):
        # 消费层旧，但远端源与本仓 tdx 仓都新 ⇒ 应判 sync_break，不许写成采集停摆
        _consumer_stale(s, "US")

    def _state(r, cid):
        return next((c["state"] for c in r["checks"] if c["id"] == cid), None)

    case("sync_break_not_labeled_collect_stop", _sync_break, "DEGRADED",
         ["C4_WRITE_US"],
         # 必须显式验 C12/C13 是 PASS，不能只验「没进 fail_ids」——
         # PENDING 也会满足那个弱断言，等于「未评估却算通过」的假绿。
         extra=lambda r: (r["root_cause"]["by_market"].get("US", {}).get("cause")
                          == "sync_break"
                          and _state(r, "C12_XT_REMOTE_US") == PASS
                          and _state(r, "C13_TDX_LOCAL_US") == PASS))

    def _collect_stop(s):
        # 源头自己也没采到 ⇒ 应判 collect_stop，且 C12 报红
        _consumer_stale(s, "US")
        s["xt_remote"]["US"]["asof"] = old12
        s["tdx_local"]["US"]["asof"] = old12

    case("collect_stop_at_source", _collect_stop, "DEGRADED",
         ["C12_XT_REMOTE_US"],
         extra=lambda r: (r["root_cause"]["by_market"].get("US", {}).get("cause")
                          == "collect_stop"))

    def _remote_unreachable(s):
        s["xt_remote"] = {}

    case("remote_unreachable_pending_no_fake_green", _remote_unreachable,
         "INCOMPLETE", [],
         extra=lambda r: "C12_XT_REMOTE_US" in r["pending_ids"])

    def _remote_unreachable_with_stale_consumer(s):
        _consumer_stale(s, "US")
        s["xt_remote"] = {}

    case("remote_unreachable_cause_undetermined", _remote_unreachable_with_stale_consumer,
         "DEGRADED", ["C4_WRITE_US"],
         extra=lambda r: (r["root_cause"]["by_market"].get("US", {}).get("cause")
                          == "undetermined"))

    def _tdx_behind(s):
        s["tdx_local"]["HK"]["asof"] = old12

    case("tdx_local_behind_remote", _tdx_behind, "DEGRADED",
         ["C13_TDX_LOCAL_HK"])

    def _tdx_bad_files(s):
        s["tdx_local"]["US"]["n_bad"] = 2

    case("tdx_local_corrupt_shards", _tdx_bad_files, "DEGRADED",
         ["C13_TDX_LOCAL_US"])

    case("tdx_local_caught_up_pass", lambda s: None, "READY", [],
         extra=lambda r: all(_state(r, "C13_TDX_LOCAL_" + m) == PASS
                             for m in XT_MARKETS)
         and all(_state(r, "C12_XT_REMOTE_" + m) == PASS for m in XT_MARKETS))

    def _mixed(s):
        # US=同步断链 / HK=源头采集停摆 / CRYPTO=独立链路，三者必须分开报
        _consumer_stale(s, "US")
        _consumer_stale(s, "HK")
        _consumer_stale(s, "CRYPTO")
        s["xt_remote"]["HK"]["asof"] = old12
        s["tdx_local"]["HK"]["asof"] = old12

    case("mixed_causes_not_merged", _mixed, "DEGRADED",
         ["C4_WRITE_US", "C12_XT_REMOTE_HK"],
         extra=lambda r: (r["root_cause"]["by_market"].get("US", {}).get("cause")
                          == "sync_break"
                          and r["root_cause"]["by_market"].get("HK", {}).get("cause")
                          == "collect_stop"
                          and r["root_cause"]["by_market"].get("CRYPTO", {}).get("cause")
                          == "independent_chain"))

    def _caught_up_but_mirror_behind(s):
        # ★2026-11-16 实盘踩中：远端 1113 / 消费层 1113 已追平，
        # 只剩 data/hk 镜像停 1109 → 必须判 mirror_export_break，
        # 不许误判成「采集停摆」。
        s["mirror"]["HK"]["local_max_asof"] = old12

    case("caught_up_not_collect_stop_is_mirror_break", _caught_up_but_mirror_behind,
         "DEGRADED", ["C8_MIRROR_HK"],
         extra=lambda r: (r["root_cause"]["by_market"].get("HK", {}).get("cause")
                          == "mirror_export_break"
                          and _state(r, "C12_XT_REMOTE_HK") == PASS
                          and _state(r, "C13_TDX_LOCAL_HK") == PASS
                          and "collect_stop" not in r["root_cause"]["by_cause"]))

    def _tdx_behind_remote(s):
        _consumer_stale(s, "US")
        s["tdx_local"]["US"]["asof"] = old12

    case("tdx_break_layer_recorded", _tdx_behind_remote, "DEGRADED",
         ["C13_TDX_LOCAL_US"],
         extra=lambda r: ("tdx_local_break" in
                          r["root_cause"]["by_market"].get("US", {}).get("layers", [])))

    # ★2026-11-16 盘中补跑实证：CN 比盘前基准超前时，不许写成「落后」FAIL
    def _cn_ahead(s):
        s["markets"]["CN"]["asof"] = today.strftime("%Y%m%d")
    case("cn_ahead_of_basis_is_pending_not_fake_red", _cn_ahead,
         "BLOCK", [],
         extra=lambda r: (_state(r, "C3_CN_ASOF") == PENDING
                          and "C3_CN_ASOF" not in r["fail_ids"]
                          and "C3_CN_ASOF" in r["pending_ids"]))

    # ---- C14 策略源层判据用例 ----
    old12b = (today - timedelta(days=12)).strftime("%Y%m%d")

    def _src_stale(s):
        s["strategy_sources"]["sources"]["strong"]["asof"] = old12b
    case("strategy_source_stale_caught", _src_stale, "DEGRADED",
         ["C14_SRC_STRONG"],
         extra=lambda r: (_state(r, "C14_SRC_STRONG") == FAIL
                          and _state(r, "C14_SRC_WEAK") == PASS))

    def _src_missing(s):
        r = s["strategy_sources"]["sources"]["chanlun"]
        r.update(asof=None, evaluated=False, error="missing_file")
    case("strategy_source_missing_is_pending_not_green", _src_missing,
         "INCOMPLETE", [],
         extra=lambda r: (_state(r, "C14_SRC_CHANLUN") == PENDING
                          and "C14_SRC_CHANLUN" in r["pending_ids"]
                          and "C14_SRC_CHANLUN" not in r["fail_ids"]))

    def _snap_misaligned(s):
        s["strategy_sources"]["snapshot"]["asof"] = today.strftime("%Y%m%d")
    case("premarket_snapshot_day_misaligned_caught", _snap_misaligned,
         "DEGRADED", ["C14_SNAP_ALIGN"],
         extra=lambda r: _state(r, "C14_SNAP_ALIGN") == FAIL)

    case("all_strategy_sources_fresh_pass", lambda s: None, "READY", [],
         extra=lambda r: all(_state(r, "C14_SRC_" + sid.upper()) == PASS
                             for sid in STRATEGY_SOURCES)
         and _state(r, "C14_SNAP_ALIGN") == PASS)

    case("strategy_red_not_merged_into_market_root_cause", _src_stale,
         "DEGRADED", ["C14_SRC_STRONG"],
         extra=lambda r: r["root_cause"]["by_cause"] == {}
         and r["root_cause"]["by_market"] == {})

    def _minute_info(s):
        s["strategy_sources"]["minute"] = {
            "day": today.strftime("%Y%m%d"), "n_files": 22,
            "first_mtime": "late", "decision_time": "09:35:00"}
    case("minute_pricing_is_info_not_a_check", _minute_info, "READY", [],
         extra=lambda r: not any(c["id"].startswith("C14_MIN")
                                 for c in r["checks"]))

    passed = sum(1 for c in cases if c["ok"])
    return {"self_test": "premarket_data_gate", "passed": passed,
            "total": len(cases), "all_ok": passed == len(cases), "cases": cases}


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description="盘前数据闸门（只读体检）")
    ap.add_argument("--no-signals", action="store_true", help="跳过 _collect_signals")
    ap.add_argument("--mirror-sample", type=int, default=0, help="镜像抽样数，0=全量")
    ap.add_argument("--json", action="store_true", help="stdout 只输出 JSON")
    ap.add_argument("--self-test", action="store_true", help="跑判据 falsifier，不连库")
    ap.add_argument("--no-write", action="store_true", help="不落盘回执（纯预跑）")
    ap.add_argument("--no-remote", action="store_true",
                    help="跳过 C12/C13（远端不可达时应急；判据会转 PENDING，不许假绿）")
    args = ap.parse_args(argv)

    if args.self_test:
        r = self_test()
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["all_ok"] else 1

    try:
        snap = collect(args)
        verdict = evaluate(snap)
    except Exception as e:
        err = {"verdict": "ERROR", "error": repr(e),
               "tb_tail": traceback.format_exc()[-600:]}
        print(json.dumps(err, ensure_ascii=False, indent=2))
        return 4

    receipt = {
        "probe": "premarket_data_gate",
        "date": date.today().isoformat(),
        "checked_at": snap["checked_at"],
        "verdict": verdict,
        "snapshot": snap,
    }
    if not args.no_write:
        try:
            os.makedirs(REPORT_DIR, exist_ok=True)
            stamp = date.today().strftime("%Y%m%d")
            p1 = os.path.join(REPORT_DIR, "premarket_data_gate_%s.json" % stamp)
            for p in (p1, os.path.join(REPORT_DIR, "latest.json")):
                with open(p, "w", encoding="utf-8") as fh:
                    json.dump(receipt, fh, ensure_ascii=False, indent=2, default=str)
            receipt["receipt_paths"] = [p1, os.path.join(REPORT_DIR, "latest.json")]
        except Exception as e:
            receipt["receipt_error"] = repr(e)

    if args.json:
        print(json.dumps(receipt, ensure_ascii=False, indent=2, default=str))
    else:
        v = verdict
        print("VERDICT %s | PASS=%d FAIL=%d PENDING=%d"
              % (v["verdict"], v["pass"], v["fail"], v["pending"]))
        print("EXPECTED_CN_ASOF %s" % v["expected_cn_asof"])
        print("UPSTREAM_DOWN %s"
              % json.dumps(v["upstream_down"], ensure_ascii=False, default=str))
        print("ROOT_CAUSE_BY_CAUSE %s"
              % json.dumps(v["root_cause"]["by_cause"], ensure_ascii=False, default=str))
        print("ROOT_CAUSE_DETAIL %s"
              % json.dumps(v["root_cause"]["by_market"], ensure_ascii=False, default=str))
        print("C12_REMOTE_ASOF %s" % json.dumps(
            {k: {"asof": x.get("asof"), "reachable": x.get("reachable"),
                 "error": x.get("error")}
             for k, x in (snap.get("xt_remote") or {}).items()},
            ensure_ascii=False, default=str))
        print("C13_TDX_ASOF %s" % json.dumps(
            {k: {"asof": x.get("asof"), "window": x.get("window"),
                 "n_files": x.get("n_files"), "error": x.get("error")}
             for k, x in (snap.get("tdx_local") or {}).items()},
            ensure_ascii=False, default=str))
        print("C14_STRATEGY_ASOF %s" % json.dumps(
            {k: {"asof": x.get("asof"), "from": x.get("asof_from"),
                 "evaluated": x.get("evaluated"), "error": x.get("error")}
             for k, x in ((snap.get("strategy_sources") or {}).get("sources") or {}).items()},
            ensure_ascii=False, default=str))
        print("C14_SNAPSHOT %s" % json.dumps(
            (snap.get("strategy_sources") or {}).get("snapshot") or {},
            ensure_ascii=False, default=str))
        print("C14_MINUTE_INFO %s" % json.dumps(
            (snap.get("strategy_sources") or {}).get("minute") or {},
            ensure_ascii=False, default=str))
        print("FAIL_IDS %s" % json.dumps(v["fail_ids"], ensure_ascii=False))
        print("PENDING_IDS %s" % json.dumps(v["pending_ids"], ensure_ascii=False))
        for c in v["checks"]:
            if c["state"] != PASS:
                print("  [%s] %s :: %s" % (c["state"], c["id"], c["detail"]))
        print("NOTE %s" % v["note"])
        if receipt.get("receipt_paths"):
            print("RECEIPT %s" % receipt["receipt_paths"][1])
    return RC.get(verdict["verdict"], 3)


if __name__ == "__main__":
    raise SystemExit(main())
