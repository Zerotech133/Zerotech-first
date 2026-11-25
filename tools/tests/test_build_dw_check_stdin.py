# -*- coding: utf-8 -*-
"""build_dw_prototype --check 的子进程 stdin 回归用例（2026-11-25）。

## 缺陷 D3
`build_dw_prototype.py` 的 `--check` 分支（L925）用 `subprocess.run(...)` 跑
`check_dw_prototype.py`，但**没传 `stdin=`**。

Windows 下 pytest 捕获期会关闭 fd 0，子进程继承到**失效句柄** → 子进程起不来或
立刻崩，报 `OSError: [WinError 6] 句柄无效`。表现是经典的
**「命令行单跑通过、pytest 里红」**。

同仓先例（都吃过这个亏）：
  · 2026-11-15 `C:\项目\t-engine` 6 处
  · 赵云技能 10 连跑 0 红（修完后）

## 判据
`--check` 这条路径**会被测试调用**（本文件就是），所以必须显式
`stdin=subprocess.DEVNULL`。

## 本文件守住
  1. 源码层面：L92x 那处 `subprocess.run` 必须带 `stdin=`
     （用 AST 判断，不用 grep —— 多行调用 grep 会误报）
  2. 行为层面：在 pytest 进程里真跑一次 `--check`，必须能拿到 rc=0
     （修前这条会因 WinError 6 而失败或返回非 0）
"""
import ast
import io
import os
import subprocess
import sys

import pytest

# 本文件在 tools/tests/ 下：往上两级是 tools/，三级才是仓根。
_HERE = os.path.dirname(os.path.abspath(__file__))    # tools/tests
_TOOLS = os.path.dirname(_HERE)                        # tools
REPO = os.path.dirname(_TOOLS)                         # 仓根
BUILD = os.path.join(_TOOLS, "build_dw_prototype.py")


# ── 1. 源码层面：AST 判据 ──────────────────────────────────────────
def test_check_branch_subprocess_has_stdin():
    """`--check` 分支里的 subprocess.run 必须带 stdin=（AST 精确判断）。

    为什么不用 grep：`subprocess.run([...],\\n  capture_output=True,\\n  stdin=...)`
    这种多行调用，grep 命中第一行时看不到后面两行的 `stdin=`，必然误报。
    AST 看的是整个 Call 节点的 keywords 集合，不会漏。
    """
    src = io.open(BUILD, encoding="utf-8", errors="replace").read()
    tree = ast.parse(src)

    # 找所有 subprocess.run 调用
    calls = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if not isinstance(f, ast.Attribute) or f.attr != "run":
            continue
        if not (isinstance(f.value, ast.Name) and f.value.id == "subprocess"):
            continue
        calls.append(node)

    assert calls, "build_dw_prototype.py 里没找到 subprocess.run，判据失效"

    # 其中「跑 check_dw_prototype」的那一个：参数里含 check_dw_prototype 字符串
    target = None
    for node in calls:
        blob = ast.dump(node)
        if "check_dw_prototype" in blob:
            target = node
            break
    assert target is not None, "没找到跑 check_dw_prototype 的那个 subprocess.run"

    kws = {k.arg for k in target.keywords if k.arg}
    assert "stdin" in kws or "input" in kws, (
        "跑 check_dw_prototype 的 subprocess.run 必须带 stdin=subprocess.DEVNULL "
        "（或 input=），否则 Windows pytest 捕获期会 WinError 6。当前 keywords=%s"
        % sorted(kws))


# ── 2. 行为层面：在 pytest 里真跑一次 ────────────────────────────
@pytest.mark.timeout(180) if hasattr(pytest.mark, "timeout") else (lambda f: f)
def test_check_runs_inside_pytest_without_winerror6():
    """在 pytest 进程里真跑 `build_dw_prototype.py --check`，必须 rc=0 且无 WinError 6。

    这是**唯一能复现该缺陷的现实路径**：pytest 捕获期 fd 0 已关闭，
    子进程若继承它就会炸。修前此用例会失败（或 stderr 出现 WinError 6）。
    """
    probe = subprocess.run(
        [sys.executable, "-X", "utf8", BUILD, "--check"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=REPO, timeout=170,
        stdin=subprocess.DEVNULL,      # 探针本身也要安全（它跑在被测对象的上一层）
    )
    combined = (probe.stdout or "") + (probe.stderr or "")

    assert "WinError 6" not in combined, (
        "子进程报 WinError 6（句柄无效）—— 说明被测的 subprocess.run 仍继承了失效 stdin。"
        "stderr 前 300 字：%s" % combined[-300:])
    assert probe.returncode == 0, (
        "`--check` 在 pytest 里返回 rc=%s（期望 0）。输出前 500 字：\n%s"
        % (probe.returncode, combined[:500]))
    # 正常路径的正面证据
    assert "check target:" in combined or "prototype check: PASS" in combined, (
        "输出里没有 check 的正常标志（check target / prototype check: PASS）。"
        "输出前 500 字：\n%s" % combined[:500])


def test_build_module_has_no_other_bare_run():
    """反向探针：本文件里除 `--check` 那处外，其余 subprocess.run 也不得缺 stdin。

    注意 L399 那处跑 powershell（由计划任务调用，不在 pytest 进程里），
    当前**故意保留未加** —— 本用例只断言「不存在既没有 stdin 又不是已知豁免」的调用。
    豁免名单在下方显式列出，新增调用必须显式登记，避免悄悄退化。
    """
    KNOWN_EXEMPT = {
        # 行号（1-based）：豁免理由。由计划任务调用，永不在 pytest 进程里跑。
        399: "powershell 采任务状态，DWFrontendSnapshot 计划任务调用",
    }
    src = io.open(BUILD, encoding="utf-8", errors="replace").read()
    tree = ast.parse(src)
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if not isinstance(f, ast.Attribute) or f.attr != "run":
            continue
        if not (isinstance(f.value, ast.Name) and f.value.id == "subprocess"):
            continue
        kws = {k.arg for k in node.keywords if k.arg}
        if "stdin" in kws or "input" in kws:
            continue
        if node.lineno in KNOWN_EXEMPT:
            continue
        offenders.append(node.lineno)
    assert not offenders, (
        "这些 subprocess.run 既没 stdin/input，也不在豁免名单：%s。"
        "若是 pytest 可达路径，补 stdin=subprocess.DEVNULL；否则加进 KNOWN_EXEMPT 并写理由。"
        % offenders)
