# -*- coding: utf-8 -*-
"""马超工作台 v4 Phase 2 实时数据端点 /api/intel0/v4/*（2026-11-25 施工）。

设计依据：
* 11-24 Phase 2 排期 + D0-D1 施工件（work/phase2/: ddl_v1.sql 六表、domain_registry_loader_v1.py、config_{jev,vid,ecom}.json、_registry.schema.json）。
* deck 早分支模式（portal_api.py: do_GET 早分支 import api_intel0_deck.handle_get）——本模块同款零侵入挂载。
* 纪律：
  1. 只读聚合优先；写端点仅 /tasks（创建合同+任务卡，走 DDL 六表）。
  2. 任何单项真源失败降级为空/错误体，不影响整包返回（学 deck 降级纪律）。
  3. 不写生产真源（news.db/org.json 零接触）；v4 数据落独立 SQLite（phase2 目录），软删/幂等按 DDL 约束。
  4. 领域无关：所有分支由 registry config 驱动，不出现 if domain_id == 'jev' 硬编码（A1-A7）。
  5. registry loader 的 deferred（V5/V9 未接线）如实透传，不伪装校验通过。

端点清单（六组）：
  GET  /api/intel0/v4/overview     —— 工作台总览（领域+实例+任务统计聚合）
  GET  /api/intel0/v4/domains      —— 领域列表（registry 快照）
  GET  /api/intel0/v4/instances    —— 实例列表（domain_instance 表，支持 ?domain_id= 过滤）
  GET  /api/intel0/v4/tasks        —— 任务列表（task_card 表，?domain_id= & ?status= 过滤）
  POST /api/intel0/v4/tasks        —— 提交统一输入（建 input_contract + task_card，幂等键 correlation_id）
  GET  /api/intel0/v4/registry     —— 领域注册表校验状态（V1-V11 结果 + deferred 明示）
  GET  /api/intel0/v4/tasks/health —— 健康检查（DB 连通 + 表存在 + registry 状态）
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

P = Path(__file__).resolve().parent.parent            # 仓库根（学 deck 的位置推导）
PHASE2 = Path("C:/Users/t/WorkBuddy/2026-11-05-02-38-30/work/phase2")
DB_PATH = PHASE2 / "intel0_v4.sqlite3"
_SHANGHAI = timezone(timedelta(hours=8))

# 单写者队列（D0 T1 纪律：WAL + 调用方 threading.Lock）
_DB_LOCK = threading.Lock()

# registry 加载器与注册表（进程级单例；import 失败降级 None）
_LOADER = None
_REGISTRY_TS = 0.0


def _now_iso() -> str:
    return datetime.now(_SHANGHAI).isoformat(timespec="milliseconds")


def _get_loader():
    """加载 phase2 施工件的 DomainRegistry（domain_registry_loader_v1）。

    loader.get() 只查内存 registry——新建后必须先 reload() 填充；
    这里统一保证：拿到 loader 时 registry 已加载（幂等：config_hash 短路）。
    """
    global _LOADER, _REGISTRY_TS
    if _LOADER is not None:
        return _LOADER
    try:
        import sys
        if str(PHASE2) not in sys.path:
            sys.path.insert(0, str(PHASE2))
        from domain_registry_loader_v1 import DomainRegistry
        _LOADER = DomainRegistry(domains_dir=str(PHASE2))
        _REGISTRY_TS = time.time()
        try:
            _LOADER.reload()  # 首建即载（幂等短路），保证 get() 非 None
        except Exception:
            pass  # registry 加载失败时 get 返回 None，端点各自降级
        return _LOADER
    except Exception:
        return None


def _db() -> sqlite3.Connection:
    """打开 v4 库；首次自动按 ddl_v1.sql 幂等建表。"""
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    ddl = (PHASE2 / "ddl_v1.sql").read_text(encoding="utf-8")
    conn.executescript(ddl)
    return conn


def _rows(conn, sql, args=()):
    cur = conn.execute(sql, args)
    return [dict(r) for r in cur.fetchall()]


def _json(handler, obj, status=200):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    try:
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionResetError):
        pass


def _qs_get(qs: str, key: str) -> str:
    for pair in qs.split("&"):
        if pair.startswith(key + "="):
            return pair[len(key) + 1:]
    return ""


# ── GET 各端点 ─────────────────────────────────────────────

def _overview() -> dict:
    loader = _get_loader()
    domains = {}
    if loader is not None:
        try:
            results = loader.reload()
            domains = {
                did: {
                    "ok": r.ok,
                    "config_hash": r.config_hash[:12],
                    "status": loader.get_status(did),
                    "short_circuited": r.short_circuited,
                }
                for did, r in results.items()
            }
        except Exception as exc:
            domains = {"_error": str(exc)[:120]}
    with _DB_LOCK, _db() as conn:
        inst = _rows(conn, "SELECT domain_id, COUNT(*) n FROM domain_instance WHERE deleted_at IS NULL GROUP BY domain_id")
        tasks_by_status = _rows(conn, "SELECT status, COUNT(*) n FROM task_card WHERE deleted_at IS NULL GROUP BY status")
    return {
        "ts": _now_iso(),
        "domains": domains,
        "instances": {r["domain_id"]: r["n"] for r in inst},
        "tasks": {r["status"]: r["n"] for r in tasks_by_status},
        "phase": "v4-phase2",
    }


def _domains() -> dict:
    loader = _get_loader()
    if loader is None:
        return {"ok": False, "error": "registry loader 不可用", "items": []}
    results = loader.reload()
    items = []
    for did, r in results.items():
        cfg = loader.get(did) or {}
        items.append({
            "domain_id": did,
            "domain_name": cfg.get("domain_name", did),
            "maturity": cfg.get("maturity", ""),
            "ok": r.ok,
            "status": loader.get_status(did),
            "config_hash": r.config_hash[:12],
            "short_circuited": r.short_circuited,
            "issues": [i for i in (x.as_dict() for x in r.issues)],
            "deferred": r.deferred,
        })
    return {"ok": True, "ts": _now_iso(), "items": items}


def _instances(domain_id: str) -> dict:
    where, args = ("WHERE deleted_at IS NULL", [])
    if domain_id:
        where = "WHERE deleted_at IS NULL AND domain_id = ?"
        args = [domain_id]
    with _DB_LOCK, _db() as conn:
        rows = _rows(conn, f"SELECT domain_id,name,code,status,created_at,updated_at FROM domain_instance {where} ORDER BY id", args)
    # registry 名同步（DB name 允许滞后，展示以 registry 为准）
    loader = _get_loader()
    for r in rows:
        cfg = (loader.get(r["domain_id"]) or {}) if loader else {}
        r["display_name"] = cfg.get("domain_name", r["name"])
        r["maturity"] = cfg.get("maturity", "")
    return {"ok": True, "ts": _now_iso(), "items": rows}


def _tasks_list(domain_id: str, status: str) -> dict:
    conds, args = ["t.deleted_at IS NULL"], []
    if domain_id:
        conds.append("c.domain_id = ?")
        args.append(domain_id)
    if status:
        conds.append("t.status = ?")
        args.append(status)
    where = " AND ".join(conds)
    with _DB_LOCK, _db() as conn:
        rows = _rows(
            conn,
            f"""SELECT t.task_id,t.task_type,t.status,t.retries,t.target_seat,t.bridge_task_id,t.created_at,t.updated_at,
                       c.domain_id, c.correlation_id, c.deadline
                FROM task_card t LEFT JOIN input_contract c ON t.contract_id = c.contract_id
                WHERE {where} ORDER BY t.id DESC LIMIT 200""",
            args,
        )
    return {"ok": True, "ts": _now_iso(), "items": rows}


def _registry() -> dict:
    loader = _get_loader()
    if loader is None:
        return {"ok": False, "error": "registry loader 不可用"}
    results = loader.reload()
    out = {}
    for did, r in results.items():
        out[did] = r.as_dict()
    return {"ok": True, "ts": _now_iso(), "domains": out, "loader_deferred": ["V5", "V9"]}


def _health() -> dict:
    checks = {}
    try:
        with _DB_LOCK, _db() as conn:
            tables = {r["name"] for r in _rows(conn, "SELECT name FROM sqlite_master WHERE type='table'")}
        need = {"event_log", "domain_instance", "input_contract", "task_card", "product_artifact", "session_card"}
        checks["db"] = "ok" if need.issubset(tables) else f"missing:{sorted(need - tables)}"
    except Exception as exc:
        checks["db"] = "error:" + str(exc)[:80]
    loader = _get_loader()
    checks["registry"] = "ok" if loader is not None else "loader 不可用"
    if loader is not None:
        try:
            snap = loader.snapshot()
            checks["domains_loaded"] = list(snap.keys())
        except Exception as exc:
            checks["domains_loaded"] = "error:" + str(exc)[:60]
    return {"ok": "db" in checks and checks["db"] == "ok", "checks": checks, "ts": _now_iso()}


# ── POST /tasks（统一输入 → 契约 + 任务卡） ─────────────────

def _create_tasks(handler, body: bytes) -> dict:
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception:
        return {"ok": False, "error": "请求体不是合法 JSON"}, 400
    if not isinstance(payload, dict):
        return {"ok": False, "error": "请求体必须是 object"}, 400

    domain_id = str(payload.get("domain_id") or "").strip()
    source_type = str(payload.get("source_type") or "text").strip()
    correlation_id = str(payload.get("correlation_id") or str(uuid.uuid4())).strip()
    requested_by = str(payload.get("requested_by") or "portal:v4").strip()
    deadline = str(payload.get("deadline") or "").strip()
    if not deadline:
        deadline = (datetime.now(_SHANGHAI) + timedelta(hours=24)).isoformat(timespec="seconds")

    # 领域合法性：必须已通过 registry 校验（active 或有旧配置保命）
    loader = _get_loader()
    if loader is None or loader.get(domain_id) is None:
        return {"ok": False, "error": f"domain_id 未注册或未通过校验：{domain_id}"}, 400

    # 契约 8 必填（payload_json 承载，会签稿 §1.1）
    contract_payload = payload.get("payload") or {}
    if not isinstance(contract_payload, dict):
        return {"ok": False, "error": "payload 必须是 object"}, 400
    required = ["title", "content", "objective", "output_format", "lang", "priority", "budget_tokens", "deadline"]
    missing = [k for k in required if k not in contract_payload]
    if missing:
        return {"ok": False, "error": "契约 8 必填缺失：" + ",".join(missing)}, 400

    now = _now_iso()
    contract_id = "ct-" + uuid.uuid4().hex[:12]
    task_id = "tk-" + uuid.uuid4().hex[:12]
    task_types = ["normalize", "analyze", "report"]  # 统一输入 → 三段任务链（会签稿 §5.2 依赖编排）

    with _DB_LOCK, _db() as conn:
        # 幂等：correlation_id UNIQUE 命中即返回既有契约
        hit = _rows(conn, "SELECT contract_id,status FROM input_contract WHERE correlation_id = ?", [correlation_id])
        if hit:
            cid = hit[0]["contract_id"]
            tasks = _rows(conn, "SELECT task_id,task_type,status FROM task_card WHERE contract_id = ?", [cid])
            return {"ok": True, "idempotent": True, "contract_id": cid, "tasks": tasks}, 200
        conn.execute(
            """INSERT INTO input_contract (contract_id, correlation_id, domain_id, source_type, payload_json,
               status, requested_by, deadline, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            [contract_id, correlation_id, domain_id, source_type,
             json.dumps({"payload": contract_payload}, ensure_ascii=False), "dispatched",
             requested_by, deadline, now, now],
        )
        # 三段任务链：normalize → analyze → report（DONE 前置于 WAITING_DEP，会签稿 §5.2 依赖编排）
        deps = []
        for i, tt in enumerate(task_types):
            tid = task_id + f"-{i+1}"
            conn.execute(
                """INSERT INTO task_card (task_id, contract_id, task_type, target_seat, depends_on_json,
                   status, retries, bridge_task_id, msg_id, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                [tid, contract_id, tt, None, json.dumps(deps), "CREATED", 0, None, None, now, now],
            )
            deps = [tid]
        # 事件埋点（会签稿 §7.1 骨干事件）
        conn.execute(
            """INSERT INTO event_log (event, entity_id, props_json, ts, created_at, updated_at)
               VALUES ('task_status_change', ?, ?, ?, ?, ?)""",
            [task_id + "-1", json.dumps({"contract_id": contract_id, "domain_id": domain_id,
                                         "status": "CREATED", "correlation_id": correlation_id},
                                        ensure_ascii=False), now, now, now],
        )
    return {
        "ok": True,
        "idempotent": False,
        "contract_id": contract_id,
        "correlation_id": correlation_id,
        "tasks": [{"task_id": task_id + f"-{i+1}", "task_type": tt, "status": "CREATED"} for i, tt in enumerate(task_types)],
        "deadline": deadline,
    }, 200


# ── handler 分发 ───────────────────────────────────────────

def handle_get(handler, path, qs):
    """GET 分发。path 已去 query；非本模块端点返回 False 由调用方继续路由。"""
    if path in ("/intel0-v4", "/intel0-v4/"):
        # v4 工作台页面（Phase 2 live 版：真数据端点 + 失败回退静态兜底）
        page = P / "portal/intel0_workbench_v4.html"
        try:
            body = page.read_bytes()
        except Exception:
            handler.send_error(404)
            return True
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        try:
            handler.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        return True
    if not path.startswith("/api/intel0/v4/"):
        return False
    tail = path[len("/api/intel0/v4/"):]
    try:
        if tail == "overview":
            _json(handler, _overview())
        elif tail == "domains":
            _json(handler, _domains())
        elif tail == "instances":
            _json(handler, _instances(_qs_get(qs, "domain_id")))
        elif tail == "tasks":
            if _qs_get(qs, "health") == "1" or tail == "tasks/health":
                _json(handler, _health())
            else:
                _json(handler, _tasks_list(_qs_get(qs, "domain_id"), _qs_get(qs, "status")))
        elif tail == "tasks/health":
            _json(handler, _health())
        elif tail == "registry":
            _json(handler, _registry())
        else:
            _json(handler, {"ok": False, "error": "unknown endpoint: " + tail}, 404)
    except Exception as exc:
        _json(handler, {"ok": False, "error": str(exc)[:200]}, 500)
    return True


def handle_post(handler, path):
    """POST 分发：/api/intel0/v4/tasks。"""
    if path != "/api/intel0/v4/tasks":
        return False
    try:
        length = int(handler.headers.get("Content-Length") or 0)
        body = handler.rfile.read(length) if length else b""
        obj, status = _create_tasks(handler, body)
        _json(handler, obj, status)
    except Exception as exc:
        _json(handler, {"ok": False, "error": str(exc)[:200]}, 500)
    return True
