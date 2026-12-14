# -*- coding: utf-8 -*-
"""t120 / P1-1：快照准入登记 registry 的判据（含 fail-closed 负控）。

四条判据（对应任务书）：
  1. 未登记 id → assert_registered 抛错且消息含 snapshot_not_registered
  2. 已登记 id（real_cn_daily_20261213）→ 通过，且能读回 purpose=mechanism_only
  3. registry.json 不存在 → fail-closed 抛错（不静默放行）
  4. registry.json 格式坏（非法 JSON / 缺 schema / snapshots 非对象）→ 抛错且消息可辨

外加两条补充：purpose 非法要拦；登记文件原件必须真的把真实快照标成 mechanism_only。
所有临时登记都写到 pytest 的 tmp_path，**不触碰仓内 registry.json 与任何快照目录**。
"""
import json
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "quant_backtest"))

from general_bt import contracts as C  # noqa: E402

REGISTERED = "real_cn_daily_20261213"
SCHEMA = "general_bt/snapshot_registry/v1"


def _write(tmp_path, doc, name="registry.json"):
    p = tmp_path / name
    p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return str(p)


# ---------------------------------------------------------------- 判据 1
def test_unregistered_snapshot_is_rejected():
    with pytest.raises(C.ContractError) as ei:
        C.assert_registered("snap_does_not_exist")
    msg = str(ei.value)
    assert "snapshot_not_registered" in msg
    assert "snap_does_not_exist" in msg          # 消息要能定位是哪个 id


# ---------------------------------------------------------------- 判据 2
def test_registered_snapshot_passes_and_returns_purpose():
    ent = C.assert_registered(REGISTERED)
    assert ent["purpose"] == "mechanism_only"
    for k in ("registered_at", "registered_by", "note"):
        assert ent.get(k), "登记项缺 %s" % k


# ---------------------------------------------------------------- 判据 3
def test_missing_registry_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv(C.REGISTRY_ENV, str(tmp_path / "nope.json"))
    with pytest.raises(C.ContractError) as ei:
        C.assert_registered(REGISTERED)
    assert "snapshot_registry_missing" in str(ei.value)
    # 连"已登记 id"也必须被挡住：文件没了就是没登记，不是"默认全放行"
    assert C.registry_path() == str(tmp_path / "nope.json")


# ---------------------------------------------------------------- 判据 4
def test_invalid_json_is_rejected(tmp_path, monkeypatch):
    p = tmp_path / "bad.json"
    p.write_text("{ this is not json", encoding="utf-8")
    monkeypatch.setenv(C.REGISTRY_ENV, str(p))
    with pytest.raises(C.ContractError) as ei:
        C.assert_registered(REGISTERED)
    assert "snapshot_registry_invalid_json" in str(ei.value)


def test_missing_schema_is_rejected(tmp_path, monkeypatch):
    p = _write(tmp_path, {"snapshots": {}})
    monkeypatch.setenv(C.REGISTRY_ENV, p)
    with pytest.raises(C.ContractError) as ei:
        C.assert_registered(REGISTERED)
    assert "snapshot_registry_bad_schema" in str(ei.value)


def test_wrong_schema_is_rejected(tmp_path, monkeypatch):
    p = _write(tmp_path, {"schema": "general_bt/snapshot_registry/v0", "snapshots": {}})
    monkeypatch.setenv(C.REGISTRY_ENV, p)
    with pytest.raises(C.ContractError) as ei:
        C.assert_registered(REGISTERED)
    assert "snapshot_registry_bad_schema" in str(ei.value)


def test_snapshots_not_mapping_is_rejected(tmp_path, monkeypatch):
    p = _write(tmp_path, {"schema": SCHEMA, "snapshots": ["real_cn_daily_20261213"]})
    monkeypatch.setenv(C.REGISTRY_ENV, p)
    with pytest.raises(C.ContractError) as ei:
        C.assert_registered(REGISTERED)
    assert "snapshot_registry_bad_schema" in str(ei.value)


# ---------------------------------------------------------------- 补充负控
def test_illegal_purpose_is_rejected(tmp_path, monkeypatch):
    p = _write(tmp_path, {"schema": SCHEMA,
                          "snapshots": {REGISTERED: {"purpose": "tradable"}}})
    monkeypatch.setenv(C.REGISTRY_ENV, p)
    with pytest.raises(C.ContractError) as ei:
        C.assert_registered(REGISTERED)
    assert "snapshot_registry_bad_entry" in str(ei.value)


def test_registry_does_not_leak_when_snapshot_unregistered_but_dir_exists(tmp_path, monkeypatch):
    """目录存在但未登记 → 仍必须拒（白名单与登记是两个问题，不能互相顶替）。"""
    snap_dir = tmp_path / "fake_snap"
    snap_dir.mkdir()
    (snap_dir / "bars.parquet").write_bytes(b"not a real parquet")
    p = _write(tmp_path, {"schema": SCHEMA, "snapshots": {}})
    monkeypatch.setenv(C.REGISTRY_ENV, p)
    monkeypatch.setenv("GENERAL_BT_SNAPSHOT_ROOT", str(tmp_path))
    assert C.assert_snapshot_allowed(str(snap_dir)) == os.path.realpath(str(snap_dir))
    with pytest.raises(C.ContractError) as ei:
        C.assert_registered("fake_snap")
    assert "snapshot_not_registered" in str(ei.value)


# ---------------------------------------------------------------- 文件原件
def test_repo_registry_marks_real_snapshot_mechanism_only():
    doc = C.load_registry()
    assert doc["schema"] == SCHEMA
    ent = doc["snapshots"][REGISTERED]
    assert ent["purpose"] == "mechanism_only"
    assert "20261211" in ent["note"]        # 写清"含终点信息，不可作业绩"的依据
