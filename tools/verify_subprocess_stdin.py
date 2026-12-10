# -*- coding: utf-8 -*-
"""子进程 stdin 继承检查 + 间歇性回归复跑（2026-12-10 军师席）

问题
----
Windows 下 pytest 捕获期会关闭 stdin 句柄。若被测模块的 `subprocess.run(...)`
没有显式 `stdin=subprocess.DEVNULL`，子进程会继承一个已失效的句柄：

    OSError: [WinError 6] 句柄无效

抛在 subprocess._make_inheritable，看着像被测工具坏了，实际是句柄继承问题。

实证（2026-12-10，本仓）：
  pytest tools/tests/test_release_legion_ide.py tools/tests/test_git_worktree_guard.py
    连跑 5 次 → 4 次红（3/4/7/7 failed）、1 次绿（15 passed）
  pytest -s 同样两个文件 → 15 passed（禁捕获就正常）
  根因：tools/git_worktree_guard.py 的 _git() 与
        tools/release_legion_ide.py 的 _run() / git_show() 缺 stdin=
  注意：同文件 release_legion_ide.py L217 的 _make_link() **已经加了**，
        注释还写着 K-PYTEST-STDIN（2026-11-20 t7）—— 当初只补了一处。

为什么不把「跑一遍 pytest」当验收
--------------------------------
因为它自己是间歇的：单次跑绿不能证明修好，单次跑红也可能是运气。
本工具改成两层：
  S1 静态判据（确定性）：指定文件里每个 subprocess 调用块必须含 stdin=（或 input=）
  S2 复跑判据（可选）：--run-tests N，连跑 N 次 pytest，要求**全绿**

用法
----
    python -X utf8 tools/verify_subprocess_stdin.py \
        --files tools/git_worktree_guard.py tools/release_legion_ide.py
    python -X utf8 tools/verify_subprocess_stdin.py --files ... \
        --run-tests 5 --pytest-targets tools/tests/test_release_legion_ide.py tools/tests/test_git_worktree_guard.py

退出码：0 通过 / 1 不通过 / 2 前置失败
"""
from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# 会继承 stdin 的子进程入口
CALL_RE = re.compile(r"subprocess\.(run|Popen|call|check_call|check_output)\(", re.M)
HAS_STDIN_RE = re.compile(r"\bstdin\s*=|\binput\s*=")


def _call_block(src: str, start: int) -> str:
    """从 ( 处开始，按括号配平截出整个调用块。"""
    depth = 0
    i = start
    while i < len(src):
        ch = src[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return src[start:i + 1]
        i += 1
    return src[start:]


def check_static(repo: Path, files: list) -> tuple:
    bad, notes = [], []
    for rel in files:
        fp = repo / rel
        if not fp.is_file():
            bad.append("文件不存在：%s" % rel)
            continue
        src = io.open(fp, encoding="utf-8", errors="replace").read()
        total = 0
        for m in CALL_RE.finditer(src):
            total += 1
            paren = src.index("(", m.start())
            block = _call_block(src, paren)
            if HAS_STDIN_RE.search(block):
                continue
            line = src[:m.start()].count("\n") + 1
            snippet = " ".join(block.split())[:80]
            bad.append("%s:%d 的 %s 缺 stdin=subprocess.DEVNULL → %s"
                       % (rel, line, m.group(1), snippet))
        if total:
            notes.append("%s：%d 处 subprocess 调用已检查" % (rel, total))
    return bad, notes


def check_repeat(repo: Path, targets: list, times: int) -> tuple:
    bad, notes = [], []
    for i in range(1, times + 1):
        r = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "pytest", "-q", "-p", "no:cacheprovider",
             "--tb=no"] + targets,
            cwd=str(repo), capture_output=True, text=True, encoding="utf-8",
            errors="replace", stdin=subprocess.DEVNULL, timeout=1800)
        tail = (r.stdout or "").strip().splitlines()
        last = tail[-1] if tail else ""
        if r.returncode != 0:
            bad.append("第 %d/%d 次复跑失败（rc=%d）：%s" % (i, times, r.returncode, last[:120]))
        else:
            notes.append("第 %d/%d 次复跑通过：%s" % (i, times, last[:80]))
    return bad, notes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="子进程 stdin 继承检查 + 间歇性回归复跑")
    ap.add_argument("--repo", default=str(REPO))
    ap.add_argument("--files", nargs="+", required=True, help="要静态检查的模块（仓内相对路径）")
    ap.add_argument("--run-tests", type=int, default=0, help="连跑 pytest 次数（0=不复跑）")
    ap.add_argument("--pytest-targets", nargs="*", default=[], help="复跑的目标测试文件")
    a = ap.parse_args(argv)

    repo = Path(a.repo)
    bad, notes = check_static(repo, a.files)

    if a.run_tests:
        if not a.pytest_targets:
            print("[前置失败] --run-tests 需要配 --pytest-targets")
            return 2
        b2, n2 = check_repeat(repo, a.pytest_targets, a.run_tests)
        bad += b2
        notes += n2

    for x in notes:
        print("  [OK]   %s" % x)
    for x in bad:
        print("  [FAIL] %s" % x)
    print()
    if bad:
        print("不通过：%d 条。每个 subprocess 调用都要显式 stdin=subprocess.DEVNULL"
              "（Windows pytest 捕获期句柄已失效，继承即 WinError 6）。" % len(bad))
        return 1
    print("全部通过：所有 subprocess 调用都显式给了 stdin，复跑无间歇性失败")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
