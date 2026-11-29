# -*- coding: utf-8 -*-
"""tools/run_prune_worktrees_daily.py 单测（2026-11-30，PruneWorktreesDaily 配套）。

锁住三类判据：
  1. 命令面：只允许 `prune --apply --all`（--dry 时替换成 --dry-run），不许带别的 prune 参数；
     不许碰 DEVTOOL_WT_TTL_HOURS / DEVTOOL_MAX_WORKTREES。
  2. 解析面：从 devtask prune 的真实输出里取出「候选 / 拒绝 / TTL-RED / [DONE] / [FAIL]」。
  3. 日志面：汇总行必须含「候选 N / 回收 M」与「拒绝 …（TTL-RED K）」——这是事后判断
     「它到底有没有真跑」的唯一依据；解析不出汇总时按失败返回 1，不许装作成功。

样例输出取自 2026-11-30 07:10 实跑 `devtask.py prune --dry-run --all` 与 `--apply` 的真实格式。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import run_prune_worktrees_daily as P  # noqa: E402

SAMPLE_APPLY = """== devtask prune（APPLY）==
仓库：C:\\项目\\老田的AI助手（当前分支 master）
-- worktree 回收：候选 3 / 拒绝 8 --
  [DONE] C:\\项目\\老田的AI助手\\.worktrees\\legion-1129090009 → 已移除
  [DONE] C:\\项目\\老田的AI助手\\.worktrees\\legion-1129090116 → 已移除
  [FAIL] C:\\项目\\老田的AI助手\\.worktrees\\legion-1129090209 → 目录被占用
  [SKIP][TTL-RED] C:\\项目\\老田的AI助手\\.worktrees\\C2-W2  # 任务状态=doing（非 done/aborted）；工作树脏（78 个未提交项）（age=214h）
-- 分支删除：候选 8 / 拒绝 4 --
  [DONE] git branch -d task/legion-1129090009
  [DONE] git branch -d task/legion-1129090116
汇总：worktree 候选 3 / 分支候选 8；拒绝 worktree 8 / 分支 4
TTL 红灯：4 个 worktree age>72h（[TTL-RED] 仅标注，需人工收口；DEVTOOL_WT_TTL_HOURS 可调）
→ apply 完成（rc=1）；建议重跑 --dry-run 复核剩余项
"""

SAMPLE_DRY = """== devtask prune（dry-run）==
-- worktree 回收：候选 3 / 拒绝 8 --
-- 分支删除：候选 8 / 拒绝 4 --
汇总：worktree 候选 3 / 分支候选 8；拒绝 worktree 8 / 分支 4
TTL 红灯：4 个 worktree age>72h（[TTL-RED] 仅标注，需人工收口；DEVTOOL_WT_TTL_HOURS 可调）
→ dry-run：未执行任何删除。确认后在有权限会话跑 `python tools/devtask.py prune --apply`
"""


# ------------------------------------------------------------------ 1) 命令面
def test_build_cmd_is_only_apply_all():
    cmd = P.build_cmd()
    tail = cmd[cmd.index("prune") + 1:]
    assert tail == ["--apply", "--all"], tail          # 顺序固定、无其它参数
    assert cmd[cmd.index("prune") - 1].endswith("devtask.py")


def test_main_dry_swaps_apply_for_dry_run(tmp_path, monkeypatch):
    seen = {}

    class _R:
        returncode = 0
        stdout = SAMPLE_DRY
        stderr = ""

    def fake_run(cmd, **kw):
        seen["cmd"] = list(cmd)
        seen["kw"] = kw
        return _R()

    monkeypatch.setattr(P.subprocess, "run", fake_run)
    rc = P.main(["--dry", "--log", str(tmp_path / "p.log")])
    assert rc == 0
    tail = seen["cmd"][seen["cmd"].index("prune") + 1:]
    assert tail == ["--dry-run", "--all"], tail
    assert seen["kw"].get("stdin") is P.subprocess.DEVNULL   # Windows 句柄坑的既有保护


# -------------------------------------------------------------------- 2) 解析面
def test_parse_apply_output():
    st = P.parse_prune_output(SAMPLE_APPLY)
    assert st["wt_cand"] == 3 and st["wt_reject"] == 8
    assert st["br_cand"] == 8 and st["br_reject"] == 4
    assert st["ttl_red"] == 4
    assert st["done_wt"] == 2           # 2 个 [DONE] worktree；同批的 [FAIL] 不算回收
    assert st["wt_fail"] == 1
    assert st["done_br"] == 2 and st["br_fail"] == 0
    assert st["apply_rc"] == 1


def test_parse_counts_done_worktrees_only():
    """[DONE] 计 worktree 回收数时只认 .worktrees 路径，别把分支的 [DONE] 算进去。"""
    st = P.parse_prune_output(SAMPLE_APPLY)
    assert st["done_wt"] == 2
    assert st["done_br"] == 2


def test_parse_all_success_sample():
    """全成功形态：3 个 worktree 都 [DONE]，回收数应等于候选数。"""
    text = SAMPLE_APPLY.replace(
        "[FAIL] C:\\项目\\老田的AI助手\\.worktrees\\legion-1129090209 → 目录被占用",
        "[DONE] C:\\项目\\老田的AI助手\\.worktrees\\legion-1129090209 → git worktree remove 完成")
    st = P.parse_prune_output(text.replace("rc=1", "rc=0"))
    assert st["done_wt"] == 3 and st["wt_fail"] == 0


# ---------------------------------------------------- 3′) 红/黄分级（重要）
def test_branch_only_failure_is_yellow_not_red():
    """分支被 git 拒绝删（未合并 origin）属安全拒绝 → 任务不红，但日志告警。"""
    text = SAMPLE_APPLY.replace(
        "[FAIL] C:\\项目\\老田的AI助手\\.worktrees\\legion-1129090209 → 目录被占用",
        "[DONE] C:\\项目\\老田的AI助手\\.worktrees\\legion-1129090209 → git worktree remove 完成")
    text += "  [FAIL] git branch -d task/WATCH-INTRADAY-20261105 → not yet merged\n"
    st = P.parse_prune_output(text)
    rc, why = P.classify_rc(st)
    assert st["wt_fail"] == 0 and st["br_fail"] == 1
    assert rc == 0 and "安全拒绝" in why


def test_worktree_failure_is_red():
    st = P.parse_prune_output(SAMPLE_APPLY)
    rc, why = P.classify_rc(st)
    assert rc == 1 and "worktree 回收失败" in why


def test_all_clean_is_green():
    text = SAMPLE_APPLY.replace(
        "[FAIL] C:\\项目\\老田的AI助手\\.worktrees\\legion-1129090209 → 目录被占用",
        "[DONE] C:\\项目\\老田的AI助手\\.worktrees\\legion-1129090209 → git worktree remove 完成")
    st = P.parse_prune_output(text)
    assert P.classify_rc(st) == (0, "")


def test_parse_missing_summary_returns_none():
    st = P.parse_prune_output("fatal: not a git repository\n")
    assert st["wt_cand"] is None and st["br_cand"] is None


def test_parse_dry_has_no_apply_rc():
    st = P.parse_prune_output(SAMPLE_DRY)
    assert st["wt_cand"] == 3 and st["apply_rc"] is None


# -------------------------------------------------------------------- 3) 日志面
def test_summary_has_candidate_and_recycle_counts():
    st = P.parse_prune_output(SAMPLE_APPLY)
    line = P.format_summary(st, 1)
    assert "候选 3 / 回收 2" in line
    assert "拒绝 worktree 8（TTL-RED 4）" in line
    assert "分支候选 8 / 已删 2 / 拒删 0" in line
    assert "devtask rc=1" in line


def test_summary_falls_back_to_process_rc():
    st = P.parse_prune_output(SAMPLE_DRY)
    assert "devtask rc=0" in P.format_summary(st, 0)


def test_main_writes_log_and_returns_rc(tmp_path, monkeypatch):
    class _R:
        returncode = 1
        stdout = SAMPLE_APPLY
        stderr = ""

    monkeypatch.setattr(P.subprocess, "run", lambda cmd, **kw: _R())
    log = tmp_path / "p.log"
    rc = P.main(["--log", str(log)])
    assert rc == 1
    text = log.read_text(encoding="utf-8")
    assert "候选 3 / 回收 2" in text
    assert "TTL-RED 4" in text
    assert "DEVTOOL_WT_TTL_HOURS" in text      # 治理参数只读记录，证明没被改
    assert ".worktrees 目录数" in text


def test_main_fails_when_output_unparseable(tmp_path, monkeypatch):
    class _R:
        returncode = 0
        stdout = "fatal: not a git repository\n"
        stderr = ""

    monkeypatch.setattr(P.subprocess, "run", lambda cmd, **kw: _R())
    log = tmp_path / "p.log"
    assert P.main(["--log", str(log)]) == 1
    assert "解析失败" in log.read_text(encoding="utf-8")


def test_main_does_not_touch_governance_env(tmp_path, monkeypatch):
    """包装器只读这两个治理参数，绝不写。"""
    monkeypatch.setenv("DEVTOOL_WT_TTL_HOURS", "72")
    monkeypatch.delenv("DEVTOOL_MAX_WORKTREES", raising=False)

    class _R:
        returncode = 0
        stdout = SAMPLE_DRY
        stderr = ""

    monkeypatch.setattr(P.subprocess, "run", lambda cmd, **kw: _R())
    P.main(["--dry", "--log", str(tmp_path / "p.log")])
    assert os.environ["DEVTOOL_WT_TTL_HOURS"] == "72"
    assert "DEVTOOL_MAX_WORKTREES" not in os.environ
