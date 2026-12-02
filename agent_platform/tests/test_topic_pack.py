# -*- coding: utf-8 -*-
"""M1 议题接线单测（CMP-171 plan §5：≥2 样例，非争议/低 severity 正确拒收）。"""

import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLATFORM))

from d1_debate_quality import SCHEMA as D1_SCHEMA, WEIGHTS as D1_WEIGHTS  # noqa: E402
from debate_pipeline.topic_pack import (  # noqa: E402
    MIN_SEVERITY_RANK,
    generate_topic_pack,
    is_contested,
    severity_rank,
)


def _entry(**over):
    base = {
        "id": "ISS-001",
        "来源": "governance_scan",
        "证据": [{"path": "agent_platform/watch_runner.py", "line": 120}],
        "severity": "黄",
        "归属席位": "AI1",
        "建议动作": "为 watch_runner 补退出码落盘",
        "状态": "open",
        "争议": True,
    }
    base.update(over)
    return base


# ---------------------------------------------------------------- 放行样例


def test_yellow_contested_passes():
    """验收样例 1：黄级含争议 → 产出合法议题包。"""
    res = generate_topic_pack(_entry())
    assert res["ok"] is True and res["reason"] == "generated"
    pack = res["pack"]
    assert pack["schema"] == "debate_topic_pack/v1"
    assert pack["topic_id"] == "TP-ISS-001"
    assert pack["source_entry_id"] == "ISS-001"
    # schema 口径对齐 d1_debate_quality（单一真源，不抄常数）
    assert pack["scoring_schema"] == D1_SCHEMA
    assert pack["scoring_weights"] == D1_WEIGHTS
    # 红方=adversarial-review 质询席；蓝方=被质询席（归属席位）
    assert pack["red_position"]["seat"] == "adversarial-review"
    assert pack["red_position"]["stance"] == "challenge"
    assert pack["blue_position"]["seat"] == "AI1"
    assert pack["blue_position"]["stance"] == "defend"
    # 证据引用保留 path+line
    assert pack["evidence"][0]["path"] == "agent_platform/watch_runner.py"
    assert pack["evidence"][0]["line"] == 120
    # 边界铁律：议题输入不是执行指令
    assert pack["not_a_verdict"] is True
    assert pack["advisory"] is True
    assert pack["replaces_d1"] is False


def test_english_yellow_also_passes():
    """severity 英文口径（yellow）与英文争议字段（contested=true）同样放行。"""
    res = generate_topic_pack(_entry(severity="Yellow", 争议=None, contested=True))
    assert res["ok"] is True
    assert res["pack"]["scoring_schema"] == D1_SCHEMA


def test_red_contested_text_passes():
    """红级 + 争议文本（非布尔）→ 放行，争议点进红方质询词。"""
    res = generate_topic_pack(_entry(severity="红", 争议=None,
                                     争议点="退出码口径两处各写一遍"))
    assert res["ok"] is True
    assert "退出码口径" in res["pack"]["red_position"]["brief"]


# ---------------------------------------------------------------- 拒收样例


def test_green_rejected():
    """验收样例 2：绿级（即使含争议）→ 拒收。"""
    res = generate_topic_pack(_entry(severity="绿"))
    assert res["ok"] is False and res["reason"] == "severity_below_threshold"
    assert res["pack"] is None


def test_no_contested_field_rejected():
    """黄级但不含争议字段 → 拒收。"""
    res = generate_topic_pack(_entry(争议=None))
    assert res["ok"] is False and res["reason"] == "no_contested_field"
    assert res["pack"] is None


def test_unknown_severity_rejected():
    """未知 severity fail-closed：不放行。"""
    res = generate_topic_pack(_entry(severity="天青色"))
    assert res["ok"] is False and res["reason"] == "unknown_severity"


def test_missing_id_rejected():
    res = generate_topic_pack(_entry(id=None))
    assert res["ok"] is False and res["reason"] == "missing_id"


def test_non_dict_rejected():
    assert generate_topic_pack("not a dict")["reason"] == "bad_entry"
    assert generate_topic_pack(None)["reason"] == "bad_entry"


# ---------------------------------------------------------------- 判定函数


def test_severity_rank_order():
    assert severity_rank({"severity": "绿"}) == 0
    assert severity_rank({"severity": "黄"}) == MIN_SEVERITY_RANK
    assert severity_rank({"severity": "orange"}) == 2
    assert severity_rank({"severity": "红"}) == 3
    assert severity_rank({"severity": "???"}) is None


def test_is_contested_variants():
    assert is_contested({"contested": True})
    assert is_contested({"争议点": "口径不一致"})
    assert is_contested({"disputed_point": ["a", "b"]})
    assert not is_contested({"contested": False})
    assert not is_contested({"争议点": "   "})
    assert not is_contested({})


# ---------------------------------------------------------------- 证据归一


def test_evidence_string_path_line_normalized():
    res = generate_topic_pack(_entry(证据="agent_platform/task.py:88"))
    pack = res["pack"]
    assert pack["evidence"] == [{"path": "agent_platform/task.py", "line": 88, "note": ""}]


def test_evidence_bare_string_no_line():
    res = generate_topic_pack(_entry(证据="docs/audit/x.md"))
    assert res["pack"]["evidence"][0]["path"] == "docs/audit/x.md"
    assert res["pack"]["evidence"][0]["line"] is None
