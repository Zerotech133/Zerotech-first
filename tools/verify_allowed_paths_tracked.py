# -*- coding: utf-8 -*-
"""派单 allowed_paths 可达性检查（2026-12-08 军师席）

问题
----
worker 在**隔离 worktree**（.worktrees/<TID>）里执行 patch。worktree 只包含
git 跟踪的内容。所以：

    allowed_paths 指向一个「未被 git 跟踪」的文件
      → worktree 里没有它
      → CodeExecError: file_missing
      → 这张卡永远做不成，却每轮占着 code 优先位，把后面的卡饿死

实证 2026-12-08 D-20261207-006：
    allowed_paths = ["work/council/写链路收口操作备忘_20261207.md"]
    该文件在主工作区**存在**（2225 B），但 work/ 整个目录被 .gitignore L240/L259
    忽略、`git ls-files work/` 为 0 → worktree 内不存在
    → 连续 2 次 file_missing，attempts=2，直到人工驳回才让位

判据
----
P1  allowed_paths 里每个路径，必须在 `git ls-files` 里有输出（已被跟踪）
P2  或者该卡显式带 allow_new_files（允许新建）
P3  若是目录（以 / 结尾或无扩展名且真实存在为目录），要求目录内至少有一个被跟踪文件
P4  报告里必须区分「未跟踪」与「被 .gitignore 忽略」，后者基本无救

用法
----
    python -X utf8 tools/verify_allowed_paths_tracked.py
    python -X utf8 tools/verify_allowed_paths_tracked.py --repo <worktree 根> --all

默认只查「在办」卡（排除 done/rejected/aborted/merged/cancelled/failed/blocked）。
--all 查全部历史卡（用于体检，噪音大）。

退出码：0 无风险 / 1 有风险卡 / 2 前置失败
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEAD = {"done", "rejected", "aborted", "merged", "cancelled", "failed", "blocked", "closed", "parked"}


def _git(repo: Path, *args) -> str:
    r = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60)
    return (r.stdout or "").strip()


def _ignored(repo: Path, path: str) -> bool:
    r = subprocess.run(["git", "check-ignore", "-q", "--", path], cwd=str(repo),
                       capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
    return r.returncode == 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="派单 allowed_paths 可达性检查")
    ap.add_argument("--repo", default=str(REPO))
    ap.add_argument("--all", action="store_true", help="查全部历史卡（默认只查在办）")
    a = ap.parse_args(argv)

    repo = Path(a.repo)
    if not (repo / ".git").exists():
        print("[前置失败] 不是 git 仓：%s" % repo)
        return 2

    sys.path.insert(0, str(repo / "tools"))
    try:
        import legion_worker as LW  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        print("[前置失败] 导入 legion_worker 失败：%s: %s" % (type(e).__name__, e))
        return 2

    tasks = LW.load_tasks() or {}
    if not tasks:
        print("[前置失败] 账本为空或读不到：%s" % getattr(LW, "TASKS", "?"))
        return 2

    checked = 0
    risky = []
    for tid, t in sorted(tasks.items()):
        if not isinstance(t, dict):
            continue
        if not a.all and str(t.get("status") or "").strip().lower() in DEAD:
            continue
        paths = t.get("allowed_paths") or []
        if not isinstance(paths, list) or not paths:
            continue
        checked += 1
        allow_new = bool(t.get("allow_new_files"))
        bad = []
        for p in paths:
            if not isinstance(p, str) or not p.strip():
                continue
            tracked = _git(repo, "ls-files", "--", p)
            if tracked:
                continue
            if allow_new:
                continue
            # 可能是目录：查目录下是否有跟踪文件
            sub = _git(repo, "ls-files", "--", p.rstrip("/") + "/")
            if sub:
                continue
            ign = _ignored(repo, p)
            bad.append((p, "被 .gitignore 忽略（无救，须换路径）" if ign
                        else "未被 git 跟踪（须先 add 或显式 allow-new-files）"))
        if bad:
            risky.append((tid, t.get("status"), t.get("execution_status"),
                          LW.deliverable_kind(t), bad))

    print("  检查 %d 张带 allowed_paths 的卡（%s）"
          % (checked, "全部历史" if a.all else "在办"))
    if not risky:
        print("\n  [OK] 所有 allowed_paths 都在 git 跟踪范围内，或已显式 allow-new-files")
        return 0

    print("\n  风险卡 %d 张（隔离 worktree 内必然 file_missing）：" % len(risky))
    for tid, st, ex, kind, bad in risky:
        print("    %-20s status=%-9s exec=%-12s kind=%s" % (tid, st, ex, kind))
        for p, why in bad:
            print("        - %s  ← %s" % (p, why))
    print("\n  处置：①把文件移出被忽略目录并 git add；或 ②卡上显式 allow-new-files；"
          "或 ③驳回重开（D-20261207-006 即此例）")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
