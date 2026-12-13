# -*- coding: utf-8 -*-
"""通用基础回测：隔离快照上的确定性 / 负控 / 不写生产。

全部测试只在 pytest 的 tmp_path 里造快照，**不碰 quant_backtest/data**，
并强制 GENERAL_BT_DIR 指向 tmp，确保「坏数据不写生产」可被断言。
"""
import json
import os
import sys

import pandas as pd
import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "quant_backtest"))
sys.path.insert(0, os.path.join(REPO, "portal"))

from general_bt import (ContractError, get_result, run_general_job,  # noqa: E402
                        schema_doc)
from general_bt import contracts as C  # noqa: E402


def _days(n, start=20250101):
    d0 = pd.Timestamp(str(start))
    out = []
    t = d0
    while len(out) < n:
        if t.weekday() < 5:
            out.append(t.strftime("%Y%m%d"))
        t += pd.Timedelta(days=1)
    return out


def make_snapshot(path, symbols=("600000.SH", "000001.SZ"), n=60, wave=0.02,
                  drop_last=False):
    """造一个确定性的小快照：正弦波，保证双均线会交叉。"""
    import math
    days = _days(n)
    rows = []
    for si, sym in enumerate(symbols):
        base = 10.0 + si
        for i, d in enumerate(days):
            px = base * (1 + 0.15 * math.sin(i / 5.0 + si) + wave * i / n)
            rows.append({"symbol": sym, "date": d, "open": round(px * 1.001, 4),
                         "high": round(px * 1.01, 4), "low": round(px * 0.99, 4),
                         "close": round(px, 4), "volume": 1000 + i})
    df = pd.DataFrame(rows)
    if drop_last:
        df = df.iloc[:-1]
    os.makedirs(path, exist_ok=True)
    fp = os.path.join(path, "bars.parquet")
    df.to_parquet(fp, index=False)
    man = {"snapshot_id": "test_snap", "bar_count": len(df),
           "sha256": C.sha256_file(fp), "created_at": "2026-12-13 00:00:00",
           "calendar_days": len(days)}
    json.dump(man, open(os.path.join(path, "snapshot_manifest.json"), "w",
                        encoding="utf-8"), ensure_ascii=False)
    return path


@pytest.fixture()
def jobdir(tmp_path, monkeypatch):
    d = tmp_path / "jobs"
    monkeypatch.setenv("GENERAL_BT_DIR", str(d))
    # 白名单：只允许 tmp 根下的快照（生产默认白名单为空 ⇒ 拒绝任意路径）
    monkeypatch.setenv("GENERAL_BT_SNAPSHOT_ROOTS", str(tmp_path))
    return d


def _payload(snap, **over):
    p = {"strategy_id": "ma_cross",
         "snapshot_dir": str(snap),
         "params": {"d0": "20250101", "d1": "20251231", "top_n": 2,
                    "slot_pct": 0.5, "cost_per_side": 0.0015,
                    "slippage_bps": 0.0, "limit_check": False},
         "signal_params": {"fast": 3, "slow": 8}}
    p.update(over)
    return p


# ── 1) 相同输入两次 → 完全相同 ───────────────────────────────────────────
def test_same_input_twice_identical(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    st1, b1 = run_general_job(_payload(snap))
    assert st1 == 200 and b1["ok"], b1
    st2, b2 = run_general_job(_payload(snap))
    assert st2 == 200
    assert b1["job"] == b2["job"], "同一输入必须得到同一 job_id"
    _, r1 = get_result(b1["job"])
    _, r2 = get_result(b2["job"])
    assert r1["result"] == r2["result"], "同一输入两次的结果必须逐字段相同"


# ── 2) 换运行顺序 → 结果不变 ────────────────────────────────────────────
def test_order_independent(tmp_path, jobdir):
    snap_a = make_snapshot(str(tmp_path / "a"), symbols=("600000.SH",))
    snap_b = make_snapshot(str(tmp_path / "b"), symbols=("000001.SZ",), wave=0.05)

    _, first_a = run_general_job(_payload(snap_a))
    _, first_b = run_general_job(_payload(snap_b))
    ra = get_result(first_a["job"])[1]["result"]
    rb = get_result(first_b["job"])[1]["result"]

    # 清空作业目录后换顺序再跑一次
    for f in os.listdir(str(jobdir)):
        os.remove(os.path.join(str(jobdir), f))
    run_general_job(_payload(snap_b))
    run_general_job(_payload(snap_a))
    ra2 = get_result(first_a["job"])[1]["result"]
    rb2 = get_result(first_b["job"])[1]["result"]
    assert ra == ra2 and rb == rb2, "换顺序不得改变任一策略的结果"


# ── 3) 负控：坏数据必须报错，且不写生产 ─────────────────────────────────
@pytest.mark.parametrize("mutate,needle", [
    (lambda df: df.drop(columns=["close"]), "missing columns"),
    (lambda df: pd.concat([df, df.iloc[[0]]], ignore_index=True), "duplicated"),
    (lambda df: df.assign(close=df["close"].mask(df.index == 3)), "missing price"),
    (lambda df: df.assign(open=-1.0), "non-positive price"),
    (lambda df: df.assign(high=df["low"] - 1), "high < low"),
])
def test_bad_data_rejected_and_nothing_written(tmp_path, jobdir, mutate, needle):
    snap = tmp_path / "bad"
    days = _days(30)
    df = pd.DataFrame([{"symbol": "600000.SH", "date": d, "open": 10.0, "high": 10.2,
                        "low": 9.8, "close": 10.0, "volume": 1} for d in days])
    os.makedirs(str(snap), exist_ok=True)
    mutate(df).to_parquet(os.path.join(str(snap), "bars.parquet"), index=False)

    st, body = run_general_job(_payload(snap))
    assert st == 400, "坏数据必须是 400，实际 %s: %s" % (st, body)
    assert needle in body["error"], body["error"]
    written = os.listdir(str(jobdir)) if jobdir.exists() else []
    assert written == [], "坏数据不得写任何 job 状态，实际写了 %s" % written


def test_signal_contract_rejections(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    base = {"schema": "general_signal/v1", "strategy_id": "ma_cross",
            "strategy_version": "1", "asof": "20251231",
            "signals": [{"symbol": "600000.SH", "signal_date": "20250601",
                         "action": "buy"}]}
    cases = [
        (dict(base, schema="wrong"), "schema"),
        (dict(base, strategy_version=None), "strategy_version"),
        (dict(base, asof="2025-12-31"), "asof"),
        (dict(base, signals=[{"symbol": "600000.SH", "signal_date": "20250601",
                              "action": "hold"}]), "action"),
        (dict(base, signals=[{"symbol": "600000.SH", "signal_date": "20261231",
                              "action": "buy"}]), "asof"),
    ]
    for doc, needle in cases:
        st, body = run_general_job(_payload(snap, signal_payload=doc))
        assert st == 400 and needle in body["error"], (needle, body)


# ── 4) 无前视：信号日 < 执行日，且执行价来自信号日之后的开盘 ─────────────
def test_no_lookahead_exec_is_next_open(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    st, body = run_general_job(_payload(snap))
    assert st == 200
    r = get_result(body["job"])[1]["result"]
    assert r["trades"], "样例策略必须产生交易"
    cal = [e["date"] for e in r["equity_curve"]]
    for t in r["trades"]:
        assert t["signal_date"] < t["exec_date"], t
        assert t["exec_date"] in cal
        i = cal.index(t["exec_date"])
        assert t["signal_date"] == cal[i - 1], "执行日必须是信号日的下一个交易日"


# ── 5) snapshot 缺失时必须显式 unknown，不许省略 ─────────────────────────
def test_snapshot_unknown_is_explicit(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    os.remove(os.path.join(snap, "snapshot_manifest.json"))
    st, body = run_general_job(_payload(snap))
    assert st == 200
    r = get_result(body["job"])[1]["result"]
    assert r["snapshot"]["snapshot_id"] == C.UNKNOWN
    assert r["snapshot"]["sha256"] != C.UNKNOWN, "清单缺失时应实测 sha256"
    assert "bar_count" in r["snapshot"]


# ── 6) 成本口径：per-side，往返 = 2× ─────────────────────────────────────
def test_cost_semantics_per_side(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    st, body = run_general_job(_payload(snap))
    r = get_result(body["job"])[1]["result"]
    pe = r["params_effective"]
    assert pe["cost_per_side"] == pytest.approx(0.0015)
    assert pe["cost_round_trip"] == pytest.approx(0.003)
    for t in r["trades"]:
        expect = t["price"] * t["qty"] * pe["cost_per_side"]
        # price/qty/fee 都按 6~8 位小数落库，这里用绝对容差而非相对容差
        assert t["fee"] == pytest.approx(expect, abs=1e-7)


# ── 7) 结果契约：键名与引擎 summary 对齐 ────────────────────────────────
def test_result_contract_keys(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    st, body = run_general_job(_payload(snap))
    r = get_result(body["job"])[1]["result"]
    for k in ("total_return_pct", "max_drawdown_pct", "win_rate_pct",
              "avg_invested_pct"):
        assert k in r["summary"], k
    assert "n_trades" in r["summary"]
    assert r["schema"] == "general_bt/result/v1"
    assert set(r["versions"]) == {"engine", "data", "signal", "exec", "result"}
    assert r["equity_curve"] and set(r["equity_curve"][0]) >= {"date", "nav", "equity"}


# ── 8) HTTP 层：路由表可断言、错误一律 JSON ─────────────────────────────
def test_http_routes_and_json_errors(tmp_path, jobdir):
    import api_backtest_general as api
    assert api.GENERAL_BT_ROUTES["POST"]["/api/general_bt/submit"] == "submit"
    assert api.GENERAL_BT_ROUTES["GET"]["/api/general_bt/result"] == "result"

    st, body = api.handle("GET", "/api/general_bt/result", {"job": "nope"})
    assert st == 404 and body["ok"] is False and "error" in body

    st, body = api.handle("POST", "/api/general_bt/submit", {}, "{bad json")
    assert st == 400 and body["ok"] is False

    st, body = api.handle("GET", "/api/general_bt/schema")
    assert st == 200 and "ma_cross" in body["strategies"]


# ── 9) running 状态不带 result；failed 必带 error 字符串 ─────────────────
def test_status_shape(tmp_path, jobdir):
    from general_bt import store
    store.write_state("gb_x", {"status": "running"})
    view = store.get_public("gb_x")
    assert view["status"] == "running" and "result" not in view
    store.write_state("gb_y", {"status": "failed", "error": "boom"})
    view = store.get_public("gb_y")
    assert view["status"] == "failed" and view["error"] == "boom"


# ── 10) 不拿旧状态冒充结果 ──────────────────────────────────────────────
def test_stale_state_not_mistaken_for_result(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    st, body = run_general_job(_payload(snap))
    job = body["job"]
    st_path = os.path.join(str(jobdir), "%s.json" % job)
    doc = json.load(open(st_path, encoding="utf-8"))
    doc["input_digest"] = "tampered"
    json.dump(doc, open(st_path, "w", encoding="utf-8"), ensure_ascii=False)
    st2, body2 = run_general_job(_payload(snap))
    assert st2 == 409, "摘要不符必须拒绝复用，实际 %s: %s" % (st2, body2)


# ── 11) limit_check 缺涨跌停列 → 显式拒单（不许按板别推导） ──────────────
def test_limit_check_requires_explicit_limit_columns(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    p = _payload(snap)
    p["params"]["limit_check"] = True
    st, body = run_general_job(p)
    assert st == 400, "缺 limit_up/limit_down 必须 400，实际 %s: %s" % (st, body)
    assert "limit_up" in body["error"] and "拒绝按板别推导" in body["error"], body
    assert os.listdir(str(jobdir)) == [] if jobdir.exists() else True


def test_limit_check_works_when_columns_present(tmp_path, jobdir):
    snap_path = tmp_path / "snap2"
    make_snapshot(str(snap_path))
    fp = os.path.join(str(snap_path), "bars.parquet")
    df = pd.read_parquet(fp)
    df["limit_up"] = df["close"] * 1.2
    df["limit_down"] = df["close"] * 0.8
    df.to_parquet(fp, index=False)
    p = _payload(snap_path)
    p["params"]["limit_check"] = True
    st, body = run_general_job(p)
    assert st == 200 and body["ok"], body


# ── 12) 清单缺失：有 sha 不等于快照已冻结，必须标 reproducible=false ──────
def test_manifest_missing_marks_not_reproducible(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    with_manifest = get_result(run_general_job(_payload(snap))[1]["job"])[1]["result"]
    assert with_manifest["snapshot"]["source"] == "manifest"
    assert with_manifest["snapshot"]["reproducible"] is True

    os.remove(os.path.join(snap, "snapshot_manifest.json"))
    r = get_result(run_general_job(_payload(snap))[1]["job"])[1]["result"]
    sn = r["snapshot"]
    assert sn["source"] == "computed"
    assert sn["sha256"] != C.UNKNOWN, "仍应给出实测 sha256"
    assert sn["snapshot_id"] == C.UNKNOWN
    assert sn["reproducible"] is False, "只有文件 sha 不能当作快照已冻结"
    assert "不满足同输入可复现验收" in sn["reproducibility_note"]


# ── 13) params_effective 记录的是**裁剪后**的真实生效值 ─────────────────
def test_effective_window_matches_runtime(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    p = _payload(snap)
    p["params"]["d0"] = "20240101"   # 早于快照起点
    p["params"]["d1"] = "20991231"   # 晚于快照终点
    r = get_result(run_general_job(p)[1]["job"])[1]["result"]
    pe = r["params_effective"]
    assert pe["d0"] == "20240101" and pe["d1"] == "20991231"      # 提交值
    assert pe["d0_effective"] == r["equity_curve"][0]["date"]      # 实际生效起点
    assert pe["d1_effective"] == r["equity_curve"][-1]["date"]     # 实际生效终点
    assert pe["n_calendar_days"] == len(r["equity_curve"])


# ── 14) 快照根白名单：越界路径必须拒绝（防任意路径读取） ────────────────
def test_snapshot_outside_allowed_roots_rejected(tmp_path, jobdir):
    import tempfile
    outside = tempfile.mkdtemp(prefix="t86_outside_")
    make_snapshot(outside)
    st, body = run_general_job(_payload(outside))
    assert st == 400, body
    assert "越界" in body["error"] or "白名单" in body["error"], body


def test_snapshot_requires_whitelist_configured(tmp_path, monkeypatch):
    monkeypatch.delenv("GENERAL_BT_SNAPSHOT_ROOTS", raising=False)
    monkeypatch.delenv("GENERAL_BT_DIR", raising=False)
    snap = make_snapshot(str(tmp_path / "snap"))
    st, body = run_general_job(_payload(snap))
    assert st == 400 and "白名单为空" in body["error"], body


# ── 15) 外部信号：未注册的 strategy_id 也能接入（不是只包 ma_cross） ────
def test_external_signal_accepts_unregistered_strategy_id(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    doc = {"schema": "general_signal/v1", "strategy_id": "third_party_x",
           "strategy_version": "9.9", "asof": "20251231",
           "signals": [{"symbol": "600000.SH", "signal_date": "20250110",
                        "action": "buy"}]}
    p = _payload(snap, strategy_id="third_party_x", signal_payload=doc)
    st, body = run_general_job(p)
    assert st == 200 and body["ok"], body
    r = get_result(body["job"])[1]["result"]
    assert r["signal_meta"]["strategy_id"] == "third_party_x"
    assert r["signal_meta"]["strategy_version"] == "9.9"
    assert any(t["side"] == "buy" for t in r["trades"])


def test_generate_path_still_requires_registered_strategy(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    p = _payload(snap, strategy_id="no_such_strategy")
    st, body = run_general_job(p)
    assert st == 400 and "unknown strategy_id" in body["error"], body
