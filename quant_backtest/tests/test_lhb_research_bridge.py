# -*- coding: utf-8 -*-
"""t149：龙虎榜研究桥（candidate + 采集回执 → event/v1 研究输入）的正控与负控。

全部离线：tmp 快照（`event_impact.fixture.make_snapshot`）+ 合成候选/回执；
不读真实 data/tdx、不读 snapshots、不打网络。**当前没有真实采集回执**，本文件
不产出也不声称任何真实事件研究结果。
"""
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
QB = os.path.dirname(HERE)
REPO = os.path.dirname(QB)
if QB not in sys.path:
    sys.path.insert(0, QB)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from event_impact import run_event_study                       # noqa: E402
from event_impact.adapters import (BRIDGE_SCHEMA,               # noqa: E402
                                   REASON_RECEIPT_INVALID,
                                   REASON_RECEIPT_MISSING,
                                   REASON_RECEIPT_ROW_KEYS_MISMATCH,
                                   REASON_RECEIPT_TABLE_MISMATCH,
                                   build_study_events, run_bridged_study)
from event_impact.adapters.lhb_top_list import SCHEMA as CAND_SCHEMA  # noqa: E402
from event_impact.fixture import make_snapshot                    # noqa: E402
from event_impact.trading import plan_event_trades                 # noqa: E402

FENCED = "2026-09-24 17:00:32"            # 源 _fetched_at 原文（无时区）
RECEIVED_UTC = "2025-01-07T17:00:32+00:00"  # 回执 received_at（UTC 带偏移）
RAW_DATE = "20250106"
SYMBOL = "600000.SH"


@pytest.fixture()
def snap(tmp_path):
    s = make_snapshot(str(tmp_path / "snap"), n_days=24, start="20250102")
    return s


def _cand(symbol=SYMBOL, raw_date=RAW_DATE, reason="当日换手率达到20%的前5只证券",
          receipt_id=None, cid=None):
    prov = {"raw_date": raw_date, "raw_fetch_time": FENCED, "rank_reason": reason,
            "dedup_key": [symbol, raw_date, reason]}
    if receipt_id:
        prov["receipt_id"] = receipt_id
    return {
        "schema": CAND_SCHEMA,
        "candidate_id": cid or ("lhb_cand:%s:%s:demo" % (symbol, raw_date)),
        "source": "lhb", "source_version": "ts_top_list/v1",
        "event_type": "lhb_listing", "symbol": symbol,
        "granularity": "date_only", "published_at": "unknown",
        "raw_fetch_time": FENCED, "raw_trade_date": raw_date,
        "timezone_proven": False, "first_seen_at": "unknown",
        "asof_available": "unknown", "trade_eligible": False,
        "unknown_fields": ["published_at", "first_seen_at", "asof_available", "timezone"],
        "provenance": prov,
        "event_v1_compatible": False, "event_v1_reject_reason": "lhb_candidate_research_only",
    }


def _receipt(keys, received_at=RECEIVED_UTC, table="ts_top_list", rid="rcpt_demo_1"):
    return {
        "schema": "tdx_page_receipt/v1", "receipt_id": rid, "table": table,
        "source_provider": "tdx-trading-table",
        "source_endpoint": "/api/data/table/ts_top_list",
        "source_request_parameters": '{"limit": 5000, "offset": 0}',
        "source_response_json_sha256": "a" * 64,
        "received_at": received_at, "rows": len(keys), "rows_kept": len(keys),
        "total": len(keys), "page_offset": 0,
        "row_keys": [list(k) for k in keys],
    }


KEY = (SYMBOL, RAW_DATE, "当日换手率达到20%的前5只证券")


# ── 1) 有回执 → 可进 run_event_study；date_only / trade_gate=false ──────
def test_candidate_with_receipt_runs_study_and_is_not_tradable(snap):
    cands = [_cand()]
    recs = [_receipt([KEY])]
    out = run_bridged_study(cands, recs, snap["path"], snap["days"][-1])
    assert out["bridge_schema"] == BRIDGE_SCHEMA
    assert out["rejected"] == []
    assert len(out["events"]) == 1
    ev = out["events"][0]
    # first_seen_at 取回执 received_at 原文；timezone 是市场时区而不是给源时刻补时区
    assert ev["first_seen_at"] == RECEIVED_UTC
    assert ev["timezone"] == "Asia/Shanghai"
    assert ev["granularity"] == "date_only"
    assert ev["published_at"] == "unknown"
    assert ev["provenance"]["raw_date"] == RAW_DATE
    assert ev["provenance"]["raw_fetch_time"] == FENCED
    assert ev["provenance"]["receipt_id"] == "rcpt_demo_1"
    assert ev["provenance"]["source_endpoint"] == "/api/data/table/ts_top_list"
    assert ev["provenance"]["source_response_json_sha256"] == "a" * 64

    study = out["study"]
    assert study["kind"] == "event_study" and study["tradability"] == "not_assumed"
    row = study["results"][0]
    assert row["granularity"] == "date_only"
    assert row["trade_gate"] is False
    assert row["trade_gate_reason"] == "timestamp_granularity_date"
    assert row["published_at"] == "unknown"
    assert "published_at" in row["unknown_fields"]
    # received_at 在 Asia/Shanghai 的本地日 2025-01-08 → anchor 20250108
    assert row["available_at"] == RECEIVED_UTC
    assert row["anchor"] == "20250108"
    assert row["status"] == "ok"
    assert isinstance(row["returns"]["1"], float)


# ── 2) 无回执 → receipt_missing，不进研究 ───────────────────────────────
def test_candidate_without_receipt_rejected_missing(snap):
    cands = [_cand()]
    out = run_bridged_study(cands, [], snap["path"], snap["days"][-1])
    assert out["events"] == []
    assert out["rejected"][0]["reason"] == REASON_RECEIPT_MISSING
    assert out["study"]["results"] == []
    assert out["study"]["coverage"]["n_events_input"] == 0


# ── 3) 坏回执：naive / 不可解析 / row_keys 不符 / table 不符 ─────────────
def test_naive_received_at_rejected_invalid():
    cands = [_cand()]
    recs = [_receipt([KEY], received_at="2025-01-07T17:00:32")]      # 无时区
    events, rejected = build_study_events(cands, recs)
    assert events == [] and rejected[0]["reason"] == REASON_RECEIPT_INVALID


def test_unparsable_received_at_rejected_invalid():
    cands = [_cand()]
    recs = [_receipt([KEY], received_at="not-a-timestamp")]
    events, rejected = build_study_events(cands, recs)
    assert events == [] and rejected[0]["reason"] == REASON_RECEIPT_INVALID


def test_wrong_table_rejected_table_mismatch():
    cands = [_cand()]
    recs = [_receipt([KEY], table="ts_other")]
    events, rejected = build_study_events(cands, recs)
    assert events == [] and rejected[0]["reason"] == REASON_RECEIPT_TABLE_MISMATCH


def test_bound_receipt_with_unmatched_row_keys_rejected():
    cands = [_cand(receipt_id="rcpt_bound")]
    other = ("600519.SH", RAW_DATE, "别的理由")
    recs = [_receipt([other], rid="rcpt_bound")]
    events, rejected = build_study_events(cands, recs)
    assert events == []
    assert rejected[0]["reason"] == REASON_RECEIPT_ROW_KEYS_MISMATCH


# ── 4) asof 早于回执 received_at 的市场本地日 → excluded after_asof ─────
def test_asof_before_receipt_local_date_excludes_after_asof(snap):
    cands = [_cand()]
    recs = [_receipt([KEY])]
    # received_at(UTC) 2025-01-07T17:00:32 → Asia/Shanghai 2025-01-08 01:00:32
    asof = "20250107"      # 本地日 20250108 > 20250107 → 必排除
    out = run_bridged_study(cands, recs, snap["path"], asof)
    study = out["study"]
    assert study["results"] == []
    assert len(study["excluded"]) == 1
    exc = study["excluded"][0]
    assert exc["reason"] == "event_after_snapshot_calendar"
    assert exc["source_reason"] == "after_asof"
    cov = study["coverage"]
    assert cov["n_excluded_after_asof"] == 1
    assert cov["n_events_input"] == 1
    assert cov["n_events_research_valid"] == 0
    assert cov["n_excluded_total"] == 1
    assert cov["n_events_input"] == cov["n_events_research_valid"] + cov["n_excluded_total"]


# ── 5) 生成的 event 喂 plan_event_trades → 全部 reject timestamp_granularity_date ──
def test_events_rejected_by_trading_bridge_as_date_only(snap):
    cands = [_cand()]
    recs = [_receipt([KEY])]
    events, rejected = build_study_events(cands, recs)
    assert rejected == [] and len(events) == 1
    planned, rej = plan_event_trades(events, snap["path"], snap["days"][-1])
    assert planned["plan"] == []
    assert len(rej) == 1
    assert rej[0]["reason"] == "timestamp_granularity_date"


# ── 6) coverage 对账（含 asof 排除的混合场景）────────────────────────────
def test_coverage_identity_mixed_valid_and_excluded(snap):
    # 两条候选：一条回执 received 在 asof 内，一条 received 晚于 asof
    c1 = _cand(symbol="600000.SH", raw_date="20250106", reason="理由A", cid="lhb_cand:a")
    c2 = _cand(symbol="600036.SH", raw_date="20250106", reason="理由B", cid="lhb_cand:b")
    rec1 = _receipt([("600000.SH", "20250106", "理由A")], rid="rcpt_1")
    rec2 = _receipt([("600036.SH", "20250106", "理由B")],
                    received_at="2025-01-09T17:00:32+00:00", rid="rcpt_2")
    out = run_bridged_study([c1, c2], [rec1, rec2], snap["path"], "20250108")
    study = out["study"]
    cov = study["coverage"]
    assert cov["n_events_input"] == 2
    assert cov["n_events_research_valid"] + cov["n_excluded_total"] == 2
    assert cov["n_excluded_after_asof"] == 1
    assert len(study["results"]) == 1
    assert study["results"][0]["symbol"] == "600000.SH"


def test_unknown_fields_and_no_clock_anomaly(snap):
    cands = [_cand()]
    recs = [_receipt([KEY])]
    out = run_bridged_study(cands, recs, snap["path"], snap["days"][-1])
    study = out["study"]
    row = study["results"][0]
    assert study["excluded"] == []
    assert row["status"] == "ok"
    assert "published_at" in row["unknown_fields"]
    # 源 _fetched_at 不被当成 first_seen（first_seen 来自回执 received_at）
    assert row["first_seen_at"] == RECEIVED_UTC
    # 源 _fetched_at 原文仍留在 provenance 里（未改写、未补时区）
    ev = out["events"][0]
    assert ev["provenance"]["raw_fetch_time"] == FENCED
    assert "+08:00" not in ev["provenance"]["raw_fetch_time"]


# ── 7) t151：伪造 dedup_key 指向别人的回执 → 拒收（先红后绿）──────────
def test_forged_dedup_key_pointing_to_other_receipt_rejected():
    cand = _cand()   # 自身键 = (600000.SH, 20250106, 理由A)
    other_key = ("600036.SH", RAW_DATE, "别人的理由")
    cand["provenance"]["dedup_key"] = list(other_key)      # 伪造：指向别人的回执
    recs = [_receipt([other_key])]
    events, rejected = build_study_events([cand], recs)
    assert events == []
    assert len(rejected) == 1
    assert rejected[0]["reason"] in ("candidate_key_mismatch", "candidate_invalid")
