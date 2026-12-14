# -*- coding: utf-8 -*-
"""事件侧适配器（只读研究用）。

2026-12-14 t145：龙虎榜 `ts_top_list` → `lhb_research_candidate/v1`（只产出研究候选，
不接交易桥）。
2026-12-15 t149：研究桥 `lhb_research_bridge` —— 候选 + t147 采集回执 → event/v1 研究输入
（`first_seen_at` 取回执 received_at，`granularity` 仍 date_only / `trade_gate=false`）。
"""
from .lhb_top_list import (SCHEMA, SOURCE, SOURCE_VERSION, AdapterSchemaError,
                           NotTradableError, refuse_event_v1, to_research_candidates)
from .lhb_research_bridge import (BRIDGE_SCHEMA, RECEIPT_TABLE,
                                  REASON_CANDIDATE_INVALID, REASON_RECEIPT_INVALID,
                                  REASON_RECEIPT_MISSING,
                                  REASON_RECEIPT_ROW_KEYS_MISMATCH,
                                  REASON_RECEIPT_TABLE_MISMATCH,
                                  build_study_events, run_bridged_study)

__all__ = ["to_research_candidates", "refuse_event_v1", "AdapterSchemaError",
           "NotTradableError", "SCHEMA", "SOURCE", "SOURCE_VERSION",
           "build_study_events", "run_bridged_study", "BRIDGE_SCHEMA", "RECEIPT_TABLE",
           "REASON_CANDIDATE_INVALID", "REASON_RECEIPT_INVALID", "REASON_RECEIPT_MISSING",
           "REASON_RECEIPT_ROW_KEYS_MISMATCH", "REASON_RECEIPT_TABLE_MISMATCH"]
