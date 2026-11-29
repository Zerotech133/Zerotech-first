# -*- coding: utf-8 -*-
"""tools/seat_ask.py 单测（2026-11-29 诸葛亮补，v3 计划 B1 第 4 个文件）。

819 行的模型调用层（多 AI 博弈 / 五角色议事 / 主公分身判断）。本文件只测
**不依赖模型**的部分：七个解析器 + prompt 构造 + 认知过滤 + 模型清单。

为什么这几个解析器值得单独测：整个"博弈 / 议事 / 分身"三条链路的输出
都靠它们从模型自由文本里抠结构化字段，抠错就是静默丢内容。例如
_parse_role_answer 抠不出「方案」时用首行兜底 —— 若兜底也空，前端就是
一个空白卡，但接口仍返回 200。

覆盖：
  _extract_evidence  抓 D/K/WO/ZQ/C 五类证据标识 + 排序去重
  _parse_cross_exam  质证四行 + 主公决策
  _cids_in           认知编号去重保序
  _labels            三行拆解 + 编号前缀 + 加粗 + 无格式兜底
  judge_verified     双条件（verified + source=user）+ 四种排除原因 + 去重
  _parse_role_answer 三点 + 首行兜底
  _parse_synthesis   六字段 + 首行兜底
  _role_prompt       含职责 / 问题 / context
  build_judge_prompt 含认知 claim 与场景
  build_prompt       含席位名与问题
  model_list         清单形状
  _ask_raw           未知模型直接返错（不联网）
"""
from __future__ import annotations

import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import seat_ask as SA  # noqa: E402


# ------------------------------------------------------------- _extract_evidence
@pytest.mark.parametrize("text,expect", [
    ("看 D-20261128-009 这张单", ["D-20261128-009"]),
    ("任务 K-STOCK-ANALYSIS-NORTH 未完成", ["K-STOCK-ANALYSIS-NORTH"]),
    ("WO-LEGION-GATE-SELFTEST-20261030 已关", ["WO-LEGION-GATE-SELFTEST-20261030"]),
    ("卡 ZQ-20261124-01 超期", ["ZQ-20261124-01"]),
    ("认知 C-0003 与 C-0010", ["C-0003", "C-0010"]),
])
def test_extract_evidence_kinds(text, expect):
    assert SA._extract_evidence(text) == expect


def test_extract_evidence_sorted_and_deduped():
    got = SA._extract_evidence("D-20261128-009 和 D-20261127-001，又提到 D-20261128-009")
    assert got == ["D-20261127-001", "D-20261128-009"]   # 排序 + 去重


def test_extract_evidence_empty():
    assert SA._extract_evidence("") == []
    assert SA._extract_evidence(None) == []


def test_extract_evidence_ignores_bad_length():
    """D 单必须是 8 位日期 + 3 位序号；KZQ 之外的不收。"""
    assert SA._extract_evidence("D-2026-1 不是单号") == []


# --------------------------------------------------------------- _parse_cross_exam
def test_parse_cross_exam_full():
    text = ("结论：应当关单\n"
            "分歧：关羽主张下线，田丰要求等确认\n"
            "可信：田丰的保守判断\n"
            "下一步：先作废旧卡\n"
            "主公决策：按田丰的来")
    r = SA._parse_cross_exam(text)
    assert r["verdict"] == "应当关单"
    assert "关羽" in r["disagreement"]
    assert r["trusted"] == "田丰的保守判断"
    assert r["next_action"] == "先作废旧卡"
    assert r["decision"] == "按田丰的来"


def test_parse_cross_exam_partial():
    r = SA._parse_cross_exam("结论: 可以")
    assert r["verdict"] == "可以"
    assert r["disagreement"] == ""      # 没写的留空，不 invent


def test_parse_cross_exam_empty():
    r = SA._parse_cross_exam("")
    assert set(r.values()) == {""}


def test_parse_cross_exam_english_colon():
    assert SA._parse_cross_exam("结论: ok")["verdict"] == "ok"


# ----------------------------------------------------------------------- _cids_in
def test_cids_in_dedup_keeps_order():
    assert SA._cids_in("C-0010 然后 C-0003 又 C-0010") == ["C-0010", "C-0003"]


def test_cids_in_empty():
    assert SA._cids_in("") == []
    assert SA._cids_in(None) == []


# ------------------------------------------------------------------------- _labels
def test_labels_three_lines():
    r = SA._labels("结论：应该关单\n依据：D-20261128-009 已交付\n风险：可能漏掉历史单")
    assert r["verdict"] == "应该关单"
    assert "D-20261128-009" in r["basis_text"]
    assert "历史单" in r["risk"]


def test_labels_strips_numbering_and_bold():
    r = SA._labels("1. **结论**：同意\n2) 依据：C-0003\n3. 风险：无")
    assert r["verdict"] == "同意"
    assert "C-0003" in r["basis_text"]
    assert r["risk"] == "无"


def test_labels_falls_back_to_first_line():
    """模型不按格式时用首行兜底，不能返回空。"""
    r = SA._labels("这就是答案\n第二行")
    assert r["verdict"] == "这就是答案"


def test_labels_empty():
    r = SA._labels("")
    assert r == {"verdict": "", "basis_text": "", "risk": ""}


# ----------------------------------------------------------------- judge_verified
def _cog(**kw):
    base = {"cid": "C-0001", "claim": "先量后拆", "status": "verified", "source": "user"}
    base.update(kw)
    return base


def test_judge_verified_keeps_verified_user():
    kept, dropped = SA.judge_verified([_cog()])
    assert len(kept) == 1 and dropped == []


def test_judge_verified_drops_draft():
    kept, dropped = SA.judge_verified([_cog(status="draft")])
    assert kept == []
    assert dropped[0]["why"].startswith("status=draft")


def test_judge_verified_drops_agent_source():
    """agent 来源是 AI 从 code 反推的原则，不算他的判断。"""
    kept, dropped = SA.judge_verified([_cog(source="agent")])
    assert kept == []
    assert "source=agent" in dropped[0]["why"]


def test_judge_verified_defaults_source_to_user():
    """没写 source 时按 user 处理（兼容老账本）。"""
    c = _cog()
    del c["source"]
    kept, _ = SA.judge_verified([c])
    assert len(kept) == 1


def test_judge_verified_drops_missing_cid_or_claim():
    kept, dropped = SA.judge_verified([_cog(cid=""), _cog(claim="")])
    assert kept == []
    assert all("missing_cid_or_claim" in d["why"] for d in dropped)


def test_judge_verified_dedups_by_cid_keeps_first():
    kept, _ = SA.judge_verified([_cog(cid="C-0002"), _cog(cid="C-0002", claim="另一条")])
    assert len(kept) == 1
    assert kept[0]["claim"] == "先量后拆"      # 首次出现的胜出


def test_judge_verified_sorts_by_cid():
    kept, _ = SA.judge_verified([_cog(cid="C-0010"), _cog(cid="C-0003")])
    assert [c["cid"] for c in kept] == ["C-0003", "C-0010"]


def test_judge_verified_handles_non_dict():
    kept, dropped = SA.judge_verified(["not-a-dict", None])
    assert kept == [] and len(dropped) == 2
    assert all(d["why"] == "not_object" for d in dropped)


def test_judge_verified_empty():
    assert SA.judge_verified([]) == ([], [])
    assert SA.judge_verified(None) == ([], [])


# ------------------------------------------------------------- _parse_role_answer
def test_parse_role_answer_three_parts():
    text = "方案：先查账本确认卡点\n执行人：赵云\n理由：他是治理官"
    r = SA._parse_role_answer(text)
    assert r["plan"] == "先查账本确认卡点"
    assert r["who"] == "赵云"
    assert r["reason"] == "他是治理官"


def test_parse_role_answer_falls_back_to_first_line():
    r = SA._parse_role_answer("直接给个方案没有标签")
    assert r["plan"] == "直接给个方案没有标签"
    assert r["who"] == "" and r["reason"] == ""


def test_parse_role_answer_empty():
    r = SA._parse_role_answer("")
    assert r == {"plan": "", "who": "", "reason": ""}


# -------------------------------------------------------------- _parse_synthesis
def test_parse_synthesis_six_fields():
    text = ("命令：关闭 D-009 并改告警条件\n"
            "执行人：监控平台负责人\n"
            "步骤：1) 核实 2) 改条件 3) 列技术债\n"
            "分歧：关羽主张直接下线\n"
            "风险：口径缺失会漏报\n"
            "需裁决：是 —— 观察期后是否彻底下线")
    r = SA._parse_synthesis(text)
    assert r["command"].startswith("关闭 D-009")
    assert r["owner"] == "监控平台负责人"
    assert "1) 核实" in r["steps"]
    assert "关羽" in r["disagreement"]
    assert "漏报" in r["risk"]
    assert r["needs_human"].startswith("是")


def test_parse_synthesis_fallback_and_empty():
    assert SA._parse_synthesis("就一句话")["command"] == "就一句话"
    r = SA._parse_synthesis("")
    assert set(r.values()) == {""}


# -------------------------------------------------------------------- prompt 构造
def test_role_prompt_contains_duty_and_question():
    role = {"name": "赵云", "post": "治理官", "duty": "管边界与合规"}
    p = SA._role_prompt(role, "这单该怎么办？", "背景：D-009 待批")
    assert "赵云" in p and "治理官" in p
    assert "管边界与合规" in p
    assert "这单该怎么办" in p
    assert "D-009 待批" in p


def test_build_judge_prompt_includes_claims_and_scenario():
    """build_judge_prompt 内部会再跑一次 judge_verified（硬规则不依赖调用方自觉）。"""
    kept = [{"cid": "C-0003", "claim": "先量后拆", "status": "verified",
             "source": "user", "applies_when": "重构类提议"}]
    p = SA.build_judge_prompt(kept, "有人提议直接重构", "他会同意吗？")
    assert "C-0003" in p and "先量后拆" in p
    assert "重构类提议" in p          # applies_when 也进 prompt
    assert "有人提议直接重构" in p and "他会同意吗" in p


def test_build_judge_prompt_filters_draft_inside():
    """draft 传进来也进不了 prompt —— 契约要求 draft 不参与判断。"""
    p = SA.build_judge_prompt(
        [{"cid": "C-0009", "claim": "未核验的想法", "status": "draft", "source": "user"}],
        "某场景", "问？")
    assert "C-0009" not in p and "未核验的想法" not in p
    assert "暂无已核验的判断标准" in p


def test_build_prompt_includes_seat_and_question():
    """seat 用 cn/agent_id/charter；work 用 dispatches/tasks/cards（不是 doing）。"""
    seat = {"cn": "赵云", "agent_id": "ZHAOYUN", "dept": "指挥部",
            "post": "治理官", "charter": "管边界与合规"}
    work = {"dispatches": [{"tid": "D-20261129-001", "status": "proposed",
                            "desc": "边界审计", "dwell_h": 2, "sla_h": 24}],
            "tasks": [], "cards": []}
    p = SA.build_prompt(seat, work, "你现在最该做什么？", [])
    assert "赵云" in p and "ZHAOYUN" in p
    assert "管边界与合规" in p
    assert "D-20261129-001" in p        # 派单进 prompt
    assert "边界审计" in p
    assert "你现在最该做什么" in p


def test_build_prompt_empty_ledgers_says_none():
    """账本全空时要说「无」，不能静默留白。"""
    p = SA.build_prompt({"cn": "赵云", "agent_id": "ZHAOYUN"}, {}, "问？", [])
    assert "【接的派单】无" in p
    assert "【在办任务】无" in p


# --------------------------------------------------------------------- model_list
def test_model_list_shape():
    lst = SA.model_list()
    assert isinstance(lst, list) and lst
    for m in lst:
        assert "id" in m and "label" in m


def test_models_constant_has_expected_ids():
    ids = [m["id"] for m in SA.MODELS]
    assert SA.DEFAULT_MODEL in ids
    # 默认博弈三模型都必须在清单里，否则 debate 会静默少一个
    for mid in SA.DEBATE_MODELS_DEFAULT:
        assert mid in ids, "DEBATE_MODELS_DEFAULT 里的 %s 不在 MODELS" % mid


# ------------------------------------------------------------------------ _ask_raw
def test_ask_raw_unknown_model_returns_error_without_network():
    r = SA._ask_raw("prompt", "no/such-model-xyz")
    assert r["ok"] is False
    assert r["error"] == "unknown_model"


def test_ask_raw_returns_expected_keys():
    r = SA._ask_raw("p", "no/such-model")
    for k in ("model", "ok", "error"):
        assert k in r
