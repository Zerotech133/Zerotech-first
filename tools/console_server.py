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
_CACHE_EMPTY = {"ts": 0.0, "payload": None, "body": None, "err": None}


def _invalidate_cache():
    """写操作后强制 /api/data 重算。

    任务/契约要求「每次写后必须 _CACHE.clear()」——写完不清缓存，台面还显示旧
    数据。但 `_CACHE` 是**带键**的 dict，`clear()` 之后 `live_payload()` 里
    `_CACHE["payload"]`（不是 .get）会直接抛 KeyError，把 /api/data 打成 500。
    所以 clear() 之后立刻按同样的初始结构补回：语义仍是「作废、下次重算」，
    但不会留一个会崩的空字典。
    """
    _CACHE.clear()
    _CACHE.update(_CACHE_EMPTY)


# ---- 分身数据层（《分身数据契约 v1》§1/§4/§5，2026-11-28）----
# 账本路径与投影都在 tools/build_persona.py（投影纯读），这里只做 HTTP + 追加写
# + 契约 §5 的校验。路径一律从那个模块取，不在本文件复制一份，免得两处漂移。
# ThreadingHTTPServer：算 cid 与追加必须同锁，否则并发两个 add 会撞同一个号
_PERSONA_LOCK = threading.Lock()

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
    ref_task = str(body.get("ref_task") or "").strip()[:120]
    return True, None, {"desc": desc, "assignee": assignee, "project": project,
                        "ref_task": ref_task}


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
        # 2026-11-28：/api/models 是只读查询，前端用 GET 更自然。
        # 原来只在 do_POST 里注册，导致浏览器直接访问 / 打开页面拉取时 404。
        path = self.path.split("?")[0]
        if path == "/api/models":
            return self._api_models()
        # 2026-11-28：分身投影是只读查询 → 必须能在 do_GET 里拿到（同一个 404 教训）
        if path == "/api/council":
            return self._send_json(405, {"ok": False, "error": "method_not_allowed",
                                         "hint": "五角色议事请用 POST"})
        if path == "/api/persona/judge":
            return self._send_json(405, {"ok": False, "error": "method_not_allowed",
                                         "hint": "「如果我不在场」请用 POST"})
        if path == "/api/persona":
            return self._api_persona_get()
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
        if path == "/api/models":
            return self._api_models()
        if path == "/api/council":
            return self._api_council(body)
        if path == "/api/debate":
            return self._api_debate(body)
        if path == "/api/seat/ask":
            return self._api_seat_ask(body)
        if path == "/api/dispatch":
            act = str(body.get("action") or "").strip()
            if act == "propose":
                return self._api_propose(body)
            if act == "report":
                return self._api_report(body)
            if act == "suggest":
                return self._api_suggest(body)
            return self._api_dispatch(body)
        if path == "/api/persona/judge":
            return self._api_persona_judge(body)
        if path == "/api/persona":
            return self._api_persona_write(body)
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
                          seats, heads, D.fold(),
                          ref_task=norm.get("ref_task") or "")
            _invalidate_cache()  # 2026-11-28 修正：原 _CACHE.clear() 会让 live_payload 抛 KeyError
            if "skipped" in r:
                return self._send_json(200, dict({"ok": True, "duplicate": True}, **r))
            return self._send_json(200, dict({"ok": True, "duplicate": False}, **r))
        except Exception as exc:  # noqa: BLE001
            return self._send_json(500, {"ok": False,
                                         "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])})

    def _api_report(self, body):
        """对已接的单追加汇报（不新建单）。

        2026-11-28 老田：单已到执行人手里时，正确动作是汇报而非再派单；
        需他席配合也要走汇报留痕，不能靠"再派一张给别人"。
        """
        import importlib
        tid = str(body.get("tid") or "").strip()
        by = str(body.get("by") or "").strip()
        rtype = str(body.get("rtype") or "progress").strip()
        why = str(body.get("why") or "").strip()[:500]
        need = [str(x).strip() for x in (body.get("need") or []) if str(x).strip()]
        if not tid or not by or not why:
            return self._send_json(400, {"ok": False, "error": "tid_by_why_required",
                                         "hint": "汇报必须说明谁报、报什么"})
        if rtype not in ("progress", "blocked", "need_help", "wrong"):
            return self._send_json(400, {"ok": False, "error": "bad_rtype"})
        if rtype == "need_help" and not need:
            return self._send_json(400, {"ok": False, "error": "need_required",
                                         "hint": "需支援必须点名席位，否则无法分派"})
        try:
            if TOOLS_DIR not in sys.path:
                sys.path.insert(0, TOOLS_DIR)
            D = importlib.import_module("dispatch_task")
            st = D.fold()
            tr = D.trace(st, tid)
            if not tr:
                return self._send_json(404, {"ok": False, "error": "no_such_tid"})
            if tr.get("status") in ("done", "rejected"):
                return self._send_json(409, {"ok": False, "error": "already_closed",
                                              "status": tr.get("status")})
            import datetime as _dt
            D.append({"event": "reported", "tid": tid, "by": by, "rtype": rtype,
                      "why": why, "need": need, "status_at": tr.get("status"),
                      "urge_count": tr.get("urge_count") or 0,
                      "at": _dt.datetime.now(D.BEIJING).isoformat(timespec="seconds")})
            _invalidate_cache()  # 2026-11-28 修正：原 _CACHE.clear() 会让 live_payload 抛 KeyError
            return self._send_json(200, {"ok": True, "tid": tid, "rtype": rtype,
                                         "status": tr.get("status")})
        except Exception as exc:  # noqa: BLE001
            return self._send_json(500, {"ok": False,
                                         "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])})

    def _api_council(self, body):
        """五角色议事：各提方案与执行人 → 汇总成可执行命令 → 交人类裁决。

        与 /api/debate 的区别：debate 是 N 个模型对同一问题各答一遍再质证（找真相）；
        council 是 5 个不同职责的角色各出一套方案再汇总（找办法）。
        """
        import importlib
        q = str(body.get("q") or "").strip()
        if not q:
            return self._send_json(400, {"ok": False, "error": "q_required"})
        ctx = str(body.get("context") or "").strip()[:3000]
        try:
            if TOOLS_DIR not in sys.path:
                sys.path.insert(0, TOOLS_DIR)
            SA = importlib.import_module("seat_ask")
            importlib.reload(SA)
            r = SA.council(q, ctx, models=body.get("models") or None)
            return self._send_json(200 if r.get("ok") else 502, r)
        except Exception as exc:  # noqa: BLE001
            return self._send_json(500, {"ok": False,
                                         "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])})

    def _api_debate(self, body):
        """多 AI 博弈：同问题并行问 N 个模型，交叉质证收敛。"""
        import importlib
        aid = str(body.get("agent_id") or "").strip()
        q = str(body.get("q") or "").strip()
        if not aid or not q:
            return self._send_json(400, {"ok": False, "error": "agent_id_and_q_required"})
        try:
            if TOOLS_DIR not in sys.path:
                sys.path.insert(0, TOOLS_DIR)
            SA = importlib.import_module("seat_ask")
            importlib.reload(SA)
            p = live_payload()
            seats = ((p.get("seats_all") or {}).get("rows") or [])
            seat = next((s for s in seats if s.get("agent_id") == aid), {"agent_id": aid})
            rows = ((p.get("dispatch") or {}).get("rows") or [])
            mine = [r for r in rows
                    if str(r.get("assignee") or "") == aid
                    or str(r.get("approver") or "") == aid]
            work = {"dispatches": [{
                "tid": r.get("tid"), "status": r.get("status"), "level": r.get("level"),
                "approver": r.get("approver"), "assignee": r.get("assignee"),
                "dwell_h": (((r.get("steps") or [{}])[-1]) or {}).get("dwell_h"),
                "sla_h": (((r.get("steps") or [{}])[-1]) or {}).get("sla_h"),
                "overdue": r.get("overdue"), "desc": r.get("desc"),
            } for r in mine],
                "tasks": [t for t in ((p.get("assets") or {}).get("action") or [])
                          if str(t.get("owner") or "") == aid],
                "cards": [],
            }
            # 2026-11-28：persona=true 时注入已核验认知，让三模型按「他的标准」作答，
            # 总结里会多出一行「主公决策」。默认 false 保持原行为（通用分析）。
            _persona = bool(body.get("persona"))
            _cogs = None
            if _persona:
                try:
                    import importlib as _il2
                    _BP2 = _il2.import_module("build_persona")
                    _cogs = list((_BP2.load_cognitions() or {}).values())
                except Exception:  # noqa: BLE001 读不到认知就退回普通模式
                    _cogs = None
            r = SA.debate(seat, work, q, models=body.get("models") or None,
                          persona_cognitions=_cogs)
            if r.get("ok"):
                r["persona_mode"] = bool(_cogs)
                r["persona_cognitions"] = len(_cogs) if _cogs else 0
            return self._send_json(200 if r.get("ok") else 502, r)
        except Exception as exc:  # noqa: BLE001
            return self._send_json(500, {"ok": False,
                                         "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])})

    def _api_models(self):
        """可选模型清单（本机 ollama + 天枢云端），带是否可用。"""
        import importlib
        try:
            if TOOLS_DIR not in sys.path:
                sys.path.insert(0, TOOLS_DIR)
            SA = importlib.import_module("seat_ask")
            importlib.reload(SA)
            return self._send_json(200, {"ok": True, "default": SA.DEFAULT_MODEL,
                                         "models": SA.model_list()})
        except Exception as exc:  # noqa: BLE001
            return self._send_json(500, {"ok": False,
                                         "error": "%s: %s" % (type(exc).__name__, str(exc)[:150])})

    def _api_seat_ask(self, body):
        """席位对话：问该席位「你现在什么情况、卡在哪」。

        上下文全部取自当前 payload 的账本投影（派单/任务/质询卡）+ org.json 的职责，
        不新增数据源；模型拿不到时如实报错，不伪造回答。
        """
        import importlib
        aid = str(body.get("agent_id") or "").strip()
        q = str(body.get("q") or "").strip()
        if not aid or not q:
            return self._send_json(400, {"ok": False, "error": "agent_id_and_q_required"})
        try:
            if TOOLS_DIR not in sys.path:
                sys.path.insert(0, TOOLS_DIR)
            p = live_payload()
            seats = ((p.get("seats_all") or {}).get("rows") or [])
            seat = next((s for s in seats if s.get("agent_id") == aid), {"agent_id": aid})
            # 职责摘要取自 org.json（seats_all 只带 cn/dept/grade/post）
            try:
                G = importlib.import_module("grade_approvals")
                org = G.load_org()
                for dep in org.get("departments") or []:
                    for pr in dep.get("agent_profiles") or []:
                        if pr.get("agent_id") == aid:
                            seat = dict(seat)
                            seat["charter"] = (pr.get("charter_detail") or "")[:400]
                            seat.setdefault("post", pr.get("office_title") or "")
                            break
            except Exception as exc:  # noqa: BLE001
                # 2026-11-28 审查发现：原来静默 pass，org.json 读不到时 charter 为空，
                # 模型会答「职责未知」，用户看不出是数据没取到。改成留在响应里。
                seat = dict(seat)
                seat["charter"] = ""
                charter_err = "%s: %s" % (type(exc).__name__, str(exc)[:120])
            rows = ((p.get("dispatch") or {}).get("rows") or [])
            # 2026-11-28：原来只挑「assignee == 自己」，导致
            # 问 ARCH1「该找谁审批」时模型答「账本没有审批人字段」——
            # 而那张单的 approver 就是 ARCH1 自己。既收我承接的单，也收我审批的单。
            mine = [r for r in rows
                    if str(r.get("assignee") or "") == aid
                    or str(r.get("approver") or "") == aid]
            work = {
                "dispatches": [{
                    "tid": r.get("tid"), "status": r.get("status"),
                    "level": r.get("level"),
                    "approver": r.get("approver"), "assignee": r.get("assignee"),
                    "dwell_h": (((r.get("steps") or [{}])[-1]) or {}).get("dwell_h"),
                    "sla_h": (((r.get("steps") or [{}])[-1]) or {}).get("sla_h"),
                    "overdue": r.get("overdue"), "desc": r.get("desc"),
                    "urge_count": r.get("urge_count"),
                    "escalated_to": r.get("escalated_to"),
                } for r in mine],
                "tasks": [t for t in ((p.get("assets") or {}).get("action") or [])
                          if str(t.get("owner") or "") == aid],
                "cards": [c for c in (((p.get("cards") or {}).get("items")) or [])
                          if aid in [x.strip() for x in str(c.get("owner") or "").split(",")]
                          and c.get("status") != "closed"],
            }
            SA = importlib.import_module("seat_ask")
            r = SA.ask(seat, work, q, body.get("history") or [],
                       model=str(body.get("model") or ""))
            # 席位职责没取到时，显式告知调用方（否则模型只会说"未知"）
            if not seat.get("charter"):
                r["degraded"] = "charter_unavailable"
                r["degraded_note"] = "未取到该席位职责（org.json 读取失败），回答可能缺少职责依据"
            return self._send_json(200 if r.get("ok") else 502, r)
        except Exception as exc:  # noqa: BLE001
            return self._send_json(500, {"ok": False,
                                         "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])})

    def _api_suggest(self, body):
        """AI 派单路由：指令描述 → 推荐承接席位。

        2026-11-27 老田：「加一个 AI 判断应该是谁，用系统的人不见得看得明白专业术语」。
        两层：bge-m3 语义粗筛 81→N，qwen3.5:9b 在候选里精判并给理由；
        9b 不可用则降级为 embedding top1，mode 字段如实标注。
        本方法只读（不写账本、不建单），耗时可达 60s；本服务是 ThreadingHTTPServer，不阻塞他人。
        """
        import importlib
        desc = str(body.get("desc") or "").strip()
        if not desc:
            return self._send_json(400, {"ok": False, "error": "desc_required"})
        try:
            if TOOLS_DIR not in sys.path:
                sys.path.insert(0, TOOLS_DIR)
            S = importlib.import_module("dispatch_suggest")
            r = S.suggest(desc,
                          top_n=int(body.get("top") or 8),
                          use_llm=bool(body.get("use_llm", True)))
            return self._send_json(200 if r.get("ok") else 502, r)
        except Exception as exc:  # noqa: BLE001
            return self._send_json(500, {"ok": False,
                                         "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])})

    def _api_dispatch(self, body):
        """派单队列状态流转：approve / reject / accept / done。

        与 tools/dispatch_task.py 共用同一套折叠与校验（同一状态机，不另写一份）。
        直接 import 函数而不是起子进程：这些操作只是追加一行 JSONL，毫秒级。
        """
        import importlib
        action = str(body.get("action") or "").strip()
        tid = str(body.get("tid") or "").strip()
        by = str(body.get("by") or "").strip()
        why = str(body.get("why") or "").strip()[:300]
        if action not in ("approve", "reject", "accept", "done", "proxy_approve",
                          "urge", "escalate"):
            return self._send_json(400, {"ok": False, "error": "bad_action",
                                         "allowed": ["approve", "reject", "accept", "done",
                                                     "proxy_approve", "urge", "escalate"]})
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
            if action in ("urge", "escalate"):
                # 2026-11-28：把 CLI 的 --urge / --escalate 搬到页面。
                # 语义与 CLI 完全一致：只追加旁注事件，不改状态、不参与 dwell。
                import datetime as _dt
                tr = D.trace(state, tid) or {}
                if tr.get("status") in ("done", "rejected"):
                    return self._send_json(409, {"ok": False, "error": "already_closed",
                                                 "status": tr.get("status")})
                last = ((tr.get("steps") or [{}])[-1]) or {}
                nowt = _dt.datetime.now(D.BEIJING)
                if action == "urge":
                    if not last.get("overdue"):
                        return self._send_json(409, {
                            "ok": False, "error": "not_overdue",
                            "dwell_h": last.get("dwell_h"), "sla_h": last.get("sla_h"),
                            "hint": "未超 SLA 的单不需要催办",})
                    prev = tr.get("last_urged_at") or ""
                    if prev:
                        try:
                            age = (nowt - _dt.datetime.fromisoformat(prev)).total_seconds() / 3600.0
                        except ValueError:
                            age = 1e9
                        if age < 5.5:
                            return self._send_json(409, {
                                "ok": False, "error": "recently_urged",
                                "hours_ago": round(age, 1),
                                "hint": "5.5h 内已催过，避免重复打扰"})
                    ev = {"event": "urged", "tid": tid, "by": by,
                          "why": (why or "页面催办：已超 SLA 未处置")[:300],
                          "status": tr.get("status"), "dwell_h": last.get("dwell_h"),
                          "sla_h": last.get("sla_h"),
                          "approver": tr.get("approver"),
                          "at": nowt.isoformat(timespec="seconds")}
                    D.append(ev)
                    _invalidate_cache()  # 2026-11-28 修正：原 _CACHE.clear() 会让 live_payload 抛 KeyError
                    return self._send_json(200, {"ok": True, "tid": tid, "event": "urged",
                                                 "urge_count": (tr.get("urge_count") or 0) + 1,
                                                 "by": by})
                # escalate
                if (tr.get("urge_count") or 0) < 2:
                    return self._send_json(409, {
                        "ok": False, "error": "not_enough_urges",
                        "urge_count": tr.get("urge_count") or 0,
                        "hint": "至少要催过 2 次才升级；先点「催办」"})
                prev = tr.get("last_escalated_at") or ""
                if prev:
                    try:
                        age = (nowt - _dt.datetime.fromisoformat(prev)).total_seconds() / 3600.0
                    except ValueError:
                        age = 1e9
                    if age < 24:
                        return self._send_json(409, {
                            "ok": False, "error": "recently_escalated",
                            "hours_ago": round(age, 1),
                            "hint": "24h 内已升级过"})
                to = str(body.get("to") or "A0").strip() or "A0"
                ev = {"event": "escalated", "tid": tid, "to": to, "by": by,
                      "why": (why or "催办 2 次无响应，升级上报")[:300],
                      "from_approver": tr.get("approver"), "status": tr.get("status"),
                      "urge_count": tr.get("urge_count") or 0,
                      "at": nowt.isoformat(timespec="seconds")}
                D.append(ev)
                _invalidate_cache()  # 2026-11-28 修正：原 _CACHE.clear() 会让 live_payload 抛 KeyError
                return self._send_json(200, {"ok": True, "tid": tid, "event": "escalated",
                                             "to": to, "by": by,
                                             "escalate_count": (tr.get("escalate_count") or 0) + 1})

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
                _invalidate_cache()  # 2026-11-28 修正：原 _CACHE.clear() 会让 live_payload 抛 KeyError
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
                # 2026-11-29 裁定（D-20261128-003 A）：accepted 必须后置 dispatched
                if status != "dispatched":
                    return self._send_json(409, {"ok": False, "error": "bad_state",
                                                 "current": status,
                                                 "hint": "只有 dispatched 能接单（先建单派发）"})
                ev = {"event": "accepted", "tid": tid, "by": by, "why": why,
                      "at": D.datetime.now(D.BEIJING).isoformat(timespec="seconds")}
            else:  # done
                if status not in ("accepted", "dispatched"):
                    return self._send_json(409, {"ok": False, "error": "bad_state",
                                                 "current": status, "hint": "只有 accepted/dispatched 能完成"})
                ev = {"event": "done", "tid": tid, "by": by, "why": why,
                      "at": D.datetime.now(D.BEIJING).isoformat(timespec="seconds")}
                # 2026-11-29 裁定（D-20261128-003 B）：done 回写校验任务账本
                # （先记状态到 done 事件；escalated 在 done 落盘后追加）
                ref = str(cur.get("ref_task") or "").strip()
                if ref:
                    st = D._devtask_status(ref)
                    ev["ref_task"] = ref
                    ev["ref_task_status"] = st
            D.append(ev)
            _invalidate_cache()  # 2026-11-28 修正：原 _CACHE.clear() 会让 live_payload 抛 KeyError
            if action == "done":
                ref = str(cur.get("ref_task") or "").strip()
                if ref:
                    st = D._devtask_status(ref)
                    if st in ("doing", "review", "in_progress", "blocked", None) \
                            and not D._recently_escalated(state, tid):
                        D.append({"event": "escalated", "tid": tid, "to": "A0",
                                  "by": "dispatch_task/done",
                                  "why": ("派单 done 但任务 %s 未闭环（devtask 状态=%s），"
                                          "请收口（merge 或 drop）" % (ref, st or "未知"))[:300],
                                  "from_approver": cur.get("approver"),
                                  "status": "done", "at": D.datetime.now(D.BEIJING)
                                  .isoformat(timespec="seconds")})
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
        _invalidate_cache()  # 2026-11-28 修正：原 _CACHE.clear() 会让 live_payload 抛 KeyError
        code = 200 if proc.returncode == 0 else 400
        return self._send_json(code, payload)

    # ---------------- 分身（《分身数据契约 v1》§1/§4/§5，2026-11-28）----------------
    def _persona_mod(self):
        """惰性导入 tools/build_persona.py；reload 让改投影逻辑不必重启服务。"""
        import importlib
        if TOOLS_DIR not in sys.path:
            sys.path.insert(0, TOOLS_DIR)
        mod = importlib.import_module("build_persona")
        return importlib.reload(mod)

    @staticmethod
    def _persona_cid_next(recs):
        """契约 §5：cid 自动递增 —— 读账本现有最大编号 +1。

        绝不能从 C-0001 重来：种子数据由另一线写，从 1 开始必然撞号覆盖历史。
        """
        n = 0
        for cid in recs or ():
            m = re.match(r"^C-(\d+)$", str(cid))
            if m:
                n = max(n, int(m.group(1)))
        return "C-%04d" % (n + 1)

    @staticmethod
    def _persona_check_evidence(ev):
        """契约 §3：≥1 条，kind 三选一，各 kind 必填字段非空。返回错误码或 None。"""
        if not isinstance(ev, list) or not ev:
            return "evidence_required"
        for idx, item in enumerate(ev):
            if not isinstance(item, dict):
                return "evidence_item_not_object:%d" % idx
            kind = str(item.get("kind") or "").strip()
            if kind not in ("dialog", "dispatch", "code"):
                return "evidence_bad_kind:%d" % idx
            if kind == "dialog" and not str(item.get("quote") or "").strip():
                # 契约 §3 硬规则：dialog 的 quote 必须是用户原话
                return "evidence_dialog_quote_required:%d" % idx
            if kind == "dispatch" and not str(item.get("ref") or "").strip():
                return "evidence_dispatch_ref_required:%d" % idx
            if kind == "code" and not str(item.get("path") or "").strip():
                return "evidence_code_path_required:%d" % idx
        return None

    @staticmethod
    def _persona_append(ledger, ev_obj):
        """账本只追加一行。文件末行缺换行时先补一个，免得两行粘成一行读不出来。"""
        folder = os.path.dirname(ledger)
        if folder:
            os.makedirs(folder, exist_ok=True)
        need_nl = False
        if os.path.isfile(ledger) and os.path.getsize(ledger) > 0:
            with open(ledger, "rb") as fh:
                fh.seek(-1, os.SEEK_END)
                need_nl = fh.read(1) != b"\n"
        line = json.dumps(ev_obj, ensure_ascii=False)
        with open(ledger, "a", encoding="utf-8", newline="\n") as fh:
            if need_nl:
                fh.write("\n")
            fh.write(line + "\n")

    def _api_persona_judge(self, body):
        """「如果我不在场」：按已核验认知判断一个假设场景。

        硬规则：draft 认知一律不参与 —— 用未核验的认知替人做决定，
        等于用猜测冒充他的判断（judge_by_persona 内部也会再过滤一次）。
        """
        import importlib
        scenario = str(body.get("scenario") or "").strip()
        if not scenario:
            return self._send_json(400, {"ok": False, "error": "scenario_required"})
        if len(scenario) > 500:
            return self._send_json(400, {"ok": False, "error": "scenario_too_long",
                                         "limit": 500, "got": len(scenario)})
        try:
            if TOOLS_DIR not in sys.path:
                sys.path.insert(0, TOOLS_DIR)
            BP = importlib.import_module("build_persona")
            SA = importlib.import_module("seat_ask")
            importlib.reload(SA)
            cogs = list((BP.load_cognitions() or {}).values())
            r = SA.judge_by_persona(cogs, scenario, models=body.get("models") or None)
            # 2026-11-28 三期：记一条调用流水，供「本月分身做了什么」统计
            try:
                import datetime as _dt
                _u = os.path.join(os.path.dirname(TOOLS_DIR), "work", "persona", "usage.jsonl")
                os.makedirs(os.path.dirname(_u), exist_ok=True)
                _rec = {"at": _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=8))).isoformat(timespec="seconds"),
                        "scenario": scenario[:200],
                        "ok": bool(r.get("ok")),
                        "verdict": (r.get("verdict") or "")[:200],
                        "basis": r.get("basis") or [],
                        "answered": (r.get("agreement") or {}).get("answered"),
                        "of": (r.get("agreement") or {}).get("of"),
                        "unanimous": (r.get("agreement") or {}).get("unanimous"),
                        "error": r.get("error") or ""}
                with open(_u, "a", encoding="utf-8") as _fh:
                    _fh.write(json.dumps(_rec, ensure_ascii=False) + "\n")
            except OSError:
                pass  # 记流水失败不影响判断本身
            if r.get("ok"):
                return self._send_json(200, r)
            # 502 只留给「上游模型全挂」。账本里一条 verified 都没有是**当前状态
            # 冲突**（用户还没验证过任何认知），报 502 会让人以为服务坏了。
            code = 409 if str(r.get("error") or "") == "no_verified_cognitions" else 502
            return self._send_json(code, r)
        except Exception as exc:  # noqa: BLE001
            return self._send_json(500, {"ok": False,
                                         "error": "%s: %s" % (type(exc).__name__, str(exc)[:200])})

    def _api_persona_get(self):
        try:
            proj = self._persona_mod().build_persona()
        except Exception as exc:  # noqa: BLE001
            return self._send_json(500, {"ok": False, "error": "persona_build_failed",
                                         "detail": "%s: %s" % (type(exc).__name__,
                                                               str(exc)[:200])})
        return self._send_json(200, proj)

    def _api_persona_write(self, body):
        """契约 §5：add / verify / deprecate / edit，校验就是契约列的 400/404/409。

        body 里没有 action 时按「读」处理（POST 也能取投影，省前端一次往返）。
        """
        try:
            P = self._persona_mod()
        except Exception as exc:  # noqa: BLE001
            return self._send_json(500, {"ok": False, "error": "persona_build_failed",
                                         "detail": "%s: %s" % (type(exc).__name__,
                                                               str(exc)[:200])})
        act = str(body.get("action") or "").strip()
        if not act:
            return self._api_persona_get()
        if act not in ("add", "verify", "deprecate", "edit"):
            return self._send_json(400, {"ok": False, "error": "bad_action",
                                         "allowed": ["add", "verify", "deprecate", "edit"]})

        at = P.now_iso()
        cid = str(body.get("cid") or "").strip()
        already_deprecated = False

        if act == "add":
            dim = str(body.get("dim") or "").strip()
            if dim not in P.DIM_ORDER:
                return self._send_json(400, {"ok": False, "error": "bad_dim",
                                             "allowed": list(P.DIM_ORDER),
                                             "hint": "dim 只能是 fact/action/deliver/verify"})
            claim = str(body.get("claim") or "").strip()
            if not claim:
                return self._send_json(400, {"ok": False, "error": "claim_required"})
            if len(claim) > P.MAX_CLAIM:
                return self._send_json(400, {"ok": False, "error": "claim_too_long",
                                             "limit": P.MAX_CLAIM, "got": len(claim)})
            evidence = body.get("evidence")
            err = self._persona_check_evidence(evidence)
            if err:
                return self._send_json(400, {
                    "ok": False, "error": err,
                    "hint": ("evidence 至少 1 条；kind=dialog 要 quote(用户原话)、"
                             "dispatch 要 ref、code 要 path")})
            status = str(body.get("status") or "draft").strip()
            if status not in P.STATUSES:
                return self._send_json(400, {"ok": False, "error": "bad_status",
                                             "allowed": list(P.STATUSES)})
            risk = str(body.get("risk") or "").strip()
            if len(risk) > 500:
                return self._send_json(400, {"ok": False, "error": "risk_too_long",
                                             "limit": 500})
            # 算号与追加必须在同一把锁里：并发两个 add 否则会拿到同一个 cid
            with _PERSONA_LOCK:
                cid = self._persona_cid_next(P.load_cognitions())
                ev_obj = {"ev": "created", "cid": cid, "dim": dim, "claim": claim,
                          "evidence": evidence, "status": status, "risk": risk,
                          "at": at}
                self._persona_append(P.COGNITIONS, ev_obj)
        else:
            if not cid:
                return self._send_json(400, {"ok": False, "error": "cid_required"})
            rec = P.load_cognitions().get(cid)
            if rec is None:
                return self._send_json(404, {"ok": False, "error": "cid_not_found",
                                             "cid": cid})
            already_deprecated = rec["status"] == "deprecated"
            if act == "verify":
                by = str(body.get("by") or "").strip()
                if not by:
                    return self._send_json(400, {"ok": False, "error": "by_required",
                                                 "hint": "必须写明是谁验证的，不得静默"})
                if len(by) > 200:
                    return self._send_json(400, {"ok": False, "error": "by_too_long",
                                                 "limit": 200})
                if already_deprecated:
                    # 契约 §5：对 deprecated 的 cid 再 verify → 409
                    return self._send_json(409, {
                        "ok": False, "error": "already_deprecated", "cid": cid,
                        "hint": "已废弃的认知不能再 verify；要复活请 edit 或重新 add 一条"})
                ev_obj = {"ev": "verified", "cid": cid, "by": by, "at": at}
            elif act == "deprecate":
                why = str(body.get("why") or "").strip()
                if not why:
                    return self._send_json(400, {"ok": False, "error": "why_required",
                                                 "hint": "废弃必须写原因，否则后面没人知道为什么废"})
                if len(why) > 500:
                    return self._send_json(400, {"ok": False, "error": "why_too_long",
                                                 "limit": 500})
                ev_obj = {"ev": "deprecated", "cid": cid, "why": why, "at": at}
            else:  # edit
                claim = str(body.get("claim") or "").strip()
                if not claim:
                    return self._send_json(400, {"ok": False, "error": "claim_required"})
                if len(claim) > P.MAX_CLAIM:
                    return self._send_json(400, {"ok": False, "error": "claim_too_long",
                                                 "limit": P.MAX_CLAIM, "got": len(claim)})
                ev_obj = {"ev": "edited", "cid": cid, "claim": claim, "at": at}
            with _PERSONA_LOCK:
                self._persona_append(P.COGNITIONS, ev_obj)

        _invalidate_cache()
        # 2026-11-28（用户选 B）：写成功后快照账本到 docs/persona/
        # work/ 被 .gitignore 排除，账本只有本机一份；快照是兜底，失败不影响业务
        try:
            import importlib as _il
            _il.import_module("snapshot_persona").snapshot()
        except Exception:  # noqa: BLE001 快照失败绝不能让核验失败
            pass
        try:
            proj = P.build_persona()
        except Exception as exc:  # noqa: BLE001 写已落盘，投影失败也要如实回报
            proj = {"ok": False, "error": "persona_build_failed",
                    "detail": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
        payload = {"ok": True, "action": act, "cid": cid, "event": ev_obj,
                   "version": proj.get("version"), "persona": proj}
        if already_deprecated:
            payload["already_deprecated"] = True
        return self._send_json(200, payload)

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
