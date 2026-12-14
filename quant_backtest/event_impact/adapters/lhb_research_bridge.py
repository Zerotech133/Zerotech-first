# -*- coding: utf-8 -*-
"""龙虎榜研究桥（t149）：`lhb_research_candidate/v1` + t147 采集回执 → event/v1（**仅研究**）。

职责边界：
- 候选本身缺「真实发布时间」与「真实 first_seen」（t145：timezone_proven=false,
  first_seen_at="unknown", asof_available="unknown"）。
- 只有找到 t147 的**逐页采集回执**（`<OUT>/ts_top_list/_receipts/receipts.jsonl` 的形制），
  才允许把候选抬进研究引擎：`first_seen_at = 回执 received_at`（UTC ISO 原文），
  `timezone = "Asia/Shanghai"` 只是**市场时区**（解释市场收盘用），**不是**给源
  `_fetched_at` 补时区 —— 源 `_fetched_at` 仍只作 provenance 的原文保留。
- `granularity` 恒 `"date_only"`、`published_at` 恒 `"unknown"`：
  ⇒ 研究引擎 `trade_gate=false` / `trade_gate_reason="timestamp_granularity_date"`；
  ⇒ 交易桥 `plan_event_trades` 一律 reject `timestamp_granularity_date`。

拒收原因（`build_study_events` 返回的 rejected 里明确给出，不静默丢弃）：
  receipt_missing            找不到该候选的回执（无回执不得进研究）
  receipt_table_mismatch     回执 table != "ts_top_list"
  receipt_row_keys_mismatch  显式绑定了 receipt_id，但该回执的 row_keys 不含此候选的键
  receipt_invalid            回执 received_at 不可解析 / 无时区 / 关键字段缺失
  candidate_invalid          候选结构缺关键字段
"""
from __future__ import annotations

from datetime import datetime

from .lhb_top_list import SCHEMA as CANDIDATE_SCHEMA, SOURCE, SOURCE_VERSION
from .lhb_top_list import NotTradableError  # noqa: F401  (re-export 便于统一拒绝口)

BRIDGE_SCHEMA = "lhb_research_bridge/v1"
RECEIPT_TABLE = "ts_top_list"
RECEIPT_KEY_COLS = ("ts_code", "trade_date", "reason")

REASON_RECEIPT_MISSING = "receipt_missing"
REASON_RECEIPT_TABLE_MISMATCH = "receipt_table_mismatch"
REASON_RECEIPT_ROW_KEYS_MISMATCH = "receipt_row_keys_mismatch"
REASON_RECEIPT_INVALID = "receipt_invalid"
REASON_CANDIDATE_INVALID = "candidate_invalid"
# 2026-12-15 t151：候选自报的 provenance.dedup_key 与 (symbol, raw_date, rank_reason)
# 不一致 → 拒收（防「伪造 dedup_key 指向别人的回执」把别的事件挂到本候选上）。
REASON_CANDIDATE_KEY_MISMATCH = "candidate_key_mismatch"


def _key_tuple(values):
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        return None
    return tuple(str(x) for x in values)


def _receipt_row_keys(receipt):
    """回执的 row_keys → set[tuple]；结构不合法返回 None。"""
    rk = receipt.get("row_keys")
    if not isinstance(rk, list):
        return None
    out = set()
    for k in rk:
        t = _key_tuple(k)
        if t is None:
            return None
        out.add(t)
    return out


def _parse_ts(value):
    """回执 received_at 必须是**带时区**的 ISO 8601；naive/不可解析 → None。"""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt


def _candidate_fields(cand):
    """抽候选的关键字段 → (fields|None, reason, detail)。

    2026-12-15 t151：匹配键**固定为** `(symbol, raw_date, rank_reason)`。
    若候选给了 `provenance.dedup_key` 且与它不等（或长度不是 3）→ 拒收
    `candidate_key_mismatch` —— 防止伪造 dedup_key 指向别人的回执。
    """
    if not isinstance(cand, dict):
        return None, REASON_CANDIDATE_INVALID, "candidate must be an object"
    if cand.get("schema") != CANDIDATE_SCHEMA:
        return None, REASON_CANDIDATE_INVALID, "schema != %s" % CANDIDATE_SCHEMA
    cid = cand.get("candidate_id")
    sym = cand.get("symbol")
    prov = cand.get("provenance")
    if not cid or not sym or not isinstance(prov, dict):
        return None, REASON_CANDIDATE_INVALID, "candidate_id/symbol/provenance required"
    raw_date = prov.get("raw_date")
    rank_reason = prov.get("rank_reason")
    if raw_date is None or rank_reason is None:
        return None, REASON_CANDIDATE_INVALID, \
            "provenance.raw_date / provenance.rank_reason required"
    canonical = (str(sym), str(raw_date), str(rank_reason))
    dedup = prov.get("dedup_key")
    if dedup is not None:
        declared = _key_tuple(dedup)
        if declared is None or declared != canonical:
            return None, REASON_CANDIDATE_KEY_MISMATCH, (
                "provenance.dedup_key %r != (symbol, raw_date, rank_reason) %r"
                % (dedup, list(canonical)))
    key = canonical
    return {
        "candidate_id": str(cid),
        "symbol": str(sym),
        "raw_date": str(raw_date),
        "rank_reason": str(rank_reason),
        "key": key,
        "raw_fetch_time": cand.get("raw_fetch_time", "unknown"),
        "bound_receipt_id": prov.get("receipt_id"),
    }, "", ""


def _receipt_valid(r):
    """回执结构 + received_at 带时区校验；返回 (dt, 原因)。"""
    if not isinstance(r, dict):
        return None, "receipt is not an object"
    rid = r.get("receipt_id")
    if not rid:
        return None, "receipt_id missing"
    dt = _parse_ts(r.get("received_at"))
    if dt is None:
        return None, "received_at missing / unparsable / naive (需带时区 ISO 8601)"
    return dt, ""


def _pick_receipt(cfields, receipts):
    """按候选找回执 → (receipt, reason)。

    优先按候选 `provenance.receipt_id` 显式绑定（若有），再按其 row_keys 里的连接键
    (ts_code, trade_date, reason) 查找。同一候选命中多条时取 received_at 最早的一条
    （最早被采到的时刻最保守），并列按 receipt_id 稳定排序。
    """
    receipt_list = [r for r in receipts if r is not None]
    bound = cfields["bound_receipt_id"]
    if bound:
        hit = [r for r in receipt_list if isinstance(r, dict) and r.get("receipt_id") == bound]
        if not hit:
            return None, REASON_RECEIPT_MISSING
        r = hit[0]
        if r.get("table") != RECEIPT_TABLE:
            return None, REASON_RECEIPT_TABLE_MISMATCH
        keys = _receipt_row_keys(r)
        if keys is None or cfields["key"] not in keys:
            return None, REASON_RECEIPT_ROW_KEYS_MISMATCH
        dt, why = _receipt_valid(r)
        if dt is None:
            return None, REASON_RECEIPT_INVALID
        return r, ""

    matches = []
    for r in receipt_list:
        if not isinstance(r, dict):
            continue
        if r.get("table") != RECEIPT_TABLE:
            continue
        keys = _receipt_row_keys(r)
        if keys is None:
            continue
        if cfields["key"] in keys:
            matches.append(r)
    if not matches:
        # 有无 table 不对但 row_keys 命中同一键的回执 → 给出更准确的原因
        for r in receipt_list:
            if isinstance(r, dict) and r.get("table") != RECEIPT_TABLE:
                keys = _receipt_row_keys(r)
                if keys is not None and cfields["key"] in keys:
                    return None, REASON_RECEIPT_TABLE_MISMATCH
        return None, REASON_RECEIPT_MISSING

    parsed = []
    for r in matches:
        dt, why = _receipt_valid(r)
        if dt is None:
            return None, REASON_RECEIPT_INVALID
        parsed.append((dt, str(r.get("receipt_id")), r))
    parsed.sort(key=lambda x: (x[0], x[1]))
    return parsed[0][2], ""


def build_study_events(candidates, receipts):
    """候选 + 回执 → (events, rejected)。

    events 可直接喂 `run_event_study(events, snapshot_dir, asof_day)`；
    rejected 里的候选不进入研究，原因明确可辨。
    """
    receipts = list(receipts or [])
    events, rejected = [], []
    seen_ids = set()
    for i, cand in enumerate(candidates or []):
        cfields, cand_reason, why = _candidate_fields(cand)
        if cfields is None:
            rejected.append({"index": i, "event_id": (
                cand.get("candidate_id") if isinstance(cand, dict) else None) or "unknown",
                "reason": cand_reason, "detail": why})
            continue
        rec, reason = _pick_receipt(cfields, receipts)
        if rec is None:
            rejected.append({"index": i, "event_id": cfields["candidate_id"],
                             "symbol": cfields["symbol"], "key": list(cfields["key"]),
                             "reason": reason,
                             "detail": "无可用采集回执：%s" % reason})
            continue
        rid = str(rec.get("receipt_id"))
        eid = cfields["candidate_id"]
        if eid in seen_ids:
            eid = "%s:%s" % (eid, rid)
        seen_ids.add(eid)
        events.append({
            "event_id": eid,
            "source": SOURCE,
            "source_version": SOURCE_VERSION,
            "event_type": "lhb_listing",
            "symbol": cfields["symbol"],
            # 市场时区：仅用于解释市场收盘；**不是**给源 _fetched_at 补时区
            "timezone": "Asia/Shanghai",
            "granularity": "date_only",
            "published_at": "unknown",
            "first_seen_at": rec.get("received_at"),
            "provenance": {
                "raw_date": cfields["raw_date"],
                "rank_reason": cfields["rank_reason"],
                "raw_fetch_time": cfields["raw_fetch_time"],
                "dedup_key": list(cfields["key"]),
                "receipt_id": rid,
                "source_endpoint": rec.get("source_endpoint", "unknown"),
                "source_response_json_sha256": rec.get(
                    "source_response_json_sha256", "unknown"),
                "source_request_parameters": rec.get(
                    "source_request_parameters", "unknown"),
            },
        })
    return events, rejected


def run_bridged_study(candidates, receipts, snapshot_dir, asof_day, **kwargs):
    """一步到位：build_study_events → run_event_study。

    返回 {"events", "rejected", "study"}。**rejected 不进入 study 的任何分母**
    （count 只反映真正送进 run_event_study 的事件）。
    """
    from ..engine import run_event_study

    events, rejected = build_study_events(candidates, receipts)
    if not events:
        # engine.validate_events 要求非空列表：没有可研究事件时直接返回空研究体，
        # 不调用引擎（也不让 ContractError 掩盖「候选都被桥拒收」的事实）。
        from ..contracts import (SCHEMA_RESULT, ENGINE_VERSION, BENCHMARK_VERSION)

        study = {
            "schema": SCHEMA_RESULT, "kind": "event_study",
            "tradability": "not_assumed",
            "engine_version": ENGINE_VERSION,
            "benchmark_version": BENCHMARK_VERSION,
            "results": [], "excluded": [],
            "coverage": {"n_events_input": 0, "n_events_research_valid": 0,
                         "n_excluded_total": 0, "n_events_total": 0},
            "note": "bridge: no candidate passed receipt check (见 rejected)；未运行引擎",
        }
    else:
        study = run_event_study(events, snapshot_dir, asof_day, **kwargs)
    return {"bridge_schema": BRIDGE_SCHEMA, "events": events,
            "rejected": rejected, "study": study}
