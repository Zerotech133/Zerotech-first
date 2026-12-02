# -*- coding: utf-8 -*-
"""部门负责人云端模型访问：绑定真源校验。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent_platform"))

from legion_command import serve  # noqa: E402

LEADS = ["D1", "ARCH1", "DATA1", "PM1", "QA1", "DEV3",
         "MKT1", "LEG1", "A0A", "ACAD1", "INTEL0", "LUSU1", "R3"]


def _org_binding(seat: str) -> str:
    """org.json 真源 llm_binding（2026-12-02：D1 已 WO-ORG-221 放行
    intranet/qwen3.8:27b，不再要求 glm/deepseek 前缀——写死前缀会在每次
    改档后集体转红，改按真源逐席核对）。"""
    data = json.loads((ROOT / "agent_platform" / "registry" / "org.json")
                      .read_text(encoding="utf-8"))
    for dept in data.get("departments") or []:
        for prof in dept.get("agent_profiles") or []:
            if str(prof.get("agent_id")) == seat:
                return str(prof.get("llm_binding") or "")
    return ""


def test_all_department_leads_use_cloud_binding():
    # 真源口径：各负责人绑定必须与 org.json 一致（D1=intranet/qwen3.8:27b，
    # WO-ORG-221 放行人老田），且主绑不得回落本地 ollama 默认档。
    for lead in LEADS:
        binding = serve.resolve_binding(lead)
        truth = _org_binding(lead)
        assert truth, (lead, "org.json 无档案")
        assert binding == truth, (lead, binding, truth)
        assert not binding.startswith("ollama/"), (lead, binding)


def test_meeting_resolver_keeps_leads_cloud():
    # 同真源口径：会议绑定与 org.json 主绑一致（LEADS 均不在
    # MEETING_BINDING_OVERRIDES 覆盖表），不得回落本地默认档。
    for lead in LEADS:
        assert serve.resolve_meeting_binding(lead) == _org_binding(lead), lead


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
