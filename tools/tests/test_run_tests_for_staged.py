# -*- coding: utf-8 -*-
"""tools/run_tests_for_staged.py 单测（2026-11-29 诸葛亮）。

pre-commit 测试闸门的检查器。它的核心是**路径映射**：
暂存的 .py → 该跑哪个测试文件。映射错了要么漏拦（该跑没跑），
要么误拦（跑无关测试、拖慢所有人的提交）。

锁定的判据：
  1. candidates_for —— 三个包目录的映射规则、改动的 test_*.py 跑它自己、
     无对应测试返回空（不考核覆盖率）、非 .py 忽略
  2. collect —— 去重保序（同一测试不被多个改动重复加入）
  3. main(--list) —— 一个匹配都没有时 exit 0 且不执行 pytest

不测的部分：真的调 git / 真的跑 pytest（属于钩子集成，端到端在安装时验过）。
"""
from __future__ import annotations

import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import run_tests_for_staged as RTS  # noqa: E402


def _mk(root, rel):
    """在 tmp root 下造一个空文件（含父目录）。"""
    p = os.path.join(str(root), rel.replace("/", os.sep))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write("")
    return rel


# ------------------------------------------------------------- candidates_for
def test_maps_tools_module_to_tools_test(tmp_path):
    _mk(tmp_path, "tools/tests/test_dispatch_task.py")
    assert RTS.candidates_for("tools/dispatch_task.py", str(tmp_path)) == \
           ["tools/tests/test_dispatch_task.py"]


def test_maps_nested_module_to_package_root_tests(tmp_path):
    """★ 真实布局：agent_platform/tools/flow_upsert.py 的测试在
    agent_platform/tests/（包根），不在 agent_platform/tools/tests/。

    第一版映射只找「与模块同级的 tests/」，会漏掉这一类 —— 而
    agent_platform 的 375 个测试全在包根。所以改成逐级上溯。
    """
    _mk(tmp_path, "agent_platform/tests/test_flow_upsert.py")
    assert RTS.candidates_for("agent_platform/tools/flow_upsert.py", str(tmp_path)) == \
           ["agent_platform/tests/test_flow_upsert.py"]


def test_maps_sibling_tests_takes_precedence(tmp_path):
    """同级的 tests/ 与包根同时存在时，**先同级**（上溯顺序从深到浅）。"""
    _mk(tmp_path, "quant_backtest/strategy_layer/tests/test_x.py")
    _mk(tmp_path, "quant_backtest/tests/test_x.py")
    assert RTS.candidates_for("quant_backtest/strategy_layer/x.py", str(tmp_path)) == \
           ["quant_backtest/strategy_layer/tests/test_x.py"]


def test_maps_deep_nested_module_two_levels_up(tmp_path):
    """再深一层也要能上溯到包根。"""
    _mk(tmp_path, "tools/tests/test_deep.py")
    assert RTS.candidates_for("tools/datawarehouse/sub/deep.py", str(tmp_path)) == \
           ["tools/tests/test_deep.py"]


def test_maps_portal_module(tmp_path):
    _mk(tmp_path, "portal/tests/test_redeliver.py")
    assert RTS.candidates_for("portal/redeliver.py", str(tmp_path)) == \
           ["portal/tests/test_redeliver.py"]


def test_changed_test_file_runs_itself(tmp_path):
    """改动的 test_*.py 直接跑它自己，不需要再找映射。"""
    _mk(tmp_path, "tools/tests/test_seat_ask.py")
    assert RTS.candidates_for("tools/tests/test_seat_ask.py", str(tmp_path)) == \
           ["tools/tests/test_seat_ask.py"]


def test_changed_test_suffix_form(tmp_path):
    """`xxx_test.py` 也算测试文件。"""
    _mk(tmp_path, "tools/tests/dispatch_test.py")
    assert RTS.candidates_for("tools/tests/dispatch_test.py", str(tmp_path)) == \
           ["tools/tests/dispatch_test.py"]


def test_module_without_test_returns_empty(tmp_path):
    """★ 没有对应测试 → 返回空（本闸门不考核覆盖率）。"""
    assert RTS.candidates_for("tools/no_such_module.py", str(tmp_path)) == []


def test_test_file_listed_but_missing_on_disk(tmp_path):
    """暂存里说改了测试，但工作区没这个文件（比如改名中）→ 不跑它。"""
    assert RTS.candidates_for("tools/tests/test_ghost.py", str(tmp_path)) == []


@pytest.mark.parametrize("rel", [
    "docs/plans/x.md", "tools/x.json", "portal/index.html",
    "tools/x.sh", "README", "",
])
def test_non_py_ignored(tmp_path, rel):
    assert RTS.candidates_for(rel, str(tmp_path)) == []


def test_top_level_module_has_no_pkg_dir(tmp_path):
    """仓库根下的孤立 .py（没有包目录）→ 不映射（避免误跑同名测试）。"""
    _mk(tmp_path, "tests/test_orphan.py")
    assert RTS.candidates_for("orphan.py", str(tmp_path)) == []


def test_backslash_path_normalized(tmp_path):
    """git 有时给反斜杠路径，映射必须照样成立。"""
    _mk(tmp_path, "tools/tests/test_x.py")
    assert RTS.candidates_for(r"tools\x.py", str(tmp_path)) == ["tools/tests/test_x.py"]


# ------------------------------------------------------------------- collect
def test_collect_dedups_keeping_order(tmp_path):
    _mk(tmp_path, "tools/tests/test_a.py")
    _mk(tmp_path, "tools/tests/test_b.py")
    got = RTS.collect(["tools/b.py", "tools/a.py", "tools/tests/test_a.py"],
                      str(tmp_path))
    assert got == ["tools/tests/test_b.py", "tools/tests/test_a.py"]


def test_collect_empty_when_nothing_matches(tmp_path):
    assert RTS.collect(["docs/x.md", "tools/no_test.py"], str(tmp_path)) == []


def test_collect_multiple_modules_same_test(tmp_path):
    """两个改动指向同一个测试时只跑一次。"""
    _mk(tmp_path, "tools/tests/test_shared.py")
    got = RTS.collect(["tools/shared.py", "tools/shared.py"], str(tmp_path))
    assert got == ["tools/tests/test_shared.py"]


# ---------------------------------------------------------------------- main
def test_main_list_mode_exits_zero_when_no_match(tmp_path, capsys, monkeypatch):
    """无匹配 → exit 0 且提示「跳过」，绝不执行 pytest。"""
    monkeypatch.setattr(RTS, "staged_files", lambda root: ["docs/x.md"])
    rc = RTS.main(["--root", str(tmp_path), "--list"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "没有对应的测试" in out


def test_main_list_mode_prints_targets(tmp_path, capsys, monkeypatch):
    _mk(tmp_path, "tools/tests/test_x.py")
    monkeypatch.setattr(RTS, "staged_files", lambda root: ["tools/x.py"])
    rc = RTS.main(["--root", str(tmp_path), "--list"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "tools/tests/test_x.py" in out
    assert "命中 1 个测试文件" in out


def test_main_caps_target_count(tmp_path, capsys, monkeypatch):
    """超过上限时截断，防止一次跑飞。"""
    files = []
    for i in range(RTS.MAX_TESTS + 5):
        rel = "tools/m%d.py" % i
        _mk(tmp_path, "tools/tests/test_m%d.py" % i)
        files.append(rel)
    monkeypatch.setattr(RTS, "staged_files", lambda root: files)
    rc = RTS.main(["--root", str(tmp_path), "--list"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "超过上限" in out
    assert "命中 %d 个" % RTS.MAX_TESTS in out


def test_main_git_failure_fails_open(tmp_path, monkeypatch, capsys):
    """git 读不到暂存区 → fail-open（不能把提交锁死）。"""
    def boom(root):
        raise SystemExit("[test-gate] git diff 失败")
    monkeypatch.setattr(RTS, "staged_files", boom)
    assert RTS.main(["--root", str(tmp_path), "--list"]) == 0


# ------------------------------------------------------------- find_python
def test_find_python_returns_existing_path(tmp_path):
    """返回的必须是真实存在的文件，或回退字符串 "python"。"""
    got = RTS.find_python(str(tmp_path))
    assert got == "python" or os.path.isfile(got)


def test_find_python_prefers_console_variant(tmp_path):
    """★ 优先 console 版：本机 GUI 版 python 不等待子进程，
    用它会让闸门「跑了 0 个测试却显示通过」。"""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "python_console.exe"
    fake.write_bytes(b"")
    assert RTS.find_python(str(tmp_path)).endswith("python_console.exe")


# ------------------------------------------------------------------ 常量口径
def test_max_tests_is_bounded():
    assert 1 <= RTS.MAX_TESTS <= 100, "上限要能让单次提交在可接受时间内结束"


def test_timeout_is_generous_enough():
    assert RTS.TIMEOUT_SEC >= 120, "太短会把慢测试误判成超时拒绝"
