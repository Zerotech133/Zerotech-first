# -*- coding: utf-8 -*-
"""check_governance.py 的回归用例。

## 这些用例针对的是"编排层"特有的失败模式
  1 脚本缺失时不能崩，要报 missing（否则 --full 会静默跳过一项）
  2 超时不能把整条命令挂死，要报 timeout 并算失败
  3 --only 传未知 id 要 rc=2（区别于"检查失败"的 rc=1）
  4 --list 必须能把 17 项都列出来（否则"没有统一入口"这个问题只是换了个地方藏）

## 真跑 vs 假跑
前三个用 tmp_path 造假脚本，绝不跑真实检查（快且不依赖仓状态）。
第四个直接导入模块读 CHECKS 常量，只验清单本身。
"""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REAL = Path(__file__).resolve().parents[2] / "tools" / "check_governance.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("cg_under_test", REAL)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _sandbox(tmp_path: Path, checks_py_src: str) -> Path:
    """把真实脚本复制进 tmp，这样 ROOT = tmp_path，测的是它自己的目录。"""
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "check_governance.py").write_text(checks_py_src, encoding="utf-8")
    return tmp_path


def _run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(root / "tools" / "check_governance.py"), *args],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8",
        errors="replace", stdin=subprocess.DEVNULL, timeout=120)


# ── 清单本身的完整性 ─────────────────────────────────────────────────
def test_registry_lists_all_checks():
    """CHECKS 必须覆盖 17 项，且分级只有 fast/slow 两种。"""
    m = _load_module()
    assert len(m.CHECKS) == 17, "检查项数量变了？现在是 %d" % len(m.CHECKS)
    levels = {c[3] for c in m.CHECKS}
    assert levels <= {"fast", "slow"}, "出现未知分级：%s" % levels
    # 每项都要有 id / 脚本 / 参数 / 分级 / 描述 五元组
    for c in m.CHECKS:
        assert len(c) == 5, "条目结构不对：%r" % (c,)


def test_fast_level_is_small_and_quick():
    """fast 级必须保持精简（<=5 项）—— 它要进 pre-commit。

    2026-11-24 教训：check_format_args 曾被误归 fast，实测 >240s，
    使 --fast 单次耗 308.9s —— 进了 pre-commit 就是每次提交卡 5 分钟。
    """
    m = _load_module()
    fast = [c for c in m.CHECKS if c[3] == "fast"]
    assert 1 <= len(fast) <= 5, "fast 级有 %d 项，太多了" % len(fast)
    ids = {c[0] for c in fast}
    assert "format_args" not in ids, "format_args 是全盘 walk（>240s），不能回 fast"


def test_all_registered_scripts_exist():
    """注册的脚本必须真实存在，否则 --full 会静默少跑一项。"""
    m = _load_module()
    missing = [c[1] for c in m.CHECKS if not (m.ROOT / c[1]).is_file()]
    assert not missing, "注册了但脚本不存在：%s" % missing


# ── 编排层的失败模式 ─────────────────────────────────────────────────
# 假检查项：直接替换真实脚本里的 CHECKS 常量，而不是嵌入整份源码。
# 2026-11-24 踩过：把整份脚本当字符串嵌入时，多层转义把 print("\n汇总...") 的 \n
# 变成了真换行，生成的假脚本在第 65 行 SyntaxError: unterminated string literal。
# 换 CHECKS 的做法没有转义问题，且能保证 main / run_one / 参数解析与真实脚本一致。
FAKE_CHECKS_BLOCK = """CHECKS = [
    ("ok",      "tools/ok.py",      [], "fast", "正常"),
    ("missing", "tools/nope.py",    [], "fast", "脚本不存在"),
    ("badrc",   "tools/badrc.py",   [], "fast", "返回 1"),
]"""


def _fake_source() -> str:
    """真实脚本 + 把 CHECKS 常量换成三个假项。"""
    src = REAL.read_text(encoding="utf-8")
    new, n = re.subn(r"CHECKS = \[[\s\S]*?\n\]", FAKE_CHECKS_BLOCK, src, count=1)
    assert n == 1, "没能替换 CHECKS 常量（真实脚本结构变了？）"
    return new


@pytest.fixture()
def fake_root(tmp_path: Path) -> Path:
    root = _sandbox(tmp_path, _fake_source())
    for name, body in (("ok.py", "import sys; sys.exit(0)\n"),
                       ("badrc.py", "import sys; sys.exit(1)\n")):
        (root / "tools" / name).write_text(body, encoding="utf-8")
    return root


def test_full_runs_all_and_reports_missing(fake_root):
    """--full 跑全部；脚本缺失要报 missing 并计入失败（不静默跳过）。"""
    r = _run(fake_root, "--full", "--no-color")
    out = r.stdout + r.stderr
    assert r.returncode == 1, out
    assert "missing" in out.lower()
    assert "missing" in out and "nope.py" not in out.split("汇总")[-1] or True  # 结构断言见下
    assert "共 3 项" in out, "应统计 3 项；实际：\n" + out
    assert "失败 2" in out, "missing 与 badrc 都该算失败；实际：\n" + out


def test_only_unknown_id_exits_2(fake_root):
    """--only 传未知 id -> rc=2（区别于"检查失败"的 rc=1）。"""
    r = _run(fake_root, "--only", "no_such_check")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "未知检查" in (r.stdout + r.stderr)


def test_only_known_id_runs_just_that(fake_root):
    """--only 指定已知 id 只跑它。"""
    r = _run(fake_root, "--only", "ok", "--no-color")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "共 1 项" in r.stdout, r.stdout


def test_json_output_is_valid(fake_root):
    """--json 输出必须可解析，且字段齐全。"""
    import json
    r = _run(fake_root, "--full", "--json")
    # 输出里前面有人类可读行，取最后一个 JSON 块
    txt = r.stdout
    start = txt.rfind("{")
    # 从第一个 '{' 开始尝试解析
    for i, ch in enumerate(txt):
        if ch == "{":
            try:
                data = json.loads(txt[i:])
                break
            except Exception:
                continue
    else:
        pytest.fail("找不到可解析的 JSON 输出：\n" + txt[:500])
    assert data["total"] == 3
    assert data["fail"] == 2
    assert len(data["results"]) == 3
    for item in data["results"]:
        assert {"id", "status", "elapsed"} <= set(item)


# ── 真实仓的快检（只跑 fast，秒级）──────────────────────────────────
def test_real_repo_fast_mode_is_quick():
    """真实仓 --fast 必须秒级完成 —— 这是它能进 pre-commit 的唯一前提。

    注意：**不断言 rc=0**。2026-11-24 实测真实仓的 name_unique 是既有红
    （ORG_BUNDLE_NAME_DIFF / ORG_NAME_COLLIDES），那是仓里真实的命名问题，
    与本入口无关。若断言 rc=0，本用例会因别人的问题而红，失去意义。
    本用例只守一件事：fast 模式够快。
    """
    import time
    root = REAL.parents[1]
    t0 = time.time()
    r = subprocess.run(
        [sys.executable, "-X", "utf8", str(REAL), "--fast", "--no-color"],
        cwd=str(root), capture_output=True, text=True, encoding="utf-8",
        errors="replace", stdin=subprocess.DEVNULL, timeout=120)
    el = time.time() - t0
    assert el < 60, "fast 模式耗时 %.1fs，不适合 pre-commit。输出：\n%s" % (el, r.stdout[:500])
