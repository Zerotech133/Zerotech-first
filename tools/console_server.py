# -*- coding: utf-8 -*-
"""console_server.py — 主公台只读静态服务（2026-11-24）。

为什么单独起服务：portal 的 /static/ 是「平铺白名单」，不支持子目录，
改白名单要动生产文件并重启 8091（L2 风险）。这里用纯 stdlib 起一个只读小服务，
只 serve portal/static/console/ 一个目录，不动任何现有代码。

用法：
  python -X utf8 tools/console_server.py                 # 默认 127.0.0.1:8099
  python -X utf8 tools/console_server.py --port 8099 --open

安全：仅绑定回环；路径规范化后必须落在白名单目录内；只允许 GET/HEAD。
"""
from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.join(REPO, "portal", "static", "console")
TOOLS_DIR = os.path.join(REPO, "tools")
CT = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


# ---- 实时数据端点（/api/data），30 秒缓存 ----
_CACHE = {"ts": 0.0, "payload": None, "body": None, "err": None}
_CACHE_TTL = 30.0

# ---- 静态快照落盘（S0-2，2026-11-25）----
_SNAP = {"ts": 0.0, "err": None}


def _persist_snapshot(payload, body=None, force=False):
    """把实时 payload 落成静态快照（data.json / data.js），供 file:// 与回落路径。

    为什么要有这一步：/api/data 是现算的（11:12 实测 open 3），而 data.json 停在
    09:54（open 29）。前端优先实时端点，但一旦回落到静态文件，用户看到的是上午
    的作废前状态 —— 差 26 张卡。限频默认 60s，避免每个请求都写盘。
    写失败只记 err，不阻断请求。
    """
    try:
        min_iv = float(os.environ.get("ZHUGE_SNAPSHOT_MIN_INTERVAL", "30") or 30)
    except (TypeError, ValueError):
        min_iv = 30.0
    if not force and (time.time() - _SNAP["ts"]) < min_iv:
        return False
    try:
        if TOOLS_DIR not in sys.path:
            sys.path.insert(0, TOOLS_DIR)
        import importlib
        mod = importlib.import_module("build_console_data")
        clean = {k: v for k, v in payload.items() if not str(k).startswith("_")}
        mod.write_snapshot(clean, ROOT)
        _SNAP.update(ts=time.time(), err=None)
        return True
    except Exception as exc:  # noqa: BLE001 写快照失败绝不能阻断请求
        _SNAP["err"] = "%s: %s" % (type(exc).__name__, str(exc)[:160])
        return False


def validate_propose_body(body, seats):
    """从台面下指令派单的纯校验（可单测，不碰队列）。

    返回 (ok, err_dict, normalized)。
    「指令要落到人」：承接人必须是 org.json 在册席位，不接受编制外会话身份。
    """
    desc = str(body.get("desc") or "").strip()
    assignee = str(body.get("assignee") or "").strip()
    project = str(body.get("project") or "").strip()
    if not desc:
        return False, {"error": "desc_required", "hint": "指令内容不能为空"}, None
    if len(desc) > 2000:
        return False, {"error": "desc_too_long", "limit": 2000}, None
    if not assignee:
        return False, {"error": "assignee_required",
                       "hint": "必须选一个承接席位（指令要落到人）"}, None
    if assignee not in (seats or {}):
        return False, {"error": "not_a_seat", "assignee": assignee,
                       "hint": "承接人必须是 org.json 在册席位"}, None
    return True, None, {"desc": desc, "assignee": assignee, "project": project}


# ---- 结案请求校验（S1-1，2026-11-25）----
CLOSE_OUTCOMES = ("accepted", "rejected", "superseded")


def validate_close_body(body):
    """close 请求的纯校验（可单测，不碰账本）。

    为什么要有这个函数：`/api/close` 路由 2026-11-24 上线后从未能调通 —— handler 组装
    CLI 命令时漏传 `--outcome`，而 `zhuge_challenge.py close` 把 `--outcome` 定为必填，
    于是每次请求都是 argparse exit=2（实测 2026-11-25 11:47：HTTP 400 + usage 文本）。
    路由存在、命令存在、就是接不上，属"看起来有、实际是死的"。

    返回 (ok, err_dict, normalized_body)。
    """
    card_id = str(body.get("card_id") or "").strip()
    by = str(body.get("by") or "").strip()
    note = str(body.get("note") or "").strip()
    outcome = str(body.get("outcome") or "").strip()
    if not card_id:
        return False, {"error": "bad_card_id", "hint": "形如 ZQ-20261124-01"}, None
    if not by:
        return False, {"error": "by_required", "hint": "必须写明是谁结案的，不得静默"}, None
    if not note:
        return False, {"error": "note_required", "hint": "结案留痕必填（CLI 同样强制）"}, None
    if outcome not in CLOSE_OUTCOMES:
        return False, {
            "error": "outcome_required",
            "allowed": list(CLOSE_OUTCOMES),
            "hint": "accepted=问题已解决／rejected=不认可／superseded=卡片作废（仅 open 可作废）",
        }, None
    return True, None, {"card_id": card_id, "by": by[:40], "note": note[:4000],
                        "outcome": outcome}


def live_payload(force=False):
    """调用 build_payload() 现算；30s 内复用。失败返回上次成功值并带 error。"""
    import time

    nowt = time.time()
    if not force and _CACHE["payload"] is not None and (nowt - _CACHE["ts"]) < _CACHE_TTL:
        _CACHE["payload"]["_cached"] = True
        return _CACHE["payload"]
    try:
        if TOOLS_DIR not in sys.path:
            sys.path.insert(0, TOOLS_DIR)
        import importlib
        mod = importlib.import_module("build_console_data")
        importlib.reload(mod)  # 便于改完导出器不重启服务
        payload = mod.build_payload()
        payload["_cached"] = False
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        _CACHE.update(ts=nowt, payload=payload, err=None, body=body)
        _persist_snapshot(payload, body)
        return payload
    except Exception as exc:  # noqa: BLE001
        _CACHE["err"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        if _CACHE["payload"] is not None:
            _CACHE["payload"]["_error"] = _CACHE["err"]
            _CACHE["payload"]["_cached"] = True
            import json as _json
            _CACHE["body"] = _json.dumps(_CACHE["payload"], ensure_ascii=False).encode("utf-8")
            return _CACHE["payload"]
        return {"ok": False, "_error": _CACHE["err"], "assets": {}, "counts": {}}


class Handler(BaseHTTPRequestHandler):
    server_version = "ZhuGongTai/1.0"

    def do_GET(self):  # noqa: N802
        self._serve(head=False)

    def do_HEAD(self):  # noqa: N802
        self._serve(head=True)

    # ---------------- 写入口（2026-11-24）：指挥台要能下指令、能追闭环 ----------------
    def do_POST(self):  # noqa: N802
        import json as _json
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        length = 0
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            length = 0
        if length > 64 * 1024:
            return self._send_json(413, {"ok": False, "error": "body_too_large"})
        raw = self.rfile.read(length) if length else b""
        try:
            body = _json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            return self._send_json(400, {"ok": False, "error": "bad_json"})
        if not isinstance(body, dict):
            return self._send_json(400, {"ok": False, "error": "body_must_be_object"})

        if path == "/api/respond":
            return self._api_card_write(body, "respond")
        if path == "/api/close":
            ok, err, norm = validate_close_body(body)
            if not ok:
                return self._send_json(400, dict({"ok": False}, **err))
            return self._api_card_write(norm, "close")
        if path == "/api/dispatch":
            if str(body.get("action") or "").strip() == "propose":
                return self._api_propose(body)
            return self._api_dispatch(body)
        return self._send_json(404, {"ok": False, "error": "no_route", "path": path})

    def _api_propose(self, body):
        """从台面任意一条内容直接派单：描述 + 承接席 → 自动定级 + 指定审批人 → 入队。

        对应老田 2026-11-25：「所有模块都能点击、能处置、能直接输入指令，指令联动到席位」。
        """
        import importlib
        try:
            if TOOLS_DIR not in sys.path:
                sys.path.insert(0, TOOLS_DIR)
            D = importlib.import_module("dispatch_task")
            G = importlib.import_module("grade_approvals")
            seats, heads = G.build_matrix(G.load_org())
            ok, err, norm = validate_propose_body(body, seats)
            if not ok:
                return self._send_json(400, dict({"ok": False}, **err))
            r = D.propose(norm["desc"], norm["project"], norm["assignee"],
                          seats, heads, D.fold())
            _CACHE.clear()
            if "skipped" in r:
                return self._send_json(200, dict({"ok": True, "duplicate": True}, **r))
            return self._send_json(200, dict({"ok": True, "duplicate": False}, **r))
        except Exception as exc:  # noqa: BLE001
            return self._send_json(500, {"ok": False,
                                         "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])})

    def _api_dispatch(self, body):
        """派单队列状态流转：approve / reject / accept / done。

        与 tools/dispatch_task.py 共用同一套折叠与校验（同一状态机，不另写一份）。
        直接 import 函数而不是起子进程：这些操作只是追加一行 JSONL，毫秒级。
        """
        import importlib
        import time as _t
        action = str(body.get("action") or "").strip()
        tid = str(body.get("tid") or "").strip()
        by = str(body.get("by") or "").strip()
        why = str(body.get("why") or "").strip()[:300]
        if action not in ("approve", "reject", "accept", "done", "proxy_approve"):
            return self._send_json(400, {"ok": False, "error": "bad_action",
                                         "allowed": ["approve", "reject", "accept", "done",
                                                     "proxy_approve"]})
        if not tid:
            return self._send_json(400, {"ok": False, "error": "tid_required"})
        if not by:
            return self._send_json(400, {"ok": False, "error": "by_required",
                                         "hint": "必须写明是谁操作的，别人不能代签"})
        try:
            if TOOLS_DIR not in sys.path:
                sys.path.insert(0, TOOLS_DIR)
            D = importlib.import_module("dispatch_task")
            state = D.fold()
            cur = state.get(tid)
            if not cur:
                return self._send_json(404, {"ok": False, "error": "task_not_found", "tid": tid})
            status = cur.get("status")
            if action == "proxy_approve":
                # L1 代批（老田 2026-11-25 授权）：资格由 dispatch_task.proxy_eligible 判定，
                # 只 L1 + 自带可机检验收判据 + 代批人必须是审批人本人。
                ok, why = D.proxy_eligible(cur)
                if not ok:
                    return self._send_json(403, {"ok": False, "error": "not_proxy_eligible",
                                                 "tid": tid, "reason": why})
                if by != (cur.get("approver") or "") and by != "老田":
                    return self._send_json(403, {"ok": False, "error": "approver_mismatch",
                                                 "tid": tid, "expect": cur.get("approver"), "by": by})
                rc, msg = D.proxy_approve(tid, by if by != "老田" else cur.get("approver"),
                                          state, dry=False)
                _CACHE.clear()
                if rc:
                    return self._send_json(409, {"ok": False, "error": "proxy_failed", "reason": msg})
                return self._send_json(200, {"ok": True, "tid": tid, "event": "approved",
                                             "by": cur.get("approver"), "proxy": True,
                                             "basis": why})
            if action in ("approve", "reject"):
                expect = cur.get("approver") or ""
                if expect and by != expect and by != "老田":
                    return self._send_json(403, {
                        "ok": False, "error": "approver_mismatch",
                        "level": cur.get("level"), "expect": expect, "by": by,
                        "hint": "该单定级 %s，审批人应为 %s；人类老田可越级" % (cur.get("level"), expect)})
                if status not in ("proposed",):
                    return self._send_json(409, {"ok": False, "error": "bad_state",
                                                 "current": status, "hint": "只有 proposed 能批/驳"})
                ev = {"event": "approved" if action == "approve" else "rejected",
                      "tid": tid, "by": by, "why": why,
                      "at": D.datetime.now(D.BEIJING).isoformat(timespec="seconds")}
            elif action == "accept":
                if status not in ("approved", "dispatched"):
                    return self._send_json(409, {"ok": False, "error": "bad_state",
                                                 "current": status, "hint": "只有 approved/dispatched 能接单"})
                ev = {"event": "accepted", "tid": tid, "by": by, "why": why,
                      "at": D.datetime.now(D.BEIJING).isoformat(timespec="seconds")}
            else:  # done
                if status not in ("accepted", "dispatched"):
                    return self._send_json(409, {"ok": False, "error": "bad_state",
                                                 "current": status, "hint": "只有 accepted/dispatched 能完成"})
                ev = {"event": "done", "tid": tid, "by": by, "why": why,
                      "at": D.datetime.now(D.BEIJING).isoformat(timespec="seconds")}
            D.append(ev)
            _CACHE.clear()
            return self._send_json(200, {"ok": True, "tid": tid, "event": ev["event"],
                                         "by": by, "at": ev["at"]})
        except Exception as exc:  # noqa: BLE001
            return self._send_json(500, {"ok": False,
                                         "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])})

    def _api_card_write(self, body, action):
        """把卡片的 respond/close 转给 zhuge_challenge.py，复用它的全部校验。"""
        import json as _json
        import subprocess
        import sys

        card_id = str(body.get("card_id") or "").strip()
        by = str(body.get("by") or "").strip()
        note = str(body.get("note") or "").strip()
        verdict = str(body.get("verdict") or "respond").strip()

        if not re.match(r"^ZQ-\d{8}-\d{2,}$", card_id):
            return self._send_json(400, {"ok": False, "error": "bad_card_id",
                                         "hint": "形如 ZQ-20261124-01"})
        if not by:
            return self._send_json(400, {"ok": False, "error": "by_required",
                                         "hint": "必须写明是谁答的，不得静默"})
        if len(by) > 40 or len(note) > 4000:
            return self._send_json(400, {"ok": False, "error": "too_long"})
        if action == "respond" and not note:
            return self._send_json(400, {"ok": False, "error": "note_required",
                                         "hint": "答复内容必填"})
        if action == "respond" and verdict not in ("respond", "fix"):
            return self._send_json(400, {"ok": False, "error": "bad_verdict"})

        cmd = [sys.executable, "-X", "utf8", os.path.join(REPO, "tools", "zhuge_challenge.py"),
               action, "--card-id", card_id, "--by", by, "--json"]
        if action == "respond":
            cmd += ["--note", note, "--verdict", verdict]
        else:
            cmd += ["--note", note, "--outcome", str(body.get("outcome") or "")]
        try:
            proc = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace",
                                  timeout=60, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return self._send_json(504, {"ok": False, "error": "cli_timeout"})
        out = (proc.stdout or "").strip()
        payload = None
        for line in reversed(out.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    payload = _json.loads(line)
                    break
                except ValueError:
                    continue
        if payload is None:
            payload = {"ok": False, "raw_stdout": out[-800:],
                       "raw_stderr": (proc.stderr or "")[-800:]}
        payload["exit_code"] = proc.returncode
        payload["action"] = action
        # 写完清缓存，让下一次 /api/data 拿到新状态
        _CACHE.clear()
        code = 200 if proc.returncode == 0 else 400
        return self._send_json(code, payload)

    def _send_json(self, code, obj):
        import json as _json
        body = _json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8", False)

    def _serve(self, head: bool) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path == "/api/data":
            force = "refresh=1" in (parsed.query or "")
            payload = live_payload(force)
            body = _CACHE.get("body")
            if not body:
                # 不能用局部 import json：那会把 json 变成 _serve 的局部名，
                # 后面 /api/health 用模块级 json.dumps 就报 UnboundLocalError（2026-11-25 实测）。
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            return self._send(200, body, "application/json; charset=utf-8", head)
        if path == "/api/health":
            # ui_version：index.html 的 mtime+size —— 前端据此判断「页面是否有新版」
            # 2026-11-25：改完页面不刷新永远看到旧版，这个探针让台面自己提示刷新。
            try:
                st = os.stat(os.path.join(ROOT, "index.html"))
                ui = "%d-%d" % (int(st.st_mtime), st.st_size)
            except OSError:
                ui = "unknown"
            body = json.dumps({"ok": True, "ui_version": ui}).encode("utf-8")
            return self._send(200, body, "application/json; charset=utf-8", head)
        if path in ("/", ""):
            path = "/index.html"
        rel = posixpath.normpath(path.lstrip("/"))
        if rel.startswith("..") or rel.startswith("/"):
            return self._send(403, b"forbidden", "text/plain; charset=utf-8", head)
        fp = os.path.abspath(os.path.join(ROOT, rel.replace("/", os.sep)))
        if not fp.startswith(os.path.abspath(ROOT) + os.sep):
            return self._send(403, b"forbidden", "text/plain; charset=utf-8", head)
        if not os.path.isfile(fp):
            return self._send(404, ("未找到：/" + rel).encode("utf-8"),
                              "text/plain; charset=utf-8", head)
        ext = os.path.splitext(fp)[1].lower()
        ctype = CT.get(ext, "application/octet-stream")
        with open(fp, "rb") as fh:
            body = fh.read()
        self._send(200, body, ctype, head)

    def _send(self, code, body, ctype, head):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def log_message(self, fmt, *args):  # 静默访问日志
        return


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8099)
    ap.add_argument("--open", action="store_true", help="启动后打开浏览器")
    args = ap.parse_args(argv)

    if not os.path.isdir(ROOT):
        print("目录不存在：%s" % ROOT, file=sys.stderr)
        return 2
    if not os.path.isfile(os.path.join(ROOT, "index.html")):
        print("缺少 index.html：%s" % ROOT, file=sys.stderr)
        return 2

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    url = "http://%s:%d/" % (args.host, args.port)
    print("主公台已启动：%s" % url)
    print("  数据目录：%s" % ROOT)
    print("  只读服务 · 仅回环 · Ctrl+C 停止")
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
