# -*- coding: utf-8 -*-
"""t97：事件影响入口 API 的真 HTTP 测试（隔离端口 + 临时快照根 + 临时草案目录）。

不打桩 `portal_api.Handler`：真的在本机回环起一个 ThreadingHTTPServer，
因此能同时验到「鉴权/频控闸门」与「路由真的接上」——这是 t96 真浏览器验收的前提。

四条负控（对应任务卡）：
  1. 根外快照：`snapshot_id` 带路径分隔符 / 不在白名单根下 → 400
  2. 缺时点：事件缺 `first_seen_at` → 400（引擎拒绝，不猜默认值）
  3. 非法基准：`benchmark.kind != market_ew` → 400（不静默替换）
  4. 无 token 非 loopback：`X-Portal-Proxy` + 非回环 `X-Real-IP` → 403

另有 B 档两条：`signal_payload` → 400 且零 job；trade 请求体四键严格相等。
"""
from __future__ import annotations

import http.server
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]          # portal/
REPO = ROOT.parent
for p in (str(ROOT), str(REPO), str(REPO / "quant_backtest")):
    if p not in sys.path:
        sys.path.insert(0, p)


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    """合成快照根 + 草案目录 + 真起一个隔离端口的 portal。"""
    tmp = tmp_path_factory.mktemp("event_impact_api")
    snap_root = tmp / "snaps"
    snap_root.mkdir()
    snap = snap_root / "S1"

    from event_impact.fixture import make_events, make_snapshot, trading_days

    make_snapshot(str(snap))
    days = trading_days(130, start="20250102")
    events = make_events(days)

    # t139：所有相关环境变量**保存后恢复**（原来直接写 os.environ，会泄漏到同进程后续用例，
    # 表现为「读仓内 registry 的用例莫名其妙 KeyError」）。
    _KEYS = ("GENERAL_BT_SNAPSHOT_ROOT", "GENERAL_BT_SNAPSHOT_ROOTS",
             "EVENT_IMPACT_DRAFT_DIR", "GENERAL_BT_DIR", "GENERAL_BT_REGISTRY_PATH")
    _saved = {k: os.environ.get(k) for k in _KEYS}
    os.environ["GENERAL_BT_SNAPSHOT_ROOT"] = str(snap_root)
    os.environ["EVENT_IMPACT_DRAFT_DIR"] = str(tmp / "drafts")
    # t139：**必须**把 job 账本隔离到 tmp，否则测试会往生产 `portal/data/general_bt_jobs`
    # 写 job state（已积累 28 个 S1），而它们引用的 snapshot_dir 是 pytest 临时目录、
    # 跑完即删 ⇒ 那些历史 replay 本来就不可执行，与新登记门无关。
    os.environ["GENERAL_BT_DIR"] = str(tmp / "jobs")
    # t139：事件入口也走快照登记准入 —— 为合成快照写**临时登记**（不碰生产 registry.json）
    reg = tmp / "registry.json"
    import json as _json
    reg.write_text(_json.dumps({"schema": "general_bt/snapshot_registry/v1",
                                "snapshots": {"S1": {"purpose": "research_ok",
                                                     "registered_by": "pytest fixture (t139)"}}},
                               ensure_ascii=False), encoding="utf-8")
    os.environ["GENERAL_BT_REGISTRY_PATH"] = str(reg)

    import portal_api

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), portal_api.Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield {"base": "http://127.0.0.1:%d" % port, "snap": str(snap),
           "snap_root": str(snap_root), "events": events, "asof": "20250630",
           "registry": str(reg), "drafts": str(tmp / "drafts"),
           "jobs": str(tmp / "jobs")}
    srv.shutdown()
    srv.server_close()
    for k, v in _saved.items():           # t139：还原，避免污染后续用例
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


_PEER_SEQ = [0]


def _req(url, payload=None, headers=None, method=None):
    """真 HTTP 请求。

    **限流桶隔离**：写端点频控按 `X-Real-IP or client_address` 计数（portal_api.py），
    同一回环 peer 连发会被 429 挡在契约守卫之前——那会让负控「没触达守卫却看着像通过」。
    这里给每个请求一个不同的 `X-Real-IP`（只影响计数桶；不带 X-Portal-Proxy 时
    `_is_local_req` 仍按 TCP peer 判本机，鉴权语义不变），**不 mock 限流器**。
    """
    data = None
    hdrs = dict(headers or {})
    if "X-Real-IP" not in hdrs and "X-Portal-Proxy" not in hdrs:
        _PEER_SEQ[0] += 1
        hdrs["X-Real-IP"] = "10.250.0.%d" % (_PEER_SEQ[0] % 250 + 1)
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs,
                                 method=method or ("POST" if data else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, raw
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def _j(raw):
    try:
        return json.loads(raw)
    except Exception:
        return {}


# ------------------------------------------------------------------ 正控
def test_study_returns_event_impact_study_v1(env):
    st, raw = _req(env["base"] + "/api/event_impact/study",
                   {"snapshot_id": "S1", "events": env["events"], "asof": env["asof"], "params": {"d0": "20250102", "d1": "20250630"}})
    assert st == 200, raw[:400]
    body = _j(raw)
    assert body["schema"] == "event_impact/study/v1"
    assert body["ok"] is True
    # 内层仍是被调引擎的原 schema，不被改写
    assert body["result"]["schema"] == "event_study/result/v1"
    assert body["request"]["asof"] == env["asof"]
    assert body["snapshot"]["sha256"]


def test_signal_draft_issues_server_draft_id(env):
    st, raw = _req(env["base"] + "/api/event_impact/signal_draft",
                   {"snapshot_id": "S1", "events": env["events"], "asof": env["asof"], "params": {"d0": "20250102", "d1": "20250630"}})
    assert st == 200, raw[:400]
    d = _j(raw)["draft"]
    assert d["draft_id"].startswith("d_"), d
    assert d["schema"] == "event_signal/v1"
    assert "signals" in d and "rejected" in d


def test_trade_with_server_draft_id_returns_job(env):
    st, raw = _req(env["base"] + "/api/event_impact/signal_draft",
                   {"snapshot_id": "S1", "events": env["events"], "asof": env["asof"], "params": {"d0": "20250102", "d1": "20250630"}})
    draft = _j(raw)["draft"]
    st, raw = _req(env["base"] + "/api/event_impact/trade",
                   {"draft_id": draft["draft_id"], "manual_review": True,
                    "snapshot_id": "S1", "timing_policy": "strict_close"})
    assert st == 200, raw[:600]
    body = _j(raw)
    assert body["ok"] is True and body.get("job"), body
    assert body["schema"] == "event_impact/trade/v1"

    st, raw = _req(env["base"] + "/api/event_impact/result?job=" + body["job"])
    assert st == 200, raw[:400]
    got = _j(raw)
    assert got["schema"] == "event_impact/trade/v1"
    assert got["binding"]["base_job"] and got["binding"]["event_hash"]
    assert got["result"]["event_trades"], "事件 job 必须带逐事件成交"
    assert got["result"]["coverage"]["n_tradable"] >= 1


def test_page_is_served(env):
    st, raw = _req(env["base"] + "/event-impact")
    assert st == 200
    assert "<html" in raw.lower()


# ------------------------------------------------------- B 档：客户端信号
def test_trade_rejects_client_signal_payload(env):
    st, raw = _req(env["base"] + "/api/event_impact/trade",
                   {"draft_id": "d_x", "manual_review": True, "snapshot_id": "S1",
                    "timing_policy": "strict_close", "signal_payload": {"signals": []}})
    assert st == 400, raw[:300]
    b = _j(raw)
    assert b["error_code"] == "client_payload_not_accepted"
    assert not b.get("job"), "拒绝时不得落 job"


def test_trade_requires_exact_four_keys(env):
    st, raw = _req(env["base"] + "/api/event_impact/trade",
                   {"draft_id": "d_x", "manual_review": True, "snapshot_id": "S1"})
    assert st == 400 and _j(raw)["ok"] is False


def test_trade_rejects_forged_draft_id(env):
    st, raw = _req(env["base"] + "/api/event_impact/trade",
                   {"draft_id": "d_does_not_exist", "manual_review": True,
                    "snapshot_id": "S1", "timing_policy": "strict_close"})
    assert st == 400, raw[:300]
    assert _j(raw)["error_code"] == "bad_draft_id"


def test_trade_requires_manual_review_true(env):
    st, raw = _req(env["base"] + "/api/event_impact/trade",
                   {"draft_id": "d_x", "manual_review": False,
                    "snapshot_id": "S1", "timing_policy": "strict_close"})
    assert st == 400 and _j(raw)["error_code"] == "manual_review_required"


# ------------------------------------------------------------- 四条负控
def test_negative_snapshot_outside_root(env):
    for bad in ("../etc", "..", "/etc", "a/b"):
        st, raw = _req(env["base"] + "/api/event_impact/study",
                       {"snapshot_id": bad, "events": env["events"], "asof": env["asof"]})
        assert st == 400, "%r 未被拒：%s" % (bad, raw[:200])


def test_negative_missing_first_seen_at(env):
    ev = [{"event_id": "X1", "symbol": "600000.SH", "event_date": "20250103"}]
    st, raw = _req(env["base"] + "/api/event_impact/study",
                   {"snapshot_id": "S1", "events": ev, "asof": env["asof"]})
    assert st == 400, raw[:300]
    assert _j(raw).get("ok") is False


def test_negative_invalid_benchmark(env):
    st, raw = _req(env["base"] + "/api/event_impact/study",
                   {"snapshot_id": "S1", "events": env["events"], "asof": env["asof"],
                    "benchmark": {"kind": "csi300"}})
    assert st == 400, raw[:300]
    assert "market_ew" in _j(raw).get("error", "")


def test_negative_no_token_from_non_loopback(env):
    """回环 TCP + 伪造反代头：按 `_is_local_req` 判为非本机 ⇒ 必须带 token，否则 403。"""
    st, raw = _req(env["base"] + "/api/event_impact/study",
                   {"snapshot_id": "S1", "events": env["events"], "asof": env["asof"], "params": {"d0": "20250102", "d1": "20250630"}},
                   headers={"X-Portal-Proxy": "1", "X-Real-IP": "10.1.2.3"})
    assert st == 403, raw[:300]
    assert "X-Portal-Token" in raw


def test_plain_base_job_is_not_an_event_job(env):
    """负控：general_bt 的普通 job 不得经事件 result 查回。

    这里用的是事件 trade 真实产生的 `result.base_job`（一个货真价实的 general_bt job）：
    它没有被事件入口登记 ⇒ 事件 result 必须 404 `not_an_event_job`。
    这条挡住「把普通回测结果当事件交易展示」。
    """
    st, raw = _req(env["base"] + "/api/event_impact/signal_draft",
                   {"snapshot_id": "S1", "events": env["events"], "asof": env["asof"],
                    "params": {"d0": "20250102", "d1": "20250630"}})
    assert st == 200, raw[:300]
    draft = _j(raw)["draft"]
    st, raw = _req(env["base"] + "/api/event_impact/trade",
                   {"draft_id": draft["draft_id"], "manual_review": True,
                    "snapshot_id": "S1", "timing_policy": "strict_close"})
    assert st == 200, raw[:400]
    base_job = _j(raw)["result"]["base_job"]
    assert base_job, "事件 trade 必须带 base_job（底层 general_bt job）"

    st, raw = _req(env["base"] + "/api/event_impact/result?job=" + base_job)
    assert st == 404, "普通 general_bt job 被当事件报告返回了：%s" % raw[:300]
    assert _j(raw)["error_code"] == "not_an_event_job"

def _count(d):
    return len(os.listdir(d)) if os.path.isdir(d) else 0


def test_registry_sha_mismatch_rejects_before_any_job_or_draft(env):
    """t141 R2：登记声明 sha 与快照实测不符 → 事件入口 400，且 job/draft **零新增**。

    与 general_bt.runner 同口径（存在性 + sha 一致性两档都在落盘前）。
    """
    import json as _json

    reg = env["registry"]
    doc = _json.load(open(reg, encoding="utf-8"))
    doc["snapshots"]["S1"]["sha256"] = "0" * 64          # 故意写错
    open(reg, "w", encoding="utf-8").write(_json.dumps(doc, ensure_ascii=False))

    drafts_before, jobs_before = _count(env["drafts"]), _count(env["jobs"])
    for path in ("/api/event_impact/study", "/api/event_impact/signal_draft"):
        st, raw = _req(env["base"] + path,
                       {"snapshot_id": "S1", "events": env["events"], "asof": env["asof"],
                        "params": {"d0": "20250102", "d1": "20250630"}})
        assert st == 400, "%s 应 400：%s" % (path, raw[:300])
        assert "snapshot_registry_sha_mismatch" in raw, raw[:400]
    assert _count(env["drafts"]) == drafts_before, "失败不得新增草案"
    assert _count(env["jobs"]) == jobs_before, "失败不得新增 job"
