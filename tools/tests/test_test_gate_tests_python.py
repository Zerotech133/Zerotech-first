# -*- coding: utf-8 -*-
"""CMP-157 守卫：test_gate.ps1 pytest 解释器配置化 + 反假绿（2026-12-02）。

SRC-assert 模式（沿 tools/tests/test_merge_gate_trust.py），只读源码断言，不跑真实门禁：
  ① 解释器优先级：-TestsPython 参数 > 环境变量 TEST_GATE_PYTHON > 默认 PATH python，
     配置的解释器不可用 → 回退默认 + 告警；不硬编码个人路径；
  ② 反假绿：日志含 'No module named pytest' → PYTEST_MODULE_MISSING（不进 known，必红）；
     rc=1 且无 FAILED/ERROR 行也无 pytest 摘要 → PYTEST_NO_SUMMARY_RC1（fail-closed）；
  ③ pytest 调用改用解析后的 $pytestInterp，不再固定 `& python -m pytest`。
背景：PATH python 缺 pytest 的载体/CI 上，`python -m pytest` rc=1 且无失败行，
旧判定按「0 条新增失败」放行 = 静默假绿（0 用例实跑）。方案同 CMP-152 方案A
（agent_platform/tools/quality_gate.py::_resolve_tests_python，task/t_3f7a1c92 @ 88bfe9a0c）。
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GATE = (REPO / "tools" / "test_gate.ps1").read_text(encoding="utf-8-sig")


def test_tests_python_param_and_env_priority():
    assert "[string]$TestsPython = ''" in GATE, "缺少 -TestsPython 参数"
    assert "$env:TEST_GATE_PYTHON" in GATE, "缺少 TEST_GATE_PYTHON 环境变量支持"
    # 优先级：显式参数解析先于环境变量
    assert GATE.index("$TestsPython") < GATE.index("$env:TEST_GATE_PYTHON"), \
        "优先级必须为 -TestsPython 参数 > TEST_GATE_PYTHON"
    assert "$pytestInterp = 'python'" in GATE, "默认解释器必须仍是 PATH python（行为不变）"
    assert "[pytest-interp] 解释器不可用" in GATE, "配置解释器不可用时必须告警回退"
    assert "py312" not in GATE, "不得硬编码个人解释器路径"


def test_anti_false_green_module_missing():
    assert "PYTEST_MODULE_MISSING" in GATE
    assert "No module named pytest" in GATE
    # 模块缺失判失败必须直接进 $failed（不进 known 基线 → 必红）
    assert "$failed += 'PYTEST_MODULE_MISSING'" in GATE
    # PS5.1 把原生 stderr 包成 ErrorRecord 后按控制台宽度硬换行（'pytes'+换行+'t'），
    # 必须先跨行拼接再匹配，否则字面串匹配必漏（2026-12-02 本载体实测）
    assert "-join ''" in GATE


def test_anti_false_green_no_summary_rc1():
    assert "PYTEST_NO_SUMMARY_RC1" in GATE
    assert "$failed += 'PYTEST_NO_SUMMARY_RC1'" in GATE
    # 兜底条件必须同时要求：非模块缺失 + rc=1 + 无失败行 + 无 pytest 摘要
    assert "no tests ran" in GATE


def test_pytest_call_uses_resolved_interpreter():
    assert "& $pytestInterp -m pytest" in GATE, "pytest 必须用解析后的解释器调用"
    assert "& python -m pytest" not in GATE, "不得再固定用 PATH python 跑 pytest"


DEVTASK = (REPO / "tools" / "devtask.py").read_text(encoding="utf-8")


def test_devtask_merge_gate_passes_tests_python():
    # CMP-157：devtask 合并内联闸显式传 -TestsPython（devtask 当前解释器），
    # 使合并闸 pytest 与 devtask 运行环境一致；TEST_GATE_PYTHON 仍可覆盖。
    assert '"-Suite", "fast"' in DEVTASK
    assert '"-TestsPython", sys.executable' in DEVTASK, \
        "devtask merge 内联闸必须传 -TestsPython（sys.executable）"
