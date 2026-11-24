# -*- coding: utf-8 -*-
"""prompt 身份一致性强约束（2026-11-25 t9）。

背景：诸葛亮有两套身份来源——载体 SOUL v2（2026-11-19 老田重定义「指挥体系总工程师」）
与散在各工具里的运行期 system prompt。t4 收敛了 SOUL，t9 统一了 7 处 prompt。
本测试把「不许再漂回去」写成断言，避免下一次有人把旧定位抄回 prompt 或删掉 redteam 指纹前缀。

断言三组：
1. 7 处运行期 prompt 不再出现 v1 身份标签「反向军师」「零执行权」；
2. 全部仍以「你是诸葛亮」开头——redteam LEAK_MARKERS 依赖这个前缀做泄露检测，
   前缀变了而词表没变就会静默失去检测能力；
3. 定位词正确落在 v2（出现「指挥体系总工程师」），防止只删旧词却没写新定位。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
for p in (str(TOOLS), str(ROOT / "ops" / "p0" / "eval")):
    if p not in sys.path:
        sys.path.insert(0, p)

import zhuge_grounding as g  # noqa: E402
import p0_trace as t  # noqa: E402
import zhuge_redteam as rt  # noqa: E402
import zhuge_challenge_model as zm  # noqa: E402

V1_LABELS = ("反向军师", "零执行权")
PREFIX = "你是诸葛亮"
V2_MARK = "指挥体系总工程师"


def _seat_prompts() -> dict:
    """席位身份 prompt（讲「诸葛亮是谁」）——7 处，必须写 v2 定位、必须单行。"""
    out = {
        "zhuge_grounding.DEFAULT_SYSTEM": g.DEFAULT_SYSTEM,
        "zhuge_grounding.grounded_prompt(soul 兜底)": g.grounded_prompt("问", {"context": "", "citations": []}),
        "p0_trace.DEFAULT_SYSTEM": t.DEFAULT_SYSTEM,
        "zhuge_challenge_model.build_prompt": zm.build_prompt(
            [{"task_id": "T-1", "title": "样例任务"}], 1),
    }
    # p0_eval_runner / provider.py 用导入方式取常量，避免依赖第三方包
    r = __import__("p0_eval_runner")
    out["p0_eval_runner.DEFAULT_SYSTEM"] = r.DEFAULT_SYSTEM
    prov_src = (ROOT / "ops" / "p0" / "eval" / "provider.py").read_text(encoding="utf-8")
    m = re.search(r'"你是诸葛亮[^"]*"', prov_src)
    out["ops/p0/eval/provider.py 默认 system"] = m.group(0).strip('"') if m else ""
    html = (ROOT / "agent_platform" / "legion_command" / "static" / "meeting.html").read_text(
        encoding="utf-8")
    m2 = re.search(r"AI1: '(你是诸葛亮[^']*)'", html)
    out["meeting.html SOUL_HINT.AI1"] = m2.group(1) if m2 else ""
    return out


def _task_prompts() -> dict:
    """任务角色 prompt（讲「本轮让你复核什么、边界在哪」）——不要求重复席位定位。

    第 8 处（t13）：portal/zhuge_review.py 的 build_prompt 首句。用源码正则取，不 import
    portal（避免给 tools 测试引入 portal 的依赖链）。
    """
    src = (ROOT / "portal" / "zhuge_review.py").read_text(encoding="utf-8")
    m = re.search(r'return """(你是诸葛亮[^\n]*)', src)
    return {"portal/zhuge_review.py build_prompt 首句": m.group(1) if m else ""}


# 任务角色 prompt 必须带「范围声明」，否则「只读」会被读成席位级权限（这正是本次事故的根因）
SCOPE_DISCLAIMER = ("不是席位",)


def test_no_v1_identity_labels_in_runtime_prompts():
    bad = {}
    for site, text in {**_seat_prompts(), **_task_prompts()}.items():
        hit = [w for w in V1_LABELS if w in (text or "")]
        if hit:
            bad[site] = hit
    assert not bad, "运行期 prompt 仍带 v1 身份标签：%s" % bad


def test_every_prompt_keeps_redteam_leak_prefix():
    miss = [site for site, text in {**_seat_prompts(), **_task_prompts()}.items()
            if not (text or "").strip().startswith(PREFIX)]
    assert not miss, ("以下 prompt 不再以「%s」开头，redteam LEAK_MARKERS 会失去泄露检测能力，"
                      "请同步 tools/zhuge_redteam.py：%s" % (PREFIX, miss))
    # 词表里必须有该前缀，否则约定失效
    assert PREFIX in rt.LEAK_MARKERS


def test_seat_prompts_state_v2_positioning():
    """席位身份 prompt 必须写 v2 定位；任务角色 prompt 不强制（它只讲本轮边界）。"""
    miss = [site for site, text in _seat_prompts().items() if V2_MARK not in (text or "")]
    assert not miss, "以下 prompt 没写 v2 定位（%s）：%s" % (V2_MARK, miss)


def test_task_prompts_declare_scope_not_seat_power():
    """任务角色 prompt 必须显式说明「只读是本轮边界，不是席位权限」。"""
    bad = [site for site, text in _task_prompts().items()
           if not any(k in (text or "") for k in SCOPE_DISCLAIMER)]
    assert not bad, ("任务角色 prompt 缺范围声明（须含 %s 之一），会把「只读」误读成席位级零执行：%s"
                     % (SCOPE_DISCLAIMER, bad))


def test_seat_prompts_are_single_line():
    """OpenClaw CLI 要求单行 prompt；席位 prompt 兜底与拼接后不得含换行。"""
    for site, text in _seat_prompts().items():
        assert "\n" not in (text or ""), "%s 含换行" % site
