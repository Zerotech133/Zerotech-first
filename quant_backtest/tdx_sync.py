# -*- coding: utf-8 -*-
"""TDX-Trading 远端数据仓全量/增量同步器（断点续传）。

数据源：http://rookie.xtcloud-tech.com:48088（TDX-Trading 数据查询 API，
30 张表 · Tushare + akshare + 通达信采集，每日 17:00 增量更新）。

落库布局（与现有数据仓对齐）：
· K线/财务/板块等结构化表 → data/tdx/<table>/part_NNNN.parquet（分片，
  读取用 pd.concat(map(pd.read_parquet, glob))）
· 公告/个股新闻/研报 → data/tdx/tdx_info.db 三张表（独立库，不进
  news.db——22 万条个股新闻会淹没 JEV 判断队列，JEV 按需选择性接入）
· 进度 → data/tdx/_manifest.json（每表 offset/分片号/done，断点续传）

增量：表 done 后重跑按本地最新日期/时间戳只拉新增（远端每日 17:00 更新，
配合每日定时任务即为增量同步）。

用法：
  python tdx_sync.py --all                # 全部结构化表（不含 ts_rt_min）
  python tdx_sync.py --tables ts_daily,stock_notice
  python tdx_sync.py --include-rtmin      # 追加 4752 万行分钟线（3-4h）
  python tdx_sync.py --status             # 查看同步进度
  python tdx_sync.py --tables X --exit-codes strict
                                          # 计划任务用：锁竞争退3、跑完0行退4
                                          # （默认 legacy 两者都退0，见文件头退出码表）
"""

import argparse
import glob
import hashlib
import json
import os
import socket
import sqlite3
import time
from datetime import datetime, timezone

import pandas as pd
import requests
import logging

BASE = "http://rookie.xtcloud-tech.com:48088"

def _api_key():
    """TDX 服务 API Key（2026-11-16 起服务端 auth_mode=enforce，无 Key 一律 401）。

    来源：环境变量 TDX_API_KEY > 向上找到的 .env.local（已 gitignore）。
    缺 Key 立刻抛错 —— 不让请求静默 401 后被当成「没有数据」
    （同 2026-11-16 抑制令判例：读不到 ≠ 没有）。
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

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data", "tdx")
INFO_DB = os.path.join(OUT, "tdx_info.db")
MANIFEST = os.path.join(OUT, "_manifest.json")

PAGE = 5000  # API 单次上限
FLUSH_PAGES = 40  # 每 40 页（20 万行）落一个 parquet 分片
# 尾部回溯上限（页）：200×5000=100 万行。远端不认 start_date 时靠它把
# "全表翻页"降为"只翻增量"，上限只用于防退化挂死，正常日增量 1~3 页。
MAX_TAIL_PAGES = 200
# 2026-12-15 t147：逐条来源回执（sidecar JSONL，仅这些表）。
# 不改 parquet schema —— 既有读方按列读/并集读列，sidecar 不破坏任何读方；
# 每页一条回执，row_keys=[(ts_code, trade_date, reason)] 让每行可连到其请求。
# 历史行不会被倒填：只在**本表未来采集成功响应页**时追加，旧分片一字不动。
RECEIPT_TABLES = ("ts_top_list",)
RECEIPT_SCHEMA = "tdx_page_receipt/v1"
RECEIPT_PROVIDER = "tdx-trading-table"
RETRY = 3  # 单页失败重试
RETRY_DELAYS = (2, 8)  # 重试间隔秒（T-I4：2s/8s 退避，覆盖 DNS
# 抖动窗口——10-17 实证 1.5s/3s 太短，
# rookie DNS 故障窗口内 3 次重试全灭）
SLEEP = 0.15  # 请求间隔（保护远端）
SQLITE_TABLES = {"stock_notice", "stock_news", "stock_report"}

# ── 退出码（2026-11-25 t10）───────────────────────────────────────────────
# 病根：四个 TdxSync 批的计划任务动作是裸 pythonw.exe，没有 stdout/stderr
#   重定向（C:\Temp\tdx_sync_out.log 停在 11-01 19:29），而且锁竞争 SKIP 与
#   「跑完 0 行」都是裸 return → 计划任务面板两者 LastTaskResult 都是 0。
#   于是「批次被跳过」与「批次跑完但一行没拉到」在面板上完全同形。
# 现状（t10 改造后）：
#   0 = OK            至少实拉 1 行
#   1 = FAILED        有表失败（沿用既有语义，wrapper/告警链靠它，勿改）
#   3 = LOCK-SKIP     锁被活跃实例占用，本批一行未执行
#   4 = NO-ROWS       本批所有表都跑完了，但本次实拉 0 行
#                     （已是最新 / 上游无新增 / 远端广告 rows<=0 返空）
# 3/4 只在显式 `--exit-codes strict` 时生效，默认 legacy 保持 0（兼容）：
#   ts_tail_sync.py 把本脚本当子进程跑并把非 0 一律判失败，改默认会让它误警。
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_LOCK_SKIP = 3
EXIT_NO_ROWS = 4
EXIT_CODE_MODES = ("legacy", "strict")
# 信息三表的去重键：表无主键，INSERT OR IGNORE 需要唯一索引才生效。
# 2026-11-12 实锤：没有唯一索引时 IGNORE 不去重，每次增量（start_date=最新日
# 重翻）把重叠行整份重复插入 —— stock_news 42 万行里 78% 是重复（同 url 出现
# 124 次），stock_notice 35%，stock_report 1.2%。键选 url/pdf_url：实测稳定非空。
SQLITE_UNIQUE = {
    "stock_news": "url",
    "stock_notice": "url",
    "stock_report": "pdf_url",
}
# ts_rt_min 4752 万行单独开关，默认跳过
SKIP_DEFAULT = {
    "ts_rt_min",
    "tdx_sector_min",
}  # K53: ts_moneyflow 移出（done 表走增量续拉，不再全量翻页）

# 远端个别表同列逐值混合类型（纯数字→float / 多号码→str / 空号→None）：
# pyarrow 按首批推断成 float，后续遇到 str 抛 "Could not convert ... with type str:
# tried to convert to double"（ts_fund_company 2026-12-01 实测：phone 165 str/17 float/32 None，
# credit_code 127 str/29 float/58 None，两列先后导致整表每日 rc=1）。
# 白名单：to_parquet 前把这些列统一转 pandas nullable string——数字去浮点尾巴
# （4008119999.0 → '4008119999'），None→NA，str 原样保留（含分号多号码）；
# 超出 float64 精确整数域（>2^53，如 18 位全数字信用代码）的 float 原值已损，
# 强转只会伪造错误尾号 → 置 NA，以既有分片真值为准（credit_code 实测 …653 → …672）。
# 只碰白名单列，其余列（main_business / introduction 等）一律不动。
FORCE_STRING_COLS = {
    "ts_fund_company": ("phone", "credit_code"),
}


def _coerce_mixed_to_string(s):
    """混合类型列 → nullable string（供 flush 白名单强转）。"""

    def _fmt(v):
        if v is None or pd.isna(v):
            return pd.NA
        if isinstance(v, float):
            if v > 2**53:  # 精度已损（18 位信用代码），置 NA 不伪造
                return pd.NA
            if v.is_integer():
                return str(int(v))  # 4008119999.0 → '4008119999'（数值型电话去浮点尾巴）
            return str(v)
        if isinstance(v, int):
            return str(v)
        return v  # str 原样

    return s.map(_fmt).astype("string")

SESS = requests.Session()
SESS.headers.update({"X-API-Key": _api_key()})
# 2026-11-05 补位修复：xtcloud 是直连可达的公网域名（实测 0.2s/页），
# 但 Session 默认 trust_env=True 会继承宿主 http(s)_proxy，经代理被拒
# 403 或挂到 60s 超时 ×3 重试 → 表现为「无输出卡死 5 分钟」。
# 计划任务以 SYSTEM 跑本无代理变量，此改动不影响夜批；人工在带代理的
# 终端里补数时才不会被代理劫持。与 ts_tail_sync 的处理一致。
SESS.trust_env = False

DNS_HOST = "rookie.xtcloud-tech.com"  # 10-17 实证该域名 DNS 间歇故障


def _dns_probe():
    """显式 getaddrinfo 复核（T-I4）：把'本机解析失败'与'远端不可达'
    分开留痕——错误码随页级错误进 err.log，才能判断该钉 hosts 还是
    该等远端。返回 None=解析已恢复，否则 ERR_DNS_RESOLVE 串。"""
    try:
        socket.getaddrinfo(DNS_HOST, None)
        return None
    except socket.gaierror as e:
        return "ERR_DNS_RESOLVE %s errno=%s %s" % (DNS_HOST, e.errno, e)


def _get(path, params=None, timeout=60):
    err = None
    for i in range(RETRY):
        try:
            r = SESS.get(BASE + path, params=params or {}, timeout=timeout)
            if r.status_code == 200:
                return r.json()
            # 诊断增强（K-STOCK-425）：保留状态码与响应体头部，
            # 不再让 r.json() 二次抛异常吞掉真实原因（曾致日志只见
            # "Expecting value" 无法区分 502/超时页/空响应）。
            err = "HTTP %s body=%r" % (r.status_code, r.content[:120])
        except requests.RequestException as e:
            msg = "%s: %s" % (type(e).__name__, str(e)[:150])
            # T-I4：DNS 类失败显式复核留痕（10-17 NameResolutionError
            # 全表连败，日志只见异常名，不知本机解析当时是否恢复）。
            ename = type(e).__name__
            if (
                "NameResolution" in ename
                or "NameResolution" in str(e)
                or "getaddrinfo failed" in str(e)
            ):
                probe = _dns_probe()
                msg = "ERR_DNS %s | probe=%s" % (
                    msg,
                    probe or "resolve-ok-now(瞬时抖动)",
                )
            err = msg
        except ValueError as e:
            err = "non-JSON response: %s" % str(e)[:80]
        if i < RETRY - 1:
            time.sleep(RETRY_DELAYS[min(i, len(RETRY_DELAYS) - 1)])
    raise RuntimeError("GET %s failed: %s" % (path, err))


def _load_manifest():
    if os.path.exists(MANIFEST):
        with open(MANIFEST, encoding="utf-8") as f:
            return json.load(f)
    return {}


def _save_manifest(m):
    tmp = MANIFEST + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=1)
    os.replace(tmp, MANIFEST)


def _remote_tables():
    d = _get("/api/data/status")
    return {t["table"]: t for t in d.get("tables", [])}


# ── parquet 分片表 ──────────────────────────────────────────
def _receipts_path(tbl):
    return os.path.join(OUT, tbl, "_receipts", "receipts.jsonl")


def _canonical_json(obj):
    """回执哈希/参数用的规范 JSON（与既有 tdx_sector_daily 先例同口径）。"""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False)


def _lhb_row_key(row, cols):
    """龙虎榜连接键 (ts_code, trade_date, reason)；缺任一列返回 None。"""
    if isinstance(row, dict):
        v = (row.get("ts_code"), row.get("trade_date"), row.get("reason"))
    else:
        if not cols or not isinstance(row, (list, tuple)):
            return None
        idx = {c: i for i, c in enumerate(cols)}
        if not all(k in idx for k in ("ts_code", "trade_date", "reason")):
            return None
        if len(row) != len(cols):
            return None
        v = (row[idx["ts_code"]], row[idx["trade_date"]], row[idx["reason"]])
    if any(x is None for x in v):
        return None
    return (str(v[0]), str(v[1]), str(v[2]))


def _write_lhb_page_receipt(tbl, endpoint, params, reply, kept_rows, cols, offset):
    """对一个**成功响应页**写一条逐页回执（sidecar JSONL）；失败/不完整/空页 → None。

    成功判据（任一不满足都不写，绝不把坏页标成成功）：
      reply 是 dict；rows 是非空 list；columns 非空且无重复；每行长度 == 列数；
      total 是 int（非 bool）且 total >= len(rows)；响应可 canonical 序列化（无 NaN）。
    received_at = UTC now 带偏移（+00:00）——**不是**源 `_fetched_at` 的猜测时区，
    两者严格分开保存。源行本身原样进 parquet（_fetched_at 一字不改、不补时区）。
    """
    if tbl not in RECEIPT_TABLES:
        return None
    if not isinstance(reply, dict):
        return None
    rows = reply.get("rows")
    cols_r = reply.get("columns")
    total = reply.get("total")
    if not isinstance(rows, list) or not rows:
        return None
    if not isinstance(cols_r, list) or not cols_r or len(cols_r) != len(set(cols_r)):
        return None
    row_len = len(cols_r)
    if not all(isinstance(r, (list, tuple)) and len(r) == row_len for r in rows):
        return None
    if not isinstance(total, int) or isinstance(total, bool) or total < len(rows):
        return None
    try:
        resp_sha = hashlib.sha256(_canonical_json(reply).encode("utf-8")).hexdigest()
        req_json = _canonical_json(params or {})
    except (TypeError, ValueError):
        return None

    received_at = datetime.now(timezone.utc).isoformat()
    keys, seen = [], set()
    for r in kept_rows or []:
        k = _lhb_row_key(r, cols)
        if k is not None and k not in seen:
            seen.add(k)
            keys.append(list(k))
    rid = "rcpt_" + hashlib.sha256(
        ("%s|%s|%s|%s" % (endpoint, req_json, resp_sha, received_at)).encode("utf-8")
    ).hexdigest()[:20]
    rec = {
        "schema": RECEIPT_SCHEMA,
        "receipt_id": rid,
        "table": tbl,
        "source_provider": RECEIPT_PROVIDER,
        "source_endpoint": endpoint,
        "source_request_parameters": req_json,
        "source_response_json_sha256": resp_sha,
        "received_at": received_at,
        "rows": len(rows),
        "rows_kept": len(keys),
        "total": total,
        "page_offset": offset,
        "row_keys": keys,
    }
    try:
        path = _receipts_path(tbl)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
    except OSError:
        return None
    return rec


def read_lhb_receipts(tbl="ts_top_list"):
    """读回该表的逐页回执（sidecar JSONL → list[dict]）；文件不存在返回 []。"""
    path = _receipts_path(tbl)
    out = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def find_lhb_receipts(tbl, ts_code, trade_date, reason):
    """按行连接键找它所属的回执（同一次请求的多行会命中同一条回执）。"""
    key = [str(ts_code), str(trade_date), str(reason)]
    return [r for r in read_lhb_receipts(tbl) if key in (r.get("row_keys") or [])]


def _part_path(tbl, idx):
    d = os.path.join(OUT, tbl)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "part_%04d.parquet" % idx)


def _norm_date(v):
    """任意值 → YYYYMMDD；不可解析返回 None。纯函数。

    2026-11-05 判例（假 SKIP 第三变种）：`ts_dividend/ts_fina_audit/ts_stk_rewards`
    的 ann_date 含少量 NaN，pandas 把整列读成 float64 → 值是 `20261008.0`
    这种 float，直接 `.replace("-","")` 抛 `'float' object has no attribute
    'replace'` → `_parquet_latest_date` 整体 except 返回 None → 表被判
    「无可解析日期列」永久 SKIP（这三张表 ann_date 其实都有值，最大
    20261008/20260930）。所以统一先 str 再规整，兼容 float / 横杠 / 时间戳 / NaN。
    """
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("nan", "none", "nat", "null"):
        return None
    s = s.replace("-", "").replace("/", "")
    for sep in (" ", "T"):
        if sep in s:
            s = s.split(sep)[0]
    if "." in s:
        s = s.split(".")[0]
    return s[:8] if len(s) >= 8 and s[:8].isdigit() else None


def _parquet_latest_date(tbl):
    """本地最新日期（增量起点）：全分片取日期列 max（分片不保证按日期
    有序，如 sector_daily 窗口补齐分片存放更早数据）。

    逐分片、逐值容错：单个分片列缺失或单值脏数据不得让整表水位归零
    （原实现一处异常就 return None，是"假 SKIP"的来源）。
    """
    parts = sorted(glob.glob(os.path.join(OUT, tbl, "part_*.parquet")))
    if not parts:
        return None
    dcol = _date_col_of(tbl)
    vals = []
    for p in parts:
        try:
            s = pd.read_parquet(p, columns=[dcol])[dcol]
        except Exception:  # noqa: BLE001  分片缺列/损坏 → 跳过该分片
            continue
        for v in s.tolist():
            nd = _norm_date(v)
            if nd:
                vals.append(nd)
    return max(vals) if vals else None


def _infer_date_col(tbl):
    """按 parquet footer 实测列名推断日期列（2026-11-05 长尾补位）。

    起因：`_date_col_of` 返回 trade_date 时，一大批表因无该列被
    `sync_parquet_table` 判成「done=true 但无可解析日期列」→ 静默 SKIP，
    这就是 35 张 xtcloud 表长期停在 10-13~10-31 的共同根因
    （ts_namechange 用 ann_date、ts_stk_surv 用 surv_date、
     ts_cctv_news 用 date、ts_report_rc 用 report_date……）。

    显式映射仍优先（财报 end_date 等语义特殊）；仅未命中时走这里。
    优先"发布/公告日"而非 end_date：水位要反映更新节奏，不是数据覆盖期。
    """
    files = sorted(glob.glob(os.path.join(OUT, tbl, "*.parquet")))
    if not files:
        return None
    names = None
    for f in reversed(files):
        try:
            from pyarrow.parquet import ParquetFile

            names = ParquetFile(f).schema.names
            break
        except Exception:  # noqa: BLE001
            continue
    if not names:
        return None
    for c in ("trade_date", "ann_date", "pub_time", "publish_date", "report_date",
              "surv_date", "ipo_date", "issue_date", "date", "datetime",
              "cal_date", "end_date", "list_date"):
        if c in names:
            return c
    return None


def _date_col_of(tbl):
    # 2026-11-02 修复：新接入表的业务日期列并非 trade_date（此前一律回退
    # trade_date → _parquet_latest_date 返回 None → 误走"全量"且沿用旧
    # offset，导致 HTTP200 零行假失败）。按各表 footer 实测列补齐映射。
    explicit = {
        "ts_income": "end_date",
        "ts_balancesheet": "end_date",
        "ts_cashflow": "end_date",
        "ts_fina_indicator": "end_date",
        "ts_index_weight": "trade_date",
        # —— 2026-11-02 D 批补漏表（footer 实测日期列）——
        "ts_anns_d": "ann_date",
        "ts_cb_call": "ann_date",
        "ts_cb_issue": "ann_date",
        "ts_cb_share": "publish_date",
        "ts_cb_basic": "list_date",
        "ts_fund_div": "ann_date",
        "ts_fund_manager": "ann_date",
        "ts_fund_portfolio": "end_date",
        "ts_pledge_detail": "ann_date",
        "ts_pledge_stat": "end_date",
        "ts_share_float": "ann_date",
        "ts_stk_holdertrade": "ann_date",
        "ts_top10_floatholders": "ann_date",
        "ts_etf_basic": "list_date",
        "ts_ths_index": "list_date",
        "ts_us_basic": "list_date",
        "ts_fund_basic": "list_date",
        "ts_fut_basic": "list_date",
        "ts_opt_basic": "list_date",
        "ts_bse_mapping": "list_date",
        "ts_hs_const": "in_date",
        "ts_sge_basic": "list_date",
        "ts_cn_cpi": "month",
        "ts_cn_m": "month",
        "ts_cn_ppi": "month",
        "ts_cn_pmi": "MONTH",
        "ts_cn_gdp": "quarter",
    }
    if tbl in explicit:
        return explicit[tbl]
    return _infer_date_col(tbl) or "trade_date"


def _filter_incremental(rows, cols, latest, date_col, *, filtered):
    """增量页过滤 → (保留下来的行, 是否终止翻页)。纯函数，便于回归测试。

    2026-11-05 判例：ts_new_share 远端不认 start_date（total=全表 2072 行），
    每页客户端过滤后只剩 2 行；原实现把 offset 按 len(过滤后) 推进 → 每次
    只前进 2 行，2072 行要 1000+ 次请求（表现为"无输出卡死 5 分钟"，而单
    请求实测 0.5s）。现由调用方按远端原始行数推进 offset，本函数只决定
    "要哪些行、是否该停"。

    filtered=False（远端没过滤）时**不能因首屏全旧就停**：后续页里仍可能有
    新行，必须翻到 offset 追上 total。只有确认远端确实按日期过滤过
    （广告 total < 全表行数），首屏全旧才等价于"没有新增"。
    """
    if not latest or not date_col or date_col not in cols:
        return rows, False
    di = cols.index(date_col)
    ld = latest.replace("-", "").split(" ")[0]
    kept = [r for r in rows if str(r[di]).replace("-", "")[:8] > ld]
    if not kept and filtered:
        return [], True
    return kept, False


def _page_bounds(rows, cols, date_col):
    """一页数据的日期极值 → (min, max)，规范成 YYYYMMDD；解析不出返回 (None, None)。"""
    if not rows or not date_col or date_col not in cols:
        return None, None
    di = cols.index(date_col)
    vals = []
    for r in rows:
        v = str(r[di]).replace("-", "").split(" ")[0][:8]
        if len(v) == 8 and v.isdigit():
            vals.append(v)
    if not vals:
        return None, None
    return min(vals), max(vals)


def decide_incremental_mode(head_min, head_max, tail_min, tail_max, latest):
    """远端不支持日期过滤时，用「首屏 + 尾页」两页定策略 → (mode, 原因)。纯函数。

    2026-11-05 判例：xtcloud 的 /api/data/table 对多数表既不支持 start_date
    也不支持 order/sort（实测 10 组参数 total 恒等），offset=0 是最旧数据。
    但实测 offset=2495283 仅 2.6s（非线性扫描），且 ts_news 首行 2020-01-01、
    尾页 2026-11-04 —— 即表按时间升序存储、尾部就是最新。
    于是「从尾部往回翻到本地水位」的请求数只与增量有关，与全表规模无关：
    ts_news 250 万行原本要 500 次请求 ≈ 25 分钟，修后 1~3 次请求。

    mode:
      tail    升序表且尾部有新行 → 从尾部回溯
      stop    头尾都已到本地水位 → 无新增（不再空翻全表）
      forward 序性无法判定或本地落后整表 → 沿用全表翻页（保守，不漏行）
    """
    ld = (latest or "").replace("-", "").split(" ")[0][:8]
    if not ld:
        return "forward", "无本地水位"
    if tail_max and tail_max > ld:
        if head_max and head_max <= ld:
            return "tail", "升序表：尾 %s > 本地 %s，头部已到水位" % (tail_max, ld)
        return "forward", "头尾都有新行（头 %s > 本地 %s，落后整表）" % (head_max, ld)
    # 降序表（头部最新，如 tdx_sector_daily 头 20261022 / 尾 2005）：首屏已
    # 收下新行，尾部已到水位 → 后续页只会更旧，必须停，否则要空翻 748 页。
    if tail_max and tail_max <= ld and head_min and head_min > tail_max:
        return "stop", "降序表：头 %s、尾 %s ≤ 本地 %s（新行已收，后续页更旧）" % (
            head_max, tail_max, ld)
    if head_max and head_max <= ld:
        asc = bool(head_max and tail_min) and head_max <= tail_min
        desc = bool(head_min and tail_max) and head_min > tail_max
        if asc or desc:
            return "stop", "%s表：头 %s / 尾 %s 均 ≤ 本地 %s" % (
                "升序" if asc else "降序", head_max, tail_max, ld)
        # 无序表（如 tdx_sector_daily 尾部是 2005 年）：头尾都旧不代表中间没新行
        return "forward", "头尾均旧但序性不明（头 %s~%s 尾 %s~%s）" % (
            head_min, head_max, tail_min, tail_max)
    return "forward", "序性不明（头 %s~%s 尾 %s~%s）" % (
        head_min, head_max, tail_min, tail_max)


def _backfill_from_tail(tbl, cols, date_col, latest, total, buf, flush, m):
    """从尾部按页回溯，收日期 > latest 的行（升序表专路径）。返回新增行数。

    终止条件：本页最小日期已 <= 本地水位（覆盖到了），或退到 offset 0。
    """
    ld = latest.replace("-", "").split(" ")[0][:8]
    off = max(0, (total or 0) - PAGE)
    got = 0
    pages = 0
    seen = set()
    while off >= 0 and pages < MAX_TAIL_PAGES:
        d = _get("/api/data/table/" + tbl, {"limit": PAGE, "offset": off})
        rows = d.get("rows") or []
        if not rows:
            break
        pcols = d.get("columns") or cols
        if date_col not in pcols:
            break
        di = pcols.index(date_col)
        fresh = []
        for r in rows:
            if str(r[di]).replace("-", "").split(" ")[0][:8] <= ld:
                continue
            try:
                key = tuple(map(str, r))
            except Exception:  # noqa: BLE001
                key = None
            if key is not None:
                if key in seen:
                    continue
                seen.add(key)
            fresh.append(r)
        if fresh:
            # 2026-12-15 t147：尾部回溯页的龙虎榜来源回执（同一写口；只对 RECEIPT_TABLES）
            if tbl in RECEIPT_TABLES:
                _write_lhb_page_receipt(tbl, "/api/data/table/" + tbl,
                                        {"limit": PAGE, "offset": off}, d,
                                        fresh, pcols, off)
            buf.extend(dict(zip(pcols, r)) for r in fresh)
            got += len(fresh)
        pages += 1
        mn, _ = _page_bounds(rows, pcols, date_col)
        if len(buf) >= FLUSH_PAGES * PAGE:
            flush()
            _save_manifest(m)
        if mn is not None and mn <= ld:
            break
        off = max(0, off - PAGE)
        time.sleep(SLEEP)
    print("[%s] 尾部回溯 %d 页 → 补 %d 行" % (tbl, pages, got), flush=True)
    return got


def sync_parquet_table(tbl, meta, m, missing_keys=None):
    """分页拉全量 → 分片 parquet；done 后重跑按最新日期增量续拉。"""
    if missing_keys is not None:
        if tbl != "tdx_sector_daily":
            raise ValueError("显式补缺仅支持通达信板块日线")
        return _sync_sector_missing(missing_keys, m)
    date_col = _date_col_of(tbl)
    total = meta.get("rows", 0)
    st = m.setdefault(tbl, {"offset": 0, "part": 0, "rows": 0, "done": False})
    buf = []
    start_time = time.time()
    rows_before_run = st[
        "rows"
    ]  # A3 闸门基线：st["rows"] 为跨会话累计值，本次实拉=差值

    def flush():
        if not buf:
            return
        df = pd.DataFrame(buf)
        # 混合类型白名单强转（ts_fund_company.phone 等）：不转 pyarrow 按首批
        # 推断 float，遇 str 抛 Could not convert，整表失败（TdxTailSync 每日 rc=1）
        for col in FORCE_STRING_COLS.get(tbl, ()):
            if col in df.columns:
                df[col] = _coerce_mixed_to_string(df[col])
        df.to_parquet(_part_path(tbl, st["part"]), index=False)
        st["part"] += 1
        buf.clear()

    # 增量：已 done 的表，从本地最新日期继续
    params = {}
    latest = _parquet_latest_date(tbl) if st.get("done") else None
    if st.get("done") and not latest:
        print("[%s] [SKIP] done=true 但无可解析日期列（%s）；按静态/特殊日期表跳过增量"
              % (tbl, date_col), flush=True)
        return
    if latest:
        ld = latest.replace("-", "").split(" ")[0]
        params["start_date"] = ld  # 重叠一天由去重兜底
        mode = "incremental from %s" % ld
    else:
        mode = "full"
    # 增量模式从 offset 0 翻页（远端 offset 基于 start_date 过滤后结果集，
    # 月度拉取表 manifest offset=累计行数非全表 offset，必须重置 0 否则秒过空）
    if latest:
        st["offset"] = 0
    print("[%s] %s rows=%s" % (tbl, mode, total))
    head_bounds = None
    tail_probed = False
    while True:
        p = dict(params)
        p["limit"] = PAGE
        p["offset"] = st["offset"]
        d = _get("/api/data/table/" + tbl, p)
        page_reply = d
        rows = d.get("rows", [])
        cols = d.get("columns", [])
        if not rows:
            # A3 加固：空页重探一次（沿用既有退避参数），区分对端真空与瞬时空页
            time.sleep(RETRY_DELAYS[0])
            d2 = _get("/api/data/table/" + tbl, p)
            rows = d2.get("rows", [])
            cols = d2.get("columns", cols)
            if not rows:
                break
            page_reply = d2
        raw_n = len(rows)  # 远端本次返回的原始行数：offset 必须按它推进
        raw_rows = rows
        if head_bounds is None:
            head_bounds = _page_bounds(raw_rows, cols, date_col)
        # 远端是否真按 start_date 过滤：比对广告 total 与全表行数。
        # 相等 → 没过滤（返回的是全表，只是本地过滤后剩得少），此时
        # 「首屏全旧就 break」会漏掉后续页里的新行，必须翻完再判。
        filtered = bool(total) and d.get("total") is not None and d["total"] < total
        if latest and not filtered and st["offset"] == 0:
            print("[%s] 远端未按 start_date 过滤（total=%s=全表），转序性探测"
                  % (tbl, d.get("total")), flush=True)
        rows, stop = _filter_incremental(rows, cols, latest, date_col, filtered=filtered)
        # 2026-11-05：不认 start_date 时，首屏全旧不再无脑翻全表，先花 1 次
        # 请求看尾页定策略（升序→尾部回溯 / 已覆盖→停 / 不明→全表翻页）。
        if (not rows) and latest and not filtered and total and not tail_probed:
            tail_probed = True
            tr = _get("/api/data/table/" + tbl,
                      {"limit": PAGE, "offset": max(0, total - PAGE)})
            trows = tr.get("rows") or []
            tcols = tr.get("columns") or cols
            tb = _page_bounds(trows, tcols, date_col)
            hmode, why = decide_incremental_mode(
                head_bounds[0] if head_bounds else None,
                head_bounds[1] if head_bounds else None,
                tb[0], tb[1], latest)
            if hmode != "forward":
                print("[%s] 序性探测 → %s（%s）" % (tbl, hmode, why), flush=True)
            if hmode == "stop":
                break
            if hmode == "tail":
                st["rows"] += _backfill_from_tail(
                    tbl, tcols, date_col, latest, total, buf, flush, m)
                break
        if stop:
            break
        # 2026-12-15 t147：龙虎榜逐页来源回执（sidecar；只在成功非空页写）
        if tbl in RECEIPT_TABLES:
            _write_lhb_page_receipt(tbl, "/api/data/table/" + tbl, p, page_reply,
                                    rows, cols, st["offset"])
        buf.extend(dict(zip(cols, r)) for r in rows)
        # 2026-11-05 修复：offset 必须按远端原始行数推进，不能用过滤后的
        # len(rows)。ts_new_share 实证：total=2072，每页过滤后只剩 2 行 →
        # offset 每次只 +2，2072 行要 1000+ 次请求，表现为「无输出卡死
        # 5 分钟」，而单请求实测仅 0.5s。修好后同一表 1 次请求完成。
        st["offset"] += raw_n
        st["rows"] += len(rows)
        if len(buf) >= FLUSH_PAGES * PAGE:
            flush()
            _save_manifest(m)
        if st["offset"] >= d.get("total", total) and d.get("total"):
            break
        time.sleep(SLEEP)
    flush()
    # 增量模式下 offset 语义还原（下次重跑仍从头翻页，靠 start_date 过滤）
    if latest:
        st["offset"] = 0
    # A3 治本闸门（20261020 老田批 A 组，方向1）：空页/截断不得无条件等同完成——
    # closed on failure：可疑完成态不盖 done，raise 进表级 failed 聚合 → 非零退出，
    # 进度已随翻页存 manifest，重跑续传。
    pulled_this_run = st["rows"] - rows_before_run
    if latest is None:
        # 全量模式三查（total 为远端广告行数；total<=0 时远端元数据异常，跳过比对）
        if total > 0 and pulled_this_run <= 0:
            raise RuntimeError(
                "[%s] 假完成拦截：全量模式实拉 0 行但远端广告 rows=%s（HTTP 200 零行软失败，不盖 done）"
                % (tbl, total)
            )
        n_parts_now = len(glob.glob(os.path.join(OUT, tbl, "part_*.parquet")))
        if total > 0 and pulled_this_run > 0 and n_parts_now == 0:
            raise RuntimeError(
                "[%s] 假完成拦截：实拉 %d 行但零分片落盘（不盖 done）"
                % (tbl, pulled_this_run)
            )
        if total > 0 and abs(pulled_this_run - total) > max(total * 0.01, 1000):
            raise RuntimeError(
                "[%s] 完整性闸门：实拉 %d 行 vs 远端广告 %s 行，差异超 1%%（不盖 done，重跑续传）"
                % (tbl, pulled_this_run, total)
            )
    else:
        # 增量模式：total 是全表行数，与 start_date 过滤后的结果集不可比，
        # 广告行数比对仅在全量模式执行；增量零新行=正常完成，不设闸不误杀。
        pass
    st["done"] = True
    _save_manifest(m)
    n_parts = len(glob.glob(os.path.join(OUT, tbl, "part_*.parquet")))
    print(
        "[%s] DONE rows=%d parts=%d %.0fs"
        % (tbl, st["rows"], n_parts, time.time() - start_time)
    )


# ── SQLite 信息表（公告/新闻/研报） ─────────────────────────
DATE_COL_SQLITE = {
    "stock_notice": "notice_date",
    "stock_news": "pub_date",
    "stock_report": "pub_date",
}


def _sqlite_latest_date(tbl):
    """本地 sqlite 表最新日期（增量起点）。"""
    if not os.path.exists(INFO_DB):
        return None
    dcol = DATE_COL_SQLITE[tbl]
    try:
        conn = sqlite3.connect(INFO_DB, timeout=30)
        v = conn.execute("SELECT MAX(%s) FROM %s" % (dcol, tbl)).fetchone()[0]  # nosec B608 - 值参数化/内部标识符（已抽查）
        conn.close()
        return str(v).replace("-", "")[:8] if v else None
    except sqlite3.OperationalError:
        return None


def sync_sqlite_table(tbl, meta, m):
    """K92 修复：远端按日期 DESC 排序且滚动窗口（rows 守恒，新数据插
    头部、旧尾部滚出）——旧 offset 续传永远拉旧尾部，INSERT OR IGNORE
    全忽略，本地停在首拉水位。改日期增量（与 parquet 同款）：done 后
    带 start_date=本地最新日重翻，重叠日由 IGNORE 幂等兜底。"""
    st = m.setdefault(tbl, {"offset": 0, "rows": 0, "done": False})
    params = {}
    if st.get("created"):
        latest = _sqlite_latest_date(tbl)
        if latest:
            params["start_date"] = latest
            st["offset"] = 0
            print("[%s] incremental from %s" % (tbl, latest))
    conn = sqlite3.connect(INFO_DB, timeout=30)
    start_time = time.time()
    while True:
        p = dict(params)
        p.update({"limit": PAGE, "offset": st["offset"]})
        d = _get("/api/data/table/" + tbl, p)
        rows = d.get("rows", [])
        cols = d.get("columns", [])
        if not rows:
            break
        ph = ",".join("?" * len(cols))
        if not st.get("created"):
            conn.execute(
                "CREATE TABLE IF NOT EXISTS %s (%s)"
                % (tbl, ",".join("%s TEXT" % c for c in cols))
            )
            conn.execute("CREATE INDEX IF NOT EXISTS ix_%s ON %s(ts_code)" % (tbl, tbl))
            st["created"] = True
        # 唯一索引（幂等）：老库没有就补建。INSERT OR IGNORE 的 IGNORE
        # 只对唯一约束生效，没有它每次增量都会把重叠日整份重复插入。
        ukey = SQLITE_UNIQUE.get(tbl)
        if ukey and ukey in cols:
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_%s_%s ON %s(%s)"
                % (tbl, ukey, tbl, ukey)
            )
        conn.executemany(
            "INSERT OR IGNORE INTO %s (%s) VALUES (%s)" % (tbl, ",".join(cols), ph),
            [tuple(str(v) for v in r) for r in rows],
        )
        conn.commit()
        st["offset"] += len(rows)
        st["rows"] += len(rows)
        _save_manifest(m)
        if st["offset"] >= d.get("total", 0) and d.get("total"):
            break
        time.sleep(SLEEP)
    conn.close()
    st["offset"] = 0  # 日期增量模式每次重翻，offset 语义还原
    st["done"] = True
    _save_manifest(m)
    print("[%s] DONE rows=%d %.0fs" % (tbl, st["rows"], time.time() - start_time))


def sync_rtmin(m):
    """ts_rt_min：按日期切片（每日全市场 ~120 万行 → 240 页/日）。"""
    meta = _remote_tables().get("ts_rt_min", {})
    latest = _parquet_latest_date("ts_rt_min")
    print("[ts_rt_min] remote=%s from=%s" % (meta.get("rows", "?"), latest or "start"))
    st = m.setdefault("ts_rt_min", {"offset": 0, "part": 0, "rows": 0, "done": False})
    buf = []

    def flush():
        if buf:
            pd.DataFrame(buf).to_parquet(
                _part_path("ts_rt_min", st["part"]), index=False
            )
            st["part"] += 1
            buf.clear()

    # 以单日为切分单位（trade_date 精确过滤），已 done 从最新日期续
    cur_date = (latest or "").replace("-", "")[:8]
    dates = []
    if latest:
        dates = [cur_date]  # 增量：仅补最新日（滚动窗口）
    else:
        dates = ["FULL"]  # 全量：不带日期翻页
    for tag in dates:
        while True:
            p = {"limit": PAGE, "offset": st["offset"]}
            if tag != "FULL":
                p["start_date"] = tag
                p["end_date"] = tag
            d = _get("/api/data/table/ts_rt_min", p, timeout=120)
            rows = d.get("rows", [])
            cols = d.get("columns", [])
            if not rows:
                break
            buf.extend(dict(zip(cols, r)) for r in rows)
            st["offset"] += len(rows)
            st["rows"] += len(rows)
            if len(buf) >= FLUSH_PAGES * PAGE:
                flush()
                _save_manifest(m)
            if st["offset"] >= d.get("total", 0) and d.get("total"):
                break
            time.sleep(SLEEP)
    flush()
    st["offset"] = 0
    st["done"] = True
    _save_manifest(m)
    print("[ts_rt_min] DONE rows=%d" % st["rows"])


def status():
    m = _load_manifest()
    remote = _remote_tables()
    print(
        "%-22s %10s %10s %8s %6s %s"
        % ("table", "remote", "local", "part", "done", "mode")
    )
    for tbl, meta in sorted(remote.items()):
        st = m.get(tbl, {})
        parts = len(glob.glob(os.path.join(OUT, tbl, "part_*.parquet")))
        if tbl in SQLITE_TABLES:
            local = st.get("rows", "-")
            parts = "-"
        else:
            local = st.get("rows", "-")
        print(
            "%-22s %10s %10s %8s %6s %s"
            % (
                tbl,
                meta.get("rows", "?"),
                local,
                parts,
                "Y" if st.get("done") else "-",
                "skip(rtmin)" if tbl in SKIP_DEFAULT else "",
            )
        )
    if os.path.exists(INFO_DB):
        conn = sqlite3.connect(INFO_DB)
        for t in SQLITE_TABLES:
            try:
                n = conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]  # nosec B608 - 值参数化/内部标识符（已抽查）
                print("tdx_info.db %-14s %d rows" % (t, n))
            except sqlite3.OperationalError as exc:
                logging.getLogger(__name__).warning("silent-except %s: %s", "quant_backtest/tdx_sync.py", exc)
        conn.close()
    print(
        "db: %.1f MB" % (os.path.getsize(INFO_DB) / 1e6)
        if os.path.exists(INFO_DB)
        else "no info db yet"
    )


CORE_LOCK = os.path.join(os.environ.get("TEMP", r"C:\Temp"), "tdx_sync_core.lock")
_CORE_LOCK_MAX_AGE_S = 2 * 3600  # 2h 视为陈锁（任务上限 2h）


def _pid_alive(pid):
    """Windows 安全的进程存活探测（判例：ollama_lock._alive——勿用
    os.kill(pid,0)，Windows 下会真杀进程）。查询失败按死进程处理
    （宁可重抢，代价只是一轮并行；同 ollama_lock 口径）。"""
    if pid <= 0:
        return False
    try:
        import ctypes

        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            k32.GetExitCodeProcess(h, ctypes.byref(code))
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    except Exception:
        return False


def _core_lock_acquire():
    """进程级互斥锁：防多链路并发直跑本脚本（K-STOCK-391 实证冲突：
    ps1 锁只护 v2 启动器，外部直跑绕锁抢写同一 out.log）。

    返回 True=拿到锁；False=已有活跃实例（打印 SKIP、调用方应静默退 0
    ——与 start_tdx_sync.ps1 v2 的 SKIP-already-running 判例一致，
    不触发失败告警链）。

    陈锁自愈（T-I4）：锁残留 age>=2h **且**锁内 pid 无存活佐证才清理，
    清理留痕 LOCK-CLEAR（对齐 ps1 v2 措辞）；pid 仍存活则 SKIP——
    ts_rt_min 全量 3-4h 超阈值，仅凭 age 强夺会误杀长任务（T-Q3
    实证 10-18 起三次会话无 exit 行锁残留，正是本函数要自愈的场景）。
    旧版锁无 pid 行/损坏时回退纯 age 判定保底。"""
    import time as _t

    while True:
        try:
            fd = os.open(CORE_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="ascii") as handle:
                handle.write("%d %d\n" % (os.getpid(), int(_t.time())))
            return True
        except FileExistsError:
            try:
                age = _t.time() - os.path.getmtime(CORE_LOCK)
            except OSError:
                continue  # 锁刚好被释放，重试
            # 读锁内 pid（本锁写入格式 "pid epoch"；读不到=None 回退 age）
            try:
                with open(CORE_LOCK, encoding="ascii") as handle:
                    pid = int(handle.readline().split()[0])
            except Exception:
                pid = 0
            if pid > 0 and _pid_alive(pid):
                print(
                    "[lock] SKIP: another tdx_sync running "
                    "(pid %d alive, lock age %ds)" % (pid, age),
                    flush=True,
                )
                return False
            if pid > 0 and age < _CORE_LOCK_MAX_AGE_S:
                # pid 已死但年龄未超阈值：同为死锁残留，即刻回收
                # （对齐 ps1 v2 判例 LOCK-CLEAR dead pid，不等满 2h）
                print("[lock] LOCK-CLEAR dead pid=%d (age %ds)" % (pid, age), flush=True)
            elif pid <= 0 and age < _CORE_LOCK_MAX_AGE_S:
                print(
                    "[lock] SKIP: another tdx_sync running "
                    "(lock age %ds < %ds, no pid line)" % (age, _CORE_LOCK_MAX_AGE_S),
                    flush=True,
                )
                return False
            else:
                print(
                    "[lock] LOCK-CLEAR stale lock age=%ds "
                    "(pid=%d not alive)" % (age, pid),
                    flush=True,
                )
            try:
                os.remove(CORE_LOCK)
            except OSError as exc:
                logging.getLogger(__name__).warning("silent-except %s: %s", "quant_backtest/tdx_sync.py", exc)


def _core_lock_release():
    try:
        os.remove(CORE_LOCK)
    except OSError as exc:
        logging.getLogger(__name__).warning("silent-except %s: %s", "quant_backtest/tdx_sync.py", exc)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--tables", default="")
    ap.add_argument("--include-rtmin", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--missing-keys-json")
    ap.add_argument("--backfill-receipt")
    ap.add_argument(
        "--exit-codes",
        choices=EXIT_CODE_MODES,
        default="legacy",
        help="legacy=锁竞争与0行都退0（默认，兼容 ts_tail_sync 子进程调用）；"
             "strict=锁竞争退3、跑完0行退4，供计划任务面板区分（见文件头退出码表）",
    )
    a = ap.parse_args()
    if a.missing_keys_json:
        if (
            not a.backfill_receipt
            or a.all
            or a.status
            or a.include_rtmin
            or a.tables not in ("", "tdx_sector_daily")
        ):
            ap.error("显式补缺需回执路径，且不能混用其他任务")
        keys = _parse_missing_keys(a.missing_keys_json)
        audit = {"requested_keys": sorted(keys), "rejected": []}
        m = _load_manifest()
        try:
            added = _sync_sector_missing(keys, m, audit=audit)
        except Exception as error:
            audit["error"] = str(error)
            _write_backfill_receipt(a.backfill_receipt, audit, None)
            raise
        _write_backfill_receipt(a.backfill_receipt, audit, added)
        return
    if a.backfill_receipt:
        ap.error("回执参数需与显式缺键JSON一起使用")
    os.makedirs(OUT, exist_ok=True)
    if a.status:
        status()
        return
    remote = _remote_tables_with_retry()
    if not _core_lock_acquire():
        # 已有实例在跑：legacy 静默退 0（SKIP 判例）；strict 退 3 让计划任务
        # 面板能与「跑完 0 行」区分开（t10）。
        if a.exit_codes == "strict":
            print(
                "[exit] 3 = LOCK-SKIP：锁被活跃实例占用，本批未执行任何表",
                flush=True,
            )
            raise SystemExit(EXIT_LOCK_SKIP)
        return
    try:
        rc = _run_sync(a, remote)
    finally:
        _core_lock_release()
    if rc:
        raise SystemExit(rc)  # 非零退出：交 wrapper 重试与告警链 / 面板区分


def _remote_tables_with_retry(tries=5, gap=30):
    """远端元数据探针（K-STOCK-425 根因修复）。

    慢性病实证：10-13~14 的 exit=1 全部死于本探针未被包裹——远端
    /api/data/status 抖动一次整个进程即死（wrapper 3 attempt 亦全灭
    同处）。表级失败 _run_sync 本就吞错续跑，探针才是唯一断链点。
    现加长重试：5 次 × 30s 间隔（覆盖远端重启窗口），仍失败才抛。
    """
    last = None
    for i in range(tries):
        try:
            return _remote_tables()
        except Exception as e:  # noqa: BLE001
            last = e
            print(
                "[probe] /api/data/status attempt %d/%d failed: %s"
                % (i + 1, tries, str(e)[:200])
            )
            if i < tries - 1:
                time.sleep(gap)
    raise last


def _run_sync(a, remote):
    strict = getattr(a, "exit_codes", "legacy") == "strict"
    started = time.time()
    if a.tables:
        tables = [t.strip() for t in a.tables.split(",") if t.strip()]
    else:
        tables = [t for t in remote if t not in SKIP_DEFAULT]
        if a.include_rtmin:
            tables.append("ts_rt_min")
    m = _load_manifest()
    # 先小表后大表（尽快见到产出；大表中断可续传）
    tables.sort(key=lambda t: remote.get(t, {}).get("rows", 0))
    # 起始横幅：让日志自己说明「谁、什么时候、跑哪批、什么退出码口径」
    # （t10：改造前四批无重定向、日志停在 11-01，事后无法复盘）
    print(
        "[start] pid=%d at=%s tables=%d exit_mode=%s"
        % (os.getpid(), time.strftime("%Y-%m-%dT%H:%M:%S"), len(tables),
           "strict" if strict else "legacy"),
        flush=True,
    )
    failed = []  # 表级失败聚合（closed on failure：不再吞错后仍退 0）
    skipped_no_date = []
    pulled_total = 0
    ran = 0
    for tbl in tables:
        meta = remote.get(tbl)
        if not meta:
            print("[%s] not in remote, skip" % tbl, flush=True)
            continue
        before_rows = int((m.get(tbl) or {}).get("rows") or 0)
        ran += 1
        try:
            if tbl == "ts_rt_min":
                sync_rtmin(m)
            elif tbl in SQLITE_TABLES:
                sync_sqlite_table(tbl, meta, m)
            else:
                sync_parquet_table(tbl, meta, m)
        except Exception as e:
            print("[%s] ERROR %s (进度已存，重跑续传)" % (tbl, e), flush=True)
            failed.append(tbl)
        after_rows = int((m.get(tbl) or {}).get("rows") or 0)
        pulled = after_rows - before_rows
        if pulled > 0:
            pulled_total += pulled
            print("[%s] pulled=+%d" % (tbl, pulled), flush=True)
        else:
            print("[%s] pulled=0（本次未新增行）" % tbl, flush=True)
            skipped_no_date.append(tbl)
    print("ALL DONE. manifest=%s" % MANIFEST, flush=True)
    elapsed = time.time() - started
    print(
        "[summary] tables_ran=%d pulled_rows=%d no_new_rows=%d elapsed=%.1fs"
        % (ran, pulled_total, len(skipped_no_date), elapsed),
        flush=True,
    )
    if failed:
        print(
            "[exit] 1 = FAILED：%d table(s) FAILED: %s"
            % (len(failed), ", ".join(failed)),
            flush=True,
        )
        return EXIT_FAILED
    if ran == 0:
        print(
            "[exit] 4 = NO-ROWS：没有任何表被执行（表名全部不在远端清单里）%s"
            % ("" if strict else "（legacy 模式实际退 0）"),
            flush=True,
        )
        return EXIT_NO_ROWS if strict else EXIT_OK
    if pulled_total == 0:
        print(
            "[exit] 4 = NO-ROWS：%d 张表全部执行完成，但本次实拉 0 行"
            "（已是最新 / 上游无新增 / 远端广告 rows<=0 返空）%s"
            % (ran, "" if strict else "（legacy 模式实际退 0）"),
            flush=True,
        )
        return EXIT_NO_ROWS if strict else EXIT_OK
    print(
        "[exit] 0 = OK：%d 张表，本次新增 %d 行，耗时 %.1fs"
        % (ran, pulled_total, elapsed),
        flush=True,
    )
    return EXIT_OK


def _parse_missing_keys(path):
    import json
    from datetime import datetime

    with open(path, encoding="utf-8") as handle:
        values = json.load(handle)
    if not isinstance(values, list) or not 1 <= len(values) <= 128:
        raise ValueError("缺键JSON必须为1至128项数组")
    keys = set()
    for value in values:
        if not isinstance(value, dict) or set(value) != {"code", "trade_date"}:
            raise ValueError("每项必须仅含code/trade_date")
        code, day = value["code"], value["trade_date"]
        if (
            not isinstance(code, str)
            or len(code) != 6
            or not code.isdigit()
            or not code.startswith(("880", "881"))
        ):
            raise ValueError("无效通达信板块代码")
        if (
            not isinstance(day, str)
            or len(day) != 8
            or datetime.strptime(day, "%Y%m%d").strftime("%Y%m%d") != day
        ):
            raise ValueError("无效交易日")
        if (code, day) in keys:
            raise ValueError("缺键JSON有重复键")
        keys.add((code, day))
    return keys


def _row_rejection(row):
    import math

    fields = ("open", "high", "low", "close", "vol", "amount")
    if any(field not in row for field in fields):
        return "six_fields_missing"
    for field in fields:
        value = row[field]
        if value is None:
            return "six_fields_unknown"
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            return "six_fields_nonfinite_or_nonnumeric"
    if row["vol"] < 0 or row["amount"] < 0:
        return "negative_volume_or_amount"
    if min(row[f] for f in ("open", "high", "low", "close")) <= 0:
        return "nonpositive_price"
    if row["low"] > min(row["open"], row["close"]) or row["high"] < max(
        row["open"], row["close"]
    ):
        return "ohlc_range_invalid"
    return None


def _write_backfill_receipt(path, audit, added):
    import json
    import math

    def safe(value):
        if isinstance(value, float) and not math.isfinite(value):
            return {"raw_nonfinite": repr(value)}
        if isinstance(value, dict):
            return {k: safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [safe(v) for v in value]
        return value

    audit["added"] = added
    audit["qualification"] = "仅六字段合同；源身份与相邻控制另行验收"
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(safe(audit), handle, ensure_ascii=False, indent=2, allow_nan=False)


def _sector_store_snapshot():
    """仅读目录/元数据与manifest指纹；作为串行补缺的变化检测。"""
    import hashlib
    import re
    import pyarrow.parquet as pq

    files = []
    rows = 0
    next_part = 0
    for path in sorted(
        glob.glob(os.path.join(OUT, "tdx_sector_daily", "part_*.parquet"))
    ):
        stat = os.stat(path)
        files.append((path, stat.st_size, stat.st_mtime_ns))
        rows += pq.ParquetFile(path).metadata.num_rows
        match = re.fullmatch(r"part_(\d+)\.parquet", os.path.basename(path))
        if not match:
            raise RuntimeError("仓分片名称不合约")
        next_part = max(next_part, int(match.group(1)) + 1)
    with open(MANIFEST, "rb") as handle:
        manifest_sha = hashlib.sha256(handle.read()).hexdigest()
    return {
        "files": files,
        "rows": rows,
        "next_part": next_part,
        "manifest_sha256": manifest_sha,
    }


def _validate_sector_store(m, snapshot):
    import json

    st = m.get("tdx_sector_daily")
    if not st or type(st.get("rows")) is not int or st["rows"] != snapshot["rows"]:
        raise RuntimeError("仓物理行数与manifest不一致，先核对再补缺")
    if type(st.get("part")) is not int or st["part"] < 0:
        raise RuntimeError("仓manifest分片序号无效")
    with open(MANIFEST, encoding="utf-8") as handle:
        if json.load(handle) != m:
            raise RuntimeError("仓manifest与调用方状态不一致，停止补缺")


def _commit_sector_missing(staged, m, audit, snapshot):
    """临时片验收、排他发布；manifest提交失败时回滚本次新片。"""
    import copy
    import hashlib
    import json
    import uuid
    import pyarrow as pa
    import pyarrow.parquet as pq

    if _sector_store_snapshot() != snapshot:
        raise RuntimeError("仓在读取源后发生变化，停止补缺")
    _validate_sector_store(m, snapshot)
    st = m["tdx_sector_daily"]
    index = max(st.get("part", 0), snapshot["next_part"])
    final = _part_path("tdx_sector_daily", index)
    temporary = final + "." + uuid.uuid4().hex + ".tmp"
    schema = pa.schema(
        [(name, pa.large_string()) for name in ("code", "trade_date")]
        + [
            (name, pa.float64())
            for name in ("open", "high", "low", "close", "vol", "amount")
        ]
        + [
            (name, pa.large_string())
            for name in (
                "_fetched_at",
                "actual_received_at",
                "source_provider",
                "source_endpoint",
                "source_request_parameters",
                "source_response_json_sha256",
            )
        ]
    )
    table = pa.Table.from_pylist(staged, schema=schema)
    published = False
    digest = None
    proposed = copy.deepcopy(m)
    proposed["tdx_sector_daily"]["part"] = index + 1
    proposed["tdx_sector_daily"]["rows"] = snapshot["rows"] + len(staged)
    try:
        pq.write_table(table, temporary)
        if pq.ParquetFile(temporary).metadata.num_rows != len(
            staged
        ) or not pq.ParquetFile(temporary).schema_arrow.equals(schema):
            raise RuntimeError("新片临时文件验收失败")
        with open(temporary, "r+b") as handle:
            os.fsync(handle.fileno())
        with open(temporary, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        if _sector_store_snapshot() != snapshot:
            raise RuntimeError("仓在临时片准备期间发生变化，停止补缺")
        # NTFS硬链接具有目标已存在时失败的语义，不覆盖现有片。
        os.link(temporary, final)
        published = True
        after_publish = _sector_store_snapshot()
        if (
            after_publish["manifest_sha256"] != snapshot["manifest_sha256"]
            or [f for f in after_publish["files"] if f[0] != final] != snapshot["files"]
            or after_publish["rows"] - len(staged) != snapshot["rows"]
        ):
            raise RuntimeError("仓在新片发布期间发生变化，停止补缺")
        _save_manifest(proposed)
    except Exception as error:
        with open(MANIFEST, encoding="utf-8") as handle:
            disk_manifest = json.load(handle)
        if published and disk_manifest == proposed:
            m.clear()
            m.update(proposed)
            audit["commit"] = {
                "part": final,
                "part_sha256": digest,
                "added": len(staged),
                "rows_after": proposed["tdx_sector_daily"]["rows"],
                "manifest_acknowledgement_error": str(error),
            }
            return len(staged)
        if published:
            with open(final, "rb") as handle:
                still_owned = hashlib.sha256(handle.read()).hexdigest() == digest
            if still_owned:
                os.remove(final)
        raise
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    m.clear()
    m.update(proposed)
    audit["commit"] = {
        "part": final,
        "part_sha256": digest,
        "added": len(staged),
        "rows_after": proposed["tdx_sector_daily"]["rows"],
    }
    return len(staged)


def _existing_sector_keys(keys):
    """只读现有键列；任何分片读取失败均中止，避免误当不存在。"""
    requested = set(keys)
    found = set()
    for part in glob.glob(os.path.join(OUT, "tdx_sector_daily", "part_*.parquet")):
        frame = pd.read_parquet(part, columns=["code", "trade_date"])
        found.update(
            (str(c), str(d))
            for c, d in frame.itertuples(index=False, name=None)
            if (str(c), str(d)) in requested
        )
    return found


def _sync_sector_missing(keys, m, audit=None):
    """每缺键仅一次小请求，先核响应合同；过滤失效立即中止。"""
    from datetime import datetime, timezone
    import hashlib
    import json

    requested = {(str(c), str(d)) for c, d in keys}
    if len(requested) > 128:
        raise ValueError("显式缺键最多128项")
    for c, d in requested:
        if len(c) != 6 or not c.isdigit() or not c.startswith(("880", "881")):
            raise ValueError("无效通达信板块代码")
        if datetime.strptime(d, "%Y%m%d").strftime("%Y%m%d") != d:
            raise ValueError("无效日期")
    snapshot = _sector_store_snapshot()
    _validate_sector_store(m, snapshot)
    pending = requested - _existing_sector_keys(requested)
    audit = audit if audit is not None else {}
    audit.setdefault("rejected", [])
    staged = []
    required = {"code", "trade_date"}
    for code, day in sorted(pending):
        reply = _get(
            "/api/data/table/tdx_sector_daily",
            {"code": code, "start_date": day, "end_date": day, "limit": 2, "offset": 0},
        )
        received_at = datetime.now(timezone.utc).isoformat()
        rows, cols = reply.get("rows"), reply.get("columns")
        total = reply.get("total")
        if (
            not isinstance(rows, list)
            or not isinstance(cols, list)
            or len(cols) != len(set(cols))
        ):
            raise ValueError("响应行列合同不完整")
        if (
            not isinstance(total, int)
            or isinstance(total, bool)
            or total != len(rows)
            or total > 1
        ):
            raise ValueError("过滤失效/重复键/分页响应：不继续扫全市场")
        if not rows:
            continue
        if not required <= set(cols) or len(rows[0]) != len(cols):
            raise ValueError("响应字段合同不完整")
        row = dict(zip(cols, rows[0]))
        if (str(row["code"]), str(row["trade_date"])) != (code, day):
            raise ValueError("响应代码日期与显式缺键不匹配")
        reason = _row_rejection(row)
        if (
            reason is None
            and row.get("_fetched_at") is not None
            and not isinstance(row["_fetched_at"], str)
        ):
            reason = "source_timestamp_invalid"
        if reason:
            audit["rejected"].append(
                {"code": code, "trade_date": day, "reason": reason, "source_row": row}
            )
            continue
        row.setdefault("_fetched_at", None)
        row["actual_received_at"] = received_at
        row["source_provider"] = "tdx-trading-table"
        row["source_endpoint"] = "/api/data/table/tdx_sector_daily"
        row["source_request_parameters"] = json.dumps(
            {"code": code, "start_date": day, "end_date": day, "limit": 2, "offset": 0},
            sort_keys=True,
        )
        row["source_response_json_sha256"] = hashlib.sha256(
            json.dumps(
                reply, sort_keys=True, ensure_ascii=False, allow_nan=False
            ).encode("utf-8")
        ).hexdigest()
        staged.append(row)
    # 写前再次排除已有键，保留原片与旧价格，原量额NULL不转换为0。
    existing = _existing_sector_keys(requested)
    staged = [
        r for r in staged if (str(r["code"]), str(r["trade_date"])) not in existing
    ]
    if not staged:
        return 0
    return _commit_sector_missing(staged, m, audit, snapshot)


if __name__ == "__main__":
    main()
