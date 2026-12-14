# -*- coding: utf-8 -*-
"""t121（P1-4）：门表「四路由 200」不能区分「鉴权生效」与「loopback 豁免」。

本测试给正反两向读数：
  反向 ① 非 loopback + 无 token → 拦（403 / _check_portal_token False）
  反向 ② 非 loopback + 错 token → 拦
  正向 ③ 非 loopback + 正确 token → 放行
  正向 ④ loopback + 无 token → 放行（现行为，默认不破坏生产）
  另加 ⑤ loopback + `PORTAL_LOOPBACK_EXEMPT=0` → 拦（证明开关真的关得掉豁免）
       ⑥ 经反代（X-Portal-Proxy）+ 非回环 X-Real-IP → 按非本机处理

两层：
  - 单元层：合成 handler（`client_address` 可控），直接调 `_check_portal_token`；
  - HTTP 层：隔离 `ThreadingHTTPServer`（端口 0，**不碰生产 8091**），真发请求看 403。

**不 mock 鉴权之外的东西**：菜鸟 OAuth 用桩（避免测试发真实网络请求），
token 比较、`_is_local_req`、路由闸门全是真的。
"""
from __future__ import annotations

import http.server
import json
import os
import sys
import threading
import types
import urllib.error
import urllib.request

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.path.dirname(HERE)
if PORTAL not in sys.path:
    sys.path.insert(0, PORTAL)

import portal_api  # noqa: E402

TOKEN = portal_api._PORTAL_TOKEN
GATE_PATH = "/api/general_bt/submit"


def _stub_cainiao(monkeypatch):
    """菜鸟 OAuth 远程校验打桩：一律未通过（否则测试会走网络，慢且不确定）。"""
    mod = types.ModuleType("cainiao_auth")
    mod.verify_request = lambda headers, ip, token: types.SimpleNamespace(ok=False)
    monkeypatch.setitem(sys.modules, "cainiao_auth", mod)


def _fake_handler(peer, extra_headers=None):
    """合成 handler：只提供 `_check_portal_token` 需要的两个属性。"""
    h = portal_api.Handler.__new__(portal_api.Handler)
    h.client_address = (peer, 54321)
    h.headers = dict(extra_headers or {})
    return h


# ------------------------------------------------------------------ 配置项
def test_loopback_exempt_default_is_on():
    """默认值必须与改造前一致：豁免开着，否则会打挂生产。"""
    assert portal_api.PORTAL_LOOPBACK_EXEMPT_ENV == "PORTAL_LOOPBACK_EXEMPT"
    assert portal_api.loopback_exempt_enabled() is True


@pytest.mark.parametrize("value,expected", [
    ("0", False), ("false", False), ("No", False), ("off", False),
    ("1", True), ("true", True), ("", True), ("yes", True),
])
def test_loopback_exempt_switch(monkeypatch, value, expected):
    monkeypatch.setenv(portal_api.PORTAL_LOOPBACK_EXEMPT_ENV, value)
    assert portal_api.loopback_exempt_enabled() is expected


# ------------------------------------------------------------------ 单元层四格
def test_cell1_non_loopback_without_token_is_denied(monkeypatch):
    _stub_cainiao(monkeypatch)
    monkeypatch.delenv(portal_api.PORTAL_LOOPBACK_EXEMPT_ENV, raising=False)
    assert _fake_handler("10.0.0.5")._check_portal_token() is False


def test_cell2_non_loopback_with_wrong_token_is_denied(monkeypatch):
    _stub_cainiao(monkeypatch)
    monkeypatch.delenv(portal_api.PORTAL_LOOPBACK_EXEMPT_ENV, raising=False)
    h = _fake_handler("10.0.0.5", {"X-Portal-Token": "wrong-token"})
    assert h._check_portal_token() is False


def test_cell3_non_loopback_with_correct_token_passes(monkeypatch):
    _stub_cainiao(monkeypatch)
    monkeypatch.delenv(portal_api.PORTAL_LOOPBACK_EXEMPT_ENV, raising=False)
    h = _fake_handler("10.0.0.5", {"X-Portal-Token": TOKEN})
    assert h._check_portal_token() is True


def test_cell4_loopback_without_token_passes_by_default(monkeypatch):
    _stub_cainiao(monkeypatch)
    monkeypatch.delenv(portal_api.PORTAL_LOOPBACK_EXEMPT_ENV, raising=False)
    assert _fake_handler("127.0.0.1")._check_portal_token() is True


def test_cell5_loopback_denied_when_exempt_switched_off(monkeypatch):
    """把豁免关掉后，同一个 loopback 请求必须被拦 —— 证明 ④ 的 200 真来自豁免。"""
    _stub_cainiao(monkeypatch)
    monkeypatch.setenv(portal_api.PORTAL_LOOPBACK_EXEMPT_ENV, "0")
    assert _fake_handler("127.0.0.1")._check_portal_token() is False


def test_cell6_reverse_proxy_from_lan_is_not_local(monkeypatch):
    """TCP peer 是回环但经反代、X-Real-IP 非回环 → 按非本机处理。"""
    _stub_cainiao(monkeypatch)
    monkeypatch.delenv(portal_api.PORTAL_LOOPBACK_EXEMPT_ENV, raising=False)
    h = _fake_handler("127.0.0.1", {"X-Portal-Proxy": "1", "X-Real-IP": "203.0.113.9"})
    assert h._check_portal_token() is False


# ------------------------------------------------------------------ HTTP 层（隔离端口）
@pytest.fixture()
def base_url():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), portal_api.Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        yield "http://127.0.0.1:%d" % port
    finally:
        srv.shutdown()
        srv.server_close()


def _post(url, headers):
    req = urllib.request.Request(url + GATE_PATH, data=b"{}", method="POST",
                                 headers=dict(headers, **{"Content-Type": "application/json"}))
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def test_gate_path_is_registered():
    """门只有在 _MUTATION_POSTS 里才生效——路径选错整条测试就是假绿。"""
    assert GATE_PATH in portal_api._MUTATION_POSTS


def test_http_non_loopback_without_token_is_403(base_url, monkeypatch):
    _stub_cainiao(monkeypatch)
    monkeypatch.delenv(portal_api.PORTAL_LOOPBACK_EXEMPT_ENV, raising=False)
    code, body = _post(base_url, {"X-Portal-Proxy": "1", "X-Real-IP": "203.0.113.9"})
    assert code == 403, (code, body[:200])
    assert "X-Portal-Token" in body or "forbidden" in body.lower()


def test_http_non_loopback_with_wrong_token_is_403(base_url, monkeypatch):
    _stub_cainiao(monkeypatch)
    monkeypatch.delenv(portal_api.PORTAL_LOOPBACK_EXEMPT_ENV, raising=False)
    code, body = _post(base_url, {"X-Portal-Proxy": "1", "X-Real-IP": "203.0.113.10",
                                  "X-Portal-Token": "not-the-token"})
    assert code == 403, (code, body[:200])


def test_http_non_loopback_with_correct_token_passes_gate(base_url, monkeypatch):
    """带对 token 不应再看到 403（后续可能是 400/500：业务层拒，不是鉴权拒）。"""
    _stub_cainiao(monkeypatch)
    monkeypatch.delenv(portal_api.PORTAL_LOOPBACK_EXEMPT_ENV, raising=False)
    code, body = _post(base_url, {"X-Portal-Proxy": "1", "X-Real-IP": "203.0.113.11",
                                  "X-Portal-Token": TOKEN})
    assert code != 403, (code, body[:200])


def test_http_loopback_without_token_passes_gate(base_url, monkeypatch):
    _stub_cainiao(monkeypatch)
    monkeypatch.delenv(portal_api.PORTAL_LOOPBACK_EXEMPT_ENV, raising=False)
    code, body = _post(base_url, {})
    assert code != 403, (code, body[:200])


def test_http_loopback_without_token_is_403_when_exempt_off(base_url, monkeypatch):
    _stub_cainiao(monkeypatch)
    monkeypatch.setenv(portal_api.PORTAL_LOOPBACK_EXEMPT_ENV, "0")
    code, body = _post(base_url, {})
    assert code == 403, (code, body[:200])
