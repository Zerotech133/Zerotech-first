# -*- coding: utf-8 -*-
"""pre-commit 用的「只跑相关测试」检查器（2026-11-29 诸葛亮）。

设计取舍
--------
全量跑 400+ 个测试文件要几分钟，每次提交都跑会把所有人的提交堵住。
所以这里**只跑与本次暂存文件相关的那几个测试**：

    tools/xxx.py              → tools/tests/test_xxx.py
    agent_platform/xxx.py     → agent_platform/tests/test_xxx.py
    portal/xxx.py             → portal/tests/test_xxx.py
    任意 test_*.py（被改动）  → 它自己

规则：
  · 暂存的 .py 若**没有**对应测试 → 安静跳过（本闸门不考核覆盖率，
    只防「已被测试守护的模块被改坏」）；
  · 一个匹配都没有 → 立刻 exit 0（不拖慢无关提交）；
  · 有匹配 → 只跑这些文件，失败即拒绝提交；
  · 找不到 pytest / python → **fail-open 并大声提示**（不能因为环境缺件
    把人锁死在仓库外）。

绕过（只在 commit message 里写明理由时用）：
    TEST_GATE=0 git commit -m "hotfix: 明知故犯 + 理由"

退出码：0 通过/无相关测试/环境缺件；1 有测试失败。
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

MAX_TESTS = 40          # 单次最多跑多少个测试文件，防跑飞
TIMEOUT_SEC = 600


def _run(cmd, cwd, timeout=120):
    """跑命令。**cwd 不存在时 subprocess 抛 OSError**（不是返回非 0 退出码），
    所以这里必须自己兜住 —— 否则 `--root 写错` 会直接抛 traceback 而不是
    fail-open。2026-11-29 干跑实测：`--root C:\不存在` 得到 Traceback。"""
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           stdin=subprocess.DEVNULL)
    except OSError as exc:
        return 1, "", "%s: %s" % (type(exc).__name__, exc)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def staged_files(root):
    """本次暂存的新增/修改/改名文件（不含删除）。"""
    rc, out, err = _run(["git", "diff", "--cached", "--name-only",
                         "--diff-filter=ACMR"], root)
    if rc != 0:
        raise SystemExit("[test-gate] git diff 失败：%s" % (err or out)[:200])
    return [l.strip() for l in out.splitlines() if l.strip()]


def candidates_for(rel, root):
    """一个暂存的相对路径 → 可能与之对应的测试文件（相对路径列表）。"""
    rel = rel.replace("\\", "/")
    if not rel.endswith(".py"):
        return []
    parts = rel.split("/")
    stem = parts[-1][:-3]                     # 去掉 .py
    # 本身就是测试文件 → 跑它自己
    if stem.startswith("test_") or stem.endswith("_test"):
        p = os.path.join(root, rel.replace("/", os.sep))
        return [rel] if os.path.isfile(p) else []
    # 逐级上溯找 tests/ 目录：真实布局里测试目录不一定与模块同级。
    # 例：agent_platform/tools/flow_upsert.py 的测试在 agent_platform/tests/
    #     （包根），而 quant_backtest/strategy_layer/x.py 的在
    #     quant_backtest/strategy_layer/tests/。两种都要覆盖。
    # **只取最近一级**：由深到浅上溯，第一次命中就返回。
    # 不把各层同名测试全收进来 —— quant_backtest/tests/test_x.py 可能与
    # quant_backtest/strategy_layer/tests/test_x.py 测的是两个不同模块，
    # 只因为同名就一起跑属于误拦（拖慢提交、且会报与本次改动无关的红）。
    for depth in range(len(parts) - 1, 0, -1):
        base = "/".join(parts[:depth])
        hits = []
        for cand in ("%s/tests/test_%s.py" % (base, stem),
                     "%s/test_%s.py" % (base, stem)):
            if os.path.isfile(os.path.join(root, cand.replace("/", os.sep))):
                hits.append(cand)
        if hits:
            return hits
    return []


def collect(staged, root):
    """所有候选去重保序。"""
    seen, out = set(), []
    for rel in staged:
        for c in candidates_for(rel, root):
            if c not in seen:
                seen.add(c)
                out.append(c)
    return out


def find_python(root):
    """挑一个**会等待**的 python。

    本机 python.exe 有 GUI 子系统版本（Subsystem=2），直接调用会立即返回、
    子进程还在后台，于是「扫了 0 个文件却显示通过」。优先用 console 版。
    """
    cands = [
        os.path.join(root, "bin", "python_console.exe"),
        r"C:\aios\bin\python_console.exe",
        sys.executable,
        r"C:\Program Files\Python311\python.exe",
    ]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return "python"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=None, help="仓库根（默认按 git 探测）")
    ap.add_argument("--staged", action="store_true", help="读 git 暂存区（默认）")
    ap.add_argument("--list", action="store_true", help="只列出将要跑的测试，不执行")
    a = ap.parse_args(argv)

    root = a.root
    if not root:
        rc, out, _ = _run(["git", "rev-parse", "--show-toplevel"], ".")
        if rc != 0:
            print("[test-gate] 不在 git 仓库内 → 跳过")
            return 0
        root = out.strip()

    try:
        staged = staged_files(root)
    except SystemExit as exc:
        print(str(exc))
        return 0                     # fail-open：git 读不到不该锁死提交

    targets = collect(staged, root)
    if not targets:
        print("[test-gate] 本次暂存文件没有对应的测试 → 跳过（不考核覆盖率）")
        return 0
    if len(targets) > MAX_TESTS:
        print("[test-gate] 命中 %d 个测试文件，超过上限 %d → 只跑前 %d 个"
              % (len(targets), MAX_TESTS, MAX_TESTS))
        targets = targets[:MAX_TESTS]

    print("[test-gate] 本次改动命中 %d 个测试文件：" % len(targets))
    for t in targets:
        print("            %s" % t)

    if a.list:
        return 0

    py = find_python(root)
    cmd = [py, "-X", "utf8", "-m", "pytest", "-q", "-p", "no:cacheprovider"] + targets
    try:
        rc, out, err = _run(cmd, root, timeout=TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        print("[test-gate] 测试超时（>%ds）→ 拒绝提交。请先本地跑：pytest %s"
              % (TIMEOUT_SEC, " ".join(targets)))
        return 1
    except OSError as exc:
        print("[test-gate] 无法启动 pytest（%s）→ fail-open，闸门跳过" % exc)
        return 0

    if rc == 0:
        tail = (out or "").splitlines()[-1:] or [""]
        print("[test-gate] 通过：%s" % tail[0][:120])
        return 0

    print("[test-gate] ★ 拒绝提交：相关测试未通过")
    print((out or err)[-2500:])
    print("-" * 60)
    print("  修好再提交；或（仅在明知故犯且理由充分时）")
    print("    TEST_GATE=0 git commit -m \"hotfix: 明知故犯 + 理由\"")
    return 1


if __name__ == "__main__":
    sys.exit(main())
