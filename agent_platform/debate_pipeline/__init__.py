# -*- coding: utf-8 -*-
"""多AI博弈流水线（蓝图 §8.3 M1-M3，CMP-171）。

M1 topic_pack    问题条目 → 争议议题包（severity≥黄 且含争议才放行）
M2 orchestrator  红蓝对辩编排（复用 engine/interpreter 辩论循环与假收敛守卫）
M3 ledger        debates.jsonl append-only 台账 + 结论回写 + 裁决派单封装 + 统计

边界铁律（平移蓝图）：本包全部产物 not_a_verdict=true，只是议题输入，
不触发任何交易/上线动作；终裁权归 D1 主席终裁 / 议会厅否决权 / 人。
"""

from debate_pipeline.topic_pack import generate_topic_pack, SEVERITY_RANK
from debate_pipeline.ledger import (
    append_debate,
    dispatch_verdict,
    ledger_stats,
    load_ledger,
    writeback_issue,
)

__all__ = [
    "generate_topic_pack",
    "SEVERITY_RANK",
    "append_debate",
    "dispatch_verdict",
    "ledger_stats",
    "load_ledger",
    "writeback_issue",
]
