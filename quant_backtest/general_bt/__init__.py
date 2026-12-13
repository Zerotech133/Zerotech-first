# -*- coding: utf-8 -*-
"""通用基础回测（`general_bt`）：外部信号策略接入面。

分层：
  contracts 四份契约与校验
  data      只读快照加载 + 日历
  signals   外部信号 JSON + 纯行情示例策略 ma_cross
  engine    T+1 开盘执行的日线执行器 + 结果指标
  store     job 状态（同输入 → 同 job_id → 同结果）
  runner    run_general_job / get_result / schema_doc（HTTP 层只转调这三个）
"""
from .runner import get_result, run_general_job, schema_doc  # noqa: F401
from .contracts import (ContractError, SCHEMA_DATA, SCHEMA_RESULT,  # noqa: F401
                        SCHEMA_SIGNAL, SCHEMA_EXEC, ENGINE_VERSION)

__all__ = ["run_general_job", "get_result", "schema_doc", "ContractError",
           "SCHEMA_DATA", "SCHEMA_SIGNAL", "SCHEMA_EXEC", "SCHEMA_RESULT",
           "ENGINE_VERSION"]
