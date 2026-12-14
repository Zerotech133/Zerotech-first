# -*- coding: utf-8 -*-
"""数据仓查询读层真源切换隔离测试（t_7d90d23c，2026-12-14）。

覆盖验收判据：
- 负控：同一查询对 11-02 旧 inventory 输入必须 state=stale（data_date=旧 mtime）；
- 正控：对 data_catalog.yaml 真源（fixture catalog，mtime=今天）应 state=ok 且 rows
  包含对应交易日（从 sqlite 文件独立核对）；
- 无数据 → no_data；不存在 id → 404；缺 id → 400；越权路径 → 403。
全部隔离：fixture 文件在 tmp_path，不读生产 catalog/inventory、不连 PG。
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
for _p in (ROOT, ROOT / "portal", ROOT / "tools" / "datawarehouse"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import api_dw_registry as DW  # noqa: E402
from dataset_registry import DatasetRegistry  # noqa: E402


class _FakeHandler:
    def __init__(self):
        self.last = None
        self.status = 200

    def _json(self, obj, status=200):
        self.last = obj
        self.status = status


@pytest.fixture(autouse=True)
def _reset_reg(monkeypatch):
    """每个用例注入自己的 registry，并重置 freshness 缓存。"""
    monkeypatch.setattr(DW, "_REG", None)
    DW._FRESHNESS_CACHE.clear()
    yield
    DW._FRESHNESS_CACHE.clear()


def _write_sqlite(db: Path, rows):
    con = sqlite3.connect(db)
    con.execute("create table daily (ts_code text, trade_date text, close real)")
    con.executemany("insert into daily values (?,?,?)", rows)
    con.commit()
    con.close()


def _write_inventory(path: Path, rows, mtime: float | None = None):
    payload = {"summary": {"total": len(rows)}, "datasets": rows}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _write_catalog(path: Path, rows, mtime: float | None = None):
    payload = {"version": 1, "datasets": rows}
    path.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
                    encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _row_sqlite(db: Path, dataset_id="ts_daily", registered=True, exposed=True):
    return {
        "suggested_id": dataset_id,   # inventory JSON 行用 suggested_id（registry 旧口径）
        "dataset_id": dataset_id,     # catalog 行用 dataset_id（真源口径）
        "domain": "接口数据",
        "label": "daily_db.daily",
        "kind": "sqlite_table",
        "path": str(db).replace("\\", "/"),
        "registered": registered,
        "exposed": exposed,
        "owner": "DATA1",
    }


def _query(reg):
    DW._REG = reg
    h = _FakeHandler()
    DW.handle_get(h, "/api/dw/query",
                  "id=ts_daily&limit=3&since=20261211")
    return h


# ── 负控：11-02 旧 inventory 输入 → stale ─────────────────────────
def test_query_old_inventory_input_is_stale(tmp_path):
    db = tmp_path / "daily.db"
    _write_sqlite(db, [("000001.SZ", "20261211", 12.1)])
    old = time.time() - 23 * 86400  # 23 天前（> STALE_DAYS=7）
    inv = _write_inventory(tmp_path / "dataset_inventory_20261102.json",
                           [_row_sqlite(db)], mtime=old)
    reg = DatasetRegistry(inv, allowed_roots=[tmp_path], pg_dsn="", temp_whitelist=[])
    h = _query(reg)
    assert h.status == 200
    assert h.last["state"] == "stale", h.last
    # 数据时点 = 旧 inventory mtime，不是今天的交易日期
    expect_date = date.fromtimestamp(old).isoformat()
    assert h.last["data_date"] == expect_date
    # 行本身仍含真行（负控是时点 stale，不是数据缺失）
    assert any(r[1] == "20261211" for r in h.last.get("rows", []))


# ── 正控：catalog 真源（mtime=今天）→ ok，行含交易日 ──────────────
def test_query_catalog_real_source_ok(tmp_path):
    db = tmp_path / "daily.db"
    _write_sqlite(db, [("000001.SZ", "20261211", 12.1), ("000001.SZ", "20261212", 12.3)])
    cat = _write_catalog(tmp_path / "data_catalog.yaml",
                         [_row_sqlite(db)], mtime=time.time())
    reg = DatasetRegistry(catalog_path=cat, allowed_roots=[tmp_path],
                          pg_dsn="", temp_whitelist=[])
    assert reg.inventory_source == "data_catalog_yaml"
    h = _query(reg)
    assert h.status == 200
    assert h.last["state"] == "ok", h.last
    # 独立核对：从 sqlite 文件直接读 trade_date，断言响应行包含它
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        file_dates = sorted(r[0] for r in
                            con.execute("select distinct trade_date from daily"))
    finally:
        con.close()
    assert "20261211" in file_dates
    got_dates = sorted({r[1] for r in h.last.get("rows", [])})
    assert "20261211" in got_dates
    # 时点 = catalog mtime（登记时点口径）
    assert h.last["data_date"] == date.today().isoformat()


# ── no_data：查询命中 0 行 ─────────────────────────────────────────
def test_query_no_data(tmp_path):
    db = tmp_path / "daily.db"
    _write_sqlite(db, [("000001.SZ", "20261210", 12.1)])
    cat = _write_catalog(tmp_path / "data_catalog.yaml",
                         [_row_sqlite(db)], mtime=time.time())
    reg = DatasetRegistry(catalog_path=cat, allowed_roots=[tmp_path],
                          pg_dsn="", temp_whitelist=[])
    h = _FakeHandler()
    DW._REG = reg
    # since 在最新数据之后 → 无命中
    DW.handle_get(h, "/api/dw/query", "id=ts_daily&limit=3&since=20261231")
    assert h.status == 200
    assert h.last["state"] == "no_data", h.last


# ── 404 / 400 / 403 ────────────────────────────────────────────────
def test_unknown_id_404_and_missing_id_400(tmp_path):
    db = tmp_path / "daily.db"
    _write_sqlite(db, [("000001.SZ", "20261211", 12.1)])
    cat = _write_catalog(tmp_path / "data_catalog.yaml",
                         [_row_sqlite(db)], mtime=time.time())
    reg = DatasetRegistry(catalog_path=cat, allowed_roots=[tmp_path],
                          pg_dsn="", temp_whitelist=[])
    DW._REG = reg
    h = _FakeHandler()
    DW.handle_get(h, "/api/dw/query", "id=__definitely_missing__")
    assert h.status == 404
    h2 = _FakeHandler()
    DW.handle_get(h2, "/api/dw/query", "since=20261211")
    assert h2.status == 400


def test_outside_allowed_roots_403(tmp_path):
    db = tmp_path / "daily.db"
    _write_sqlite(db, [("000001.SZ", "20261211", 12.1)])
    cat = _write_catalog(tmp_path / "data_catalog.yaml",
                         [_row_sqlite(db)], mtime=time.time())
    # allowed_roots 收窄到另一个目录 → 数据集路径越权
    other = tmp_path / "allowed_only"
    other.mkdir()
    reg = DatasetRegistry(catalog_path=cat, allowed_roots=[other],
                          pg_dsn="", temp_whitelist=[])
    DW._REG = reg
    h = _FakeHandler()
    DW.handle_get(h, "/api/dw/query", "id=ts_daily&limit=3&since=20261211")
    assert h.status == 403, (h.status, h.last)


# ── stats 口径：catalog 真源 total 随 catalog 实列 ─────────────────
def test_stats_source_caliber(tmp_path):
    db = tmp_path / "daily.db"
    _write_sqlite(db, [("000001.SZ", "20261211", 12.1)])
    cat = _write_catalog(tmp_path / "data_catalog.yaml",
                         [_row_sqlite(db)], mtime=time.time())
    reg = DatasetRegistry(catalog_path=cat, allowed_roots=[tmp_path],
                          pg_dsn="", temp_whitelist=[])
    st = reg.stats()
    assert st["total"] == 1 and st["registered"] == 1
    DW._REG = reg
    h = _FakeHandler()
    DW.handle_get(h, "/api/dw/stats", "")
    assert h.last["ok"] is True
    assert h.last["inventory_source"] == "data_catalog_yaml"
