# -*- coding: utf-8 -*-
"""t132：事件交易结果透传 base 的 tradable（含旧 job 负向）。"""
import hashlib
import json
import os
import sys

import pandas as pd
import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "quant_backtest"))
sys.path.insert(0, os.path.join(REPO, "portal"))

from event_impact import trading as TRADING   # noqa: E402

D0, D1, D2, D3 = "20250102", "20250103", "20250106", "20250107"
SYM = "600000.SH"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GENERAL_BT_DIR", str(tmp_path / "jobs"))
    monkeypatch.setenv("GENERAL_BT_SNAPSHOT_ROOT", str(tmp_path))
    return tmp_path


def _snapshot(path, with_sha=True):
    rows = []
    for sym, base in ((SYM, 10.0), ("000001.SZ", 20.0)):
        for i, d in enumerate((D0, D1, D2, D3)):
            px = base * (1 + 0.01 * i)
            rows.append({"symbol": sym, "date": d, "open": round(px, 3),
                         "high": round(px * 1.01, 3), "low": round(px * 0.99, 3),
                         "close": round(px, 3), "volume": 100})
    os.makedirs(path, exist_ok=True)
    fp = os.path.join(path, "bars.parquet")
    pd.DataFrame(rows).to_parquet(fp, index=False)
    man = {"snapshot_id": "evt", "bar_count": len(rows),
           "created_at": "2026-12-14 14:40:00", "calendar_days": 4}
    if with_sha:
        man["sha256"] = hashlib.sha256(open(fp, "rb").read()).hexdigest()
    json.dump(man, open(os.path.join(path, "snapshot_manifest.json"), "w", encoding="utf-8"))
    return str(path)


def _ev():
    return {"event_id": "e1", "source": "synthetic", "source_version": "1",
            "event_type": "block_discount", "symbol": SYM, "timezone": "Asia/Shanghai",
            "published_at": "2025-01-03T18:00:00+08:00",
            "first_seen_at": "2025-01-03T18:05:00+08:00", "granularity": "timestamp"}


PARAMS = {"d0": "20250101", "d1": "20251231", "top_n": 5, "slot_pct": 0.2,
          "cost_per_side": 0.0015}


def test_tradable_true_and_matches_base(tmp_path, env):
    """判据 1：合法快照 → 事件结果 tradable=true，且与 base job 一致。"""
    snap = _snapshot(str(tmp_path / "snap"))
    st, body = TRADING.run_event_trade([_ev()], snap, "20250108", PARAMS)
    assert st == 200 and body["ok"], body
    res = body["result"]
    assert res["tradable"] is True
    assert res.get("tradable_reason") is None
    # 与 base job 一致（不另算一套）
    from general_bt import get_result
    base = get_result(body["job"])[1]["result"]
    assert base["tradable"] is res["tradable"]


def test_missing_manifest_sha_is_not_tradable(tmp_path, env):
    """判据 2：缺 manifest sha256 → 事件结果 false + snapshot_not_reproducible。"""
    snap = _snapshot(str(tmp_path / "snap"), with_sha=False)
    st, body = TRADING.run_event_trade([_ev()], snap, "20250108", PARAMS)
    assert st == 200 and body["ok"], body
    res = body["result"]
    assert res["tradable"] is False
    assert res["tradable_reason"] == "snapshot_not_reproducible"


def test_legacy_base_result_gives_null_not_true(tmp_path, env, monkeypatch):
    """判据 3（负向）：base 结果无 tradable 字段 → 事件侧 null + base_result_legacy。"""
    snap = _snapshot(str(tmp_path / "snap"))

    import general_bt

    real_run = general_bt.run_general_job
    real_get = general_bt.get_result

    def legacy_run(payload):
        return real_run(payload)

    def legacy_get(job):
        st, view = real_get(job)
        res = ((view or {}).get("result") or {})
        res.pop("tradable", None)          # 模拟旧 job：没有这两个字段
        res.pop("tradable_reason", None)
        view["result"] = res
        return st, view

    monkeypatch.setattr(TRADING, "run_general_job", legacy_run)
    monkeypatch.setattr(TRADING, "get_result", legacy_get)
    st, body = TRADING.run_event_trade([_ev()], snap, "20250108", PARAMS)
    assert st == 200 and body["ok"], body
    res = body["result"]
    assert res["tradable"] is None, "旧 job 不得默认 true：%r" % (res["tradable"],)
    assert res["tradable_reason"] == "base_result_legacy"
