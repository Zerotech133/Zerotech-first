# -*- coding: utf-8 -*-
"""git 钩子在受限 PATH 下的健壮性验收（2026-12-08 军师席）

问题
----
多个钩子直接调用仓库内置的 `bin/python_console.exe`：

    CONSOLE_PY="$ROOT/bin/python_console.exe"
    ...  "$CONSOLE_PY" -X utf8 xxx.py ...

在**受限 PATH**（计划任务 / 精简环境）下，它加载不到 CRT 运行时：

    C:/.../bin/python_console.exe: error while loading shared libraries:
    api-ms-win-crt-heap-l1-1-0.dll: cannot open shared object file
    → 钩子 rc=127

后果：AI worker 在受限环境里提交**必被拒**，且 `commit_failed` 的错误只留 200 字符，
      全是前面几个钩子的「✓ 通过」，真因被挤掉（另案：worker 的 detail 截断）。

判据
----
H1  每个被检查的钩子，在受限 PATH 下 **rc != 127**
H2  输出里不得出现 `error while loading shared libraries`
H3  允许的合法结果：rc=0（通过）或输出含 SKIP/fail-open 字样（明确降级放行）
    —— 不允许「静默崩掉」

用法
----
    python -X utf8 tools/verify_hooks_min_path.py
    python -X utf8 tools/verify_hooks_min_path.py --repo <worktree 根>

退出码：0 全过 / 1 有钩子崩 / 2 前置失败
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# 只查「已入库」的钩子源：未跟踪的在隔离 worktree 里根本不存在，改不了也验不了
CHECK_HOOKS = (
    "tools/hooks/ps1-exitcode-guard.sh",
    "tools/hooks/egress-guard.sh",
    "tools/hooks/plan-registry-guard.sh",
    # 2026-12-08：此前只装在 .git/hooks/、仓内无源文件，故本验收不覆盖它，
    # 结果 pre-commit 在受限 PATH 下仍 rc=127（它同样只判 -f）。现已补出源文件并入库。
    "tools/hooks/pre-commit-test-guard.sh",
)

# 受限 PATH：只留系统目录 + git，模拟计划任务环境
MIN_PATH = r"C:\Windows\system32;C:\Windows;C:\Program Files\Git\cmd;C:\Program Files\Git\bin"

BAD_MARK = "error while loading shared libraries"
OK_MARKS = ("SKIP", "skip", "跳过", "fail-open", "降级", "WARN", "warn")


def _sh() -> str:
    for c in (r"C:\Program Files\Git\bin\sh.exe", r"C:\Program Files\Git\usr\bin\sh.exe", "sh"):
        if c == "sh" or Path(c).exists():
            return c
    return "sh"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="钩子受限 PATH 健壮性验收")
    ap.add_argument("--repo", default=str(REPO))
    a = ap.parse_args(argv)

    repo = Path(a.repo)
    tracked = subprocess.run(["git", "ls-files"], cwd=str(repo), capture_output=True,
                             text=True, encoding="utf-8", errors="replace",
                             stdin=subprocess.DEVNULL, timeout=120).stdout.split()
    tracked_set = set(tracked)

    env = dict(os.environ)
    env["PATH"] = MIN_PATH
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)

    fails, notes, skipped = [], [], []
    for rel in CHECK_HOOKS:
        if rel not in tracked_set:
            skipped.append(rel)
            continue
        fp = repo / rel
        if not fp.is_file():
            skipped.append(rel + "（文件不存在）")
            continue
        try:
            r = subprocess.run([_sh(), rel], cwd=str(repo), capture_output=True, text=True,
                               encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                               env=env, timeout=180)
        except subprocess.TimeoutExpired:
            fails.append("%s：超时（>180s）" % rel)
            continue
        out = (r.stdout or "") + (r.stderr or "")
        if BAD_MARK in out:
            fails.append("%s：受限 PATH 下加载器崩溃（rc=%d）—— 钩子直接调 console python 前没验证可用性"
                         % (rel, r.returncode))
            continue
        if r.returncode == 127:
            fails.append("%s：rc=127（命令找不到），输出：%s" % (rel, out.strip()[:120]))
            continue
        if r.returncode == 0:
            notes.append("%s：rc=0 ✓" % rel)
        elif any(m in out for m in OK_MARKS):
            notes.append("%s：rc=%d 但明确降级/跳过 ✓" % (rel, r.returncode))
        else:
            fails.append("%s：rc=%d 且无 SKIP/fail-open 说明（静默失败）输出：%s"
                         % (rel, r.returncode, out.strip()[:120]))

    for n in notes:
        print("  [OK]   %s" % n)
    for s in skipped:
        print("  [skip] %s（未入库或不存在，本验收不覆盖）" % s)
    for f in fails:
        print("  [FAIL] %s" % f)
    print()
    if fails:
        print("受限 PATH 下有 %d 个钩子不健壮：worker 在计划任务环境提交会被拒" % len(fails))
        return 1
    print("全部通过：受限 PATH 下钩子要么通过、要么明确降级，不会崩溃")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
