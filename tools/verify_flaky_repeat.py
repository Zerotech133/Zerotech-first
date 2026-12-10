# -*- coding: utf-8 -*-
"""间歇性测试复跑验收（2026-12-10 军师席）

用途
----
有些失败是**间歇性**的：单次跑可能绿、也可能红。拿单次结果当验收判据，
既会放过没修好的改动，也会冤枉没问题的改动。

本工具把「连跑 N 次、全部通过」作为判据，并打印每次的读数。

实证（2026-12-10 本仓两例）：
  · tools/tests/test_release_legion_ide.py + test_git_worktree_guard.py
      连跑 5 次：红/绿/红/红/红（4/5 红）——真 bug（subprocess 缺 stdin=）
  · commercial/tests/test_audit_chain.py
      连跑 5 次：红/绿/红/绿/红（3/5 红）——并发测试本身不稳

用法
----
    python -X utf8 tools/verify_flaky_repeat.py --times 5 \
        --targets commercial/tests/test_audit_chain.py
    python -X utf8 tools/verify_flaky_repeat.py --times 5 --keep-going \
        --targets tools/tests/test_release_legion_ide.py

判据
----
R1  连跑 --times 次，每次 rc 都必须 0
R2  任一次非 0 → 判失败，并报出该次读数
R3  --max-fail N：允许最多 N 次失败仍判过（仅在确认为环境噪声时显式放水，
    默认 0，即不允许任何一次失败）

退出码：0 全绿 / 1 有失败 / 2 前置失败
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="间歇性测试复跑验收")
    ap.add_argument("--repo", default=str(REPO))
    ap.add_argument("--targets", nargs="+", required=True, help="pytest 目标（文件或 nodeid）")
    ap.add_argument("--times", type=int, default=5)
    ap.add_argument("--max-fail", type=int, default=0,
                    help="允许失败次数上限（默认 0=不允许）")
    ap.add_argument("--timeout", type=int, default=1800)
    a = ap.parse_args(argv)

    repo = Path(a.repo)
    fails = 0
    for i in range(1, a.times + 1):
        r = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "pytest", "-q", "-p", "no:cacheprovider",
             "--tb=no"] + a.targets,
            cwd=str(repo), capture_output=True, text=True, encoding="utf-8",
            errors="replace", stdin=subprocess.DEVNULL, timeout=a.timeout)
        tail = (r.stdout or "").strip().splitlines()
        last = tail[-1] if tail else "(无输出)"
        ok = r.returncode == 0
        if not ok:
            fails += 1
        print("  第 %d/%d 次  rc=%-3d %s  %s"
              % (i, a.times, r.returncode, "OK  " if ok else "FAIL", last[:90]))

    print()
    if fails <= a.max_fail:
        print("通过：%d 次中失败 %d 次（上限 %d）" % (a.times, fails, a.max_fail))
        return 0
    print("不通过：%d 次中失败 %d 次（上限 %d）—— 间歇性失败必须查到确定原因，"
          "不能靠单次跑绿收口" % (a.times, fails, a.max_fail))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
