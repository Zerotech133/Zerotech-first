# -*- coding: utf-8 -*-
"""通用基础回测的 HTTP 接面（被动新增，不改 portal_api.py 的既有逻辑）。

用法（接线方只需两行）：
    from api_backtest_general import GENERAL_BT_ROUTES, handle
    status, body = handle(method, path, query, payload)

路由契约（与赵云 v1 敲定）：
    POST /api/general_bt/submit        body = 提交契约
    GET  /api/general_bt/result?job=   → 结果契约
    GET  /api/general_bt/schema        → 契约自描述（前端可自检版本）

**本模块不 import portal 的任何东西**（只依赖 quant_backtest.general_bt），
因此可以独立单测，也不会把 portal 的启动顺序带进来。
"""
from __future__ import annotations

import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_QBT = os.path.join(_ROOT, "quant_backtest")
if _QBT not in sys.path:
    sys.path.insert(0, _QBT)

from general_bt import get_result, run_general_job, schema_doc  # noqa: E402

SUBMIT_PATH = "/api/general_bt/submit"
RESULT_PATH = "/api/general_bt/result"
SCHEMA_PATH = "/api/general_bt/schema"

GENERAL_BT_ROUTES = {
    "POST": {SUBMIT_PATH: "submit"},
    "GET": {RESULT_PATH: "result", SCHEMA_PATH: "schema"},
}


def submit(payload):
    """纯函数：payload(dict) → (status, body)。所有失败都返回 JSON 结构。"""
    return run_general_job(payload)


def result(job):
    return get_result(job)


def schema():
    return 200, schema_doc()


def handle(method, path, query=None, payload=None):
    """给 portal 分发表用的统一入口。

    query 可为 dict 或 "a=1&b=2" 字符串；payload 可为 dict 或 JSON 字符串。
    """
    method = (method or "").upper()
    path = (path or "").split("?")[0].rstrip("/") or "/"
    if isinstance(query, str):
        q = {}
        for kv in query.split("&"):
            if not kv:
                continue
            k, _, v = kv.partition("=")
            q[k] = v
    else:
        q = dict(query or {})

    table = GENERAL_BT_ROUTES.get(method, {})
    name = table.get(path)
    if name is None:
        return 404, {"ok": False, "error": "no such route: %s %s" % (method, path)}
    if name == "submit":
        if isinstance(payload, (str, bytes)):
            try:
                payload = json.loads(payload)
            except Exception:
                return 400, {"ok": False, "error": "payload is not valid JSON"}
        return submit(payload)
    if name == "result":
        return result(q.get("job"))
    return schema()
