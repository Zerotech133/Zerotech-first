# -*- coding: utf-8 -*-
"""事件侧适配器（只读研究用）。

2026-12-14 t145：第一个适配器 = 龙虎榜 `ts_top_list` → `lhb_research_candidate/v1`。
它**只产出研究候选**，不做 event/v1 转换、不接交易桥（见 lhb_top_list 的 refuse_* 接口）。
"""
from .lhb_top_list import (SCHEMA, SOURCE, SOURCE_VERSION, AdapterSchemaError,
                           NotTradableError, refuse_event_v1, to_research_candidates)

__all__ = ["to_research_candidates", "refuse_event_v1", "AdapterSchemaError",
           "NotTradableError", "SCHEMA", "SOURCE", "SOURCE_VERSION"]
