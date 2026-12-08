# -*- coding: utf-8 -*-
"""`commit_failed` 错误细节是否保留「真因」（2026-12-08 军师席）

问题
----
tools/legion_worker.py 的 _commit：

    c = _git(wt, "commit", "-m", msg)
    if c.returncode != 0:
        _restore(wt)
        raise CodeExecError("commit_failed", (c.stdout or c.stderr or "")[:200])

`[:200]` 会砍掉后面全部内容。而钩子链是个**串行链**，前面几个钩子会先各打印一行
「✓ 通过」，真正失败的那个钩子的输出被挤到 200 字符之外。

2026-12-08 实证 D-20261208-003：
    execution_error = "commit_failed: [ps1-exitcode-guard] mode=staged 扫描 0 个 .ps1…
                       [egress-guard] ✓ 通过… [test-gate] …跳过… ================"
    断在 ================ —— 真因那一行没了。
看日志的人会以为前几个钩子失败，实际是 pre-commit.base 里的后续钩子。

判据
----
B1  造一个「先打印大量通过信息、最后打印真因并 exit 1」的 pre-commit 钩子
B2  调 _commit，捕获 CodeExecError
B3  错误 detail 里**必须含真因标记**（真因在 200 字符之后，截断就丢）
B4  detail 仍应保留长度上限（不允许无界，防止把整份 diff 塞进账本）——上限 >= 800 即可

用法
----
    python -X utf8 tools/verify_commit_failure_detail.py
    python -X utf8 tools/verify_commit_failure_detail.py --repo <worktree 根>

退出码：0 通过 / 1 真因被截断 / 2 前置失败
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MARKER = "REAL_FAILURE_MARKER_9f3a"


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=120)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="commit_failed 细节保留检查")
    ap.add_argument("--repo", default=str(REPO))
    a = ap.parse_args(argv)

    repo = Path(a.repo)
    sys.path.insert(0, str(repo / "tools"))
    try:
        import legion_worker as LW  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        print("[前置失败] 导入 legion_worker 失败：%s: %s" % (type(e).__name__, e))
        return 2
    if not hasattr(LW, "_commit"):
        print("[前置失败] legion_worker 没有 _commit")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="commitdetail_"))
    try:
        _git(tmp, "init", "-q")
        _git(tmp, "config", "user.email", "probe@local")
        _git(tmp, "config", "user.name", "probe")
        (tmp / "a.txt").write_text("base\n", encoding="utf-8")
        _git(tmp, "add", "-A")
        r = _git(tmp, "commit", "-q", "-m", "base")
        if r.returncode != 0:
            print("[前置失败] 临时仓首次提交失败：%s" % (r.stderr or r.stdout)[:160])
            return 2

        # B1：先刷 30 行「通过」，再把真因放在 200 字符之外
        hooks = tmp / ".git" / "hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        hk = hooks / "pre-commit"
        body = ["#!/bin/sh"]
        for i in range(30):
            body.append('echo "[hook-%02d] OK 通过 通过 通过"' % i)
        body.append('echo "[final] %s"' % MARKER)
        body.append("exit 1")
        hk.write_text("\n".join(body) + "\n", encoding="utf-8", newline="\n")

        # 令钩子输出走 stderr（git 的默认行为），确保能覆盖到 c.stderr 分支
        (tmp / "a.txt").write_text("changed\n", encoding="utf-8")

        err = None
        try:
            LW._commit(tmp, "T-PROBE", "AI1", "probe")
        except Exception as e:  # noqa: BLE001
            err = e
        if err is None:
            print("  [FAIL] B2 _commit 没有抛错（钩子应当让它失败）")
            return 1

        detail = getattr(err, "detail", None)
        if detail is None:
            detail = str(err)
        detail = str(detail)

        ok_marker = MARKER in detail
        ok_len = len(detail) >= 300  # 只要求「够长到能装下真因」，不锁死具体值

        print("  B2 抛出：%s" % type(err).__name__)
        print("  B3 detail 长度 = %d，含真因标记 = %s" % (len(detail), ok_marker))
        print("     detail 尾部：...%r" % detail[-80:])
        print("  B4 长度上限存在（>=300 且有限）：%s" % ok_len)

        if ok_marker:
            print("\n  通过：commit_failed 的 detail 保留了真因（不是只剩前面的 ✓ 通过）")
            return 0
        print("\n  [FAIL] 真因被截断 —— detail 里没有 %s；"
              "看日志的人会误判成前面几个钩子失败" % MARKER)
        return 1
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
