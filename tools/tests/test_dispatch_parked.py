# -*- coding: utf-8 -*-
"""催办上限与 parked（2026-12-14 · 治「无限催办」）。

背景（实测）：dispatch_queue 1654 条事件里 urged 1166 / escalated 257，而 done 仅 14；
1166 条催办只压在 64 张单上，最高一张被催 49 次 + 升级 12 次、状态 12 天未动。
根因不是催得不够，是 `escalated` 不是终态 —— 升级后卡片状态仍是 dispatched，
下一轮 SLA 检查照旧超期，于是无限催下去。

本文件锁三条，防回归：
  1 达上限（MAX_URGE_PER_CARD）的卡：--urge __ALL__ 不再催它，并提示 --park；
  2 --park 写 parked 事件 → 状态变 parked → overdue_list 不再含它（不再催办）；
  3 幂等与边界：对已 parked / done 的卡再 --park 会跳过，不重复写事件。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

_TOOLS = Path(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手")) / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import dispatch_task as D  # noqa: E402


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """临时队列 + 临时账本目录，不碰真队列 / 真 tasks.json。"""
    q = tmp_path / "queue.jsonl"
    monkeypatch.setattr(D, "QUEUE", q)
    repo = tmp_path / "repo"
    (repo / ".worktrees").mkdir(parents=True)
    monkeypatch.setattr(D, "REPO", repo)
    monkeypatch.setattr(D, "WORKTREES", repo / ".worktrees")
    monkeypatch.setenv("AGENT_NAME", "DOC1")
    return {"queue": q, "repo": repo}


def events(env):
    p = Path(env["queue"])
    if not p.is_file():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def write_card(env, tid, urge_n=0, final_event=None):
    """造一张卡：proposed（created_at 早已超 24h SLA）+ 可选 N 条 urged + 可选终态事件。"""
    p = Path(env["queue"])
    lines = [{"event": "proposed", "tid": tid, "desc": "parked 回归用例 " + tid,
              "desc_key": "k-" + tid, "project": "general", "assignee": "DOC1",
              "dept": "产品管理部", "level": "L1", "approver": "PM1",
              "reasons": ["L1·部门内"], "created_at": "2026-12-01T00:00:00+08:00"}]
    for i in range(urge_n):
        lines.append({"event": "urged", "tid": tid, "by": "test",
                      "why": "超期未处置", "status": "proposed", "urge_no": i + 1,
                      "at": "2026-12-02T%02d:00:00+08:00" % (i % 24)})
    if final_event:
        lines.append({"event": final_event, "tid": tid, "by": "test",
                      "at": "2026-12-03T00:00:00+08:00"})
    with p.open("a", encoding="utf-8") as fh:
        for x in lines:
            fh.write(json.dumps(x, ensure_ascii=False) + "\n")


def test_urge_cap_skips_over_limit_card(env):
    """达上限的卡：--urge __ALL__ 不写 urged 事件（催办上限生效）。"""
    write_card(env, "D-TEST-001", urge_n=D.MAX_URGE_PER_CARD)
    before = len([e for e in events(env) if e["event"] == "urged"])
    rc = D.main(["--urge", "__ALL__"])
    after = [e for e in events(env) if e["event"] == "urged"]
    assert rc == 0
    assert len(after) == before, "达上限的卡不得再被催办"
    assert D.trace(D.fold(env["queue"]), "D-TEST-001")["urge_count"] == D.MAX_URGE_PER_CARD


def test_park_writes_event_and_leaves_overdue(env):
    """--park 写 parked 事件，状态变 parked，overdue_list 不再含它。"""
    write_card(env, "D-TEST-002", urge_n=D.MAX_URGE_PER_CARD)
    assert "D-TEST-002" in [x["tid"] for x in D.overdue_list(D.fold(env["queue"]))]

    rc = D.main(["--park", "D-TEST-002", "--apply"])
    assert rc == 0
    pk = [e for e in events(env) if e["event"] == "parked"]
    assert len(pk) == 1 and pk[0]["tid"] == "D-TEST-002"
    assert pk[0]["from_status"] == "proposed"

    state = D.fold(env["queue"])
    assert D.trace(state, "D-TEST-002")["status"] == "parked"
    assert "D-TEST-002" not in [x["tid"] for x in D.overdue_list(state)]


def test_park_is_idempotent_and_skips_terminal(env):
    """对已 parked / done 的卡再 park 会跳过，不重复写事件。"""
    write_card(env, "D-TEST-003", urge_n=D.MAX_URGE_PER_CARD)
    write_card(env, "D-TEST-004", urge_n=D.MAX_URGE_PER_CARD, final_event="done")
    D.main(["--park", "D-TEST-003", "--apply"])
    n_before = len([e for e in events(env) if e["event"] == "parked"])

    D.main(["--park", "D-TEST-003", "--apply"])   # 已 parked
    D.main(["--park", "D-TEST-004", "--apply"])   # 已 done
    n_after = len([e for e in events(env) if e["event"] == "parked"])
    assert n_after == n_before == 1, "已 parked / 已终态的卡不得重复写 parked"


def test_park_skips_ledger_done(env):
    """tasks.json 已 done 的卡不许 park —— 两账不一致时以账本为准。"""
    write_card(env, "D-TEST-005", urge_n=D.MAX_URGE_PER_CARD)
    p = Path(env["repo"]) / ".worktrees" / "tasks.json"
    p.write_text(json.dumps({"D-TEST-005": {"status": "done"}}), encoding="utf-8")
    D.main(["--park", "D-TEST-005", "--apply"])
    assert [e for e in events(env) if e["event"] == "parked"] == [], "账本已 done 的卡不得被 park"
