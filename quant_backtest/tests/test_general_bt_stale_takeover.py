# -*- coding: utf-8 -*-
"""t129：stale running 接管（存活探测 + 阈值 + 留痕）四条判据。

1 stale 接管成功（owner 已死 + 超阈值 → 重跑，state=done 且含 taken_over_from）
2 fresh running 不得被抢（owner 活着 → deduped，run_engine 新增调用 0 次）
3 阈值边界（已死但未到阈值 → 不接管）
4 旧 state 无 owner_pid → 不得因缺字段就接管，返回 deduped + stale_unknown_owner
"""
import json
import os
import sys
import time

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "quant_backtest"))
sys.path.insert(0, os.path.join(REPO, "portal"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from general_bt import engine as ENGINE      # noqa: E402
from general_bt import runner as RUNNER      # noqa: E402
from general_bt import store as STORE        # noqa: E402
from test_general_bt import _payload, make_snapshot, jobdir  # noqa: E402,F401

DEAD_PID = 999999      # 本机不存在的 pid


def _seed_running(job, age_sec, owner_pid):
    """手造一个 running 状态，并把 mtime 调到 age_sec 之前。"""
    STORE.ensure_dir()
    fp = STORE.state_path(job)
    prev = STORE.read_state(job) or {}
    doc = {"job": job, "status": "running",
           "input_digest": prev.get("input_digest") or "seeded",
           "strategy_id": "ma_cross", "created_at": "2026-12-14 10:00:00",
           "started_at": "2026-12-14 10:00:00"}
    if owner_pid is not None:
        doc["owner_pid"] = owner_pid
    with open(fp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    t = time.time() - age_sec
    os.utime(fp, (t, t))
    return fp


def _job_of(snap):
    """先用同一 payload 算出 job id（不落盘）。"""
    from general_bt import contracts as C
    p = _payload(snap)
    params = C.effective_params(p["params"])
    params["strategy_id"] = p["strategy_id"]
    params["snapshot_dir"] = str(snap)
    snap_meta = C.load_manifest(str(snap))
    sig = {"strategy_version": "1", "signals": []}
    digest = STORE.input_digest(p["strategy_id"], params, sig, snap_meta["sha256"], snap_meta)
    return STORE.job_id_for(digest)


def test_stale_running_is_taken_over(tmp_path, jobdir, monkeypatch):
    """判据 1：owner 已死 + mtime 20 分钟前 → 接管重跑，state=done 且含 taken_over_from。"""
    monkeypatch.setenv("GENERAL_BT_STALE_RUNNING_SEC", "600")
    snap = make_snapshot(str(tmp_path / "snap"), n=40)
    st, body = run_general_job_quiet(_payload(snap))
    assert st == 200 and body.get("ok"), body
    job = body["job"]
    # 用同一个 job 造 stale running（模拟上一次跑到一半被杀）
    _seed_running(job, age_sec=1200, owner_pid=DEAD_PID)

    st2, body2 = run_general_job_quiet(_payload(snap))
    assert st2 == 200 and body2.get("ok"), body2
    assert body2["job"] == job
    assert body2.get("status") == "done" and not body2.get("deduped"), body2
    disk = STORE.read_state(job)
    assert disk["status"] == "done"
    assert disk.get("taken_over_from"), "必须留痕 taken_over_from"
    assert disk["taken_over_from"]["owner_pid"] == DEAD_PID


def test_fresh_running_is_not_stolen(tmp_path, jobdir, monkeypatch):
    """判据 2：owner 活着 → deduped，且 run_engine 新增调用必须为 0。"""
    monkeypatch.setenv("GENERAL_BT_STALE_RUNNING_SEC", "600")
    snap = make_snapshot(str(tmp_path / "snap"), n=40)
    st, body = run_general_job_quiet(_payload(snap))
    job = body["job"]
    _seed_running(job, age_sec=1200, owner_pid=os.getpid())   # 活着 = 本进程

    calls = {"n": 0}
    real = ENGINE.run_engine

    def counting(*a, **kw):
        calls["n"] += 1
        return real(*a, **kw)

    ENGINE.run_engine = counting
    try:
        st2, body2 = run_general_job_quiet(_payload(snap))
    finally:
        ENGINE.run_engine = real
    assert st2 == 200
    assert body2.get("deduped") is True, body2
    assert calls["n"] == 0, "fresh running 不得重跑，实际新增调用 %d 次" % calls["n"]


def test_below_threshold_is_not_taken_over(tmp_path, jobdir, monkeypatch):
    """判据 3：owner 已死但 mtime 未到阈值（阈值-60 秒）→ 不接管。"""
    monkeypatch.setenv("GENERAL_BT_STALE_RUNNING_SEC", "600")
    snap = make_snapshot(str(tmp_path / "snap"), n=40)
    st, body = run_general_job_quiet(_payload(snap))
    job = body["job"]
    _seed_running(job, age_sec=STORE.stale_running_sec() - 60, owner_pid=DEAD_PID)

    st2, body2 = run_general_job_quiet(_payload(snap))
    assert st2 == 200
    assert body2.get("deduped") is True, body2
    assert not body2.get("stale_unknown_owner")


def test_legacy_state_without_owner_pid_is_not_taken_over(tmp_path, jobdir, monkeypatch):
    """判据 4：老 state 无 owner_pid → 不接管，deduped + stale_unknown_owner。"""
    monkeypatch.setenv("GENERAL_BT_STALE_RUNNING_SEC", "600")
    snap = make_snapshot(str(tmp_path / "snap"), n=40)
    st, body = run_general_job_quiet(_payload(snap))
    job = body["job"]
    _seed_running(job, age_sec=7200, owner_pid=None)      # 缺字段 + 很久以前

    st2, body2 = run_general_job_quiet(_payload(snap))
    assert st2 == 200
    assert body2.get("deduped") is True, body2
    assert body2.get("stale_unknown_owner") is True, body2
    assert STORE.read_state(job)["status"] == "running", "不得因缺字段就接管"


def run_general_job_quiet(payload):
    import contextlib
    import io as _io
    buf = _io.StringIO()
    with contextlib.redirect_stdout(buf):
        return RUNNER.run_general_job(payload)
