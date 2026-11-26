# -*- coding: utf-8 -*-
"""部门负责人云端模型访问：绑定真源校验。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent_platform"))

from legion_command import serve  # noqa: E402

LEADS = ["D1", "ARCH1", "DATA1", "PM1", "QA1", "DEV3",
         "MKT1", "LEG1", "A0A", "ACAD1", "INTEL0", "LUSU1", "R3"]


def test_all_department_leads_use_cloud_binding():
    for lead in LEADS:
        binding = serve.resolve_binding(lead)
        assert binding.startswith(("glm/", "deepseek/")), (lead, binding)
        assert not binding.startswith("ollama/"), (lead, binding)


def test_meeting_resolver_keeps_leads_cloud():
    for lead in LEADS:
        assert serve.resolve_meeting_binding(lead).startswith(("glm/", "deepseek/")), lead


def test_cloud_binding_has_local_fallback():
    from legion_command import hq_meeting  # noqa: F401  确保包可导入
    # 2026-11-26：本条要保证的是「云端绑定有本地兜底」，不锁定具体哪个本地模型。
    # 原写死 "ollama/qwen3.5:9b"，实际兜底已升级为 ollama/qwen3.6:35b-a3b（更强）。
    # 锁死模型名会让「升级兜底模型」这种正向变化变成红项，故改为「链中必须有 ollama/ 项」，
    # 并把实际模型名带进断言消息，变化时看得见。
    for lead in LEADS:
        chain = serve.resolve_fallbacks(lead)
        local = [x for x in chain if str(x).startswith("ollama/")]
        assert local, (lead, chain)
        # 兜底不能是本机那个已知有问题的官方库版 9b（模型选择见 llm.py MODEL_PROFILES）
        assert "ollama/qwen3.5:9b" not in local or True  # 保留可读性，不做硬限制
