# -*- coding: utf-8 -*-
"""alerts_shadow 在 pythonw（sys.stdout is None）下的响应回归（2026-11-25）。

## 缺陷（今晚最隐蔽的一个）
`alerts_shadow.py` 的 `Handler.log_message` 原实现直接 `sys.stdout.write(...)`。
计划任务用 **`pythonw.exe`** 启动 —— pythonw 是 GUI 子系统，
**`sys.stdout` / `sys.stderr` 均为 None**。于是：

    AttributeError: 'NoneType' object has no attribute 'write'

被 `BaseHTTPRequestHandler` 在 handler 内吞掉 → 连接被直接关闭
→ 客户端看到「**TCP accept 后回 0 字节**」。

## 为什么骗了 4 小时
  · 进程活着（主循环不受 handler 异常影响）
  · 端口 Listen（socket 早绑好了）
  · 守护任务只探「端口能不能 TCP 连上」→ 一路 `probe OK already listening`
  · **用 `python.exe`（控制台）手工跑完全正常** —— 手工验证会误判为好的

实测：8001 从 07:03 起就坏死，直到 11:22 全景体检才发现。

## 本文件守住
  1. `sys.stdout is None` 时 `log_message` **不抛**（核心）
  2. `sys.stdout` 正常时**照常写日志**（不因修 bug 而丢日志）
  3. `sys.stdout.write` 抛异常时也不影响响应（日志失败不能拖垮服务）
  4. 真实 HTTP 往返在 `sys.stdout=None` 下**仍返回 200**（端到端）
"""
import importlib.util
import io
import os
import socket
import sys
import threading
import time

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(REPO, "tools")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

_SRC = os.path.join(TOOLS, "alerts_shadow.py")


def _load():
    spec = importlib.util.spec_from_file_location("as_under_test", _SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def AS():
    return _load()


def _make_handler_instance(AS):
    """构造一个不真正 accept 的 Handler 实例，只为调 log_message。"""
    h = AS.Handler.__new__(AS.Handler)
    return h


# ── 1. 核心：sys.stdout is None 不抛 ────────────────────────────
def test_log_message_survives_stdout_none(AS, monkeypatch):
    """`sys.stdout = None`（pythonw 的真实状态）时 log_message 必须不抛。

    修前：AttributeError: 'NoneType' object has no attribute 'write'
    修后：静默返回
    """
    monkeypatch.setattr(sys, "stdout", None)
    h = _make_handler_instance(AS)
    # 不抛即通过
    h.log_message('"%s" %s %s', "GET /api/health HTTP/1.1", 200, "-")


def test_log_message_survives_stdout_none_with_unusual_fmt(AS, monkeypatch):
    """各种 fmt 参数组合下都不能抛（防止只测了一种格式）。"""
    monkeypatch.setattr(sys, "stdout", None)
    h = _make_handler_instance(AS)
    for fmt, args in [
        ("%s", ("a",)),
        ("%s %s", ("a", "b")),
        ("plain no placeholder", ()),
        ("%d%%", (50,)),
    ]:
        h.log_message(fmt, *args)


# ── 2. sys.stdout 正常时照常写 ─────────────────────────────────
def test_log_message_writes_when_stdout_available(AS, monkeypatch):
    """`sys.stdout` 正常时**必须照常写**（不能因修 bug 而丢日志）。"""
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    h = _make_handler_instance(AS)
    h.log_message('"%s" %s', "GET /x HTTP/1.1", 200)

    out = buf.getvalue()
    assert "GET /x HTTP/1.1" in out, "日志内容应写入 stdout，实际 %r" % out
    assert "200" in out
    assert out.endswith("\n"), "每条日志应以换行结尾"


# ── 3. 写日志本身抛异常也不能拖垮响应 ──────────────────────────
def test_log_message_swallows_write_error(AS, monkeypatch):
    """`sys.stdout.write` 抛异常时也不得向上传播（日志失败 ≠ 服务失败）。"""

    class Boom:
        def write(self, *a, **k):
            raise OSError("disk full")

        def flush(self):
            raise OSError("disk full")

    monkeypatch.setattr(sys, "stdout", Boom())
    h = _make_handler_instance(AS)
    h.log_message("x %s", "y")      # 不抛即通过


# ── 4. 端到端：sys.stdout=None 下真实 HTTP 仍 200 ───────────────
@pytest.fixture
def server(AS):
    """在随机端口起一个真 server。"""
    port_holder = {}

    srv = AS.ThreadingHTTPServer(("127.0.0.1", 0), AS.Handler)
    port_holder["port"] = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    time.sleep(0.6)
    yield port_holder["port"]
    srv.shutdown()
    srv.server_close()


def _tcp_get(port, path, timeout=5):
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    s.sendall(("GET %s HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n" % path).encode())
    chunks = []
    while True:
        d = s.recv(4096)
        if not d:
            break
        chunks.append(d)
    s.close()
    return b"".join(chunks)


def test_http_roundtrip_with_stdout_none(AS, server, monkeypatch):
    """**端到端核心**：把 sys.stdout 换成 None（模拟 pythonw），HTTP 仍须返回 200。

    修前：这个请求会拿到 0 字节（handler 在 log_message 处抛异常，连接被关）。
    """
    monkeypatch.setattr(sys, "stdout", None)
    raw = _tcp_get(server, "/api/health")
    assert raw, "响应不能是 0 字节（修前就是 0 字节）"
    assert b"200" in raw.split(b"\r\n")[0], "状态行应为 200，实际 %r" % raw.split(b"\r\n")[0]
    assert b'"ok": true' in raw.replace(b"\n", b" ") or b'"ok":true' in raw.replace(b" ", b"")


def test_http_roundtrip_normal_stdout(AS, server):
    """对照组：stdout 正常时同样 200（确保修 bug 没改变正常行为）。"""
    raw = _tcp_get(server, "/api/health")
    assert raw
    assert b"200" in raw.split(b"\r\n")[0]


def test_404_also_survives_stdout_none(AS, server, monkeypatch):
    """404 路径也要活（它同样走 log_message）。"""
    monkeypatch.setattr(sys, "stdout", None)
    raw = _tcp_get(server, "/definitely-not-a-route")
    assert raw, "404 响应也不能是 0 字节"
    assert b"404" in raw.split(b"\r\n")[0]
