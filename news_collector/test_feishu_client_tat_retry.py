# -*- coding: utf-8 -*-
"""D-20261130-002：get_tat 失败重试 + token 失败原因进 push_flow 流水单测。

离线运行：全部 HTTP 走注入的 feishu_client._HTTP_OPEN（W3 判例），
time.sleep 打桩——不发真实请求、不等真实退避。锁死四件事：
  1. get_tat 遇网络失败重试 3 次（共 4 次尝试）后放弃，而非单次即弃，
     每次失败都打 stderr（"get_tat FAIL" 可 grep 计数）；
  2. 中途一次成功即返回并写缓存（瞬断容忍）；缓存命中零网络调用；
  3. 响应体无 token（空响应）同样走重试并留原因；
  4. _openapi_direct_send 在 token 拿不到时把原因带进 why 与 _flow_record
     （push_flow.jsonl 行内 reason 键可见具体原因），openapi_fallback:
     前缀保留（8097 fallback_24h 统计 grep 依赖）。
"""

import json
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
for p in (str(HERE), str(HERE.parent)):  # news_collector + 仓根（push_flow）
    if p not in sys.path:
        sys.path.insert(0, p)

import feishu_client as client  # noqa: E402


class _Resp:
    """context-manager 响应（_HTTP_OPEN mock 用）。"""

    def __init__(self, payload):
        self._b = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self):
        return self._b


def _no_sleep(monkeypatch):
    monkeypatch.setattr(client.time, "sleep", lambda s: None)


def _fresh_cache(monkeypatch):
    monkeypatch.setattr(client, "_TAT_CACHE", {})
    monkeypatch.setattr(client, "_LAST_TAT_ERROR", "")


# ── 改动 1：get_tat 重试 ───────────────────────────────────────
def test_get_tat_retries_3_times_then_gives_up(monkeypatch, capsys):
    """网络持续失败 → 共尝试 4 次（首次+3 次重试）后 return None，非单次即弃。"""
    calls = {"n": 0}

    def always_fail(req, timeout=15):
        calls["n"] += 1
        raise OSError("conn reset")

    monkeypatch.setattr(client, "_HTTP_OPEN", always_fail)
    _fresh_cache(monkeypatch)
    monkeypatch.setattr(client, "load_app_creds", lambda: ("app", "sec"))
    _no_sleep(monkeypatch)

    assert client.get_tat(use_cache=False) is None
    assert calls["n"] == 4  # 首次 + 3 次重试，3 次全失败才放弃
    assert client._LAST_TAT_ERROR == "conn reset"
    err = capsys.readouterr().err
    assert err.count("get_tat FAIL") == 4  # 每次失败都打 stderr（可 grep）


def test_get_tat_succeeds_on_retry_and_caches(monkeypatch):
    """第 2 次尝试成功 → 立即返回并写缓存，不再等后续退避。"""
    calls, toks = {"n": 0}, iter([None, "tok-ok"])  # noqa: E731 首败次成

    def opener(req, timeout=15):
        calls["n"] += 1
        v = next(toks)
        if v is None:
            raise OSError("<urlopen error timed out>")
        return _Resp({"tenant_access_token": v})

    monkeypatch.setattr(client, "_HTTP_OPEN", opener)
    _fresh_cache(monkeypatch)
    monkeypatch.setattr(client, "load_app_creds", lambda: ("app", "sec"))
    _no_sleep(monkeypatch)

    tok = client.get_tat(use_cache=False)
    assert tok == "tok-ok"
    assert calls["n"] == 2  # 首败 + 重试成功，退避 1s 后即恢复
    with client._TAT_LOCK:
        exp, cached = client._TAT_CACHE[("app", "sec")]
    assert cached == "tok-ok" and exp > time.time()


def test_get_tat_cache_hit_skips_network(monkeypatch):
    """缓存有效 → 零网络调用（重试循环不破坏缓存语义）。"""
    monkeypatch.setattr(
        client, "_TAT_CACHE", {("app", "sec"): (time.time() + 999, "cached-tok")}
    )
    calls = {"n": 0}

    def opener(req, timeout=15):
        calls["n"] += 1
        raise AssertionError("缓存命中不应发起网络")

    monkeypatch.setattr(client, "_HTTP_OPEN", opener)
    assert client.get_tat(app_id="app", app_secret="sec") == "cached-tok"
    assert calls["n"] == 0


def test_get_tat_empty_token_body_retries_and_records_reason(monkeypatch):
    """响应体无 tenant_access_token → 视为失败重试并留原因（原单次即弃）。"""
    calls = {"n": 0}

    def empty_body(req, timeout=15):
        calls["n"] += 1
        return _Resp({"code": 0, "msg": "ok"})  # 缺 tenant_access_token 键

    monkeypatch.setattr(client, "_HTTP_OPEN", empty_body)
    _fresh_cache(monkeypatch)
    monkeypatch.setattr(client, "load_app_creds", lambda: ("app", "sec"))
    _no_sleep(monkeypatch)

    assert client.get_tat(use_cache=False) is None
    assert calls["n"] == 4
    assert "no tenant_access_token" in client._LAST_TAT_ERROR


# ── 改动 2：token 失败原因进 why 与流水 ─────────────────────────
def _direct_env(monkeypatch, last_error):
    """直发链路 mock：无 webhook + 降级开 + TAT 拿不到 + 流水 spy。

    直接调 _openapi_direct_send（改动 2 的目标函数）：send_msg 固定传
    flow_record=False（流水由 8097 hub 闸内自管），经它验证不到原因透传。
    """
    monkeypatch.setattr(client, "_LAST_TAT_ERROR", last_error)
    monkeypatch.setattr(client, "get_tat", lambda *a, **kw: None)
    monkeypatch.setattr(client, "_agent_webhook", lambda: "")
    monkeypatch.setattr(client, "agent_webhook_fallback_enabled", lambda: True)
    flow = []
    monkeypatch.setattr(client, "_flow_record", lambda *a, **kw: flow.append((a, kw)))
    return flow


def test_no_tenant_token_why_carries_reason_and_prefix(monkeypatch):
    """token 失败：why 带具体原因、openapi_fallback: 前缀保留、流水收到原因。"""
    flow = _direct_env(monkeypatch, "URLError: <urlopen error timed out>")

    ok, why, mid = client._openapi_direct_send(
        '{"text":"hi"}', "text", "oc_test", "chat_id", kind="selftest",
        flow_record=True,
    )
    assert ok is False and mid is None
    assert why == (
        "openapi_fallback: no tenant token "
        "(URLError: <urlopen error timed out>)"
    )
    assert why.startswith("openapi_fallback:")  # 8097 fallback_24h grep 前缀
    assert flow and flow[0][1]["reason"] == why
    assert flow[0][1]["channel"] == "openapi-fallback"


def test_no_tenant_token_without_reason_keeps_legacy_why(monkeypatch):
    """无原因时 why 与改前完全一致（行为零变化判据）。"""
    flow = _direct_env(monkeypatch, "")

    ok, why, mid = client._openapi_direct_send(
        '{"text":"hi"}', "text", "oc_test", "chat_id", kind="selftest",
        flow_record=True,
    )
    assert ok is False and mid is None
    assert why == "openapi_fallback: no tenant token"
    assert flow[0][1]["reason"] == why


def test_flow_row_contains_reason_key(monkeypatch, tmp_path):
    """push_flow 行内 reason 键（jsonl 真实落盘，三个月后可查原因）。"""
    import push_flow as pf

    flow = tmp_path / "push_flow.jsonl"
    monkeypatch.setattr(pf, "FLOW_PATH", str(flow))
    client._flow_record(
        False,
        "oc_test",
        kind="selftest",
        channel="openapi-fallback",
        reason="openapi_fallback: no tenant token (URLError: timeout)",
    )
    rows = [json.loads(line) for line in flow.read_text(encoding="utf-8").splitlines()]
    assert rows and rows[-1]["ok"] is False
    assert rows[-1]["channel"] == "openapi-fallback"
    assert rows[-1]["reason"] == "openapi_fallback: no tenant token (URLError: timeout)"
