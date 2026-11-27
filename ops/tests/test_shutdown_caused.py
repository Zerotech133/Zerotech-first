# -*- coding: utf-8 -*-
"""守卫「关机导致的任务中断降为 NOISE」的五条约束。

对应用户验收清单：
    ① 判定函数保持纯函数（rc=1 + 有事件 必须 False，不误伤其它失败码）
    ② 只对引发歧义的那个 rc（267014）生效
    ③ 事件 ID 选明确的关机信号（1074/6006/6008/41），不是宽泛的 Kernel-Power
    ④ 查询限定时间窗口（LastRunTime 起 24 小时）
    ⑤ 降级方向是 NOISE 不是 OK，且能在 --json 的 shutdown_caused 里看到

为什么要写成用例：
    这套判定的「正确」不是看代码读起来对不对，而是看
    **有事件 / 无事件 / 手工停** 三种情况是否给出三个不同且正确的结论。
    2026-11-26 那天我在同类问题上判错 7 次，每次都是「查一下就能避免」。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

OPS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OPS))

import alert_semantics as AS  # noqa: E402
import health_check_tasks as HC  # noqa: E402


# ── ① 纯函数边界：不许误伤其它失败码 ──
@pytest.mark.parametrize("rc,hit,expected", [
    # 267014 + 有关机事件 → True（唯一该降级的情形）
    (267014, "2026-11-22 15:51:02|1074", True),
    (267014, "2026-11-08 12:43:33|1074", True),
    ("267014", "2026-11-22 15:51:02|1074", True),   # 字符串形式也要认
    # 267014 + 无事件 → False（真被终止，必须保留 FAILED）
    (267014, "", False),
    (267014, None, False),
    # 其它失败码 + 有关机事件 → **必须 False**，不许被这条盖掉
    (1, "2026-11-22 15:51:02|1074", False),
    (2, "2026-11-22 15:51:02|1074", False),
    (267011, "2026-11-22 15:51:02|1074", False),
    # 成功码 + 有关机事件 → False
    (0, "2026-11-22 15:51:02|1074", False),
    (None, "2026-11-22 15:51:02|1074", False),
])
def test_is_shutdown_caused_boundaries(rc, hit, expected):
    """纯函数的 10 个边界。核心是第 6~9 行：**其它 rc 不许被误伤**。"""
    assert AS.is_shutdown_caused(rc, hit) is expected


def test_is_shutdown_caused_is_pure():
    """纯函数：同一个输入调两次结果一致，且不依赖任何外部状态。"""
    args = (267014, "2026-11-22 15:51:02|1074")
    assert AS.is_shutdown_caused(*args) is AS.is_shutdown_caused(*args)


# ── ③ 事件 ID 必须是明确的关机信号 ──
def test_shutdown_event_ids_are_specific():
    """只收 1074/6006/6008/41，不收宽泛的 Kernel-Power（后者含睡眠/唤醒，误报率高）。"""
    assert set(AS.SHUTDOWN_EVENT_IDS) == {1074, 6006, 6008, 41}
    # 每个 ID 都要有可读说明（写进证据时才看得懂）
    for eid, desc in AS.SHUTDOWN_EVENT_IDS.items():
        assert desc and len(desc) >= 6, "事件 %d 缺说明" % eid


# ── ④ 查询限定时间窗口（LastRunTime 起 24 小时）──
def test_check_shutdown_kill_cmd_has_bounded_window(monkeypatch):
    """查事件日志必须带 StartTime + EndTime，不能翻全量。

    判据：拼出来的 PowerShell 命令里同时出现
      · [datetime]::Parse(<last_run)
      · StartTime=$t
      · EndTime=$t.AddHours(24)
    """
    captured = {}

    def fake_ps(cmd, *a, **kw):
        captured["cmd"] = cmd
        return ""

    monkeypatch.setattr(HC, "_ps", fake_ps)
    HC.check_shutdown_kill("11/22/2026 10:30:00")
    cmd = captured.get("cmd", "")
    assert "[datetime]::Parse" in cmd, "要用 last_run 作为起点"
    assert "StartTime=$t" in cmd, "必须有 StartTime 边界"
    assert "AddHours(24)" in cmd, "必须有 EndTime 边界（24 小时窗口）"
    for eid in ("1074", "6006", "6008", "41"):
        assert eid in cmd, "缺事件 ID %s" % eid


def test_check_shutdown_kill_empty_when_no_last_run(monkeypatch):
    """last_run 为空时不该发查询（省一次 1~2 秒的 PowerShell）。"""
    def boom(*a, **kw):
        raise AssertionError("不该被调用")
    monkeypatch.setattr(HC, "_ps", boom)
    assert HC.check_shutdown_kill("") == ""


# ── ⑤ 降级方向 + shutdown_caused 可机读 ──
def _mk_snapshot_env(monkeypatch, *, last_run: str, rc: str, hit: str):
    """搭一个最小环境：1 个 failed 任务 + mock 掉关机查询与 stale。"""
    monkeypatch.setattr(HC, "collect_tasks", lambda: [
        HC.TaskState(name="FakeTask", state="Ready", last_run=last_run, rc=rc)
    ])
    monkeypatch.setattr(HC, "collect_stale", lambda: [])
    monkeypatch.setattr(HC, "check_shutdown_kill", lambda last: hit)
    monkeypatch.setattr(HC, "check_output_stall", lambda n, r: None)


def test_snapshot_moves_shutdown_caused_to_noise(monkeypatch):
    """关机导致的 267014 → 从 failed 移到 noise，且 shutdown_caused 记录任务名与时间。"""
    _mk_snapshot_env(monkeypatch, last_run="11/22/2026 10:30:00", rc="267014",
                     hit="2026-11-22 15:51:02|1074")
    snap = HC.snapshot()
    assert snap["failed"] == [], "关机导致的不该留在 failed"
    assert len(snap["noise"]) == 1, "应该进 noise（不是 ok）"
    assert snap["noise"][0]["name"] == "FakeTask"
    assert snap["shutdown_caused"] == [
        {"name": "FakeTask", "shutdown_at": "2026-11-22 15:51:02|1074"}
    ], "shutdown_caused 必须能列出任务名与关机时间"


def test_snapshot_keeps_manual_stop_as_failed(monkeypatch):
    """手工 Stop-ScheduledTask 导致的 267014（无关机事件）→ **仍留在 failed**。

    这是最关键的一条：2026-11-26 我自己 Stop 了 AnnHistoryWeekly，
    如果这条判据写宽了，那次「我杀错了」就会被悄悄降级成正常。
    """
    _mk_snapshot_env(monkeypatch, last_run="11/26/2026 20:28:00", rc="267014", hit="")
    snap = HC.snapshot()
    assert len(snap["failed"]) == 1, "无关机事件必须留 failed"
    assert snap["failed"][0]["name"] == "FakeTask"
    assert snap["shutdown_caused"] == [], "没降级就不该出现在 shutdown_caused 里"


def test_snapshot_does_not_downgrade_rc1_even_with_shutdown(monkeypatch):
    """rc=1 + 有关机事件 → 仍 FAILED（② 只对 267014 生效）。"""
    _mk_snapshot_env(monkeypatch, last_run="11/22/2026 10:30:00", rc="1",
                     hit="2026-11-22 15:51:02|1074")
    snap = HC.snapshot()
    assert len(snap["failed"]) == 1
    assert snap["shutdown_caused"] == []


def test_snapshot_json_contains_shutdown_caused_key(monkeypatch):
    """--json 的最后一段：snapshot() 的返回体必须有 shutdown_caused 键。

    注意：只要键存在即可（空数组也算），因为 main() 的 --json 分支
    直接把 snapshot() 的返回值 json.dumps 出去，没有再加工。
    """
    _mk_snapshot_env(monkeypatch, last_run="11/22/2026 10:30:00", rc="0", hit="")
    snap = HC.snapshot()
    assert "shutdown_caused" in snap
    assert isinstance(snap["shutdown_caused"], list)
