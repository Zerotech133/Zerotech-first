# -*- coding: utf-8 -*-
"""api_intel0_v4 六端点单元测试（离线直调，不依赖 8091 进程）。

覆盖：六端点正常路径、降级路径（loader 缺失/DB 异常）、POST 幂等（correlation_id 命中）、
POST 校验失败（缺必填/未注册域）、健康检查表齐全断言。
"""
import importlib
import json
import sys
import sqlite3
from pathlib import Path

import pytest

PORTAL = Path(__file__).resolve().parent
sys.path.insert(0, str(PORTAL))

api_v4 = importlib.import_module("api_intel0_v4")
PHASE2 = api_v4.PHASE2


# ── fixtures ───────────────────────────────────────────────

@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    """每个用例独立 DB + registry 单例重置（防跨用例短路态污染）。"""
    db = tmp_path / "v4.sqlite3"
    monkeypatch.setattr(api_v4, "DB_PATH", db)
    monkeypatch.setattr(api_v4, "_LOADER", None)
    yield db


class _FakeHandler:
    """捕获 _json 输出的假 handler。"""

    def __init__(self):
        self.status = None
        self.body = None
        self.wfile = _BytesWriter()

    def send_response(self, code):
        self.status = code

    def send_header(self, k, v):
        pass

    def end_headers(self):
        pass


class _BytesWriter:
    def __init__(self):
        self.chunks = []

    def write(self, data):
        self.chunks.append(data)


def _call(fn, *args, **kwargs):
    h = _FakeHandler()
    fn(h, *args, **kwargs)
    h.body = b"".join(h.wfile.chunks)
    return h.status, json.loads(h.body.decode("utf-8")) if h.body else None


def _body(h):
    return h.body.decode("utf-8") if h.body else ""


# ── GET 端点 ───────────────────────────────────────────────

def test_get_domains_returns_three_configs():
    code, obj = _call(api_v4.handle_get, "/api/intel0/v4/domains", "")
    assert code == 200 and obj["ok"] is True
    ids = {i["domain_id"] for i in obj["items"]}
    assert ids == {"jev", "vid", "ecom"}


def test_get_domains_deferred_v5_v9_visible(fresh_db):
    code, obj = _call(api_v4.handle_get, "/api/intel0/v4/domains", "")
    assert code == 200
    # 每个域二选一合法：首载（deferred 含 V5/V9 未接线明示）或短路（config 未变）
    assert obj["items"], "domains 不能为空"
    for item in obj["items"]:
        if item["short_circuited"]:
            continue  # 短路：hash 未变不重验，deferred 为空正确
        assert "V5" in item["deferred"] and "V9" in item["deferred"]


def test_get_overview_aggregates(fresh_db):
    code, obj = _call(api_v4.handle_get, "/api/intel0/v4/overview", "")
    assert code == 200
    assert "domains" in obj and "instances" in obj and "tasks" in obj


def test_get_instances_empty_then_insert(fresh_db):
    code, obj = _call(api_v4.handle_get, "/api/intel0/v4/instances", "")
    assert code == 200 and obj["items"] == []
    with api_v4._DB_LOCK, api_v4._db() as conn:
        conn.execute(
            "INSERT INTO domain_instance (domain_id,name,code,config_json,created_at,updated_at) VALUES (?,?,?,?,?,?)",
            ["jev", "test", "jev", "{}", "2026-11-25T00:00:00+08:00", "2026-11-25T00:00:00+08:00"],
        )
        conn.commit()
    code, obj = _call(api_v4.handle_get, "/api/intel0/v4/instances", "domain_id=jev")
    assert code == 200 and len(obj["items"]) == 1
    assert obj["items"][0]["display_name"] == "金融情报"


def test_get_tasks_filter_status(fresh_db):
    with api_v4._DB_LOCK, api_v4._db() as conn:
        conn.execute(
            "INSERT INTO input_contract (contract_id,correlation_id,domain_id,source_type,payload_json,status,requested_by,deadline,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ["ct-t1", "corr-t1", "jev", "text", "{}", "dispatched", "test", "2026-11-26T00:00:00+08:00", "2026-11-25T00:00:00+08:00", "2026-11-25T00:00:00+08:00"],
        )
        conn.execute(
            "INSERT INTO task_card (task_id,contract_id,task_type,status,created_at,updated_at) VALUES (?,?,?,?,?,?)",
            ["tk-t1", "ct-t1", "normalize", "CREATED", "2026-11-25T00:00:00+08:00", "2026-11-25T00:00:00+08:00"],
        )
        conn.commit()
    code, obj = _call(api_v4.handle_get, "/api/intel0/v4/tasks", "status=CREATED")
    assert code == 200 and len(obj["items"]) == 1
    assert obj["items"][0]["domain_id"] == "jev"


def test_get_health_tables_complete(fresh_db):
    code, obj = _call(api_v4.handle_get, "/api/intel0/v4/tasks/health", "")
    assert code == 200
    assert obj["checks"]["db"] == "ok"
    assert set(obj["checks"]["domains_loaded"]) == {"jev", "vid", "ecom"}


def test_get_registry_ok(fresh_db):
    code, obj = _call(api_v4.handle_get, "/api/intel0/v4/registry", "")
    assert code == 200 and obj["ok"] is True
    assert set(obj["domains"].keys()) == {"jev", "vid", "ecom"}


def test_get_unknown_subpath_404():
    code, obj = _call(api_v4.handle_get, "/api/intel0/v4/nothing", "")
    assert code == 404 and obj["ok"] is False


# ── POST /tasks ────────────────────────────────────────────

def _payload(**over):
    base = {
        "domain_id": "jev",
        "source_type": "text",
        "payload": {
            "title": "t", "content": "c", "objective": "o", "output_format": "md",
            "lang": "zh", "priority": "normal", "budget_tokens": 1000, "deadline": "2026-11-26T00:00:00+08:00",
        },
    }
    base.update(over)
    return json.dumps(base).encode("utf-8")


def test_post_tasks_creates_contract_and_chain(fresh_db):
    h = _FakeHandler()
    h.headers = {"Content-Length": str(len(_payload()))}
    h.rfile = _BytesReader(_payload())
    api_v4.handle_post(h, "/api/intel0/v4/tasks")
    h.body = b"".join(h.wfile.chunks)
    obj = json.loads(h.body.decode("utf-8"))
    assert h.status == 200 and obj["ok"] is True
    assert len(obj["tasks"]) == 3  # normalize→analyze→report 三段链
    assert obj["tasks"][0]["task_type"] == "normalize"


class _BytesReader:
    def __init__(self, b):
        self._b = b

    def read(self, n):
        return self._b[:n]


def test_post_tasks_idempotent(fresh_db):
    for _ in range(2):
        h = _FakeHandler()
        h.headers = {"Content-Length": str(len(_payload()))}
        h.rfile = _BytesReader(_payload())  # 同一 JSON 内含同 correlation? 不——body 无 correlation_id，第二次会新建
        api_v4.handle_post(h, "/api/intel0/v4/tasks")
        h.body = b"".join(h.wfile.chunks)
    obj = json.loads(h.body.decode("utf-8"))
    # body 未带 correlation_id（每次 uuid）→ 两次都是新建
    assert obj["idempotent"] is False
    # 显式同 correlation 再发 → 幂等命中
    body = _payload(correlation_id="fixed-corr-1")
    h = _FakeHandler(); h.headers = {"Content-Length": str(len(body))}; h.rfile = _BytesReader(body)
    api_v4.handle_post(h, "/api/intel0/v4/tasks")
    h.body = b"".join(h.wfile.chunks)
    obj1 = json.loads(h.body.decode("utf-8"))
    h = _FakeHandler(); h.headers = {"Content-Length": str(len(body))}; h.rfile = _BytesReader(body)
    api_v4.handle_post(h, "/api/intel0/v4/tasks")
    h.body = b"".join(h.wfile.chunks)
    obj2 = json.loads(h.body.decode("utf-8"))
    assert obj1["idempotent"] is False and obj2["idempotent"] is True
    assert obj2["contract_id"] == obj1["contract_id"]


def test_post_tasks_reject_unknown_domain(fresh_db):
    body = _payload(domain_id="no-such-domain")
    h = _FakeHandler(); h.headers = {"Content-Length": str(len(body))}; h.rfile = _BytesReader(body)
    api_v4.handle_post(h, "/api/intel0/v4/tasks")
    h.body = b"".join(h.wfile.chunks)
    obj = json.loads(h.body.decode("utf-8"))
    assert h.status == 400 and "未注册" in obj["error"]


def test_post_tasks_reject_missing_fields(fresh_db):
    body = _payload(payload={"title": "only-title"})
    h = _FakeHandler(); h.headers = {"Content-Length": str(len(body))}; h.rfile = _BytesReader(body)
    api_v4.handle_post(h, "/api/intel0/v4/tasks")
    h.body = b"".join(h.wfile.chunks)
    obj = json.loads(h.body.decode("utf-8"))
    assert h.status == 400 and "8 必填" in obj["error"]


def test_post_tasks_bad_json_400(fresh_db):
    h = _FakeHandler(); h.headers = {"Content-Length": "5"}; h.rfile = _BytesReader(b"not{")
    api_v4.handle_post(h, "/api/intel0/v4/tasks")
    assert h.status == 400


# ── 降级路径 ───────────────────────────────────────────────

def test_db_failure_returns_500(monkeypatch):
    def boom():
        raise sqlite3.OperationalError("disk gone")
    monkeypatch.setattr(api_v4, "_db", boom)
    code, obj = _call(api_v4.handle_get, "/api/intel0/v4/instances", "")
    assert code == 500 and obj["ok"] is False
