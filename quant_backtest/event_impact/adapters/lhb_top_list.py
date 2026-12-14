# -*- coding: utf-8 -*-
"""龙虎榜 `ts_top_list` → `lhb_research_candidate/v1`（**只读、只研究、不可交易**）。

事实基础（t134 / t138 实测，分母 56,577 行，采样 3,000 行）：
- 列：`ts_code, trade_date, name, close, pct_change, net_amount, l_buy, l_sell, amount, reason, _fetched_at`
- `_fetched_at`：采样 3000/3000 有值，**全部带秒**，但**没有任何时区/偏移列**；
  时刻分布 `17:00`=1841 / **`01:25`=824** / `17:01`=335 ⇒ 存在**夜间批处理补采**。
- 因此：**发布时间不可证（只有 trade_date）**，**首见时刻不可证（无时区、且部分是补采）**。

设计纪律（本模块的"不做什么"比"做什么"重要）：
1. **不伪造时区**：`_fetched_at` 原样存 `raw_fetch_time`，另标 `timezone_proven=False`；
   **绝不**给它补 `+08:00` 变成 `first_seen_at`。
2. **不伪造首见**：`first_seen_at = "unknown"` 且进 `unknown_fields`。
3. **不伪造 asof**：`asof_available = "unknown"`（没有成功回执 ⇒ 无法证明某天当时可拿到）。
4. **不可交易**：`trade_eligible = False`（常量，不由入参决定）。
5. **不接 event/v1**：`refuse_event_v1()` 一律抛 `NotTradableError`；研究引擎也不得直接吃本结构。
6. 去重键 `(ts_code, trade_date, reason)`：同一票同日可因**多个入选原因**多次上榜，必须都保留。

只读：入参为 DataFrame / records，**不做任何网络请求**，也不写任何文件。
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime

SCHEMA = "lhb_research_candidate/v1"
SOURCE = "lhb"
SOURCE_VERSION = "ts_top_list/v1"

REQUIRED_COLUMNS = ("ts_code", "trade_date", "reason", "_fetched_at")
DATE_RE = re.compile(r"^\d{8}$")

# 候选里恒定不变的"不可交易"声明（写死在结构里，避免上游误改）
TRADE_ELIGIBLE = False
TIMEZONE_PROVEN = False
ASOF_AVAILABLE = "unknown"
FIRST_SEEN_AT = "unknown"
UNKNOWN_FIELDS = ("published_at", "first_seen_at", "asof_available", "timezone")

REJECT_MISSING_FETCHED_AT = "missing_fetched_at"
REJECT_FETCHED_BEFORE_TRADE_DATE = "fetched_at_before_trade_date"
REJECT_BAD_TRADE_DATE = "bad_trade_date"
REJECT_DUPLICATE_KEY = "duplicate_key"
REJECT_MISSING_SYMBOL = "missing_symbol"


class AdapterSchemaError(ValueError):
    """入参结构不满足要求（缺列等）——必须可辨，不能静默返回空列表。"""


class NotTradableError(ValueError):
    """试图把研究候选转成 event/v1 / 交易链时抛出。"""


def _as_records(value):
    """DataFrame / list[dict] → list[dict]（只读，不修改入参）。"""
    if value is None:
        raise AdapterSchemaError("input is None")
    if hasattr(value, "to_dict") and hasattr(value, "columns"):
        cols = [str(c) for c in value.columns]
        missing = [c for c in REQUIRED_COLUMNS if c not in cols]
        if missing:
            raise AdapterSchemaError("missing columns: %s（可用：%s）"
                                     % (",".join(missing), ",".join(cols)))
        return value.to_dict("records")
    if isinstance(value, (list, tuple)):
        if not value:
            return []
        first = value[0]
        if not isinstance(first, dict):
            raise AdapterSchemaError("records must be dicts, got %r" % type(first).__name__)
        missing = [c for c in REQUIRED_COLUMNS if c not in first]
        if missing:
            raise AdapterSchemaError("missing columns: %s（可用：%s）"
                                     % (",".join(missing), ",".join(sorted(first))))
        return [dict(r) for r in value]
    raise AdapterSchemaError("unsupported input type: %s" % type(value).__name__)


def _valid_date(s):
    if not isinstance(s, str) or not DATE_RE.match(s):
        return False
    try:
        datetime.strptime(s, "%Y%m%d")
    except ValueError:
        return False
    return True


def _literal(value):
    """原样保留为字符串；None 明确写成 "unknown"（不猜、不补）。"""
    if value is None:
        return "unknown"
    return str(value)


def to_research_candidates(value):
    """ts_top_list 行 → (candidates, rejects)。

    candidates: list[lhb_research_candidate/v1]，全部 trade_eligible=False
    rejects:    list[{"row_index", "reason", "detail"}]（原因可辨，不静默丢弃）
    """
    rows = _as_records(value)
    candidates, rejects = [], []
    seen = set()

    for i, r in enumerate(rows):
        symbol = r.get("ts_code")
        raw_date = r.get("trade_date")
        reason_txt = r.get("reason")
        raw_fetch = r.get("_fetched_at")

        if not symbol or not str(symbol).strip():
            rejects.append({"row_index": i, "reason": REJECT_MISSING_SYMBOL,
                            "detail": "ts_code 为空"})
            continue
        if not _valid_date(raw_date):
            rejects.append({"row_index": i, "reason": REJECT_BAD_TRADE_DATE,
                            "detail": "trade_date 必须是严格 YYYYMMDD，实际 %r" % (raw_date,)})
            continue
        if raw_fetch is None or str(raw_fetch).strip() == "":
            rejects.append({"row_index": i, "reason": REJECT_MISSING_FETCHED_AT,
                            "detail": "缺 _fetched_at：拒绝，**不得**用交易当日时钟补"})
            continue
        fetch_literal = _literal(raw_fetch)
        # 只做**日期部分**比较（原文不含时区，不能解析成带 tz 的时刻）
        fetch_day = fetch_literal[:10].replace("-", "")
        if _valid_date(fetch_day) and fetch_day < str(raw_date):
            rejects.append({"row_index": i, "reason": REJECT_FETCHED_BEFORE_TRADE_DATE,
                            "detail": "_fetched_at 日期 %s 早于 trade_date %s（倒填，拒收）"
                                      % (fetch_day, raw_date)})
            continue

        reason_key = "" if reason_txt is None else str(reason_txt)
        key = (str(symbol), str(raw_date), reason_key)
        if key in seen:
            rejects.append({"row_index": i, "reason": REJECT_DUPLICATE_KEY,
                            "detail": "重复 (ts_code, trade_date, reason)"})
            continue
        seen.add(key)

        cand_id = "lhb_cand:%s:%s:%s" % (
            symbol, raw_date,
            hashlib.sha1(reason_key.encode("utf-8")).hexdigest()[:8])
        candidates.append({
            "schema": SCHEMA,
            "candidate_id": cand_id,
            "source": SOURCE,
            "source_version": SOURCE_VERSION,
            "event_type": "lhb_listing",
            "symbol": str(symbol),
            "granularity": "date_only",
            "published_at": "unknown",
            # ↓ 原文字面保存，不做任何时区/格式改写
            "raw_fetch_time": fetch_literal,
            "raw_trade_date": str(raw_date),
            "timezone_proven": TIMEZONE_PROVEN,
            "first_seen_at": FIRST_SEEN_AT,
            "asof_available": ASOF_AVAILABLE,
            "trade_eligible": TRADE_ELIGIBLE,
            "unknown_fields": list(UNKNOWN_FIELDS),
            "provenance": {
                "raw_date": str(raw_date),
                "raw_fetch_time": fetch_literal,
                "rank_reason": reason_key,
                "source_columns": {"trade_date": str(raw_date),
                                   "_fetched_at": fetch_literal,
                                   "reason": reason_key},
                "dedup_key": [str(symbol), str(raw_date), reason_key],
            },
            # 明确告诉下游：这不是 event/v1，必须经过合法的时区/回执才能谈交易
            "event_v1_compatible": False,
            "event_v1_reject_reason": "lhb_candidate_research_only",
        })
    return candidates, rejects


def refuse_event_v1(candidate=None):
    """`event/v1` / 交易桥 / 研究引擎的**统一拒绝口**。

    不论传入什么 candidate，都抛 NotTradableError：本结构缺「已证时区」与「成功回执」，
    在补到合法时区来源与回执之前，不得进入 event/v1 契约、研究引擎（engine.run_event_study）
    或交易侧（trading.py）。
    """
    cid = "unknown"
    if isinstance(candidate, dict):
        cid = candidate.get("candidate_id", "unknown")
    raise NotTradableError(
        "lhb_research_candidate/v1 不可进入 event/v1 或交易链：candidate_id=%s 缺"
        "「已证时区」(timezone_proven=False) 与「抓取成功回执」；只能用于 date_only 研究。"
        % cid)
