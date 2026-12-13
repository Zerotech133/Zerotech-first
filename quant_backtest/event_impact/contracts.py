# -*- coding: utf-8 -*-
"""event/v1 契约：八字段、时区、可知时点、unknown 纪律。

与曹操（t92）对齐的八字段里，**四个是我们唯一能保证真实的**：`event_id` / `first_seen_at`
/ `source_version` / `symbol`；`published_at` 允许 `"unknown"`（写 `granularity: date_only`
+ `provenance.raw_date`），但**绝不用事件日回填**。

三条硬纪律：
1. `first_seen_at >= published_at`；倒挂 → 标 `clock_anomaly` 并**剔除**，不修正不猜。
2. `granularity: date_only` 的事件永不进交易链路（本包是研究引擎，只出研究收益）。
3. 任何 `None` 不许出现：缺失写 `"unknown"` 并登记进 `unknown_fields`。
"""
from __future__ import annotations

from datetime import datetime, timezone

SCHEMA_EVENT = "event_study/event/v1"
SCHEMA_RESULT = "event_study/result/v1"
ENGINE_VERSION = "event_impact/0.1"
BENCHMARK_VERSION = "market_ew/v1（快照内等权、同锚同窗、不按市值加权）"

UNKNOWN = "unknown"
SOURCES = ("cninfo", "lhb", "block_trade", "report_rc", "news", "synthetic")
# 2026-12-13 t98（R13）：timezone 从必填项移出 —— 缺失时**逐事件**拒绝 reason=timezone_missing，
# 不整批 400，也绝不默认猜时区（默认值 = 伪造可知时点）。
REQUIRED = ("event_id", "source", "source_version", "event_type", "symbol",
            "published_at", "first_seen_at", "effective_at")
GRANULARITIES = ("timestamp", "date_only", UNKNOWN)
DEFAULT_TZ = "Asia/Shanghai"


class ContractError(ValueError):
    """输入不满足 event/v1。调用方必须把它转成 4xx，不得静默降级。"""


def parse_ts(value, field):
    """解析带时区的 ISO 8601。**不接受 naive 时间**（否则时区只能靠猜）。"""
    if not isinstance(value, str) or not value.strip():
        raise ContractError("%s required (ISO 8601 with offset)" % field)
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        raise ContractError("%s is not ISO 8601: %r" % (field, value))
    if dt.tzinfo is None:
        raise ContractError("%s must carry a timezone offset (got naive %r)" % (field, value))
    return dt


def _require(obj, key, where):
    if key not in obj or obj[key] in (None, ""):
        raise ContractError("%s.%s required（缺失不得留 None）" % (where, key))
    return obj[key]


def validate_event(ev, idx=0):
    """单条事件校验 → 规范化 dict（含 derived effective_at / unknown_fields）。"""
    where = "events[%d]" % idx
    if not isinstance(ev, dict):
        raise ContractError("%s must be an object" % where)

    eid = _require(ev, "event_id", where)
    src = _require(ev, "source", where)
    if src not in SOURCES:
        raise ContractError("%s.source %r not in %s" % (where, src, list(SOURCES)))
    sver = _require(ev, "source_version", where)
    etype = _require(ev, "event_type", where)
    sym = _require(ev, "symbol", where)

    # 2026-12-13 t98（R13）：缺真时区不再让整批失败 —— 逐事件拒绝 reason=timezone_missing。
    # **禁止**默认 Asia/Shanghai 猜（那是伪造可知时点）。
    tz_raw = ev.get("timezone")
    tz_missing = not (isinstance(tz_raw, str) and "/" in tz_raw)
    tz = None if tz_missing else tz_raw

    first_seen = parse_ts(_require(ev, "first_seen_at", where), where + ".first_seen_at")

    # granularity 三值（R13）：timestamp / date_only / unknown
    gran = ev.get("granularity") or "timestamp"
    if gran not in ("timestamp", "date_only", "unknown"):
        raise ContractError("%s.granularity must be timestamp|date_only|unknown" % where)
    prov = dict(ev.get("provenance") or {})
    pub_raw = ev.get("published_at")
    unknown_fields = []

    if pub_raw in (None, "", UNKNOWN) or gran in ("date_only", "unknown"):
        # 允许「不知道发布时刻」，但必须显式声明，并把原始日留在 provenance
        published = None
        if gran == "timestamp":
            gran = "date_only"
        if not prov.get("raw_date"):
            raise ContractError(
                "%s.published_at unknown 时必须给 provenance.raw_date（禁止用事件日回填）" % where)
        unknown_fields.append("published_at")
    else:
        published = parse_ts(pub_raw, where + ".published_at")

    # 采集时刻若是**估算值**，仍可用但必须登记（R13：unknown_fields 非空 ⇒ 交易候选必须 False）
    if ev.get("first_seen_at_estimated") is True:
        unknown_fields.append("first_seen_at")

    # 派生 effective_at：可决策时刻 = max(published, first_seen)；published 未知取 first_seen
    eff = first_seen if published is None else max(published, first_seen)
    eff_raw = ev.get("effective_at")
    if eff_raw not in (None, "", UNKNOWN):
        declared = parse_ts(eff_raw, where + ".effective_at")
        if declared != eff:
            raise ContractError(
                "%s.effective_at %s != 派生值 %s（effective_at 必须与 max(published,first_seen) 一致）"
                % (where, declared.isoformat(), eff.isoformat()))

    anomaly = bool(published is not None and first_seen < published)
    if anomaly:
        prov["clock_anomaly"] = True

    out = {
        # 2026-12-13 t93（captain）：RFC3339 规范化会把 Z 改成 +00:00。
        # 若下游要逐字符保留原串（关羽 N9），必须另存 raw 原文，不与规范化字段混用。
        "raw": {"published_at": pub_raw if pub_raw is not None else UNKNOWN,
                "first_seen_at": ev.get("first_seen_at"),
                "available_at": eff_raw if eff_raw is not None else UNKNOWN},
        "event_id": str(eid), "source": src, "source_version": str(sver),
        "event_type": str(etype), "symbol": str(sym), "timezone": tz,
        "timezone_missing": tz_missing,
        "granularity": gran,
        "published_at": published.isoformat() if published else UNKNOWN,
        "first_seen_at": first_seen.isoformat(),
        "effective_at": eff.isoformat(),
        "provenance": prov,
        "clock_anomaly": anomaly,
        "unknown_fields": unknown_fields,
    }
    return out


def validate_events(events):
    if not isinstance(events, list) or not events:
        raise ContractError("events must be a non-empty list")
    seen = set()
    out = []
    for i, ev in enumerate(events):
        e = validate_event(ev, i)
        if e["event_id"] in seen:
            raise ContractError("duplicate event_id %r" % e["event_id"])
        seen.add(e["event_id"])
        out.append(e)
    return out


def now_utc():
    return datetime.now(timezone.utc)
