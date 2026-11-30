# -*- coding: utf-8 -*-
"""tools/dispatch_task.py 归因兜底单测（2026-11-30 P1-d）。

背景（t7 实测）：`dispatch_task --dispatch X --devtask --apply` 直接调
`devtask.py new`，而 devtask 有归因闸（devtask.py:_attribution_gate）——
AGENT_NAME / DEVTOOL_AGENT 都为空时 rc=2 拒建单，dispatch_task 收到 rc≠0 就
append 一条 **rejected**。队列 append-only，卡被打脏拉不回来。

本文件锁住兜底的四条边界：
  ① 环境为空 + 承接席可推导 → 兜底建单，输出里有兜底提示，卡不变 rejected
  ② 环境为空 + TIANFENG       → 兜底为 A0（owner_domain 无 TIANFENG）
  ③ 环境已设（DEVTOOL_AGENT / AGENT_NAME）→ 以环境为准，不被覆盖
  ④ 环境为空 + 承接席推导不出（空 / 未知码）→ 不调 devtask、不写 rejected、返回 4

真 devtask 一律用 monkeypatch 拦住（真跑会建生产任务 + 509MB worktree），
队列全部指向 tmp_path。
"""
from __future__ import annotations

import json
import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import dispatch_task as D  # noqa: E402

TID = "D-T-001"


# ------------------------------------------------------------------ 夹具
def make_queue(tmp_path, assignee="GUANYU", project="general", level="L1",
               approver="A0", tid=TID):
    """写一条 proposed + 一条 approved 的最小队列（卡到 approved 才能 dispatch）。"""
    q = tmp_path / "q.jsonl"
    lines = [
        {"event": "proposed", "tid": tid, "desc": "归因探针", "desc_key": "k",
         "project": project, "assignee": assignee, "dept": "", "level": level,
         "approver": approver, "reasons": [], "ref_task": "",
         "created_at": "2026-11-30T00:00:00+08:00"},
        {"event": "approved", "tid": tid, "by": approver, "why": "",
         "at": "2026-11-30T00:00:01+08:00"},
    ]
    q.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n",
                 encoding="utf-8")
    return q


def events(q):
    return [json.loads(l) for l in q.read_text(encoding="utf-8").splitlines() if l.strip()]


class _Rec:
    def __init__(self, rc=0, out="工单 %s 已开：归因探针" % TID, err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


def patch_run(monkeypatch, rc=0, out=None):
    """拦住真 devtask，返回 calls 列表（每条含 cmd 与 kwargs）。"""
    calls = []

    def fake(cmd, **kw):
        calls.append(dict(kw, cmd=list(cmd)))
        return _Rec(rc) if out is None else _Rec(rc, out)

    monkeypatch.setattr(D.subprocess, "run", fake)
    return calls


@pytest.fixture()
def no_env(monkeypatch):
    monkeypatch.delenv("AGENT_NAME", raising=False)
    monkeypatch.delenv("DEVTOOL_AGENT", raising=False)
    return monkeypatch


# ------------------------------------------------------------ 纯函数：判定
@pytest.mark.parametrize("assignee,expect", [
    ("GUANYU", "GUANYU"),
    ("guanyu", "GUANYU"),
    ("ARCH1", "ARCH1"),
    ("INTEL0", "INTEL0"),
    ("A0", "A0"),
])
def test_derive_from_assignee(no_env, assignee, expect):
    agent, mode, why = D.resolve_attribution(assignee, env={})
    assert (agent, mode) == (expect, "derived")
    assert "兜底" in why and expect in why


def test_derive_tianfeng_maps_to_a0(no_env):
    """TIANFENG 不在 owner_domain，兜底成 A0（不许用这个非法码去建单）。"""
    agent, mode, why = D.resolve_attribution("TIANFENG", env={})
    assert (agent, mode) == ("A0", "derived")
    assert "TIANFENG" in why and "A0" in why


@pytest.mark.parametrize("var", ["AGENT_NAME", "DEVTOOL_AGENT"])
def test_env_wins_and_is_not_overridden(var):
    """环境已设 → mode=env，agent 为 None（表示不改环境、不覆盖调用方身份）。"""
    agent, mode, _why = D.resolve_attribution("GUANYU", env={var: "SOMEONE"})
    assert (agent, mode) == (None, "env")


def test_env_wins_even_if_illegal(no_env):
    """环境显式设了（哪怕不合法）也不推翻 —— 兜底只补空白，不做审查。"""
    agent, mode, _ = D.resolve_attribution("TIANFENG", env={"DEVTOOL_AGENT": "zzz-not-a-seat"})
    assert (agent, mode) == (None, "env")


@pytest.mark.parametrize("assignee", ["", "   ", None])
def test_refused_when_assignee_missing(no_env, assignee):
    agent, mode, why = D.resolve_attribution(assignee, env={})
    assert (agent, mode) == (None, "refused")
    assert "承接席为空" in why


@pytest.mark.parametrize("assignee", ["ZZ-NOPE", "unknown-agent", "NOT_A_REAL_SEAT"])
def test_refused_when_seat_unknown(no_env, assignee):
    """推导出的码在 owner_domain 里不认 → 不猜，拒绝。"""
    agent, mode, why = D.resolve_attribution(assignee, env={})
    assert (agent, mode) == (None, "refused")
    assert "owner_domain" in why and "AGENT_NAME" in why


# ------------------------------------------------------ 集成：--dispatch --devtask
def test_dispatch_builds_when_env_empty(tmp_path, no_env, monkeypatch, capsys):
    """① 环境为空 + GUANYU → 建单成功、兜底值进子进程环境、卡不是 rejected。"""
    q = make_queue(tmp_path, assignee="GUANYU")
    calls = patch_run(monkeypatch, rc=0)

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    out = capsys.readouterr().out

    assert rc == 0
    assert len(calls) == 1
    assert calls[0]["env"]["AGENT_NAME"] == "GUANYU"
    assert "按承接席 GUANYU 兜底为 GUANYU" in out
    evs = events(q)
    assert [e["event"] for e in evs] == ["proposed", "approved", "dispatched"]
    assert evs[-1]["ref_task"] == TID
    assert not any(e["event"] == "rejected" for e in evs)


def test_dispatch_tianfeng_falls_back_to_a0(tmp_path, no_env, monkeypatch, capsys):
    """② 环境为空 + TIANFENG → 子进程 AGENT_NAME=A0。"""
    q = make_queue(tmp_path, assignee="TIANFENG", level="L2")
    calls = patch_run(monkeypatch, rc=0)

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    out = capsys.readouterr().out

    assert rc == 0
    assert calls[0]["env"]["AGENT_NAME"] == "A0"
    assert "TIANFENG" in out and "A0" in out
    assert events(q)[-1]["event"] == "dispatched"


def test_dispatch_respects_existing_devtool_agent(tmp_path, monkeypatch, capsys):
    """③ 环境已设 DEVTOOL_AGENT → 不覆盖（子进程沿用当前环境 env=None）。"""
    monkeypatch.delenv("AGENT_NAME", raising=False)
    monkeypatch.setenv("DEVTOOL_AGENT", "ops-engineer")
    q = make_queue(tmp_path, assignee="GUANYU")
    calls = patch_run(monkeypatch, rc=0)

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    out = capsys.readouterr().out

    assert rc == 0
    assert calls[0]["env"] is None, "环境已有身份时不得改写子进程环境"
    assert "兜底" not in out
    assert events(q)[-1]["event"] == "dispatched"


def test_dispatch_respects_existing_agent_name(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGENT_NAME", "GUANYU")
    monkeypatch.delenv("DEVTOOL_AGENT", raising=False)
    q = make_queue(tmp_path, assignee="ARCH1")
    calls = patch_run(monkeypatch, rc=0)

    assert D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)]) == 0
    capsys.readouterr()
    assert calls[0]["env"] is None
    assert events(q)[-1]["event"] == "dispatched"


def test_refused_assignee_missing_writes_nothing(tmp_path, no_env, monkeypatch, capsys):
    """④ 承接席为空 → 不调 devtask、不写 rejected、返回 4、卡仍 approved。"""
    q = make_queue(tmp_path, assignee="")
    calls = patch_run(monkeypatch, rc=0)
    before = q.read_text(encoding="utf-8")

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    out = capsys.readouterr().out

    assert rc == 4
    assert calls == [], "推导不出归因时不得调用 devtask"
    assert q.read_text(encoding="utf-8") == before, "拒绝时不许写任何事件"
    assert not any(e["event"] == "rejected" for e in events(q))
    assert "保持 approved" in out and "AGENT_NAME" in out


def test_refused_unknown_seat_writes_nothing(tmp_path, no_env, monkeypatch, capsys):
    q = make_queue(tmp_path, assignee="ZZ-NOPE")
    calls = patch_run(monkeypatch, rc=0)

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    out = capsys.readouterr().out

    assert rc == 4 and calls == []
    assert not any(e["event"] == "rejected" for e in events(q))
    assert "owner_domain" in out


def test_dry_run_previews_attribution_without_calling_devtask(tmp_path, no_env, monkeypatch, capsys):
    """dry-run 也要如实预告会用的 AGENT_NAME，且绝不调用子进程。"""
    q = make_queue(tmp_path, assignee="GUANYU")
    calls = patch_run(monkeypatch, rc=0)

    rc = D.main(["--dispatch", TID, "--devtask", "--queue", str(q)])
    out = capsys.readouterr().out

    assert rc == 0
    assert calls == []
    assert "子进程 AGENT_NAME=GUANYU（兜底推导）" in out
    assert not any(e["event"] == "dispatched" for e in events(q))


def test_dry_run_refusal_still_reports(tmp_path, no_env, monkeypatch, capsys):
    """dry 模式下推导不出也照样报 4（不假装能派）。"""
    q = make_queue(tmp_path, assignee="")
    calls = patch_run(monkeypatch, rc=0)

    rc = D.main(["--dispatch", TID, "--devtask", "--queue", str(q)])
    out = capsys.readouterr().out

    assert rc == 4 and calls == []
    assert "拒绝建单" in out


# ------------------------------------------------------------------ 回归
def test_real_failure_still_marks_rejected(tmp_path, no_env, monkeypatch, capsys):
    """兜底只补归因：devtask 真失败（rc≠0）时仍按原语义写 rejected 并返回 1。"""
    q = make_queue(tmp_path, assignee="GUANYU")
    calls = patch_run(monkeypatch, rc=1, out="[error] worktree 上限")

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    capsys.readouterr()

    assert rc == 1 and len(calls) == 1
    evs = events(q)
    assert evs[-1]["event"] == "rejected"
    assert evs[-1]["ref_task"] == ""
