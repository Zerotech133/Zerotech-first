# -*- coding: utf-8 -*-
"""领取优先级：code 卡优先 + 防饿死（2026-11-30 t32）。

原来 _claim_one 按 tid 字母序领、每轮 1 张：D-20261130-003/004（report）排在
D-20261130-006（code）前面，唯一真改代码的卡要等约三轮。这里锁住新排序与防饿死规则。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import legion_worker as L  # noqa: E402

NOW = datetime(2026, 11, 30, 14, 0, 0)


def T(**kw):
    base = {"desc": "x", "status": "doing", "execution_status": "queued"}
    base.update(kw)
    return base


def R(**kw):
    return T(legion_worker=True, deliverable_kind="report", **kw)


def C(**kw):
    return T(code_worker=True, deliverable_kind="code", allowed_paths=["a.py"], **kw)


def claim(tasks, monkeypatch=None):
    """深拷贝后跑一次领取（避免用例间互相污染）。"""
    copy = {k: dict(v) for k, v in tasks.items()}
    tid, task = L._claim_one(copy, now=NOW)
    return tid, copy


# ---------------------------------------------------------------- 1 code 优先
def test_code_first_over_alphabetical_report(capsys):
    tasks = {"D-1": R(), "D-2": R(), "D-3": C()}
    tid, _ = claim(tasks)
    capsys.readouterr()
    assert tid == "D-3", "字母序最小的是 D-1（report），应优先 code 卡 D-3"


def test_two_reports_pick_first_alphabetically(capsys):
    tid, _ = claim({"D-1": R(), "D-2": R()})
    capsys.readouterr()
    assert tid == "D-1"


def test_two_codes_pick_first_code_alphabetically(capsys):
    tasks = {"D-1": R(), "D-5": C(), "D-2": C()}
    tid, _ = claim(tasks)
    capsys.readouterr()
    assert tid == "D-2", "code 卡之间仍按 tid 字母序"


# ---------------------------------------------------------------- 4 防饿死
def test_starved_report_wins_over_code(capsys):
    tasks = {"D-0": R(skipped_rounds=L.CLAIM_STARVE_ROUNDS), "D-9": C()}
    tid, _ = claim(tasks)
    out = capsys.readouterr().out
    assert tid == "D-0"
    assert "防饿死" in out


def test_not_starved_yet_still_code_wins(capsys):
    tasks = {"D-0": R(skipped_rounds=L.CLAIM_STARVE_ROUNDS - 1), "D-9": C()}
    tid, _ = claim(tasks)
    capsys.readouterr()
    assert tid == "D-9"


def test_skipped_rounds_accumulate_and_reset(capsys):
    tasks = {"D-1": R(), "D-2": R(), "D-3": C()}
    tid, copy = claim(tasks)
    capsys.readouterr()
    assert tid == "D-3" and copy["D-3"]["skipped_rounds"] == 0
    assert copy["D-1"]["skipped_rounds"] == 1 and copy["D-2"]["skipped_rounds"] == 1, \
        "没被选中的可领卡要累加，否则谈不上防饿死"


def test_report_forced_after_n_code_rounds(capsys):
    """持续有新 code 卡插队时，report 卡最多被跳过 N 轮就会被强制领。"""
    tasks = {"D-1": R(), "D-2": R()}
    rounds = 0
    while True:
        tasks["C-%02d" % rounds] = C()          # 每轮都有新的 code 卡竞争
        tid, tasks = claim(tasks)
        capsys.readouterr()
        tasks.pop(tid)                          # 本轮跑完就出队
        rounds += 1
        if tid.startswith("D-"):
            break
        assert rounds <= 20, "code 卡没能被优先，或防饿死失效"
    # 语义：被跳过 N 轮之后，**下一轮**强制优先 —— 所以是第 N+1 轮轮到它
    assert rounds == L.CLAIM_STARVE_ROUNDS + 1, "应在第 %d 轮轮到 report" % (L.CLAIM_STARVE_ROUNDS + 1)


# ---------------------------------------------------------------- 5 fifo 开关
def test_fifo_switch_restores_alphabetical(capsys, monkeypatch):
    monkeypatch.setenv(L.CLAIM_PRIORITY_ENV, "fifo")
    tid, _ = claim({"D-1": R(), "D-3": C()})
    out = capsys.readouterr().out
    assert tid == "D-1", "fifo 下应按字母序领 report 卡"
    assert "fifo" in out


def test_default_mode_is_code_first(monkeypatch):
    monkeypatch.delenv(L.CLAIM_PRIORITY_ENV, raising=False)
    assert L.claim_priority_mode() == "code_first"


def test_unknown_mode_falls_back_to_default(monkeypatch):
    monkeypatch.setenv(L.CLAIM_PRIORITY_ENV, "whatever")
    assert L.claim_priority_mode() == "code_first"


# ---------------------------------------------------------------- 6 日志
def test_log_line_format(capsys):
    claim({"D-1": R(), "D-2": R(), "D-3": C()})
    out = capsys.readouterr().out
    assert "本轮候选 code=1 report=2" in out
    assert "选中=D-3" in out and "原因：code优先" in out


# ---------------------------------------------------------------- 每轮只领 1 张
def test_claim_returns_single_card(capsys):
    tid, copy = claim({"D-1": C(), "D-2": C()})
    capsys.readouterr()
    claimed = [k for k, v in copy.items() if v.get("execution_status") == "claimed"]
    assert claimed == [tid], "每轮只许领 1 张"


# ---------------------------------------------------------------- is_claimable 未改
def test_claimable_rules_unchanged():
    assert L.is_claimable(C()) is True
    assert L.is_claimable(R()) is True
    assert L.is_claimable(T(code_worker=True, deliverable_kind="code")) is False
    assert L.is_claimable(T(legion_worker=True, status="aborted")) is False
