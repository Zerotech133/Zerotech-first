# -*- coding: utf-8 -*-
"""PruneWorktreesDaily —— 每日 04:20 自动回收已完成 worktree/分支的包装器。

为什么需要这一层（而不是直接把 devtask.py prune 挂进计划任务）：
  · 计划任务用 pythonw + hidden_launch 拉起，**子进程 stdout 没有去处**；
    而 prune 的全部判据都在 stdout 里（候选/拒绝/TTL-RED/[DONE]/[FAIL]）。
    没有这一层，"它到底跑没跑、回收了几个"永远无法事后取证。
  · 这一层只做三件事：拼命令、把 stdout 原样落盘、解析出可机检的结果行。

安全纪律（硬编码，不接受参数覆盖）：
  · 只跑 `devtask.py prune --apply --all`；不加任何其它 prune 参数。
  · 不碰 TTL/配额治理参数（DEVTOOL_WT_TTL_HOURS / DEVTOOL_MAX_WORKTREES 只读记录）。
  · 不手工删任何目录 —— 删除动作全部由 devtask.py 的判据决定（doing / 工作树脏 /
    分支未合并的一律 SKIP，含 TTL-RED 的 C2-W2 / C2-W4-D1 / .oh-locks / backups）。

退出码：devtask 的 rc 原样透传（0=全部成功 / 1=有 [FAIL]）；解析不出汇总行 → 1。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
BEIJING = timezone(timedelta(hours=8))
DEFAULT_LOG = Path(r"C:\Temp\prune_worktrees_daily.log")
WT_DIR = REPO / ".worktrees"
PY_FALLBACK = Path(r"C:\Program Files\Python311\python.exe")
TASK_NAME = "PruneWorktreesDaily"


def _python() -> str:
    exe = sys.executable or ""
    if exe and Path(exe).is_file():
        return exe
    return str(PY_FALLBACK)


def log(msg: str, path: Path = None) -> None:
    line = "[%s] %s" % (datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    target = Path(path) if path else DEFAULT_LOG
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception as e:  # noqa: BLE001  日志失败不许挡住主流程
        print("[warn] 日志落盘失败：%s" % e)


def wt_count() -> int:
    try:
        return sum(1 for p in WT_DIR.iterdir() if p.is_dir())
    except Exception:  # noqa: BLE001
        return -1


def build_cmd() -> list:
    """固定的 prune 命令：--apply --all，别无其它参数。"""
    return [_python(), "-X", "utf8", str(TOOLS / "devtask.py"), "prune", "--apply", "--all"]


def parse_prune_output(stdout: str) -> dict:
    """从 prune 输出里解析出可机检的计数（解析不到置 None，不猜）。"""
    text = stdout or ""
    out = {"wt_cand": None, "wt_reject": None, "br_cand": None, "br_reject": None,
           "ttl_red": None, "done_wt": 0, "wt_fail": 0, "done_br": 0, "br_fail": 0,
           "apply_rc": None}
    m = re.search(r"worktree 回收：候选 (\d+) / 拒绝 (\d+)", text)
    if m:
        out["wt_cand"], out["wt_reject"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"分支删除：候选 (\d+) / 拒绝 (\d+)", text)
    if m:
        out["br_cand"], out["br_reject"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"TTL 红灯：(\d+) 个 worktree", text)
    if m:
        out["ttl_red"] = int(m.group(1))
    m = re.search(r"→ apply 完成（rc=(\d+)）", text)
    if m:
        out["apply_rc"] = int(m.group(1))
    out["done_wt"] = len(re.findall(r"\[DONE\] .*\.worktrees", text))
    out["done_br"] = len(re.findall(r"\[DONE\] git branch -d", text))
    out["wt_fail"] = len(re.findall(r"\[FAIL\] .*\.worktrees", text))
    out["br_fail"] = len(re.findall(r"\[FAIL\] git branch -d", text))
    return out


def classify_rc(st: dict) -> tuple:
    """把 devtask 的 rc 映射成「本任务红/黄」：worktree 回收失败才是红。

    为什么分支删除被拒不算红：git 的 `branch -d` 自己在「未合并到 upstream」时就会拒绝，
    方向是**安全的一侧**（没删任何东西），且会天天重复出现；把它当红会让任务永久变红，
    真故障反而被淹没。所以：worktree 回收失败 → 1（红）；只有分支被拒 → 0（黄，日志告警）。
    返回 (rc, 说明)。
    """
    if st["wt_fail"]:
        return 1, "worktree 回收失败 %d 个（锁/权限类），需人工看" % st["wt_fail"]
    if st["br_fail"]:
        return 0, ("分支 %d 个被 git 拒绝删除（多为未合并到 origin，属安全拒绝），"
                   "需人工收口；不计任务失败" % st["br_fail"])
    return 0, ""


def format_summary(st: dict, rc: int = None) -> str:
    def n(v):
        return "?" if v is None else v
    shown_rc = st["apply_rc"] if st["apply_rc"] is not None else rc
    return ("候选 %s / 回收 %s / 失败 %d ｜ 拒绝 worktree %s（TTL-RED %s）｜ "
            "分支候选 %s / 已删 %d / 拒删 %d ｜ devtask rc=%s"
            % (n(st["wt_cand"]), n(st["done_wt"]), st["wt_fail"], n(st["wt_reject"]),
               n(st["ttl_red"]), n(st["br_cand"]), st["done_br"], st["br_fail"],
               n(shown_rc)))


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    lp = DEFAULT_LOG
    if "--log" in argv:
        i = argv.index("--log")
        if i + 1 < len(argv):
            lp = Path(argv[i + 1])
    dry = "--dry" in argv                      # 只用于注册前演练：不写仓，仅打命令

    log("=" * 72, lp)
    log("%s 启动｜模式=%s｜.worktrees 目录数=%d" % (TASK_NAME, "DRY-RUN" if dry else "APPLY",
                                                   wt_count()), lp)
    log("治理参数（只读记录，本脚本绝不修改）：DEVTOOL_WT_TTL_HOURS=%r DEVTOOL_MAX_WORKTREES=%r"
        % (os.environ.get("DEVTOOL_WT_TTL_HOURS"), os.environ.get("DEVTOOL_MAX_WORKTREES")), lp)

    cmd = build_cmd()
    if dry:
        cmd = [c if c != "--apply" else "--dry-run" for c in cmd]
    log("命令：%s" % " ".join(cmd), lp)

    before = wt_count()
    r = subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True,
                       encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, timeout=900)
    out = (r.stdout or "") + ("\n" + r.stderr if (r.stderr or "").strip() else "")
    for line in out.rstrip().splitlines():
        log("  | " + line, lp)

    st = parse_prune_output(r.stdout or "")
    after = wt_count()
    log("结果：%s" % format_summary(st, r.returncode), lp)
    log(".worktrees 目录数：%d → %d" % (before, after), lp)

    if st["wt_cand"] is None and st["br_cand"] is None:
        log("解析失败：prune 输出里没有候选汇总行（命令异常/版本变化），按失败处理 → 1", lp)
        return 1
    rc_out, why_rc = classify_rc(st)
    if why_rc:
        log("判定：%s（devtask 进程退出码 %d）" % (why_rc, r.returncode), lp)
    log("结束 rc=%d" % rc_out, lp)
    return rc_out


if __name__ == "__main__":
    sys.exit(main())
