# -*- coding: utf-8 -*-
"""契约体检 —— 按 data_contracts 的容差逐表核新鲜度，红项归因到「谁的问题」。

与已有的 data_health.py 分工（别混）
------------------------------------
  data_health.py        : 存量盘点（文件在不在、列对不对、完整性）。980 行，10-30 写，
                          覆盖 12 个 datamart 别名，容差全局写死 1/3 天，
                          **没有任何板块表**，且从未接过流水线/告警。
                          本次事故正是从它的覆盖缝里漏掉的。
  contract_health.py    : 契约体检（本文件）。覆盖数据湖全部表，容差按表定制
                          （季度财务 130 天 vs 日频 1 天），带责任方与下游消费方。

状态词表（分清楚才不会毁掉报警可信度）
--------------------------------------
  ok          容差内
  late        超容差 1~2 个交易日
  dead        超容差 ≥3 个交易日           ← 该报警
  absent      目录无分片，表从未落地        ← 该报警（登记了却没数据）
  reader_gap  有数据但读取层日期列读不出    ← 该报警（消费者静默拿到空）
  n/a         维度/字典表，无日期概念       ← 不报警
  unknown     算不出（日历缺失等）

判据（硬约束）
--------------
  · 只认「表内业务日期 asof」和「上游行数」，不认 rc、不认 mtime。
  · 落后按【交易日】算。
  · 快路径只读末两片的日期列（0.03s/表）；只有疑似红项才全片复核。

用法
----
  python contract_health.py                  # 体检并打印
  python contract_health.py --probe           # 红项探测上游：断供还是我们漏取
  python contract_health.py --all             # 打印全部表
  python contract_health.py --only ts_daily,tdx_sector_daily
  python contract_health.py --refresh-consumers
  python contract_health.py --strict          # 有 dead 项时退出码 2

退出码：0 = 跑完（红绿都算跑完）；1 = 体检自身崩溃；2 = --strict 且有 dead。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import data_contracts as DC  # noqa: E402

REPORTS = os.path.join(HERE, "reports")
MANIFEST = os.path.join(HERE, "data", "tdx", "_manifest.json")
SQLITE_DB = os.path.join(HERE, "data", "tdx", "tdx_info.db")
UPSTREAM = "http://rookie.xtcloud-tech.com:48088"

def _api_key():
    """TDX 服务 API Key（2026-11-16 起服务端 auth_mode=enforce，无 Key 一律 401）。

    来源：环境变量 TDX_API_KEY > 向上找到的 .env.local（已 gitignore）。
    缺 Key 立刻抛错 —— 不让请求静默 401 后被当成「没有数据」。
    """
    k = (os.environ.get("TDX_API_KEY") or "").strip()
    if k:
        return k
    d = os.path.dirname(os.path.abspath(__file__))
    for _ in range(6):
        f = os.path.join(d, ".env.local")
        if os.path.isfile(f):
            try:
                with open(f, encoding="utf-8-sig") as fh:
                    for raw in fh:
                        raw = raw.strip()
                        if raw.startswith("TDX_API_KEY="):
                            v = raw.split("=", 1)[1].strip().strip('"').strip("'")
                            if v:
                                return v
            except OSError:
                pass
            # 不 break：本层没有该键就继续向上（就近优先）
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    raise RuntimeError(
        "未配置 TDX_API_KEY —— 2026-11-16 起 TDX 服务强制鉴权。"
        "请在环境变量或仓库根 .env.local 设置 TDX_API_KEY=<tdx_...>")

CONS_CACHE = os.path.join(HERE, "reports", "_consumers_cache.json")
SKIP_DIRS = ("__pycache__", ".git", "data", "reports", "h5_daily",
             "node_modules", ".workbuddy", "logs")
_DATE_KEYS = ("trade_date", "cal_date", "end_date", "ann_date", "notice_date",
              "pub_date", "date", "datetime", "time", "pub_time", "ipo_date",
              "surv_date", "week_date", "break_time")
_TBL_RE = re.compile(r"\b((?:ts|tdx|stock|dknife)_[a-z0-9_]+)\b")


# ── 日期归一：兼容 '20261022' / '2026-10-23 13:48:00' / 月频 '2026-10' ──
def _norm(v):
    s = str(v)
    if len(s) >= 10 and s[4] == "-":
        s = s[:10].replace("-", "")
    else:
        s = s[:8]
    if len(s) == 8 and s.isdigit():
        return s
    # 月频/季频：'2026-10'、'202610' 一律补成当月 1 号。
    # 踩过：ts_cn_cpi 的日期列是 month（值 '2026-10'），_norm 只认 8 位数字，
    # 于是整表 asof 算成空 → 被判 absent → 再被归因成「账实不符」，一次误报 14 张。
    t = str(v).strip()
    if len(t) >= 7 and t[4] == "-" and t[:4].isdigit() and t[5:7].isdigit():
        return t[:4] + t[5:7] + "01"
    if len(t) == 6 and t.isdigit():
        return t + "01"
    return None


def _schema(tbl):
    import pyarrow.parquet as pq
    import tdx_read as T
    parts = T._parts(tbl)
    if not parts:
        return None
    try:
        return list(pq.read_schema(str(parts[0])).names)
    except Exception:
        return None


def _resolve_dcol(tbl, cols):
    """定这张表该用哪一列当业务日期。返回 (列名|None, 是否读取层原始猜错)。"""
    import tdx_read as T
    if not cols:
        return None, False
    hint = DC.DATE_COL_HINT.get(tbl)
    guessed = T.date_col_of(tbl)
    if hint and hint in cols:
        return hint, (hint != guessed)
    if guessed in cols:
        return guessed, False
    for k in _DATE_KEYS:
        if k in cols:
            return k, True
    return None, False


def _fast_asof(tbl, dcol):
    """只读末两片的日期列。实测末片 max == 全片 max（ts_daily 0.03s vs 6.05s）。"""
    import pandas as pd
    import tdx_read as T
    parts = [str(x) for x in T._parts(tbl)]
    if not parts or not dcol:
        return None
    for p in parts[-2:][::-1]:
        try:
            s = pd.read_parquet(p, columns=[dcol])[dcol].astype(str)
        except Exception:
            continue
        vals = [v for v in (_norm(x) for x in s) if v]
        if vals:
            return max(vals)
    return None


def _meta_asof(tbl, dcol):
    """从 parquet 页脚的 row-group statistics 取全表最大日期 —— 只读 footer，不读数据。

    为什么必须换成这个（2026-11-12 复核计划任务队列时发现）
    ------------------------------------------------------
    分片【不按日期排序】：远端会把新行 append 进旧分片。原来的快路径只读末两片，
    于是 ts_fund_portfolio 被算成 asof=2020-08-31（真实 2026-06-30）、
    ts_stk_week_month_adj 算成 1995-02-10（真实 2026-10-31），滞后 1500+ 交易日，
    全被误判成 dead，还差点让自愈 Agent 去拉一堆根本没缺的数据。
    大表又因为"全片复核太慢"被跳过 —— 两头都不准。

    页脚统计里有每个 row-group 每列的 min/max，是写入时算好的，
    实测 5 张大表各 0.01~0.05s；比"读末两片"还快，且覆盖全部分片。
    """
    import pyarrow.parquet as pq
    import tdx_read as T
    best = None
    for p in T._parts(tbl):
        try:
            pf = pq.ParquetFile(str(p))
            cols = pf.schema_arrow.names
            if dcol not in cols:
                continue
            j = cols.index(dcol)
            md = pf.metadata
            for i in range(md.num_row_groups):
                st = md.row_group(i).column(j).statistics
                if not st or st.max is None:
                    continue
                v = st.max.decode("utf-8", "replace") if isinstance(st.max, bytes) \
                    else str(st.max)
                n = _norm(v)
                if n and (best is None or n > best):
                    best = n
        except Exception:
            continue
    return best


def _full_asof(tbl, dcol):
    import pandas as pd
    import tdx_read as T
    best = None
    for p in [str(x) for x in T._parts(tbl)]:
        try:
            s = pd.read_parquet(p, columns=[dcol])[dcol].astype(str)
        except Exception:
            continue
        for v in (_norm(x) for x in s):
            if v and (best is None or v > best):
                best = v
    return best


def _shrink(tbl, dcol, day):
    """asof 当天的行数只剩历史中位的一半以下 = 数据萎缩（假绿）。

    为什么必须有这条（2026-11-12 实证）
    ----------------------------------
    tdx_sector_daily 不是 10-22 突然停的。**10-13 起每天只剩 3 行**（此前 1119 行），
    上游每天照常写入、_fetched_at 一直很新、日期一直在前走。所有只看
    「最后日期 / 有没有新行 / rc」的检查全部通过 —— 一道防线都没响。
    真实缺口是 21 个交易日，表面上只缺 14 个，前面 8 天里有 3 个板块在「陪着走」。

    判据：**asof 那一天**的行数 / 末片各日行数中位数。低于 50% 报警。
    · 必须按 asof 取，不能取末片 max：分片不按日期排序，末片最大日期
      可能是 2021 年某天（ts_top10_floatholders 就这么误报过）。
    · asof 不在末片里就放弃判断（宁可漏报，不可误报）。
    · 门槛 med>=10 排除「一天一行」的表（宏观/日历）。
    · **asof 是非交易日（周六/周日）直接跳过**（2026-11-23 加）：
      周末业务量天然只有工作日零头，按「< 中位 50%」必误报。实测三张
      sqlite 表同时因周日误报，parquet 表同理。宁可漏报，不可误报。
    """
    import pandas as pd
    import tdx_read as T
    # 2026-11-23：非交易日不判 shrink
    try:
        import datetime as _dt2

        if _dt2.datetime.strptime(str(day), "%Y%m%d").weekday() >= 5:
            return None
    except (ValueError, TypeError):
        pass
    parts = [str(x) for x in T._parts(tbl)]
    if not parts or not dcol or not day:
        return None
    try:
        # 分片不按日期排序，asof 那天可能不在最后一片里（_fast_asof 也是读末两片
        # 才拿到的），所以末两片都试一遍。
        s = None
        for p in parts[-2:][::-1]:
            try:
                t = pd.read_parquet(p, columns=[dcol])[dcol].astype(str).map(_norm)
            except Exception:
                continue
            if day in t.dropna().values:
                s = t
                break
        if s is None:
            return None
    except Exception:
        return None
    v = s.dropna().value_counts()
    if len(v) < 5 or day not in v.index:
        return None
    med = float(v.median())
    if med < 10:
        return None
    rows = int(v[day])
    ratio = round(rows / med, 3)
    return {"day": day, "rows": rows, "median": int(med), "ratio": ratio,
            "shrunk": ratio < 0.5}


# ── SQLite 后端：新闻三表不在 parquet 分片里 ─────────────────────────────
# 2026-11-12 实证（挂计划任务前复核消费方式时挖出来的）：
#   stock_news / stock_notice / stock_report 由 tdx_sync.sync_sqlite_table 写进
#   data/tdx/tdx_info.db（289MB，41万/22万/15万行，数据到 11-10），根本没有
#   data/tdx/<表>/*.parquet 目录。体检器只找 parquet，把它们判成 absent，
#   再归因成「账实不符」，差点让 heal_agent 去重置账本全量重拉 ——
#   而那三张表在 SQLite 里【没有主键】，INSERT OR IGNORE 不去重，
#   整份重拉等于把每张表复制一遍。判据错 → 修法跟着错 → 自动执行就是事故。
# 所以：数据在哪就按哪读，不能只认一种存储形态。
_SQL_TBLS = None


def _sqlite_tables():
    """只读打开，从 sqlite_master 取真实表名集合（不写死名单）。"""
    global _SQL_TBLS
    if _SQL_TBLS is None:
        found = set()
        try:
            uri = "file:%s?mode=ro" % SQLITE_DB.replace("\\", "/")
            c = sqlite3.connect(uri, uri=True, timeout=5)
            found = {r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            c.close()
        except Exception:
            pass
        _SQL_TBLS = found
    return _SQL_TBLS


def _sqlite_schema(tbl):
    try:
        uri = "file:%s?mode=ro" % SQLITE_DB.replace("\\", "/")
        c = sqlite3.connect(uri, uri=True, timeout=5)
        cols = [r[1] for r in c.execute("PRAGMA table_info(%s)" % tbl)]
        n = c.execute("SELECT COUNT(*) FROM %s" % tbl).fetchone()[0]
        c.close()
        return cols, n
    except Exception:
        return None, 0


def _sqlite_asof(tbl, dcol):
    """SQLite 里全表 MAX(日期列)：SQL 聚合，几十万行也是毫秒级，不用快路径。"""
    try:
        uri = "file:%s?mode=ro" % SQLITE_DB.replace("\\", "/")
        c = sqlite3.connect(uri, uri=True, timeout=5)
        v = c.execute("SELECT MAX(%s) FROM %s" % (dcol, tbl)).fetchone()[0]
        c.close()
        return _norm(v)
    except Exception:
        return None


def _sqlite_shrink(tbl, dcol, day):
    """按日聚合行数，判「日期在走但行数塌了」。口径与 parquet 版一致。

    盘中误报防护（2026-11-12 实证）：asof 是【今天】且现在还没到 19:00 时，
    上游仍在往当天写数据，行数塌是正常盘中态 —— tdx_sync 白天补拉后
    stock_news 11-12 只有 126 行（前日全天 631），被判 shrink。
    19:10 的夜间体检不受影响；只有白天手工跑才会碰到这条路。

    周末误报防护（2026-11-23 实证）：asof 落在周六/周日时，新闻/公告/研报
    的当日条数天然只有工作日的零头，按「< 中位 50%」必判 shrink —— 但那是
    正常业务节奏，不是数据萎缩。实测三张表同时误报：
      stock_news   11-20 周五 726 行 → 11-21 周六 85 → 11-22 周日 52
      stock_notice 11-20 周五 1217   → 11-22 周日 2
      stock_report 11-20 周五 17     → 11-22 周日 13
    所以 asof 是非交易日时直接跳过本判据（宁可漏报，不可误报）。
    """
    try:
        import datetime as _dt
        n = _dt.datetime.now()
        today = n.strftime("%Y%m%d")
        if day == today and (n.hour, n.minute) < (19, 0):
            return None          # 当天还没写完，判不得
        # 2026-11-23：asof 是非交易日（周六/周日）→ 不判 shrink。
        # 只做周末判断，不做节假日表：漏报方向更安全（宁可漏报，不可误报）。
        try:
            d = _dt.datetime.strptime(str(day), "%Y%m%d")
            if d.weekday() >= 5:
                return None
        except (ValueError, TypeError):
            pass
    except Exception:
        pass
    try:
        uri = "file:%s?mode=ro" % SQLITE_DB.replace("\\", "/")
        c = sqlite3.connect(uri, uri=True, timeout=5)
        rows = c.execute(
            "SELECT %s AS d, COUNT(*) FROM %s GROUP BY d ORDER BY d DESC LIMIT 40"
            % (dcol, tbl)).fetchall()
        c.close()
    except Exception:
        return None
    vals = {_norm(d): int(cnt) for d, cnt in rows if _norm(d)}
    if len(vals) < 5:
        return None
    import statistics
    med = statistics.median(vals.values())
    if med < 10 or day not in vals:
        return None
    cnt = vals[day]
    return {"day": day, "rows": cnt, "median": int(med),
            "ratio": round(cnt / med, 3), "shrunk": cnt / med < 0.5,
            "backend": "sqlite"}



# ── 上游探针 ─────────────────────────────────────────────
_UP_CACHE = os.path.join(REPORTS, "_upstream_cache.json")
_UP_TTL = 1800


def _up_load():
    try:
        return json.load(open(_UP_CACHE, encoding="utf-8"))
    except Exception:
        return {}


def _up_save(c):
    try:
        os.makedirs(REPORTS, exist_ok=True)
        with open(_UP_CACHE, "w", encoding="utf-8") as f:
            json.dump(c, f, ensure_ascii=False)
    except Exception:
        pass


def _upstream(tbl, timeout=12, use_cache=True):
    """探上游：拿到「上游这批数据的最新业务日」。

    判据为什么是这个（2026-11-12 踩过两次）
    ----------------------------------------
    ① 上游**有** `_fetched_at`，但它是最后一列、列数逐表不同，且并非每张表都有
       （ts_rt_min / tdx_sector_daily 9 列 → row[8] 恰好对；ts_daily 12 列 →
       row[8] 是业务列；ts_index_weekly / ts_hs_const 干脆没这列）。早先硬编码
       row[8] 在 9 列表上碰巧是对的，换张表就取到业务值、看着仍像时间戳。
       更根本的是：**投喂时间答不了「数据到哪天」**。tdx_sector_daily 从 10-13
       起每天只写 3 行，`_fetched_at` 天天很新，实质已经断供。
       （2026-11-12 复核更正：此前写成「上游不返回该列」是以偏概全，别再沿用。）
    ② 用 total 差判「我方漏取」也不可靠：历史上漏过的量会永久差着，
       tdx_sector_daily 上游 374 万 vs 本地 361 万，差 12 万看着像我们的错，
       实际是上游 10-22 就停了 —— 差异是长期漏取的存量，不是当下的缺口。
    ③ 唯一可靠的问法：**上游这批数据 date_col 的首行值**（实测倒序）。
       ts_daily 首行 20261111（=基准日）、tdx_sector_daily 首行 20261022
       （=断供日）、ts_rt_min 首行 当天 10:59（还活着）—— 一目了然。
    """
    c = _up_load() if use_cache else {}
    hit = c.get(tbl)
    if hit and time.time() - hit.get("t", 0) < _UP_TTL:
        return hit["d"]

    url = "%s/api/data/table/%s?%s" % (
        UPSTREAM, tbl, urllib.parse.urlencode({"limit": 1, "offset": 0}))
    req = urllib.request.Request(url, headers={"User-Agent": "contract-health/1.0",
                                       "X-API-Key": _api_key()})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        out = ({"missing": True} if e.code in (400, 404)
               else {"err": "HTTP %s" % e.code})
        c[tbl] = {"t": time.time(), "d": out}
        _up_save(c)
        return out
    except Exception as e:
        return {"err": str(e)[:80]}          # 网络问题不缓存，下次重试

    cols = d.get("columns") or []
    dcol = d.get("date_col")
    if dcol not in cols:
        dcol = DC.DATE_COL_HINT.get(tbl) or next(
            (k for k in _DATE_KEYS if k in cols), None)
    row = (d.get("rows") or [None])[0]
    first = None
    if isinstance(row, list) and dcol in cols:
        first = _norm(row[cols.index(dcol)])
    out = {"total": d.get("total"), "date_col": dcol, "first": first,
           "name_cn": d.get("name_cn"), "n_cols": len(cols)}
    c[tbl] = {"t": time.time(), "d": out}
    _up_save(c)
    return out


CAUSES = ("our_gap", "upstream_dead", "upstream_frozen",
          "local_built", "no_upstream_table", "ledger_mismatch",
          "upstream_snapshot")


def attribute(rec, open_days=None, base=None):
    """归因：四种结论修法完全相反，混在一起就是「天天报警天天没人能动」。

      our_gap            上游比我们新        → 自己补拉
      upstream_dead      上游和我们一样停在同一天 → 上游断供，等或切源
      upstream_frozen    上游自己停在 >130 交易日前 → 存量冻结，不该报警
      local_built        上游没这张表但本地有分片 → 本方自建表，设计如此
      no_upstream_table  上游没这张表且本地也没分片 → 契约写错了，改名单
      ledger_mismatch    manifest 记账有量、实际无分片 → 账实不符，先修账
    """
    u = _upstream(rec["table"])
    rec["upstream"] = u

    if u.get("missing"):
        # 上游没这张表：本地有分片的是自建表（tdx_*/ts_emotion_* 等），
        # 本地也没分片的才是契约写错了表名（ts_limit_list_d 判例）。
        local = rec.get("rows") or 0
        rec["cause"] = "local_built" if local > 0 else "no_upstream_table"
        return rec
    if u.get("err") and u.get("total") is None:
        rec["cause"] = "upstream_unreachable"
        return rec

    if rec["status"] == "absent" and (rec.get("rows") or 0) > 0:
        rec["cause"] = "ledger_mismatch"
        return rec

    up_first = u.get("first")
    rec["upstream_asof"] = up_first
    local_asof = rec.get("asof")
    up_lag = (DC.lag_in_trade_days(open_days, up_first, base)
              if (up_first and open_days and base) else None)
    rec["upstream_lag"] = up_lag

    if not (up_first and local_asof):
        # 2026-11-23：上游 **first 拿不到** 不等于「无从判断」。
        # ts_hs_const（陆股通成分变动）的上游 `in_date` 字段回空，
        # up_first=None → 老逻辑直接判 unknown，于是：
        #   · 本地 823 行 vs 上游 823 行（完全一致）
        #   · 表被标 dead、lag=1669，进了 strict 的「我方待修」
        # 但那张表的设计就是「事件/存量表，只在发生时才写行」——
        # 最后一次成分变动是 2019-12-27，之后没有新行是正常的。
        # 所以：日期拿不到时，**先看行数**。行数持平/更多 → no_gap。
        _lr0 = rec.get("rows") or 0
        _ut0 = u.get("total") or 0
        if _ut0 and _lr0 >= _ut0:
            rec["cause"] = "no_gap"
            rec["cause_note"] = (
                "上游日期字段为空（%s），但行数本地 %s ≥ 上游 %s，无缺口"
                % (rec.get("date_col") or "?", format(_lr0, ","), format(_ut0, ",")))
            return rec
        rec["cause"] = "unknown"
        return rec

    # ── 两个前置例外（2026-11-23 实测补充）────────────────────────────────
    #
    # 例外一：**行数已持平或更多** → 不是缺口。
    #   ts_new_share：本地 2074 行 / 上游 2074 行，只因为 asof 不同就被判
    #   our_gap「自己补拉」——补拉什么？行数已经一样了。这种差异是同一份
    #   数据的不同快照，不是缺失。判 no_gap。
    _local_rows = rec.get("rows") or 0
    _up_total = u.get("total") or 0
    if _up_total and _local_rows >= _up_total:
        rec["cause"] = "no_gap"
        rec["cause_note"] = "本地行数 %s ≥ 上游 %s，无缺口" % (
            format(_local_rows, ","), format(_up_total, ","))
        return rec

    # 例外二：**上游是当日快照形态** → 本地主仓是历史归档，两者定位不同。
    #   ts_rt_min：上游 8762 万行、first=今天（当日实时快照，每天重置）；
    #   本地 ts_rt_min 是 10-23 的历史切片。而真正消费实时的
    #   paper_trade.py 读的是 ts_rt_min_roll（滚动仓，今天 09:35–15:00
    #   一直在写）。按 asof 对比必然判 our_gap，但那是口径错配不是缺口。
    #   判据：上游 first 就是最近 3 天内，且上游行数 ≥ 本地 50 倍。
    try:
        import datetime as _dtx

        _uf = _dtx.datetime.strptime(str(up_first), "%Y%m%d")
        _fresh = (_dtx.datetime.now() - _uf).days <= 3
        _ratio = (_up_total / _local_rows) if _local_rows else 0
        if _fresh and _ratio >= 50:
            rec["cause"] = "upstream_snapshot"
            rec["cause_note"] = (
                "上游是当日快照（%s，%s 行）而非历史累积；本地主仓 %s 行是归档。"
                "实时消费走 *_roll 滚动仓，不是缺口"
                % (up_first, format(_up_total, ","), format(_local_rows, ",")))
            return rec
    except (ValueError, TypeError):
        pass

    # 判据只有一条主线：**上游和本地谁更新**。
    # 早先按「上游是否到基准日」判，把「上游到 10-31、本地停在 1995」判成了断供，
    # 实际是本地二十年没拉（ts_stk_week_month_adj 判例）。
    if up_first > local_asof:
        rec["cause"] = "our_gap"          # 上游比我们新 → 自己补拉
        return rec

    # 上游不比我们新：看【双方一起停在哪】
    if up_lag is not None and up_lag > 130 and (rec.get("lag") or 0) > 130:
        rec["cause"] = "upstream_frozen"  # 双方都停在很久以前 = 一次性快照
    elif up_lag is not None and up_lag > 3:
        rec["cause"] = "upstream_dead"    # 一起停在最近某天 = 上游断供
    else:
        rec["cause"] = "no_gap"           # 上游也没更多数据（本地略新或持平）
    return rec


# ── 下游消费方（正则一次扫完 + 缓存）──────────────────────────────────
def build_consumers(tables, refresh=False, ttl=7 * 86400):
    """返回 {表: [py 文件]}。

    缓存必须覆盖【全部表】：曾因为只用一个 2 张表的子集调用把缓存覆盖了，
    导致后续全量体检的「下游消费方」全是 0，而这一列正是判断影响面的依据。
    所以缓存带 scope，请求的表不在 scope 内就重扫全量。
    """
    want = set(tables)
    try:
        _man = json.load(open(MANIFEST, encoding="utf-8"))
        # manifest 两种形态：旧版 {"tables": {...}}；现网是顶层直接映射。
        # 只读 .get("tables") 会让 all_tables 恒空，缓存 scope 退化成子集。
        all_tables = set((_man.get("tables") or _man).keys())
    except Exception:
        all_tables = set(want)
    if not refresh and os.path.exists(CONS_CACHE):
        try:
            c = json.load(open(CONS_CACHE, encoding="utf-8"))
            scope = set(c.get("scope") or [])
            if time.time() - c.get("t", 0) < ttl and want <= scope:
                m = c.get("m") or {}
                return {t: m.get(t, []) for t in want}
        except Exception:
            pass
    hits = {t: [] for t in all_tables | want}
    roots = [HERE, os.path.join(HERE, "..", "portal")]
    seen = set()
    for base in roots:
        base = os.path.abspath(base)
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for fn in files:
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(root, fn)
                if path in seen:
                    continue
                seen.add(path)
                try:
                    txt = open(path, encoding="utf-8", errors="ignore").read()
                except Exception:
                    continue
                for name in set(_TBL_RE.findall(txt)):
                    if name in hits:
                        hits[name].append(os.path.relpath(path, HERE))
    try:
        json.dump({"t": time.time(), "scope": sorted(hits), "m": hits},
                  open(CONS_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    except Exception:
        pass
    return {t: hits.get(t, []) for t in want}


# ── 主流程 ────────────────────────────────────────────────────────────
def check(probe=True, only=None, now=None, refresh_consumers=False):
    now = now or dt.datetime.now()
    t0 = time.time()

    open_days = DC.load_open_days()
    cd = DC.closed_days(open_days, now)
    base = cd[0] if cd else None

    man = json.load(open(MANIFEST, encoding="utf-8"))
    entries = man.get("tables") or man
    tables = sorted(entries.keys())
    if only:
        keep = {x.strip() for x in only.split(",") if x.strip()}
        tables = [t for t in tables if t in keep]

    cons = build_consumers(tables, refresh=refresh_consumers)

    def _one(tbl):
        c = DC.contract(tbl)
        sqlite = tbl in _sqlite_tables()
        sql_cols, sql_rows = _sqlite_schema(tbl) if sqlite else (None, 0)
        cols = sql_cols if sqlite else _schema(tbl)
        rec = {"table": tbl, "cn": c["cn"], "want": base, "allowed": c["lag"],
               "tier": c["tier"], "review": c["review"], "owner": c["owner"],
               "active_fetch": c["active_fetch"], "why": c["why"],
               "storage": "sqlite" if sqlite else "parquet",
               "rows": entries.get(tbl, {}).get("rows"),
               "n_consumers": len(cons.get(tbl, [])),
               "consumers": cons.get(tbl, [])[:6]}
        if sqlite and cols:
            # 账本记的是"累计拉过多少行"，SQLite 里是实际行数 ——
            # 滚动窗口下两者会差很远，row 数一律以库里实测为准。
            rec["rows"] = sql_rows

        if c["tier"] == "GHOST":
            # 上游确认无此表：报 dead/absent 都是噪音，要报「契约错」
            rec.update({"asof": None, "lag": None, "status": "contract_bug",
                        "date_col": None, "cause": "no_upstream_table",
                        "superseded_by": c["superseded_by"]})
            return rec
        if cols is None:
            rec.update({"asof": None, "lag": None, "status": "absent", "date_col": None})
            return rec
        dcol, mism = _resolve_dcol(tbl, cols)
        rec["date_col"] = dcol
        rec["reader_mismatch"] = mism
        if dcol is None:
            # 没有日期列：维度表算正常，其余是读取层无解
            rec.update({"asof": None, "lag": None,
                        "status": "n/a" if c["lag"] is None else "reader_gap"})
            return rec
        if c["lag"] is None:                      # 维度表：算 asof 只为展示
            rec.update({"asof": _fast_asof(tbl, dcol), "lag": None, "status": "n/a"})
            return rec

        # asof 优先读 parquet 页脚统计（覆盖全部分片、0.02s），SQLite 走 SQL 聚合。
        # 只在「页脚没统计」时才回落到旧的读末两片 + 贴边全扫路径。
        if sqlite:
            asof, rec["how"] = _sqlite_asof(tbl, dcol), "sql"
        else:
            asof = _meta_asof(tbl, dcol)
            rec["how"] = "meta" if asof is not None else "fast"
            if asof is None:
                asof = _fast_asof(tbl, dcol)
                lag0 = DC.lag_in_trade_days(open_days, asof, base)
                nrows = rec.get("rows") or 0
                edge = (lag0 is not None and c["lag"] + 2 < lag0 <= c["lag"] + 5)
                cheap = (lag0 is not None and lag0 > c["lag"] + 2
                         and nrows <= 2_000_000)
                if edge or cheap:
                    full = _full_asof(tbl, dcol)
                    if full and (asof is None or full > asof):
                        asof, rec["how"] = full, "full"
        lag = DC.lag_in_trade_days(open_days, asof, base)
        if asof is None:
            status = "absent"
        elif lag is None:
            status = "unknown"
        elif lag <= c["lag"]:
            status = "ok"
        elif lag <= c["lag"] + 2:
            status = "late"
        else:
            status = "dead"
        rec.update({"asof": asof, "lag": lag, "status": status})
        # 假绿探测：日期在走、行数塌了。只对「看着没问题」的表改状态，
        # 已经红的表也查一次，把萎缩起点挂上去（dead 的成因常常就是这个）。
        if status in ("ok", "late", "dead"):
            sh = (_sqlite_shrink(tbl, dcol, asof) if sqlite
                  else _shrink(tbl, dcol, asof))
            if sh:
                rec["shrink"] = sh
                if sh["shrunk"] and status in ("ok", "late"):
                    rec["was_status"] = status
                    rec["status"] = "shrink"
        return rec

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=8) as ex:
        rows = list(ex.map(_one, tables))

    if probe:
        todo = [r for r in rows if r["status"] in ALERT + ("late",)]
        # 上游探针是纯 I/O 等待（大表 count 慢），16 路比 8 路省一半时间
        with ThreadPoolExecutor(max_workers=16) as ex:
            list(ex.map(lambda r: attribute(r, open_days, base), todo))
        # 存量冻结：上游自己也早就不写了（落后 >130 交易日）、且没有下游依赖。
        # 这类表天天报 dead 的唯一效果是让报警慢性失效 —— 单列，不占报警额度。
        # 有下游消费的一律留在 dead（例如 tdx_sector_daily 有 37 个消费方）。
        for r in todo:
            if (r.get("cause") == "upstream_frozen" and r["n_consumers"] == 0
                    and r["status"] in ("dead", "absent")):
                r["was_status"] = r["status"]
                r["status"] = "frozen"
            elif r.get("cause") == "no_upstream_table":
                # 上游没这张表、本地也没分片 = 名单写错了，不该混在「数据没来」里
                r["was_status"] = r["status"]
                r["status"] = "contract_bug"
            elif r.get("cause") == "upstream_snapshot":
                # 2026-11-23：上游是当日快照（如 ts_rt_min），本地主仓是历史归档。
                # lag 大不等于我们缺——实时消费走 *_roll 滚动仓。单列，不占报警额度。
                r["was_status"] = r["status"]
                r["status"] = "snapshot"
            elif r.get("cause") == "no_gap" and r.get("status") in ("dead", "absent", "late"):
                # 2026-11-23：行数已持平或更多，只是 asof 不同（如 ts_new_share
                # 2074/2074）。lag 大不是因为缺数据，不该报 dead。
                r["was_status"] = r["status"]
                r["status"] = "ok"

    return {"run_at": now.strftime("%Y-%m-%d %H:%M:%S"), "base_asof": base,
            "n_tables": len(rows), "elapsed_s": round(time.time() - t0, 1),
            "counts": _counts(rows), "tables": rows}


def _counts(rows):
    c = {}
    for r in rows:
        c[r["status"]] = c.get(r["status"], 0) + 1
    return c


ALERT = ("contract_bug", "shrink", "dead", "absent", "reader_gap")


def _table(items):
    if not items:
        print("  （无）")
        return
    print("  %-22s %-9s %4s %4s %-5s %-24s %-22s %s"
          % ("表", "asof", "落后", "容差", "级", "负责方", "归因", "下游"))
    for r in items:
        up = r.get("upstream") or {}
        cause = r.get("cause") or r["status"]
        if up.get("total") is not None:
            cause += "(%s/%s)" % (up["total"], r["rows"])
        print("  %-22s %-9s %4s %4s %-5s %-24s %-22s %s"
              % (r["table"], r["asof"] or "-",
                 r["lag"] if r["lag"] is not None else "?", r["allowed"],
                 r["tier"], (r["owner"] or "")[:24], cause[:22], r["n_consumers"]))


def report(out, show_all=False):
    rows = out["tables"]
    print("契约体检 · %s   该到=%s   表数=%d   耗时=%.1fs"
          % (out["run_at"], out["base_asof"], out["n_tables"], out["elapsed_s"]))
    print("分布:", out["counts"])

    bug = [r for r in rows if r["status"] == "contract_bug"]
    if bug:
        print("\n【契约错误】%d 张（上游确认无此表 —— 不是数据没来，是名单写错了）:"
              % len(bug))
        for r in bug:
            print("  %-22s -> 应为 %-18s 负责方=%s" %
                  (r["table"], r.get("superseded_by") or "?", (r["owner"] or "")[:22]))

    bad = [r for r in rows if r["status"] in ALERT + ("late", "unknown")
           and r["status"] != "contract_bug"]
    # 分两段：近期断供（能定位到某次上游事故）vs 存量遗留（落后两个月以上）
    fresh = [r for r in bad if (r["lag"] is None) or r["lag"] <= 60]
    legacy = [r for r in bad if (r["lag"] is not None) and r["lag"] > 60]
    fresh.sort(key=lambda r: (ALERT.index(r["status"]) if r["status"] in ALERT else 9,
                              -(r["lag"] or 0)))
    print("\n【近期断供】%d 张（shrink=日期在走但行数塌了 / dead=超容差3交易日+ / "
          "absent=无分片 / reader_gap=读不出）:" % len(fresh))
    _table(fresh)
    if legacy:
        print("\n【存量遗留】%d 张（落后 60 个交易日以上，多为一次性快照表，未修）:"
              % len(legacy))
        _table(legacy)

    frozen = [r for r in rows if r["status"] == "frozen"]
    if frozen:
        print("\n【存量冻结】%d 张（上游自己也停在 >130 交易日前、且无下游 —— 只登记不报警）:"
              % len(frozen))
        print("  " + "、".join("%s(%s)" % (r["table"], r["asof"]) for r in frozen))

    if show_all:
        print("\n全部 %d 张:" % len(rows))
        for r in rows:
            print("  %-24s %-9s lag=%-6s 容差=%-5s %-10s 列=%s"
                  % (r["table"], r["asof"], r["lag"], r["allowed"],
                     r["status"], r.get("date_col")))

    passive = [r for r in rows if not r["active_fetch"] and r["n_consumers"] >= 1
               and r["status"] != "n/a"]
    passive.sort(key=lambda r: -r["n_consumers"])
    print("\n无主动拉取任务、却有下游消费的表 %d 张（新鲜完全靠上游喂）:" % len(passive))
    for r in passive[:12]:
        print("  %-22s asof=%-9s lag=%-4s 消费方%-3d %s"
              % (r["table"], r["asof"], r["lag"], r["n_consumers"],
                 ",".join(r["consumers"][:2])))


def audit_catalog(tables=None, out_path=None):
    """逐表对上游自证：这张表上游到底有没有、叫什么、日期列是什么。

    P0 必须全绿 —— 名单写错的代价是永远修不好。判例：ts_limit_list_d 上游 400、
    本地 part=0，被当「数据没来」挂了很久，实际是名字错了。
    """
    from concurrent.futures import ThreadPoolExecutor
    tables = tables or ([t for t, _cn, _l, _w in DC.P0] + sorted(DC.GHOST))

    def _one(t):
        u = _upstream(t)
        return {"table": t, "upstream": u,
                "ok": u.get("total") is not None,
                "name_cn": u.get("name_cn"), "date_col": u.get("date_col"),
                "local_date_col": DC.DATE_COL_HINT.get(t)}

    with ThreadPoolExecutor(max_workers=8) as ex:
        rows = list(ex.map(_one, tables))

    print("\n上游自证 · %d 张" % len(rows))
    print("  %-22s %-9s %-22s %-14s %s" % ("表", "上游", "中文名", "上游date_col", "本地hint"))
    for r in rows:
        u = r["upstream"]
        print("  %-22s %-9s %-22s %-14s %s"
              % (r["table"], "OK" if r["ok"] else ("无此表" if u.get("missing") else "探不通"),
                 (r["name_cn"] or "-")[:22], (r["date_col"] or "-"),
                 r["local_date_col"] or "-"))
    bad = [r for r in rows if not r["ok"]]
    if bad:
        print("\n上游对不上的 %d 张：%s" %
              (len(bad), "、".join(r["table"] for r in bad)))
    out_path = out_path or os.path.join(REPORTS, "catalog_audit.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"run_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "n": len(rows), "n_bad": len(bad), "tables": rows},
                  f, ensure_ascii=False, indent=1)
    print("JSON -> %s" % out_path)
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", default=True,
                    help="死项探上游归因（默认开）")
    ap.add_argument("--no-probe", dest="probe", action="store_false",
                    help="跳过上游探测，只做本地体检")
    ap.add_argument("--audit", action="store_true",
                    help="上游自证：P0 名单逐张核实（表存在性/中文名/日期列）")
    ap.add_argument("--json", default=os.path.join(REPORTS, "contract_health.json"))
    ap.add_argument("--only", default=None)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--refresh-consumers", action="store_true")
    args = ap.parse_args(argv)

    if args.audit:
        audit_catalog()

    out = check(probe=args.probe, only=args.only,
                refresh_consumers=args.refresh_consumers)
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    with open(args.json, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    report(out, show_all=args.all)
    print("\nJSON -> %s" % args.json)
    if args.strict:
        # 2026-11-23（用户确认）：strict 不再「有 dead 就红」，改为**按归因 + 按真实消费**判。
        #
        # 原判据 `counts["dead"] > 0 → return 2` 的问题：12 张 dead 里有 6 张
        # 是上游断供（等对方）、5 张是本地自建（本来就没上游）——这两类我们
        # **什么都做不了**，天天报红只会让报警慢性失效，真出「该拉没拉」时
        # 反而没人看。
        #
        # 两道收窄：
        #   ① 归因必须是**我们能处理的**：our_gap / contract_bug / unknown
        #      （upstream_dead / local_built / upstream_snapshot 不算）
        #   ② 必须**有真实业务消费**。「消费」要排除元数据类脚本——
        #      data_contracts.py / build_catalog.py / metadata_backfill.py /
        #      tdx_zero_done_audit.py / contract_health.py / 任何 test_*.py
        #      这些只是「登记、审计、体检、测试」，不是真在算东西。
        #      实测 16 张 unknown 里 15 张只被这类脚本引用，唯有 ts_hs_const
        #      被 pool_workbench2.py 真读——那两个性质完全不同。
        _OUR_PROBLEM = ("our_gap", "contract_bug", "unknown")
        _META_ONLY = (
            "data_contracts.py", "build_catalog.py", "metadata_backfill.py",
            "tdx_zero_done_audit.py", "contract_health.py", "heal_agent.py",
            "upstream_health.py", "data_integrity.py", "full_refresh_baseline.py",
            "build_history_backfill_plan.py", "build_history_runstore_candidate.py",
            "gen_registry_catalog.py", "data_health.py",
        )

        def _real_consumers(r):
            """排除元数据/测试/审计类，只留真实业务消费方。"""
            out_c = []
            for c in (r.get("consumers") or []):
                base = os.path.basename(str(c).replace("\\", "/"))
                if base in _META_ONLY:
                    continue
                if base.startswith("test_") or base.startswith("test"):
                    continue
                out_c.append(c)
            return out_c

        _blocking, _upstream, _meta_only = [], [], []
        for r in (out.get("tables") or []):
            if r.get("status") not in ("dead", "absent"):
                continue
            cause = r.get("cause") or "unknown"
            if cause in ("upstream_dead", "upstream_frozen"):
                _upstream.append(r)
                continue
            if cause not in _OUR_PROBLEM:
                continue  # local_built / upstream_snapshot / no_upstream_table
            real = _real_consumers(r)
            if real:
                r["_real_consumers"] = real
                _blocking.append(r)
            else:
                _meta_only.append(r)

        if _upstream:
            print("\n[strict] 上游侧 %d 张不进 strict（等上游，不阻塞）：%s"
                  % (len(_upstream),
                     ", ".join(r["table"] for r in _upstream[:6])
                     + (" …" if len(_upstream) > 6 else "")))
        if _meta_only:
            print("[strict] 仅元数据/测试引用 %d 张不进 strict（名单冗余，不是业务缺口）：%s"
                  % (len(_meta_only),
                     ", ".join(r["table"] for r in _meta_only[:8])
                     + (" …" if len(_meta_only) > 8 else "")))
        if _blocking:
            print("\n[strict] **我方待修 %d 张**（有真实消费方 + 归因在我方）：" % len(_blocking))
            for r in _blocking:
                print("  %-22s status=%-8s cause=%-16s tier=%-4s 消费方: %s"
                      % (r["table"], r["status"], r.get("cause"), r.get("tier"),
                         ", ".join(r["_real_consumers"][:3])))
            return 2
        print("\n[strict] 无我方待修项")
    return 0


if __name__ == "__main__":
    sys.exit(main())
