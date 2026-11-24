# -*- coding: utf-8 -*-
"""「数据怎么来」页面的本地托管（白名单单文件，不暴露整个目录）。

portal(8091) 不 serve static 目录（实测 /static/*.html 全 404），
所以单独起一个只服务这一个文件的 handler。

用法：
    python ops/serve_data_lineage.py            # 默认 127.0.0.1:8110
    python ops/serve_data_lineage.py --port 8111

安全边界：只允许 `/`、`/data_lineage.html`、`/healthz` 三个路径，
其余一律 404 —— 不用 http.server 的目录列表，避免把 portal/static 整个摊开。
"""
from __future__ import annotations

import argparse
import json
import socket
import socketserver
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TARGET = REPO / "portal" / "static" / "data_lineage.html"
ALLOWED = {"/", "/data_lineage.html"}


class Handler(BaseHTTPRequestHandler):
    server_version = "DataLineage/1.0"

    def _send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/healthz":
            body = json.dumps({
                "ok": TARGET.exists(),
                "file": str(TARGET),
                "bytes": TARGET.stat().st_size if TARGET.exists() else 0,
                "mtime": (datetime.fromtimestamp(TARGET.stat().st_mtime).isoformat(timespec="seconds")
                          if TARGET.exists() else None),
            }, ensure_ascii=False).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8")
            return
        if path not in ALLOWED:
            self._send(404, b"not found")
            return
        if not TARGET.exists():
            self._send(503, "页面尚未生成：python tools/build_data_lineage.py".encode("utf-8"))
            return
        self._send(200, TARGET.read_bytes())

    do_HEAD = do_GET

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (datetime.now().strftime("%H:%M:%S"), fmt % args))


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8110)
    a = ap.parse_args()
    if not TARGET.exists():
        print("页面尚未生成，先跑： python tools/build_data_lineage.py")
    if not port_free(a.port):
        print("端口 %d 被占用，换一个： --port 8111" % a.port)
        return 2
    srv = Server(("127.0.0.1", a.port), Handler)
    print("serving %s" % TARGET)
    print("open    http://127.0.0.1:%d/" % a.port)
    print("health  http://127.0.0.1:%d/healthz" % a.port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
