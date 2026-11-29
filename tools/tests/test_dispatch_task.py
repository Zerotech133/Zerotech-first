# -*- coding: utf-8 -*-
"""tools/dispatch_task.py 单测（2026-11-29 诸葛亮补，v3 计划 B1）。

背景：dispatch_task 是派单状态机（839 行），改一次就可能悄悄破坏状态流转，
但一直没有测试。本文件锁住四类判据：

  1. 状态机 fold：事件流 → {tid: state}，status 由事件推进
  2. trace 的 dwell 语义：旁注事件（urged/escalated/reported）不参与计时
  3. 超期判据：只看**当前步骤**是否超期（2026-11-27 修过的那个坑）
  4. 去重指纹 desc_key：中文标点归一化 + 尾部标点剥离（2026-11-28 修过的坑）

另外覆盖 resolve_profile（agent_id → profile 名，A0→tianfeng / DATA1→zhangsong）
与 proxy_eligible（L1 代批的五条拒绝分支）。

全部纯函数级：fold 用 tmp_path，不碰真队列。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

# pytest.ini 里 addopts = --import-mode=importlib，此时 Path(__file__).parents 的
# 解析结果与 import-path 模式下不同，直接用绝对路径最稳（项目路径固定）。
_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import dispatch_task as D  # noqa: E402

BEIJING = timezone(timedelta(hours=8))


def iso(hours_ago: float) -> str:
    return (datetime.now(BEIJING) - timedelta(hours=hours_ago)).isoformat(timespec="seconds")


# ------------------------------------------------------------------ _age_hours
def test_age_hours_normal():
    assert 0.9 < D._age_hours(iso(1.0)) < 1.1


def test_age_hours_naive_treated_as_beijing():
    """无时区的时间当北京时间处理。"""
    naive = (datetime.now(BEIJING) - timedelta(hours=2)).replace(tzinfo=None).isoformat()
    assert 1.9 < D._age_hours(naive) < 2.1


def test_age_hours_invalid_returns_zero():
    assert D._age_hours("not-a-date") == 0.0
    assert D._age_hours(None) == 0.0


# --------------------------------------------------------------- desc_key 去重
def test_desc_key_normalizes_chinese_punctuation():
    """中文冒号与英文冒号归一化后同指纹（2026-11-28 修的坑）。"""
    assert D.desc_key("补全判据：x") == D.desc_key("补全判据:x")


def test_desc_key_strips_trailing_punctuation():
    """尾部标点被剥掉 —— 「…+ 断言：」与「…+ 断言」判成同一张单。"""
    assert D.desc_key("a + 断言：") == D.desc_key("a + 断言")


def test_desc_key_collapses_whitespace():
    assert D.desc_key("a   b\n c") == D.desc_key("a b c")


def test_desc_key_legacy_differs_on_trailing_colon():
    """legacy 不归一化 —— 这正是当初队列凭空多一张单的原因，锁住行为。"""
    assert D.desc_key_legacy("a + 断言：") != D.desc_key_legacy("a + 断言")


def test_desc_key_empty_safe():
    assert D.desc_key("") == D.desc_key(None)
    assert len(D.desc_key("")) == 12


# ------------------------------------------------------------- resolve_profile
@pytest.mark.parametrize("agent,profile", [
    ("A0", "tianfeng"), ("a0", "tianfeng"), ("DATA1", "zhangsong"),
    ("data1", "zhangsong"),
    ("AI1", "AI1"), ("ZHAOYUN", "ZHAOYUN"), ("", ""),
])
def test_resolve_profile(agent, profile):
    assert D.resolve_profile(agent) == profile


# ------------------------------------------------------------------- next_tid
def test_next_tid_empty_state():
    tid = D.next_tid({})
    assert tid.startswith("D-") and tid.endswith("-001")


def test_next_tid_increments():
    day = datetime.now(BEIJING).strftime("%Y%m%d")
    state = {"D-%s-001" % day: {}, "D-%s-002" % day: {}, "D-20000101-001": {}}
    assert D.next_tid(state) == "D-%s-003" % day


# ---------------------------------------------------------------- fold / trace
def test_fold_advances_status(tmp_path):
    q = tmp_path / "q.jsonl"
    for ev in ({"tid": "D-1", "event": "proposed", "at": iso(3), "desc": "x", "level": "L1"},
               {"tid": "D-1", "event": "approved", "at": iso(2), "by": "老田"},
               {"tid": "D-1", "event": "dispatched", "at": iso(1)}):
        D.append(ev, q)
    st = D.fold(q)
    assert st["D-1"]["status"] == "dispatched"
    assert st["D-1"]["desc"] == "x"          # 首见即定，不被后续事件覆盖
    assert st["D-1"]["approved_by"] == "老田"


def test_fold_missing_file_returns_empty(tmp_path):
    assert D.fold(tmp_path / "nope.jsonl") == {}


def test_fold_skips_bad_json(tmp_path):
    q = tmp_path / "q.jsonl"
    q.write_text('{"tid":"D-1","event":"proposed","at":"%s"}\nnot-json\n' % iso(1),
                 encoding="utf-8")
    st = D.fold(q)
    assert list(st) == ["D-1"]


def test_trace_note_events_do_not_reset_dwell(tmp_path):
    """urged/escalated/reported 是旁注，不进 steps、不影响 dwell。

    这是 2026-11-27 修的坑：催办若算成一步，dwell=0 等于「催一下就重置 SLA」。
    """
    q = tmp_path / "q.jsonl"
    for ev in ({"tid": "D-2", "event": "proposed", "at": iso(10), "level": "L1"},
               {"tid": "D-2", "event": "urged", "at": iso(5)},
               {"tid": "D-2", "event": "reported", "at": iso(3)}):
        D.append(ev, q)
    t = D.trace(D.fold(q), "D-2")
    assert [s["event"] for s in t["steps"]] == ["proposed"]
    assert t["steps"][0]["dwell_h"] > 9      # 仍按 10 小时算，没被催办重置


def test_trace_marks_overdue_on_current_step(tmp_path):
    """proposed 停留 30 小时 > SLA 24 小时 → 该步 overdue。"""
    q = tmp_path / "q.jsonl"
    D.append({"tid": "D-3", "event": "proposed", "at": iso(30),
              "level": "L1", "desc": "x"}, q)
    t = D.trace(D.fold(q), "D-3")
    assert t["status"] == "proposed"
    assert t["steps"][-1]["sla_h"] == 24
    assert t["steps"][-1]["overdue"] is True


def test_trace_unknown_tid_returns_none():
    assert D.trace({}, "D-nope") is None


# ---------------------------------------------------------------- overdue_list
def test_overdue_list_only_current_step(tmp_path):
    """历史超期但当前步骤不超期 → 不进 overdue（2026-11-27 修的坑）。"""
    q = tmp_path / "q.jsonl"
    for ev in ({"tid": "D-4", "event": "proposed", "at": iso(100), "level": "L1", "desc": "x"},
               {"tid": "D-4", "event": "approved", "at": iso(70), "by": "A"},
               {"tid": "D-4", "event": "dispatched", "at": iso(70)}):
        D.append(ev, q)
    st = D.fold(q)
    # proposed 停了 30h（超 24h），但当前是 dispatched？
    # dispatched 这一步的 dwell = 70h（到 now），SLA 48h → 仍超期
    # 换成刚 dispatched 的例子更清楚：
    q2 = tmp_path / "q2.jsonl"
    for ev in ({"tid": "D-5", "event": "proposed", "at": iso(100), "level": "L1", "desc": "x"},
               {"tid": "D-5", "event": "approved", "at": iso(99), "by": "A"},
               {"tid": "D-5", "event": "dispatched", "at": iso(1)}):
        D.append(ev, q2)
    st2 = D.fold(q2)
    over = {o["tid"] for o in D.overdue_list(st2)}
    # proposed 曾超期 100h，但当前 dispatched 只停 1h < 48h → 不该列
    assert "D-5" not in over


def test_overdue_list_excludes_terminal(tmp_path):
    q = tmp_path / "q.jsonl"
    for ev in ({"tid": "D-6", "event": "proposed", "at": iso(200), "level": "L1", "desc": "x"},
               {"tid": "D-6", "event": "done", "at": iso(100)}):
        D.append(ev, q)
    assert [o["tid"] for o in D.overdue_list(D.fold(q))] == []


# -------------------------------------------------------------- proxy_eligible
def _cur(**kw):
    base = {"status": "proposed", "level": "L1", "approver": "A0",
            "desc": "补全判据；完成后审计 A 段三项应为 0"}
    base.update(kw)
    return base


def test_proxy_eligible_ok():
    ok, why = D.proxy_eligible(_cur())
    assert ok is True and "可机检" in why


@pytest.mark.parametrize("patch,expect", [
    ({"status": "approved"}, "只有 proposed"),
    ({"level": "L3"}, "只有 L1"),
    ({"approver": ""}, "没有审批人"),
    ({"desc": "普通描述，没写验收判据"}, "缺可机检验收判据"),
])
def test_proxy_eligible_rejections(patch, expect):
    ok, why = D.proxy_eligible(_cur(**patch))
    assert ok is False and expect in why
