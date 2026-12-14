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
    # t139：登记准入也是仓库级真源 —— 测试**不依赖生产 registry.json**，
    # 而是为 tmp 快照写一份临时登记（make_snapshot 的 snapshot_id 恒为 test_snap）。
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({
        "schema": C.REGISTRY_SCHEMA,
        "snapshots": {"test_snap": {"purpose": "research_ok",
                                    "registered_at": "2026-12-14T00:00:00+08:00",
                                    "registered_by": "pytest fixture (t139)"}},
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv(C.REGISTRY_ENV, str(reg))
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
    """t139 语义变更：清单缺失 → snapshot_id=unknown → **无法登记** → 400 且零 job。

    理由：没有清单就没有快照身份，无法做准入登记；此前「200 + snapshot_id=unknown」
    等于让无身份的快照跑出结果，正好是 G2「合成数据自封真实」那条漏洞。
    快照身份缺失时的**可读性证据**仍保留：错误信息里能看出是登记缺失。
    """
    snap = make_snapshot(str(tmp_path / "snap"))
    os.remove(os.path.join(snap, "snapshot_manifest.json"))
    st, body = run_general_job(_payload(snap))
    assert st == 400, body
    assert "snapshot_not_registered" in json.dumps(body, ensure_ascii=False)
    # 零 job：坏输入不得留下任何状态文件
    leftover = os.listdir(str(jobdir)) if os.path.isdir(str(jobdir)) else []
    assert leftover == [], "400 不得留下 job 状态文件：%r" % leftover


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
    # t113：改了 bars 就必须同步 manifest 的 sha256，否则新契约会 fail-closed 拒跑
    mfp = os.path.join(str(snap_path), "snapshot_manifest.json")
    man = json.load(open(mfp, encoding="utf-8"))
    man["sha256"] = C.sha256_file(fp)
    json.dump(man, open(mfp, "w", encoding="utf-8"), ensure_ascii=False)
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
    # t139：清单缺失 ⇒ 无快照身份 ⇒ 登记准入直接拒（不能再跑出「不可复现但可研究」的结果）
    st2, body2 = run_general_job(_payload(snap))
    assert st2 == 400 and not body2.get("ok"), body2
    assert "snapshot_not_registered" in json.dumps(body2, ensure_ascii=False)
    # 「有 sha 不等于已冻结」的判据仍由 load_manifest 单测覆盖（不需要跑 job）：
    snap_meta = C.load_manifest(snap)
    assert snap_meta["source"] == "computed"
    assert snap_meta["sha256"] != C.UNKNOWN
    assert snap_meta["snapshot_id"] == C.UNKNOWN
    assert snap_meta["reproducible"] is False
    assert "不满足同输入可复现验收" in snap_meta["reproducibility_note"]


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


# ══ 16) t87：外部策略可用 + 授权快照根（函数级 + 隔离 HTTP 真负控） ═══════
def _signal_doc(sid="third_party_x", ver="9.9", date="20250110", action="buy"):
    return {"schema": "general_signal/v1", "strategy_id": sid, "strategy_version": ver,
            "asof": "20251231",
            "signals": [{"symbol": "600000.SH", "signal_date": date, "action": action}]}


def _http_client():
    """隔离 ASGI：只包 general_bt 的 handle()，**不启 8091**、不碰 portal_api。"""
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient
    import api_backtest_general as A          # portal/ 已在 sys.path

    app = FastAPI()

    @app.post("/api/general_bt/submit")
    def _submit(payload: dict):
        st, body = A.handle("POST", "/api/general_bt/submit", None, payload)
        return JSONResponse(status_code=st, content=body)

    @app.get("/api/general_bt/schema")
    def _schema():
        st, body = A.handle("GET", "/api/general_bt/schema")
        return JSONResponse(status_code=st, content=body)

    return TestClient(app)


# --- A1′：第三方 ID + 自带 payload → 200 且有 job；无 payload → 400 ---
def test_http_external_strategy_with_payload_gets_job(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    cli = _http_client()
    p = _payload(snap, strategy_id="external_demo_v1",
                 signal_payload=_signal_doc("external_demo_v1"))
    r = cli.post("/api/general_bt/submit", json=p)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] and body["status"] == "done" and body["job"]
    assert list(jobdir.glob("*.json")), "200 必须真的留下 job 状态"


def test_http_external_strategy_without_payload_400(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    cli = _http_client()
    r = cli.post("/api/general_bt/submit",
                 json=_payload(snap, strategy_id="external_demo_v1"))
    assert r.status_code == 400, r.text
    assert "unknown strategy_id" in r.json()["error"]
    assert list(jobdir.glob("*.json")) == [], "400 不得写产物"


# --- 外部信号 job 身份对账：同输入同 job，改一条信号即换 job ---
def test_external_signal_job_identity(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    doc = _signal_doc("third_party_x")
    p1 = _payload(snap, strategy_id="third_party_x", signal_payload=doc)
    st1, b1 = run_general_job(p1)
    st2, b2 = run_general_job(p1)                       # 同 ID 同 payload 再提一次
    assert st1 == st2 == 200 and b1["job"] == b2["job"]
    assert b2.get("reused") is True, b2                 # 复用而非重算

    doc2 = _signal_doc("third_party_x", date="20250113")   # 只改一条信号日期
    st3, b3 = run_general_job(_payload(snap, strategy_id="third_party_x",
                                       signal_payload=doc2))
    assert st3 == 200 and b3["job"] != b1["job"], "信号变了 job 必须变"

    v1 = get_result(b1["job"])[1]["result"]
    v3 = get_result(b3["job"])[1]["result"]
    assert v1["signal_meta"]["strategy_version"] == "9.9"
    assert v1["snapshot"]["sha256"] == v3["snapshot"]["sha256"]   # 快照没变
    # 输入变了要有可观测差异：信号条目的日期变了（public 视图不含 input_digest，
    # 摘要只在 state 内部用于 job 身份，此处用信号内容断言）
    assert v1["signal_meta"] != v3["signal_meta"] or v1["trades"] != v3["trades"]


# --- A7：快照根四类负控（函数级） ---
def test_snapshot_dotdot_escape_rejected(tmp_path, monkeypatch):
    root = tmp_path / "root"
    os.makedirs(root, exist_ok=True)
    monkeypatch.setenv("GENERAL_BT_SNAPSHOT_ROOTS", str(root))   # 只允许 root
    monkeypatch.setenv("GENERAL_BT_DIR", str(tmp_path / "jobs"))
    outside = tmp_path / "outside"
    make_snapshot(str(outside))
    escape = str(root / ".." / "outside")        # 用 .. 从允许根爬到根外
    st, body = run_general_job(_payload(escape))
    assert st == 400, body
    assert "越界" in body["error"], body


def test_snapshot_junction_escape_rejected(tmp_path, monkeypatch):
    import subprocess
    root = tmp_path / "root"
    os.makedirs(root, exist_ok=True)
    monkeypatch.setenv("GENERAL_BT_SNAPSHOT_ROOTS", str(root))
    monkeypatch.setenv("GENERAL_BT_DIR", str(tmp_path / "jobs"))
    outside = tmp_path / "outside_real"
    make_snapshot(str(outside))
    link = root / "junc_to_outside"
    # pytest 捕获期 stdin 句柄已关闭，子进程必须显式 DEVNULL（否则 WinError 6）
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                       capture_output=True, text=True, errors="replace",
                       stdin=subprocess.DEVNULL)
    if r.returncode != 0 or not os.path.isdir(str(link)):
        pytest.skip("无法创建 junction：%s" % (r.stderr or r.stdout))
    st, body = run_general_job(_payload(str(link)))
    assert st == 400, body            # realpath 解出根外真身 → 必须拒
    assert "越界" in body["error"], body


def test_http_snapshot_root_unset_rejected(tmp_path, monkeypatch):
    for env in ("GENERAL_BT_SNAPSHOT_ROOT", "GENERAL_BT_SNAPSHOT_ROOTS", "GENERAL_BT_DIR"):
        monkeypatch.delenv(env, raising=False)
    snap = make_snapshot(str(tmp_path / "snap"))
    cli = _http_client()
    r = cli.post("/api/general_bt/submit", json=_payload(snap))
    assert r.status_code == 400, r.text
    body = r.json()
    assert "白名单为空" in body["error"] and "GENERAL_BT_SNAPSHOT_ROOT" in body["error"], body


def test_jobdir_alone_does_not_authorize_snapshot_root(tmp_path, monkeypatch):
    """t87 修订：GENERAL_BT_DIR（作业目录）单独设置**不得**授权任何快照根。"""
    monkeypatch.setenv("GENERAL_BT_DIR", str(tmp_path / "portal" / "data" / "jobs"))
    monkeypatch.delenv("GENERAL_BT_SNAPSHOT_ROOT", raising=False)
    monkeypatch.delenv("GENERAL_BT_SNAPSHOT_ROOTS", raising=False)
    snap = make_snapshot(str(tmp_path / "snap"))     # 就在 jobs 的祖先目录下
    st, body = run_general_job(_payload(snap))
    assert st == 400 and "白名单为空" in body["error"], body


def test_http_inside_root_ok(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    cli = _http_client()
    r = cli.post("/api/general_bt/submit", json=_payload(snap))
    assert r.status_code == 200 and r.json()["ok"], r.text


def test_http_outside_root_400_no_artifacts(tmp_path, jobdir):
    import tempfile
    outside = tempfile.mkdtemp(prefix="t87_outside_")
    make_snapshot(outside)
    cli = _http_client()
    before = set(jobdir.glob("*")) if jobdir.exists() else set()
    r = cli.post("/api/general_bt/submit", json=_payload(outside))
    assert r.status_code == 400, r.text
    after = set(jobdir.glob("*")) if jobdir.exists() else set()
    assert after == before, "越界被拒时不得留下任何 job 产物"


# --- 自描述与实现同源（关羽 t86 报告的缺陷） ---
def test_schema_params_match_effective_params():
    keys = list(schema_doc()["submit"]["params"])
    probe = {"d0": "20000101", "d1": "20000102"}
    assert keys == list(C.effective_params(probe)), (keys, list(C.effective_params(probe)))
    assert "cost_per_side" in keys and "cost" not in keys
    assert "GENERAL_BT_SNAPSHOT_ROOT" in schema_doc()["snapshot_roots_env"]


def test_single_root_env_is_honored(tmp_path, monkeypatch):
    """卡片口径用的是单数 GENERAL_BT_SNAPSHOT_ROOT —— 必须生效。"""
    root = tmp_path / "r"
    os.makedirs(root, exist_ok=True)
    snap = make_snapshot(str(root / "snap"))
    monkeypatch.setenv("GENERAL_BT_SNAPSHOT_ROOT", str(root))
    monkeypatch.delenv("GENERAL_BT_SNAPSHOT_ROOTS", raising=False)
    monkeypatch.setenv("GENERAL_BT_DIR", str(tmp_path / "jobs"))
    # t139：登记准入也要隔离到 tmp（与 jobdir fixture 同做法的内联版）
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"schema": C.REGISTRY_SCHEMA,
                               "snapshots": {"test_snap": {"purpose": "research_ok"}}},
                              ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv(C.REGISTRY_ENV, str(reg))
    st, body = run_general_job(_payload(snap))
    assert st == 200 and body["ok"], body


# --- t113：manifest 声明哈希必须与 bars.parquet 实测逐字节比对 ----------------
def _rewrite_bars(snap, bump=1.0):
    """只改 bars.parquet，**不动** manifest —— 模拟「快照被改写但清单没同步」。"""
    fp = os.path.join(str(snap), "bars.parquet")
    df = pd.read_parquet(fp)
    df["volume"] = df["volume"] + bump
    df["close"] = df["close"] * (1 + 0.001 * bump)
    df.to_parquet(fp, index=False)


def test_manifest_sha_match_marks_reproducible(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    m = C.load_manifest(str(snap))
    assert m["source"] == "manifest"
    assert m["declared_sha256"] == m["actual_sha256"], "造出来的快照本来是一致的"
    assert m["sha_mismatch"] is False
    assert m["reproducible"] is True
    assert m["sha256"] == m["actual_sha256"], "job 身份必须用实测哈希"


def test_manifest_sha_mismatch_marks_not_reproducible(tmp_path, jobdir):
    snap = make_snapshot(str(tmp_path / "snap"))
    before = C.load_manifest(str(snap))
    _rewrite_bars(snap)
    after = C.load_manifest(str(snap))
    assert after["sha_mismatch"] is True, "改了 bars 不改 manifest 必须被判为不一致"
    assert after["reproducible"] is False
    assert after["declared_sha256"] == before["declared_sha256"], "manifest 没被动过"
    assert after["actual_sha256"] != before["actual_sha256"]
    # 内容变了 → job 身份必须变（否则会撞到旧 done）
    assert after["sha256"] != before["sha256"]
    note = after["reproducibility_note"]
    assert str(before["declared_sha256"])[:16] in note and str(after["actual_sha256"])[:16] in note


def test_manifest_sha_mismatch_rejected_and_old_done_not_reused(tmp_path, jobdir):
    """核心负控：先跑出 done，再改 bars 不改 manifest → 二次提交不得复用旧 done。"""
    snap = make_snapshot(str(tmp_path / "snap"))
    st1, b1 = run_general_job(_payload(snap))
    assert st1 == 200 and b1["status"] == "done", b1
    done_before = sorted(p.name for p in jobdir.glob("*.json"))

    _rewrite_bars(snap)
    st2, b2 = run_general_job(_payload(snap))
    assert st2 == 400, "清单与文件不一致必须 fail-closed，实际 %s %s" % (st2, b2)
    assert "snapshot_manifest_sha_mismatch" in b2["error"], b2
    assert not b2.get("reused"), "绝不能把旧 done 当成新输入的结果"
    assert b2.get("job") is None, "被拒不产生新 job id"
    done_after = sorted(p.name for p in jobdir.glob("*.json"))
    assert done_after == done_before, "被拒时不得留下任何新 job 产物"


def test_manifest_missing_sha_is_unknown_not_equal(tmp_path, jobdir):
    """manifest 存在但没写 sha256：无法判定 ≠ 一致。"""
    snap = make_snapshot(str(tmp_path / "snap"))
    fp = os.path.join(str(snap), "snapshot_manifest.json")
    man = json.load(open(fp, encoding="utf-8"))
    man.pop("sha256", None)
    json.dump(man, open(fp, "w", encoding="utf-8"), ensure_ascii=False)
    m = C.load_manifest(str(snap))
    assert m["declared_sha256"] == "unknown"
    assert m["sha_mismatch"] is None, "缺声明是「无法判定」，不许当成一致"
    assert m["source"] == "computed"
    assert m["sha256"] == m["actual_sha256"]
    st, body = run_general_job(_payload(snap))
    assert st == 200 and body["ok"], body


# ── t119：summary 三计票增量（不改 n_trades 语义）─────────────────────────
def test_summary_counts_buy_only_scenario(tmp_path, jobdir):
    """判据 1：只买不卖 → n_buys>=1 / n_sells==0 / n_round_trips==0，且 n_trades 仍为 0。"""
    snap = make_snapshot(str(tmp_path / "snap"), n=40)
    days = _days(40)
    buy_day, exec_day = days[-3], days[-2]     # 末段买入，之后窗口内无卖出机会
    doc = {"schema": "general_signal/v1", "strategy_id": "buy_only", "strategy_version": "1",
           "asof": days[-1], "signals": [{"symbol": "600000.SH", "signal_date": buy_day,
                                          "action": "buy"}]}
    st, body = run_general_job(_payload(snap, strategy_id="buy_only", signal_payload=doc))
    assert st == 200 and body.get("ok"), body
    res = get_result(body["job"])[1]["result"]
    s = res["summary"]
    assert len(res["trades"]) == 1 and res["trades"][0]["exec_date"] == exec_day
    assert s["n_buys"] == 1
    assert s["n_sells"] == 0
    assert s["n_round_trips"] == 0
    assert s["n_trades"] == 0, "原字段语义不得变（仍为平仓往返数）"


def test_summary_counts_cross_check_with_trades(tmp_path, jobdir):
    """判据 2：常规 ma_cross → n_buys + n_sells == len(trades)。"""
    snap = make_snapshot(str(tmp_path / "snap"), n=60)
    st, body = run_general_job(_payload(snap))
    assert st == 200 and body.get("ok"), body
    res = get_result(body["job"])[1]["result"]
    s, trades = res["summary"], res["trades"]
    assert s["n_buys"] + s["n_sells"] == len(trades)
    assert s["n_round_trips"] == s["n_trades"] == s["n_sells"]
    assert s["n_buys"] >= 1, "常规模板必须至少产生一次买入"


def test_summary_old_job_still_readable(tmp_path, jobdir):
    """判据 3：已落盘 done job 的 json 仍能读出 n_trades（字段未改名）。"""
    snap = make_snapshot(str(tmp_path / "snap"), n=60)
    st, body = run_general_job(_payload(snap))
    assert st == 200 and body.get("ok"), body
    fp = os.path.join(str(jobdir), body["job"] + ".json")
    assert os.path.exists(fp), fp
    on_disk = json.load(open(fp, encoding="utf-8"))
    assert on_disk["status"] == "done"
    assert "n_trades" in on_disk["result"]["summary"]