# -*- coding: utf-8 -*-
"""t123：state 审计三件套 + replay 复现 + 并发单跑（含先红证据）。"""
import json
import os
import sys
import threading

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "quant_backtest"))
sys.path.insert(0, os.path.join(REPO, "portal"))

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from general_bt import get_result, run_general_job  # noqa: E402
from general_bt import engine as ENGINE  # noqa: E402
from general_bt import runner as RUNNER  # noqa: E402
from general_bt import store as STORE  # noqa: E402
from test_general_bt import _payload, make_snapshot, jobdir  # noqa: E402,F401


def test_concurrent_same_payload_runs_engine_once(tmp_path, jobdir, monkeypatch):
    """判据 1：并发同一 payload ×2 → run_engine 只被调用一次，job 文件只有一个。

    修前实测 calls == 2（无锁无 CAS）；修后必须 == 1。
    """
    snap = make_snapshot(str(tmp_path / "snap"), n=60)
    calls = {"n": 0}
    real = ENGINE.run_engine

    def counting(*a, **kw):
        calls["n"] += 1
        return real(*a, **kw)

    monkeypatch.setattr(ENGINE, "run_engine", counting)
    p = _payload(snap)
    out = []

    def go():
        out.append(run_general_job(p))

    ts = [threading.Thread(target=go) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()

    assert calls["n"] == 1, "并发应只算一次，实际 %d 次" % calls["n"]
    files = [f for f in os.listdir(str(jobdir)) if f.endswith(".json")]
    assert len(files) == 1, files
    jobs = {b[1].get("job") for b in out}
    assert len(jobs) == 1
    # 至少一个成功拿到 done，另一个是 deduped/running（不重复计算）
    assert any(b[1].get("status") == "done" or b[1].get("reused") for b in out)


def test_state_has_audit_fields(tmp_path, jobdir):
    """判据 4（前半）：state 落盘 signals 原文 / engine_git_commit / actor。"""
    snap = make_snapshot(str(tmp_path / "snap"), n=60)
    st, body = run_general_job(_payload(snap, actor="test-actor"))
    assert st == 200 and body.get("ok"), body
    disk = STORE.read_state(body["job"])
    assert isinstance(disk["signals"], list) and disk["signals"], disk.get("signals")
    assert disk["engine_git_commit"] != "" and disk["engine_git_commit"] is not None
    assert disk["actor"] == "test-actor"


def test_actor_blank_becomes_unknown(tmp_path, jobdir):
    """判据 4（后半）：actor 为空/None ⇒ 写 unknown，不许空串。"""
    snap = make_snapshot(str(tmp_path / "snap"), n=60)
    for i, actor in enumerate((None, "   ")):
        st, body = run_general_job(_payload(snap, actor=actor))
        assert st == 200 and body.get("ok"), body
        disk = STORE.read_state(body["job"])
        assert disk["actor"] == "unknown", (actor, disk["actor"])


def test_old_state_without_new_fields_is_readable(tmp_path, jobdir):
    """判据 3：旧 state（无新字段）读取不抛错，审计字段返回 unknown。"""
    import time as _t
    job = "gb_legacy_selfmade"
    STORE.ensure_dir()
    with open(os.path.join(str(jobdir), job + ".json"), "w", encoding="utf-8") as fh:
        json.dump({"job": job, "status": "done", "input_digest": "x",
                   "result": {"summary": {"n_trades": 0}}}, fh)
    st = STORE.read_state(job)
    assert st is not None and st["status"] == "done"
    audit = STORE.read_audit(job)
    assert audit == {"signals": "unknown", "engine_git_commit": "unknown",
                     "actor": "unknown"}
    pub = STORE.get_public(job)
    assert pub["status"] == "done" and "result" in pub
    _ = _t


def test_replay_reproduces_summary(tmp_path, jobdir):
    """判据 2：replay 仅凭 state 重跑，summary 相对差 ≤ 1e-9。"""
    snap = make_snapshot(str(tmp_path / "snap"), n=60)
    st, body = run_general_job(_payload(snap))
    assert st == 200 and body.get("ok"), body
    job = body["job"]
    rst, rbody = RUNNER.replay(job)
    assert rst == 200 and rbody["ok"], rbody
    assert rbody["max_rel_diff"] <= 1e-9, rbody
    assert rbody["new_summary"]["n_buys"] == rbody["old_summary"]["n_buys"]
