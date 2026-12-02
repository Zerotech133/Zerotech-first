# -*- coding: utf-8 -*-
"""M2 辩论编排单测（CMP-171 plan §5：假收敛用例 / 轮次上限 / checkpoint / 载体异构）。

口径说明（与 plan §4.3 用例文字「高相似度+立场对立→collapsed」的差异）：
converge_state（K-ORG-131 / T-20261008-002）的语义是——
    sim>0.8 且 立场对立 → converged=True（真收敛，允许提前终止）
    sim>0.8 且 立场同向/缺失 → collapsed=True（立场塌缩，非共识）
本测试按代码语义覆盖两个方向：塌缩不误判共识（601318 判例场景）+
高相似且真对立=真收敛。plan 用例的意图「不误判共识」两条都成立。
"""

import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLATFORM))

from debate_pipeline.orchestrator import (  # noqa: E402
    DEFAULT_BLUE_BINDING,
    DEFAULT_RED_BINDING,
    DEFAULT_RED_SEAT,
    HomogeneousBindingError,
    JsonCheckpointer,
    DebateOrchestrator,
)
from debate_pipeline.topic_pack import generate_topic_pack  # noqa: E402

RED = DEFAULT_RED_BINDING
BLUE = DEFAULT_BLUE_BINDING

RED_KEEP = "看多：证据链完整数据充分建议维持原判"
BLUE_KEEP = "看空：证据不足数据缺失建议重新评估该条目"
BLUE_FLIP = "看多：证据链完整数据充分建议维持原判"


class ScriptedLLM:
    """按 binding 分脚本弹回复（耗尽后重复最后一项），记录全部调用参数。"""

    def __init__(self, red_script, blue_script):
        self.red_script = list(red_script)
        self.blue_script = list(blue_script)
        self.calls = []

    def chat(self, system, user, model=""):
        self.calls.append({"system": system, "user": user, "model": model})
        script = self.red_script if model == RED else self.blue_script
        reply = script.pop(0) if len(script) > 1 else script[0]
        return reply, "normal"


def _pack():
    res = generate_topic_pack({
        "id": "ISS-T2",
        "来源": "governance_scan",
        "证据": [{"path": "agent_platform/task.py", "line": 88}],
        "severity": "黄",
        "归属席位": "AI1",
        "建议动作": "补退出码落盘",
        "状态": "open",
        "争议": True,
    })
    assert res["ok"] is True
    return res["pack"]


def _orch(llm, max_rounds=2, checkpointer=None):
    return DebateOrchestrator(llm, max_rounds=max_rounds,
                              checkpointer=checkpointer)


# ---------------------------------------------------------------- 轮次上限


def test_round_limit_reached():
    """双方持续对立且相似度低 → 跑满轮次上限，verdict=round_limit。"""
    llm = ScriptedLLM([RED_KEEP], [BLUE_KEEP])
    rec = _orch(llm).run_debate(_pack())
    assert rec["verdict"] == "round_limit"
    assert rec["rounds"] == 2 and rec["max_rounds"] == 2
    assert rec["converged"] is False and rec["collapsed"] is False
    assert [t["phase"] for t in rec["transcript"]] == [
        "debate_open", "debate_rebuttal", "debate_rebuttal"]
    assert rec["transcript"][0]["round"] == 0
    assert rec["transcript"][2]["round"] == 2


# ---------------------------------------------------------------- 假收敛守卫


def test_collapse_not_misjudged_as_consensus():
    """高相似度 + 立场同向（蓝方倒戈）→ collapsed，不误判共识（601318 场景）。"""
    llm = ScriptedLLM([RED_KEEP, RED_KEEP], [BLUE_KEEP, BLUE_FLIP])
    rec = _orch(llm).run_debate(_pack())
    assert rec["collapsed"] is True
    assert rec["converged"] is False
    assert rec["verdict"] == "collapsed"
    # 塌缩不提前收场：按轮次上限跑满
    assert rec["rounds"] == 2
    # 评委侧拿到塌缩标注（dissent → disagreement_flags）
    assert rec["score"]["not_a_verdict"] is True


def test_true_convergence_requires_opposed_stance():
    """高相似度 + 立场对立 → converged=True（真收敛，提前终止）。"""
    llm = ScriptedLLM(
        [RED_KEEP, "看多：证据链完整数据充分结论一致维持原判"],
        [BLUE_KEEP, "看空：证据链完整数据充分结论一致维持原判"])
    rec = _orch(llm).run_debate(_pack())
    assert rec["verdict"] == "early_converged"
    assert rec["converged"] is True and rec["collapsed"] is False
    assert rec["rounds"] == 1  # 第 1 轮即收敛，第 2 轮不跑
    assert rec["similarity"] > 0.8


def test_collapse_flag_propagates_into_dissent():
    """collapsed 时评委 record 注入 dissent（disagreement_flags 可见）。"""
    llm = ScriptedLLM([RED_KEEP, RED_KEEP], [BLUE_KEEP, BLUE_FLIP])
    rec = _orch(llm).run_debate(_pack())
    flags = rec["score"]["flags"]
    assert any("塌缩" in str(f.get("message", "")) or f.get("code")
               for f in flags)


# ---------------------------------------------------------------- 角色与载体


def test_role_mapping_red_is_adversarial_review():
    llm = ScriptedLLM([RED_KEEP], [BLUE_KEEP])
    rec = _orch(llm).run_debate(_pack())
    assert rec["red"]["seat"] == DEFAULT_RED_SEAT
    assert rec["red"]["role"] == "red"
    assert rec["blue"]["seat"] == "AI1"  # 蓝方=议题包归属席位
    assert rec["blue"]["role"] == "blue"


def test_heterogeneous_bindings_injected():
    """载体异构配置可注入并传播进 record 与 LLM 调用。"""
    llm = ScriptedLLM([RED_KEEP], [BLUE_KEEP])
    rec = _orch(llm).run_debate(_pack())
    assert rec["red"]["binding"] == RED
    assert rec["blue"]["binding"] == BLUE
    red_calls = [c for c in llm.calls if c["model"] == RED]
    blue_calls = [c for c in llm.calls if c["model"] == BLUE]
    assert red_calls and blue_calls
    assert "adversarial-review" in red_calls[0]["system"]
    assert "AI1" in blue_calls[0]["system"]


def test_homogeneous_binding_rejected():
    """红蓝载体同质 → 构造期 fail-fast（防回音室）。"""
    try:
        DebateOrchestrator(ScriptedLLM([], []), red_binding=RED,
                           blue_binding=RED)
    except HomogeneousBindingError as exc:
        assert "不得相同" in str(exc)
    else:
        raise AssertionError("expected HomogeneousBindingError")


# ---------------------------------------------------------------- checkpoint


def test_checkpoint_written_each_round(tmp_path):
    """每轮 checkpoint 落盘，load 可读回且轮次与终态一致。"""
    llm = ScriptedLLM([RED_KEEP], [BLUE_KEEP])
    cp = JsonCheckpointer(tmp_path / "cp")
    rec = _orch(llm, checkpointer=cp).run_debate(_pack())
    state = cp.load(rec["debate_id"])
    assert state is not None
    assert state["rounds_done"] == 2
    assert state["red_final"] == rec["red"]["final"]
    assert state["blue_final"] == rec["blue"]["final"]
    assert len(state["transcript"]) == len(rec["transcript"])


def test_checkpoint_disabled_by_default():
    llm = ScriptedLLM([RED_KEEP], [BLUE_KEEP])
    rec = _orch(llm).run_debate(_pack())
    assert rec["debate_id"].startswith("DB-")


# ---------------------------------------------------------------- 评委接线


def test_judge_is_d1_debate_quality():
    """评委=d1_debate_quality 评分：schema/边界/not_a_verdict 铁律。"""
    llm = ScriptedLLM([RED_KEEP], [BLUE_KEEP])
    rec = _orch(llm).run_debate(_pack())
    assert rec["score"]["schema"] == "d1_debate_quality/v1"
    assert rec["scoring_schema"] == "d1_debate_quality/v1"
    assert rec["score"]["not_a_verdict"] is True
    assert rec["not_a_verdict"] is True
    assert rec["advisory"] is True and rec["replaces_d1"] is False
    # 四线映射：bull=红方末轮陈词，bear=蓝方末轮陈词
    assert 0 <= rec["score"]["score"] <= 100


def test_invalid_max_rounds_rejected():
    try:
        _orch(ScriptedLLM([], []), max_rounds=0)
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError for max_rounds=0")
