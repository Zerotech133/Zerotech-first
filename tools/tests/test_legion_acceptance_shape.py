# -*- coding: utf-8 -*-
"""acceptance 形状回归（2026-12-13 t61，t56 前发现）。

病灶（隔离夹具已复现）：
  devtask 建单把 `--acceptance "<命令串>"` 原样存成**字符串**
  （devtask.py `rec["acceptance"] = acceptance`），而 worker 两处都按「列表」用：
    · `_prompt()` 逐字符拼 → 验收段出现 `- p / - y / - t …` 十几个单字母条目；
    · `validate_output()` 逐字符查别名 → 卡面验收判据**一条都不执行**（静默跳过）。
两处都改走 `acceptance_criteria()` 归一，语义不变（字符串仍算一条判据）。

本文件只读内存对象，不写任何账本。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import legion_worker as L  # noqa: E402


# ---------------- 归一化单元 ----------------
@pytest.mark.parametrize("value,expected", [
    (None, []),
    ("", []),
    ("   ", []),
    ("python -m pytest -q", ["python -m pytest -q"]),
    ("列出限制和后续动作", ["列出限制和后续动作"]),
    ("第一行\n第二行\n", ["第一行", "第二行"]),
    (["a", " ", "b"], ["a", "b"]),
    (("x",), ["x"]),
    ({"k"}, ["k"]),
    (123, ["123"]),
])
def test_acceptance_criteria_normalizes(value, expected):
    assert L.acceptance_criteria(value) == expected


def test_str_acceptance_is_one_criterion_not_characters():
    got = L.acceptance_criteria("python -m pytest -q")
    assert got == ["python -m pytest -q"]
    assert len(got) == 1, "字符串必须算一条判据，不能逐字符拆开"


# ---------------- 病灶①：提示词里的验收段 ----------------
def _criteria_block(prompt: str) -> list:
    seg = prompt.split("验收标准：")[1].split("不要声称")[0]
    return [ln for ln in seg.splitlines() if ln.strip().startswith("- ")]


def test_prompt_renders_str_acceptance_as_single_bullet():
    task = {"tid": "T-1", "desc": "示例", "owner": "AI1", "agent": "AI1",
            "acceptance": "python -m pytest -q"}
    bullets = _criteria_block(L._prompt("T-1", task))
    assert len(bullets) == 1, bullets
    assert "python -m pytest -q" in bullets[0]


def test_prompt_renders_list_acceptance_as_bullets():
    task = {"tid": "T-2", "desc": "示例", "owner": "AI1",
            "acceptance": ["判据甲", "判据乙"]}
    bullets = _criteria_block(L._prompt("T-2", task))
    assert len(bullets) == 2
    assert "判据甲" in bullets[0] and "判据乙" in bullets[1]


def test_prompt_falls_back_to_defaults_when_empty():
    bullets = _criteria_block(L._prompt("T-3", {"tid": "T-3", "desc": "d",
                                                "acceptance": "   "}))
    assert len(bullets) == len(L.DEFAULT_ACCEPTANCE)


# ---------------- 病灶②：验收判据在 validate 里是否真被执行 ----------------
def _report(tmp_path, text="执行结论：xx\n证据：yy\n风险：zz\n" + "填充内容" * 60):
    p = tmp_path / "out.md"
    p.write_text(text, encoding="utf-8")
    return str(p)


def test_validate_enforces_alias_when_acceptance_is_str(tmp_path):
    """字符串形态的 acceptance 必须被执行 —— 修前这条判据被静默跳过。"""
    task = {"tid": "T-4", "desc": "d", "owner": "AI1", "legion_worker": True,
            "deliverable_kind": "report", "acceptance": "列出限制和后续动作"}
    ok, findings = L.validate_output(task, {"output": _report(tmp_path)})
    assert ok is False
    assert any("验收未通过" in f for f in findings), findings


def test_validate_enforces_alias_when_acceptance_is_list(tmp_path):
    task = {"tid": "T-5", "desc": "d", "owner": "AI1", "legion_worker": True,
            "deliverable_kind": "report", "acceptance": ["列出限制和后续动作"]}
    ok, findings = L.validate_output(task, {"output": _report(tmp_path)})
    assert ok is False
    assert any("验收未通过" in f for f in findings), findings


def test_validate_str_and_list_agree(tmp_path):
    """同一判据、两种形状，结论必须一致（这就是「同一合同」的意思）。"""
    base = {"desc": "d", "owner": "AI1", "legion_worker": True,
            "deliverable_kind": "report"}
    out = {"output": _report(tmp_path)}
    ok1, f1 = L.validate_output(dict(base, tid="T-6", acceptance="列出限制和后续动作"), dict(out))
    ok2, f2 = L.validate_output(dict(base, tid="T-7",
                                      acceptance=["列出限制和后续动作"]), dict(out))
    assert ok1 == ok2 is False
    assert [f for f in f1 if "验收未通过" in f] == [f for f in f2 if "验收未通过" in f]


# ---------------- 不误伤 owner/assignee 语义（t61 提示）----------------
def test_prompt_agent_uses_assignee_then_agent_never_owner():
    """t56 后契约变更：执行席只认 assignee → agent；**owner（开单人）不再当执行人**。

    本用例原断言「owner 兜底」（t61 时期），t56 已按 t48 的 owner≠assignee 结论废止。
    """
    base = {"desc": "d", "owner": "AI1", "acceptance": "判据"}
    assert "你是数字军团成员 ARCH1" in L._prompt(
        "T-8", dict(base, tid="T-8", assignee="ARCH1"))
    assert "你是数字军团成员 ARCH1" in L._prompt(
        "T-9", dict(base, tid="T-9", agent="ARCH1"))
    legacy = L._prompt("T-10", dict(base, tid="T-10"))
    assert "数字军团成员 UNKNOWN" in legacy
    assert "数字军团成员 AI1" not in legacy, "开单人不得被当作执行席"
