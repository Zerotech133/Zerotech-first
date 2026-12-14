# -*- coding: utf-8 -*-
"""事件信号交易桥（t94）：把 event/v1 的可交易事件映射成 general_signal/v1，交给 general_bt 执行。

边界（队长已裁）：
- **只做映射**：`available_at` + 冻结快照日历 → `signal_date = T0`（strict_close 锚）；
  执行时点、撮合、费用、滑点、停牌、涨跌停**全部由 general_bt 决定**，本模块**不再 +1、不复制任何执行逻辑**。
- **不信任客户端 payload**：`signal_payload` 一律拒（`client_payload_not_accepted`），
  执行源只能是服务端事件 + 服务端 draft（draft 的保存/校验在马超 t97，本模块只消费 draft 绑定的原时戳）。
- **date_only / clock_anomaly / 无可用会话 ⇒ 不交易**，进 `rejected[]`，不进交易分母。
- 研究侧（`event_study/result/v1`）与交易侧（`event_impact/trade/v1`）是两份结果，互不覆盖。
"""
from __future__ import annotations

from datetime import datetime

import os

from general_bt import get_result, run_general_job

from .asof import first_open_after, resolve_anchor, shift_sessions
from .contracts import ContractError, validate_event
from .data import load_snapshot

SCHEMA_TRADE = "event_impact/trade/v1"
TIMING_MODE = "strict_close"   # 与研究和曹操 §3.3 同一口径；单条记录可自证走哪套时间口径
ENGINE_VERSION = "event_impact/trade-bridge/0.1"

# 拒绝原因枚举（曹操 t92 §3.5 定稿 7 项；本模块只用其中 5 个 + 两个入口级）
REASON_GRANULARITY = "timestamp_granularity_date"
REASON_AVAILABLE = "available_at_unknown"
REASON_TZ = "timezone_missing"
REASON_AFTER_CAL = "event_after_snapshot_calendar"
REASON_NO_SESSION = "no_eligible_session"
REASON_CLOCK = "clock_anomaly"
REASON_MISMATCH = "calendar_mismatch"

ENTRY_CLIENT_PAYLOAD = "client_payload_not_accepted"
REASON_INVALID_CONTRACT = "invalid_event_contract"   # t102：兜底项的正式枚举名

# 拒绝原因全集（写进文档与模块注释，便于对账）
REJECT_REASONS = (
    REASON_CLOCK, REASON_GRANULARITY, REASON_TZ, REASON_AVAILABLE,
    REASON_NO_SESSION, REASON_AFTER_CAL, REASON_MISMATCH, REASON_INVALID_CONTRACT,
)


def _pre_classify(raw):
    """按**字段事实**给拒绝原因；返回 (reason | None, detail)。

    顺序与严重度一致：缺时区 → 粒度/未知发布 → 缺可知时戳 → 其余交给 validate_event。
    这里只看字段是否存在/取值，**不做任何异常文本匹配**。
    """
    if not isinstance(raw, dict):
        return REASON_INVALID_CONTRACT, "event must be an object"
    tz = raw.get("timezone")
    if not tz or tz == "unknown":
        return REASON_TZ, "timezone missing or unknown"
    gran = raw.get("granularity") or "timestamp"
    if gran in ("date_only", "unknown"):
        return REASON_GRANULARITY, "granularity=%s" % gran
    pub = raw.get("published_at")
    if pub in (None, "", "unknown"):
        return REASON_GRANULARITY, "published_at unknown (date_only proxy)"
    fs = raw.get("first_seen_at")
    if fs in (None, "", "unknown"):
        return REASON_AVAILABLE, "first_seen_at missing"
    return None, ""


def _reject_raw(raw, reason, detail):
    """坏事件的统一拒绝记录：event_id 必留，detail 供与原文对账。"""
    d = raw if isinstance(raw, dict) else {}
    return {"event_id": d.get("event_id", "unknown"),
            "symbol": d.get("symbol", "unknown"),
            "available_at": d.get("published_at", "unknown"),
            "reason": reason, "detail": detail}



def _reject(reason, ev, extra=None):
    row = {"event_id": ev.get("event_id", "unknown"),
           "symbol": ev.get("symbol", "unknown"),
           "available_at": ev.get("available_at", "unknown"),
           "reason": reason}
    if extra:
        row.update(extra)
    return row


def plan_event_trades(events, snapshot_dir, asof_day, default_tz="Asia/Shanghai",
                      provided_trading_day=None):
    """纯规划：不执行、不写盘。返回 (plan, rejected)。

    plan: [{event_id, symbol, signal_date, available_at, timezone, delay_days}]
    rejected: [{event_id, symbol, available_at, reason}]

    `provided_trading_day`：**request 级不可信输入**，一律忽略且不参与任何判定，
    只在返回值里回显（防"用户随手填错就废掉整批样本"的拒绝服务）。
    """
    snap = load_snapshot(snapshot_dir)
    calendar = snap["calendar"]
    plan, rejected = [], []
    # 逐事件校验：一条坏事件不得让整批 400（张松 t98：缺时区改逐事件拒绝）
    evs = []
    for i, raw in enumerate(events or []):
        # 字段级分类（t102）：**不靠异常文本 contains 猜严重度**，按字段事实定原因
        reason, detail = _pre_classify(raw)
        if reason:
            rejected.append(_reject_raw(raw, reason, detail))
            continue
        try:
            evs.append(validate_event(raw, i))
        except ContractError as exc:
            # 兜底：其余格式/字段错误统一归到**明确定义的枚举项**，不再出现游离 contract_error
            rejected.append(_reject_raw(raw, REASON_INVALID_CONTRACT, str(exc)[:200]))
    for ev in sorted(evs, key=lambda e: e["event_id"]):
        tz = ev.get("timezone")
        if not tz or tz == "unknown":
            rejected.append(_reject(REASON_TZ, ev))
            continue
        # ① clock_anomaly 必须最先判（倒挂是数据事实，优先于粒度）
        if ev.get("clock_anomaly"):
            rejected.append(_reject(REASON_CLOCK, ev))
            continue
        # ② 粒度/未知字段（published_at 未知必然落到 date_only + unknown_fields）
        if ev.get("granularity") != "timestamp" or ev.get("unknown_fields"):
            rejected.append(_reject(REASON_GRANULARITY, ev,
                                    {"unknown_fields": ev.get("unknown_fields") or []}))
            continue
        # ③ 可知时刻必须能用
        avail = ev.get("effective_at")
        if not avail or avail == "unknown":
            rejected.append(_reject(REASON_AVAILABLE, ev))
            continue
        # ④ strict_close 锚：首个「当日 15:00 收盘 ≥ available_at」的会话日
        try:
            avail_dt = datetime.fromisoformat(str(avail))
        except Exception:
            rejected.append(_reject(REASON_AVAILABLE, ev, {"detail": "unparsable available_at"}))
            continue
        anchor, why = resolve_anchor(calendar, avail_dt, tz)
        if anchor is None:
            rejected.append(_reject(
                REASON_AFTER_CAL if why == "no_session_after_known" else REASON_NO_SESSION, ev,
                {"detail": why}))
            continue
        if anchor not in calendar:      # 显式断言，不靠推导
            rejected.append(_reject(REASON_AFTER_CAL, ev, {"anchor": anchor}))
            continue
        # ② asof 过滤：anchor 晚于 asof 即拒，不能靠 base 400 模糊
        if anchor > str(asof_day):
            rejected.append(_reject(REASON_AFTER_CAL, ev,
                                    {"anchor": anchor, "asof": asof_day}))
            continue
        # ① 真实最早可执行开盘（open≥available_at 的首个会话），与实际成对算延迟
        fe_day = first_open_after(calendar, avail_dt, tz)
        if fe_day is None:
            rejected.append(_reject(REASON_NO_SESSION, ev, {"detail": "no open after known"}))
            continue
        plan.append({"event_id": ev["event_id"], "symbol": ev["symbol"],
                     "signal_date": anchor, "available_at": avail,
                     "timezone": tz,
                     "first_eligible_open": "%sT09:30:00" % fe_day})
    return {"schema": SCHEMA_TRADE, "snapshot_dir": snapshot_dir, "asof": asof_day,
            "snapshot": snap["meta"], "plan": plan, "calendar": calendar,
            "ignored_request_fields": ({"trading_day": provided_trading_day}
                                       if provided_trading_day else {})}, rejected


def run_event_trade(events, snapshot_dir, asof_day, params, *,
                    client_payload=None, client_trading_day=None,
                    default_tz="Asia/Shanghai"):
    """执行桥：规划 → 构造 general_signal/v1 → 调 general_bt → 合并成 trade/v1。

    返回 (http_status, body)。**任何拒绝都在写 job 之前**。
    """
    if client_payload is not None:
        # B 档：客户端 payload 一律拒，零 job、零成交
        return 400, {"ok": False, "error_code": ENTRY_CLIENT_PAYLOAD,
                     "error": "事件交易入口不接受 signal_payload；只接受服务端 draft_id"}

    planned, rejected = plan_event_trades(
        events, snapshot_dir, asof_day, default_tz=default_tz,
        provided_trading_day=client_trading_day)
    if not planned["plan"]:
        return 400, {"ok": False, "error_code": "no_tradable_event",
                     "rejected": rejected,
                     "ignored_request_fields": planned["ignored_request_fields"]}

    sig = {"schema": "general_signal/v1",
           "strategy_id": params.get("strategy_id", "event_bridge"),
           "strategy_version": params.get("strategy_version", "1"),
           "asof": asof_day,
           "signals": [{"symbol": p["symbol"], "signal_date": p["signal_date"],
                        "action": "buy"} for p in planned["plan"]]}
    gp = dict(params)
    gp["strategy_id"] = sig["strategy_id"]
    payload = {"strategy_id": sig["strategy_id"], "snapshot_dir": snapshot_dir,
               "params": gp, "signal_payload": sig}

    st, body = run_general_job(payload)
    if st != 200 or not body.get("ok"):
        return st, {"ok": False, "error_code": "base_engine_rejected",
                    "base_error": body,
                    "rejected": rejected,
                    "ignored_request_fields": planned["ignored_request_fields"]}

    job = body["job"]
    _, view = get_result(job)
    res = (view or {}).get("result") or {}
    trades = res.get("trades") or []

    cal = planned.get("calendar") or []
    by_event = []
    for p in planned["plan"]:
        fills = [t for t in trades if t["symbol"] == p["symbol"]
                 and t["signal_date"] == p["signal_date"]]
        exec_day = fills[0]["exec_date"] if fills else "unknown"
        actual_open = ("%sT09:30:00" % exec_day) if fills else "unknown"
        delay = "unknown"
        if fills:
            # 复用 asof.shift_sessions 断言「执行日 == 信号日的下一个会话」，不靠推导
            nxt = shift_sessions(cal, p["signal_date"], 1)
            assert nxt == exec_day, "执行日必须恰为 signal_date 的下一会话：%s vs %s" % (nxt, exec_day)
            fe = (p["first_eligible_open"] or "")[:8]
            if fe in cal:
                # 延迟按「真实最早可执行开盘 → 实际执行」的会话差，缺日不得算 0
                delay = cal.index(exec_day) - cal.index(fe)
        by_event.append({
            "event_id": p["event_id"], "symbol": p["symbol"],
            "timing_mode": TIMING_MODE,
            "available_at": p["available_at"], "signal_date": p["signal_date"],
            "first_eligible_open": p["first_eligible_open"],
            "exec_date": exec_day,
            "actual_exec_open": actual_open,
            "delay_vs_earliest_days": delay,
            "exec_price": fills[0]["price"] if fills else "unknown",
            "fee": fills[0]["fee"] if fills else "unknown",
            "filled": bool(fills),
        })

    # t132：能不能交易**只由 base 结果决定**，事件侧不重算 reproducible/sha_mismatch。
    # 旧 base job（无 tradable 字段）⇒ null + base_result_legacy，**不得默认 true**。
    if "tradable" in res:
        tradable = res.get("tradable")
        tradable_reason = res.get("tradable_reason")
    else:
        tradable = None
        tradable_reason = "base_result_legacy"

    out = {
        "schema": SCHEMA_TRADE, "kind": "event_trade", "engine_version": ENGINE_VERSION,
        "timing_mode": TIMING_MODE,
        "tradable": tradable, "tradable_reason": tradable_reason,
        "base_job": job,
        "base_schema": res.get("schema"),
        "snapshot": planned["snapshot"],
        "params_effective": res.get("params_effective") or {},
        "summary": res.get("summary") or {},
        "trades": trades,
        "equity_curve": res.get("equity_curve") or [],
        "event_trades": by_event,
        "rejected": rejected,
        "ignored_request_fields": planned["ignored_request_fields"],
        "coverage": {"n_events": len(planned["plan"]) + len(rejected),
                     "n_tradable": len(planned["plan"]),
                     "n_rejected": len(rejected),
                     "rejected_reason_counts": _count_reasons(rejected),
                     "n_filled": sum(1 for r in by_event if r["filled"])},
        "note": ("交易收益 = general_bt 实际成交口径（含 per-side 费用与滑点）；"
                 "不含研究侧 T0 收盘收益，两者不可互相替代。"),
    }
    return 200, {"ok": True, "job": job, "result": out}


def _count_reasons(rejected):
    """按原因计数，并断言没有游离枚举值（t102）。"""
    counts = {}
    for r in rejected:
        k = r.get("reason", "unknown")
        counts[k] = counts.get(k, 0) + 1
    stray = [k for k in counts if k not in REJECT_REASONS]
    assert not stray, "出现未登记的原因：%s" % stray
    return counts
