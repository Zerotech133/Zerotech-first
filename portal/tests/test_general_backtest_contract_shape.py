# -*- coding: utf-8 -*-
"""通用回测：真后端结果 × 前端判据 的交叉验证（不发 HTTP、不写生产、不重启 8091）。

做两件事：
  1. 用 t83 的真实引擎（`run_general_job` + `get_result`）在 **tmp 快照** 上跑一次，
     断言结果里**前端要消费的每个字段**都存在（契约 ↔ 页面 的字段对账）；
  2. 把这份**真实结果**交给前端交互测试（node）跑一遍，断言页面的
     「曲线可解析 / 自洽检查 / 成交字段 / 成本口径 / snapshot.source」在真数据上也都成立。

为什么不做 HTTP：`portal_api.py` 未接线（本次不授权改、也不重启 8091）。
本文件验证的是「同一个引擎产出的 JSON，页面解析得了吗」，这是 HTTP 之外唯一能证明契约对齐的方式；
真正的 HTTP 端到端仍需接线后另行执行（报告里列为未验证）。

快照夹具复用 `quant_backtest/tests/test_general_bt.py: make_snapshot`（t83 所有），
不复制一份：他改夹具，这里会跟着一起红，而不是静默漂移。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
QBT = ROOT / "quant_backtest"
PAGE = ROOT / "portal" / "general_backtest.html"
NODE_TEST = Path(__file__).resolve().parent / "general_backtest_page_test.mjs"

pytest.importorskip("pandas")
sys.path.insert(0, str(QBT))
sys.path.insert(0, str(QBT / "tests"))

from general_bt import get_result, run_general_job  # noqa: E402
import test_general_bt as T83  # noqa: E402  （复用 t83 的快照夹具）


@pytest.fixture()
def jobdir(tmp_path, monkeypatch):
    """作业目录 + **快照授权根** + **快照准入登记**（三者都要显式隔离到 tmp）。

    授权根显式指向 tmp_path（jobs/ 与 snap/ 都在它下面，`commonpath` 判定即通过）；
    **不能**依赖 GENERAL_BT_DIR 的父目录隐式授权 —— t87 已删掉那条，测试也不许把它重新打开。

    t143：t139 起新提交必须先过**登记准入**，所以这里也要写一份 tmp registry
    （照 `portal/tests/test_api_event_impact.py` 的做法），否则三条用例会以
    `snapshot_not_registered` 失败 —— 那是夹具缺登记，不是被测行为。
    登记项说明：
      · `test_snap`：`make_snapshot()` 造的合成快照（research_ok）；
      · `unknown`：**仅供本文件的「清单缺失→snapshot_id=unknown」用例**走通渲染路径，
        生产 registry **不得**登记这个字面量（已列为待办）。
    """
    d = tmp_path / "jobs"
    monkeypatch.setenv("GENERAL_BT_DIR", str(d))
    monkeypatch.setenv("GENERAL_BT_SNAPSHOT_ROOT", str(tmp_path))
    monkeypatch.delenv("GENERAL_BT_SNAPSHOT_ROOTS", raising=False)   # 只留单数，避免别名互相掩盖

    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({
        "schema": "general_bt/snapshot_registry/v1",
        "snapshots": {
            "test_snap": {"purpose": "research_ok", "registered_by": "pytest fixture (t143)"},
            "unknown": {"purpose": "research_ok", "registered_by": "pytest fixture (t143, test-only)"},
        },
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("GENERAL_BT_REGISTRY_PATH", str(reg))
    return d


def _payload(snap, **over):
    p = {"strategy_id": "ma_cross",
         "snapshot_dir": str(snap),
         "params": {"d0": "20250101", "d1": "20251231", "top_n": 2, "slot_pct": 0.5,
                    "cost_per_side": 0.0015, "slippage_bps": 0.0, "limit_check": False},
         "signal_params": {"fast": 3, "slow": 8}}
    p.update(over)
    return p


def _real_result(tmp_path, jobdir):
    snap = T83.make_snapshot(str(tmp_path / "snap"))
    status, body = run_general_job(_payload(snap))
    assert status == 200 and body.get("ok"), body
    job = body["job"]
    st2, view = get_result(job)
    assert st2 == 200 and view.get("status") == "done", view
    return view


def test_backend_result_has_every_field_the_page_reads(tmp_path, jobdir):
    """契约 ↔ 页面 字段对账：少一个，页面就会显示 (未提供)/unknown。"""
    view = _real_result(tmp_path, jobdir)
    res = view["result"]

    # summary：页面 KPI 区直接读这五个
    for k in ("total_return_pct", "max_drawdown_pct", "n_trades", "win_rate_pct", "avg_invested_pct"):
        assert k in res["summary"], "summary 缺 %s" % k

    # equity_curve：页面优先 equity，回退 nav
    curve = res["equity_curve"]
    assert curve, "equity_curve 为空"
    assert any(("equity" in r) or ("nav" in r) for r in curve), "曲线里没有 equity/nav 任一键"
    assert all("date" in r for r in curve), "曲线有行缺 date"

    # trades：页面 9 列
    for tr in res["trades"]:
        for k in ("symbol", "signal_date", "exec_date", "side", "price", "qty", "fee"):
            assert k in tr, "trades 缺 %s" % k
        assert "pnl" in tr, "trades 缺 pnl（买入笔应为 null，但不能没有这个键）"

    # params_effective：页面全量渲染，且成本必须是 per-side 两键
    pe = res["params_effective"]
    for k in ("d0", "d1", "top_n", "slot_pct", "cost_per_side", "cost_round_trip",
              "slippage_bps", "limit_check", "max_defer_days", "init_cash", "adjust"):
        assert k in pe, "params_effective 缺 %s" % k
    assert abs(pe["cost_round_trip"] - pe["cost_per_side"] * 2) < 1e-12

    # snapshot / versions / signal_meta
    for k in ("snapshot_id", "source", "sha256", "bar_count"):
        assert k in res["snapshot"], "snapshot 缺 %s" % k
    assert res["snapshot"]["source"] in ("manifest", "computed", "unknown")
    for k in ("engine", "data", "signal", "exec", "result"):
        assert k in res["versions"], "versions 缺 %s" % k
    for k in ("strategy_id", "strategy_version", "asof", "n_signals"):
        assert k in res["signal_meta"], "signal_meta 缺 %s" % k


def test_unknown_snapshot_is_explicit_not_guessed(tmp_path, jobdir):
    """清单删掉后，source 必须是 computed/unknown，且 snapshot_id 必须是字面 'unknown'。"""
    snap = T83.make_snapshot(str(tmp_path / "snap_nomanifest"))
    os.remove(os.path.join(snap, "snapshot_manifest.json"))
    status, body = run_general_job(_payload(snap))
    assert status == 200 and body.get("ok"), body
    view = get_result(body["job"])[1]
    res = view["result"]
    assert res["snapshot"]["source"] in ("computed", "unknown")
    assert res["snapshot"]["snapshot_id"] == "unknown", "缺清单时 snapshot_id 必须显式 unknown"
    assert res["snapshot"]["sha256"] != "unknown", "bars 在时 sha256 应实测算出（computed）"


def test_page_judgements_hold_on_real_backend_result(tmp_path, jobdir):
    """把真结果灌给前端测试：页面的自洽检查/曲线解析/字段渲染在真数据上也成立。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("本机没有 node，无法执行前端交互测试")
    view = _real_result(tmp_path, jobdir)
    out_json = tmp_path / "real_result.json"
    out_json.write_text(json.dumps(view["result"], ensure_ascii=False), encoding="utf-8")

    env = dict(os.environ, GBT_REAL_RESULT=str(out_json))
    proc = subprocess.run(
        [node, str(NODE_TEST), str(PAGE)],
        capture_output=True, stdin=subprocess.DEVNULL, env=env,   # Windows pytest 捕获期必备
        text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, "真结果灌入前端测试失败：\n" + out[-4000:]
    m = re.search(r"(\d+) passed, 0 failed", out)
    assert m, "输出里没有通过计数：\n" + out[-2000:]
    assert int(m.group(1)) >= 20, "真实结果场景应额外跑满 4 条（总计 ≥20），实得 %s" % m.group(1)


# ---------------------------------------------------------------- 授权根负控（t87）
def test_snapshot_root_missing_is_fail_closed_even_with_jobdir(tmp_path, monkeypatch):
    """只配作业目录、不配快照根 → 必须 400，且不得写任何状态。

    这条是「不许靠隐式父根变绿」的机器判据：t87 删掉了 GENERAL_BT_DIR 父目录授权，
    如果有人把它加回来，这条会红。
    """
    monkeypatch.setenv("GENERAL_BT_DIR", str(tmp_path / "jobs"))
    for env in ("GENERAL_BT_SNAPSHOT_ROOT", "GENERAL_BT_SNAPSHOT_ROOTS"):
        monkeypatch.delenv(env, raising=False)
    snap = T83.make_snapshot(str(tmp_path / "snap"))
    status, body = run_general_job(_payload(snap))
    assert status == 400, body
    assert body.get("ok") is False
    err = body.get("error") or ""
    assert "白名单为空" in err and "GENERAL_BT_SNAPSHOT_ROOT" in err, err
    assert not (tmp_path / "jobs").exists() or not list((tmp_path / "jobs").glob("*")), \
        "被授权的失败不许落任何 job 状态"


def test_snapshot_outside_root_is_rejected(tmp_path, monkeypatch):
    """快照根之外（同盘、同前缀也不行）→ 400 越界，且错误里带两个路径便于排查。"""
    root = tmp_path / "root"
    root.mkdir()
    outside = T83.make_snapshot(str(tmp_path / "outside_snap"))     # 在 root 之外
    monkeypatch.setenv("GENERAL_BT_DIR", str(tmp_path / "jobs2"))
    monkeypatch.setenv("GENERAL_BT_SNAPSHOT_ROOT", str(root))
    monkeypatch.delenv("GENERAL_BT_SNAPSHOT_ROOTS", raising=False)
    status, body = run_general_job(_payload(outside))
    assert status == 400, body
    assert "越界" in (body.get("error") or ""), body

# ---------------------------------------------------------------- t143：读时按当前登记重算
def test_direct_get_after_registry_downgrade_is_not_tradable(tmp_path, jobdir):
    """research_ok 跑完 → 登记降级 → **不重提**直接 GET → tradable 不得是 True。

    钉的是「读侧」：runner 只在**重提**时刷新 state，所以不重提的直读必须由
    `store.get_public()` 每次按当前 registry 重算，否则旧结论会冒充新准入。
    """
    snap = T83.make_snapshot(str(tmp_path / "snap"))
    status, body = run_general_job(_payload(snap))
    assert status == 200 and body.get("ok"), body
    job = body["job"]

    first = get_result(job)[1]["result"]
    assert first["tradable"] is True, first.get("tradable")

    # 只改登记，不重提
    reg = Path(os.environ["GENERAL_BT_REGISTRY_PATH"])
    reg.write_text(json.dumps({
        "schema": "general_bt/snapshot_registry/v1",
        "snapshots": {"test_snap": {"purpose": "mechanism_only",
                                    "registered_by": "pytest (t143 downgrade)"},
                      "unknown": {"purpose": "research_ok"}},
    }, ensure_ascii=False), encoding="utf-8")

    st2, view = get_result(job)                      # ← 没有重提，直接读
    assert st2 == 200 and view["status"] == "done", view
    r = view["result"]
    assert r["tradable"] is not True, "降级后直读不得仍为 True：%r" % (r.get("tradable"),)
    assert r["tradable"] is False
    assert r["tradable_reason"] == "purpose_mechanism_only"
    assert r["tradable_purpose"] == "mechanism_only"
    assert r.get("tradable_source") == "current_registry"
