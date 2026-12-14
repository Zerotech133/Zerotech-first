# -*- coding: utf-8 -*-
"""event/v1 研究引擎：逐事件 T+n 收益 + 等权市场对照 + 覆盖率。

**T0（anchor，研究口径）**：`strict_close` —— 第一个「当日 15:00 收盘 ≥ available_at」
的交易日（`available_at = max(published_at, first_seen_at)`）。
- 18:00 盘后发布 → 次日（当日收盘在发布之前，绝不作为信号）
- 周五 18:00 / 周六 18:00 → 下周一（跨周末）
- 08:00 开盘前发布 → 当日（当日收盘在 08:00 之后）；但**同日开盘不可成交**
- 盘中 10:00 发布 → 当日（当日收盘已在事件之后）

**交易桥口径（给桥接方，本包不实现）**：桥的 `signal_date` = **首次 15:00 收盘 ≥ available_at
的那个会话日**（即上式 T0），执行由 `general_bt` 放到该日**下一交易日开盘**，桥**不得再 +1**。
因此实际执行可能比研究 T0 收盘**晚一个交易日**（盘后与盘前事件均如此，见
`delay_vs_earliest_days`）；研究侧只按收盘计价，不假设任何时点可成交。

**`trade_gate` 语义（重要）**：它只是「时间粒度是否允许进入交易候选」的**候选标记**，
**不是「已可交易」**：`status=unknown`（无行情 / 无对照 / 超出快照）的行同样会是 true。
是否真的下单由桥结合日历、快照、可成交性最终决定；研究层不越权。
"""
from __future__ import annotations

import hashlib
import json

from . import asof, bench, data
from .contracts import (BENCHMARK_VERSION, ENGINE_VERSION, SCHEMA_RESULT, UNKNOWN,
                        validate_events)

NOTE = ("研究口径：非交易收益（research-only）。T+n = close[T0+n]/close[T0]-1，"
        "T0 为可知时刻之后下一合法交易日；不假设可在任何时点成交，未计入费用与滑点。")


def _digest(payload):
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True)
                          .encode("utf-8")).hexdigest()


def run_event_study(events, snapshot_dir, asof_day,
                    horizons=(1, 3, 5), open_time="09:30", default_tz="Asia/Shanghai"):
    """events: event/v1 列表；snapshot_dir: 合成日线快照；asof_day: 'YYYYMMDD'。"""
    evs = validate_events(events)
    snap = data.load_snapshot(snapshot_dir)
    bars, calendar = snap["bars"], snap["calendar"]
    if open_time != "09:30":
        from datetime import time as _t
        hh, mm = open_time.split(":")
        open_at = _t(int(hh), int(mm))
    else:
        open_at = asof.OPEN_TIME

    rows, excluded = [], []
    asof_end = asof_day + "T23:59:59"

    for ev in sorted(evs, key=lambda e: e["event_id"]):
        # 2026-12-13 t98（R13）：时区缺失 → 逐事件拒绝，不猜、不整批失败
        if ev.get("timezone_missing"):
            excluded.append({"event_id": ev["event_id"], "reason": "timezone_missing",
                             "source_reason": "timezone_missing",
                             "detail": "timezone 缺失或非 IANA 名；禁止默认猜测（会伪造可知时点）"})
            continue
        tz = ev["timezone"] or default_tz
        # 交易门（R13）：granularity=="timestamp" **且** unknown_fields 为空，才可能是候选。
        # 注意：true 只是「候选」，不是「已可交易」——最终由桥结合日历/快照决定。
        gate = (ev["granularity"] == "timestamp") and not ev["unknown_fields"]
        if ev["granularity"] == "date_only":
            gate_reason = "timestamp_granularity_date"
        elif ev["granularity"] == UNKNOWN or ev["unknown_fields"]:
            gate_reason = "available_at_unknown"
        else:
            gate_reason = "ok"
        row = {"event_id": ev["event_id"], "symbol": ev["symbol"],
               "source": ev["source"], "source_version": ev["source_version"],
               "event_type": ev["event_type"], "granularity": ev["granularity"],
               "published_at": ev["published_at"],
               "first_seen_at": ev["first_seen_at"],
               "available_at": ev["effective_at"],      # 曹操 t92 新名
               "effective_at": ev["effective_at"],      # 兼容别名（赵云页面已按此名渲染）
               # 原串逐字符保留（关羽 t94 N9：规范化会把 Z 变成 +00:00，不能当原文）
               "published_at_raw": ev["raw"]["published_at"],
               "first_seen_at_raw": ev["raw"]["first_seen_at"],
               "available_at_raw": ev["raw"]["available_at"],
               "trade_gate": gate,
               "trade_gate_reason": gate_reason,
               "unknown_fields": list(ev["unknown_fields"])}

        if ev["clock_anomaly"]:
            excluded.append({"event_id": ev["event_id"], "reason": "clock_anomaly",
                             "source_reason": "clock_anomaly",
                             "detail": "first_seen_at < published_at，按纪律剔除不修正"})
            continue
        local_date = asof.to_market_tz(
            __import__("datetime").datetime.fromisoformat(ev["effective_at"]), tz
        ).strftime("%Y%m%d")
        if local_date > asof_day:
            excluded.append({"event_id": ev["event_id"],
                             "reason": "event_after_snapshot_calendar",
                             "source_reason": "after_asof",
                             "detail": "effective_at 本地日 %s 晚于 asof %s"
                                       % (local_date, asof_day)})
            continue

        eff_dt = __import__("datetime").datetime.fromisoformat(ev["effective_at"])
        anchor, rule = asof.resolve_anchor(calendar, eff_dt, tz)
        first_open = asof.first_open_after(calendar, eff_dt, tz, open_at)
        row["anchor"] = anchor or UNKNOWN
        row["trading_day"] = anchor or UNKNOWN     # 与 anchor 同义；桥用于交叉校验
        row["anchor_rule"] = rule
        row["timing_mode"] = asof.TIMING_POLICY    # 曹操 t92 定稿：恒 strict_close
        row["close_cutoff_at"] = (asof.market_close_dt(anchor, tz).isoformat()
                                  if anchor else UNKNOWN)
        row["first_eligible_open"] = (asof.market_open_dt(first_open, tz).isoformat()
                                      if first_open else UNKNOWN)  # 仅对照，非 signal_date
        lag = asof.extra_lag_days(calendar, anchor, first_open)
        row["delay_vs_earliest_days"] = UNKNOWN if lag is None else lag
        row["actual_exec_open"] = UNKNOWN   # 由 general_bt 执行后回填；研究侧不假设成交
        if anchor is None:
            # R13：契约定稿把「无可用会话」列为 rejected 原因 ⇒ 剔除，不进研究分母。
            # （旧行为是留一行 status=unknown 并计入分母；此处**改变了排除集合**，
            #   报告里给出了前后分母读数作证据。）
            excluded.append({"event_id": ev["event_id"],
                             "reason": "no_eligible_session",
                             "source_reason": "no_session_after_known",
                             "detail": "available_at 之后（快照日历内）无任何交易日"})
            continue

        series = bars.get(ev["symbol"])
        base = series.get(anchor) if series else None
        returns, benchmarks, excess = {}, {}, {}
        reasons = []
        for h in horizons:
            k = str(h)
            tgt = asof.shift_sessions(calendar, anchor, h)
            if tgt is None:
                returns[k] = UNKNOWN
                reasons.append("h%s:beyond_snapshot" % k)
            elif base is None or tgt not in series:
                returns[k] = UNKNOWN
                reasons.append("h%s:missing_bar" % k)
            else:
                returns[k] = series[tgt] / base - 1.0

            b = bench.bench_return(bars, anchor, h)
            benchmarks[k] = {"return": b["value"], "n_used": b["n_used"],
                             "version": b["version"], "reason": b["reason"]}
            if isinstance(returns[k], float) and isinstance(b["value"], float):
                excess[k] = returns[k] - b["value"]
            else:
                excess[k] = UNKNOWN

        row["returns"] = returns
        row["benchmark"] = benchmarks
        row["excess"] = excess
        row["status"] = "ok" if all(isinstance(v, float) for v in returns.values()) else "unknown"
        row["reason"] = "ok" if row["status"] == "ok" else ";".join(reasons) or "partial"
        rows.append(row)

    # 2026-12-13 t100（黄忠 t96）：双分母必须显式 —— 读者曾把 n_events_total=19 当成输入总数。
    #   n_events_input           原始输入条数（含所有被拒的）
    #   n_events_research_valid  真正进了研究分母的条数（= len(rows)）
    #   n_excluded_total         被拒条数（= len(excluded)）
    # 恒等式：n_events_input == n_events_research_valid + n_excluded_total
    # n_events_total 保留为兼容别名，值等于 n_events_research_valid（不要改成输入数）。
    coverage = {"n_events_input": len(evs),
                "n_events_research_valid": len(rows),
                "n_excluded_total": len(excluded),
                "n_events_total": len(rows),          # 兼容别名（= 研究有效，不是输入）
                "n_date_only_proxy": sum(1 for r in rows if r["granularity"] == "date_only"),
                "n_with_delay": sum(1 for r in rows
                                    if r.get("delay_vs_earliest_days") == 1),
                "n_with_extra_lag": sum(1 for r in rows      # 兼容别名
                                        if r.get("delay_vs_earliest_days") == 1),
                # 剔除项**不在**上面任何分母里（分母只含纳入研究的事件）
                "n_excluded_clock_anomaly": sum(1 for e in excluded
                                                if e["reason"] == "clock_anomaly"),
                "n_excluded_after_asof": sum(1 for e in excluded
                                             if e.get("source_reason") == "after_asof"),
                "n_excluded_no_eligible_session": sum(
                    1 for e in excluded if e["reason"] == "no_eligible_session"),
                "n_excluded_timezone_missing": sum(
                    1 for e in excluded if e["reason"] == "timezone_missing")}
    for h in horizons:
        k = str(h)
        got_ret = [r for r in rows if isinstance((r.get("returns") or {}).get(k), float)]
        got_exc = [r for r in rows if isinstance((r.get("excess") or {}).get(k), float)]
        coverage[k] = {
            "n_events": len(rows), "n_return": len(got_ret), "n_excess": len(got_exc),
            "pct_return": round(100.0 * len(got_ret) / len(rows), 2) if rows else 0.0,
            "pct_excess": round(100.0 * len(got_exc) / len(rows), 2) if rows else 0.0,
        }

    return {
        "schema": SCHEMA_RESULT, "kind": "event_study", "tradability": "not_assumed",
        "note": NOTE, "engine_version": ENGINE_VERSION,
        "benchmark_version": BENCHMARK_VERSION,
        "asof": asof_day, "horizons": list(horizons),
        # 2026-12-14 t118（P0-1）：快照身份三态与 reproducible 必须透传到研究结果
        "snapshot": {k: snap["meta"].get(k, UNKNOWN) for k in
                     ("sha256", "declared_sha256", "actual_sha256", "sha_mismatch",
                      "reproducible", "reproducibility_note",
                      "source", "bar_count", "snapshot_id", "n_symbols",
                      "n_sessions", "path")},
        "results": rows, "coverage": coverage, "excluded": excluded,
        "input_digest": _digest({"events": sorted(evs, key=lambda e: e["event_id"]),
                                 "asof": asof_day,
                                 "horizons": list(horizons),
                                 "snapshot_sha256": snap["meta"]["sha256"]}),
    }
