# -*- coding: utf-8 -*-
"""tools/ensure_daily_review.py 单测（2026-12-01 t37）。

锁住的判据：
  1) 复盘已产出 → exit 0，jobs.json 一个字节都不动（sha256 比对）
  2) 复盘缺失 + job 正常 → exit 0，next_run_at 变 now+60s，其余字段逐一相等
  3) enabled=False / 4) state=paused → exit 4，文件不变
  5) 当日重试已达上限 → exit 5，文件不变
  6) dry-run → exit 0 且不改文件、不写计数
  7) 原子性：写盘中途异常 → 原文件完好、退出 8
  8) 中文不转义、无 CRLF
  9) 连续两次重排计数递增，第三次撞上限
 10) 注册器 dry-run：参数行含工具侧 --apply、含 20:56、含卸载命令

全部在 tmp_path 里造 repo/jobs.json/state，不碰真实 profile。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import ensure_daily_review as E  # noqa: E402

BEIJING = timezone(timedelta(hours=8))
# 真实 guanyu job 的 37 个键（从 ~/.hermes/profiles/guanyu/cron/jobs.json 实测抄来）
JOB_FIELDS = [
    "base_url", "canonical_completions", "context_from", "created_at", "deliver",
    "enabled", "enabled_toolsets", "failure_streak", "fire_claim", "id",
    "last_delivery_error", "last_delivery_unverified", "last_dispatch", "last_error",
    "last_failure", "last_run_at", "last_status", "model", "monitor_script",
    "monitor_state", "monitor_url", "name", "next_run_at", "no_agent", "origin",
    "paused_at", "paused_reason", "prompt", "provider", "repeat", "schedule",
    "schedule_display", "script", "skill", "skills", "state", "workdir",
]


def _job(**over) -> dict:
    j = {k: None for k in JOB_FIELDS}
    j.update({
        "id": "2493e207edb8",
        "name": "C2晚会·复盘·每日20:45",
        "state": "scheduled",
        "enabled": True,
        "next_run_at": "2026-12-01T20:45:00+08:00",
        "schedule": {"kind": "cron", "expr": "45 20 * * *", "display": "45 20 * * *"},
        "prompt": "今日复盘：按证据纪律写；取不到写「证据不足」。",
        "workdir": "C:/项目/老田的AI助手",
        "deliver": "local",
    })
    j.update(over)
    return j


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "work" / "council").mkdir(parents=True)
    jobs = tmp_path / "jobs.json"
    data = {"jobs": [_job()], "updated_at": "2026-11-30T20:50:50.029253+08:00"}
    jobs.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    state = tmp_path / "state.json"
    log = tmp_path / "run.log"
    fixed = datetime(2026, 12, 1, 20, 56, 30, tzinfo=BEIJING)
    monkeypatch.setattr(E, "now_bj", lambda: fixed)
    return {"repo": repo, "jobs": jobs, "state": state, "log": log, "now": fixed,
            "review": repo / "work" / "council" / "review_20261201.md"}


def _argv(e, *extra):
    return ["--date", "20261201", "--repo", str(e["repo"]), "--jobs", str(e["jobs"]),
            "--state", str(e["state"]), "--log", str(e["log"])] + list(extra)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _job_of(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["jobs"][0]


# ------------------------------------------------------------ 1) 已有复盘 → noop
def test_existing_review_is_noop(env):
    env["review"].write_text("# 复盘 2026-12-01\n", encoding="utf-8")
    before = _sha(env["jobs"])
    assert E.main(_argv(env, "--apply")) == 0
    assert _sha(env["jobs"]) == before          # 一个字节都不许动
    assert not env["state"].exists()            # 连计数都不写
    assert "结果=noop:review_exists" in env["log"].read_text(encoding="utf-8")


# ------------------------------------------------------- 2) 缺失 → rearmed
def test_missing_review_rearms_job(env):
    before_job = _job_of(env["jobs"])
    assert E.main(_argv(env, "--apply")) == 0

    after_job = _job_of(env["jobs"])
    expect_next = (env["now"] + timedelta(seconds=60)).replace(microsecond=0).isoformat()
    assert after_job["next_run_at"] == expect_next
    assert after_job["state"] == "scheduled"

    # 其余字段逐一相等（除 next_run_at 外一个都不许变）
    diff = {k: (before_job.get(k), after_job.get(k))
            for k in set(before_job) | set(after_job)
            if k != "next_run_at" and before_job.get(k) != after_job.get(k)}
    assert diff == {}, diff
    assert set(after_job) == set(before_job)     # 键集合零丢失
    assert len(after_job) == 37

    st = json.loads(env["state"].read_text(encoding="utf-8"))
    assert st["20261201"]["retries"] == 1
    text = env["log"].read_text(encoding="utf-8")
    assert "结果=rearmed date=20261201 retries=1" in text
    assert "next_run=2026-12-01T20:57:30+08:00" in text


# ------------------------------------------------------------- 3/4) 安全闸
def test_disabled_job_untouched(env):
    data = json.loads(env["jobs"].read_text(encoding="utf-8"))
    data["jobs"][0]["enabled"] = False
    env["jobs"].write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    before = _sha(env["jobs"])
    assert E.main(_argv(env, "--apply")) == 4
    assert _sha(env["jobs"]) == before
    assert "结果=skipped:disabled" in env["log"].read_text(encoding="utf-8")


def test_paused_job_untouched(env):
    data = json.loads(env["jobs"].read_text(encoding="utf-8"))
    data["jobs"][0]["state"] = "paused"
    env["jobs"].write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    before = _sha(env["jobs"])
    assert E.main(_argv(env, "--apply")) == 4
    assert _sha(env["jobs"]) == before
    assert "结果=skipped:paused" in env["log"].read_text(encoding="utf-8")


def test_paused_reason_untouched(env):
    data = json.loads(env["jobs"].read_text(encoding="utf-8"))
    data["jobs"][0]["paused_reason"] = "老田手动暂停"
    env["jobs"].write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    before = _sha(env["jobs"])
    assert E.main(_argv(env, "--apply")) == 4
    assert _sha(env["jobs"]) == before


# ------------------------------------------------------------- 5) 重试上限
def test_retry_cap(env):
    env["state"].write_text(json.dumps({"20261201": {"retries": 2}}, ensure_ascii=False),
                            encoding="utf-8")
    before = _sha(env["jobs"])
    assert E.main(_argv(env, "--apply")) == 5
    assert _sha(env["jobs"]) == before
    assert "结果=skipped:retry_cap" in env["log"].read_text(encoding="utf-8")


# --------------------------------------------------------------- 6) dry-run
def test_dry_run_changes_nothing(env):
    before = _sha(env["jobs"])
    assert E.main(_argv(env)) == 0
    assert _sha(env["jobs"]) == before
    assert not env["state"].exists()
    text = env["log"].read_text(encoding="utf-8")
    assert "DRY-RUN" in text and "结果=dry_run" in text


# --------------------------------------------------------------- 7) 原子性
def test_atomic_write_failure_keeps_original(env, monkeypatch):
    before = _sha(env["jobs"])
    raw_before = env["jobs"].read_bytes()

    def boom(path, text):
        raise OSError("模拟磁盘满/被杀")

    monkeypatch.setattr(E, "atomic_write_text", boom)
    assert E.main(_argv(env, "--apply")) == 8
    assert _sha(env["jobs"]) == before
    assert env["jobs"].read_bytes() == raw_before     # 原文件完好
    assert sorted(p.name for p in env["jobs"].parent.iterdir() if ".tmp-" in p.name) == []


# ----------------------------------------------------- 8) 中文 / 换行 / 缩进
def test_output_encoding_and_newlines(env):
    assert E.main(_argv(env, "--apply")) == 0
    raw = env["jobs"].read_bytes()
    assert b"\r\n" not in raw                      # 全程 LF
    text = raw.decode("utf-8")
    assert "\\u" not in text                       # 中文不转义
    assert '"今日复盘' in text
    assert '\n  "jobs"' in text                    # indent=2


# ------------------------------------------------------------ 9) 连续重排
def test_two_rearms_then_cap(env):
    assert E.main(_argv(env, "--apply")) == 0
    assert json.loads(env["state"].read_text(encoding="utf-8"))["20261201"]["retries"] == 1
    assert E.main(_argv(env, "--apply")) == 0
    assert json.loads(env["state"].read_text(encoding="utf-8"))["20261201"]["retries"] == 2
    assert E.main(_argv(env, "--apply")) == 5      # 第三次撞上限
    text = env["log"].read_text(encoding="utf-8")
    assert "结果=rearmed date=20261201 retries=2" in text


# ------------------------------------------------------- 10) 注册器 dry-run
PS_EXE = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
REG_PS1 = Path(_TOOLS) / "register_ensure_daily_review.ps1"


def _reg_dry():
    if not PS_EXE.is_file() or not REG_PS1.is_file():
        pytest.skip("无 powershell.exe 或注册器不存在")
    cmd = [str(PS_EXE), "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
           "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; & '%s'" % REG_PS1]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", stdin=subprocess.DEVNULL, timeout=180)


def test_register_dry_run_definition():
    r = _reg_dry()
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    assert "EnsureDailyReview" in out
    assert "每天 20:56" in out
    # 任务参数里必须带工具侧的 --apply（否则装了个永远 dry-run 的看护）
    argline = [l for l in out.splitlines() if "参数     :" in l]
    assert argline and argline[0].rstrip().endswith("--apply"), argline
    assert "StartWhenAvailable=False" in out
    assert "Unregister-ScheduledTask -TaskName 'EnsureDailyReview'" in out
    assert "[dry-run] 未写入" in out


# ======================================================================
# 2026-12-01 补：两道并发/时序守卫（本次实测暴露的真风险）
#
# 背景：看护在 20:56 检查，复盘 20:45 启动、正常 2-6 分钟。
#   ① 若某次复盘跑得慢（>11 分钟），到 20:56 文件还没落盘 → 会被判"缺失"→ 重排
#      → 第二个实例与第一个并发跑，产出两份 / 互相覆盖。
#      判据：hermes cron/constants.py 的 FIRE_CLAIM_TTL_SECONDS=300，心跳 60s，
#            "A fire_claim younger than this is a live run"。
#   ② 没有窗口闸时，白天手动跑一次 --apply 就会把复盘提前几小时拉起
#      （2026-12-01 17:37 演练实测：next_run_at 从 20:45 被改成 17:38）。
# ======================================================================
def _set_claim(env, at_iso):
    data = json.loads(env["jobs"].read_text(encoding="utf-8"))
    data["jobs"][0]["fire_claim"] = {"at": at_iso, "owner": "pid:1234"} if at_iso else None
    env["jobs"].write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def test_running_job_is_not_rearmed(env, monkeypatch):
    """fire_claim 未过期 = 正在执行 → 绝不重排（否则两实例并发）。"""
    _set_claim(env, (env["now"] - timedelta(seconds=10)).isoformat())
    before = _sha(env["jobs"])
    assert E.main(_argv(env, "--apply")) == 4
    assert _sha(env["jobs"]) == before                       # 一个字节都不许动
    assert "结果=skipped:running" in env["log"].read_text(encoding="utf-8")


def test_stale_claim_does_not_block_rearm(env):
    """fire_claim 已过期（>300s）= 上一轮已死 → 按正常逻辑重排。"""
    _set_claim(env, (env["now"] - timedelta(seconds=600)).isoformat())
    assert E.main(_argv(env, "--apply")) == 0
    after = _job_of(env["jobs"])
    assert after["next_run_at"] == (env["now"] + timedelta(seconds=60)).replace(microsecond=0).isoformat()
    assert "结果=rearmed" in env["log"].read_text(encoding="utf-8")


def test_unparsable_claim_is_conservative(env):
    """fire_claim 时间解析不了 → 保守不动（宁可漏救一次，不可并发跑两次）。"""
    _set_claim(env, "not-a-timestamp")
    before = _sha(env["jobs"])
    assert E.main(_argv(env, "--apply")) == 4
    assert _sha(env["jobs"]) == before
    assert "结果=skipped:claim_unparsable" in env["log"].read_text(encoding="utf-8")


def test_before_scheduled_window_does_nothing(env, monkeypatch):
    """该 job 今天 20:45 还没到（现在 17:50）→ 不得提前触发。"""
    monkeypatch.setattr(E, "now_bj", lambda: datetime(2026, 12, 1, 17, 50, 0, tzinfo=BEIJING))
    before = _sha(env["jobs"])
    assert E.main(_argv(env, "--apply")) == 4
    assert _sha(env["jobs"]) == before
    assert "结果=skipped:before_window" in env["log"].read_text(encoding="utf-8")


def test_at_scheduled_window_is_allowed(env, monkeypatch):
    """正好 20:45（边界含）= 窗口已到 → 允许重排。"""
    monkeypatch.setattr(E, "now_bj", lambda: datetime(2026, 12, 1, 20, 45, 0, tzinfo=BEIJING))
    assert E.main(_argv(env, "--apply")) == 0
    assert "结果=rearmed" in env["log"].read_text(encoding="utf-8")


def test_missing_schedule_means_no_window_guard(env):
    """job 没有 schedule 表达式 → 算不出窗口 → 不加限制（降级，不是永久拒绝工作）。"""
    data = json.loads(env["jobs"].read_text(encoding="utf-8"))
    data["jobs"][0]["schedule"] = None
    data["jobs"][0]["schedule_display"] = None
    env["jobs"].write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    assert E.main(_argv(env, "--apply")) == 0
    assert "结果=rearmed" in env["log"].read_text(encoding="utf-8")
