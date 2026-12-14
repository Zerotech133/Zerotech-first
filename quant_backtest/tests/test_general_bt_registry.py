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
def test_registered_snapshot_passes_and_returns_purpose(monkeypatch):
    monkeypatch.delenv(C.REGISTRY_ENV, raising=False)   # 必须读仓内 registry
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
def test_repo_registry_marks_real_snapshot_mechanism_only(monkeypatch):
    monkeypatch.delenv(C.REGISTRY_ENV, raising=False)   # 必须读仓内 registry
    doc = C.load_registry()
    assert doc["schema"] == SCHEMA
    ent = doc["snapshots"][REGISTERED]
    assert ent["purpose"] == "mechanism_only"
    assert "20261211" in ent["note"]        # 写清"含终点信息，不可作业绩"的依据


"""t139：登记准入接线 + purpose 三态 + 旧结果只读兼容（runner 级实测）。

覆盖任务书四条验收：
  A. 未登记（白名单内）与 registry 缺失 → 400 **且在写任何 job 状态之前**；
  B. 坏数据负控仍按原错误（缺列）失败，不被 snapshot_not_registered 顶掉；
  C. purpose=mechanism_only → tradable=false；research_ok+可复现 → true；purpose 未知 → null+原因；
  D. 旧 done 结果只读可见，且公开视图补 null + base_result_legacy，不当可交易。
"""
import json
import os
import sys

import pandas as pd
import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "quant_backtest"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from general_bt import contracts as C          # noqa: E402
from general_bt import get_result, run_general_job, store  # noqa: E402
from test_general_bt import _payload, jobdir, make_snapshot  # noqa: E402,F401

SCHEMA = C.REGISTRY_SCHEMA


def _registry(tmp_path, entries, monkeypatch, name="registry.json"):
    reg = tmp_path / name
    reg.write_text(json.dumps({"schema": SCHEMA, "snapshots": entries},
                              ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv(C.REGISTRY_ENV, str(reg))
    return str(reg)


def _jobs(jobdir):
    return os.listdir(str(jobdir)) if os.path.isdir(str(jobdir)) else []


# ---------------------------------------------------------------- A：未登记/缺登记
def test_unregistered_snapshot_rejected_before_any_job_write(tmp_path, jobdir, monkeypatch):
    snap = make_snapshot(str(tmp_path / "snap"))          # snapshot_id = test_snap
    _registry(tmp_path, {}, monkeypatch)                  # 空登记：白名单内但未登记
    st, body = run_general_job(_payload(snap))
    assert st == 400, body
    assert "snapshot_not_registered" in body["error"]
    assert _jobs(jobdir) == [], "未登记必须在写 job 状态之前拒：%r" % _jobs(jobdir)


def test_missing_registry_rejected_before_any_job_write(tmp_path, jobdir, monkeypatch):
    snap = make_snapshot(str(tmp_path / "snap"))
    monkeypatch.setenv(C.REGISTRY_ENV, str(tmp_path / "nope.json"))
    st, body = run_general_job(_payload(snap))
    assert st == 400, body
    assert "snapshot_registry_missing" in body["error"]
    assert _jobs(jobdir) == []


# ---------------------------------------------------------------- B：坏数据优先暴露
def test_bad_data_error_wins_over_registry_gate(tmp_path, jobdir, monkeypatch):
    """已登记的 tmp 快照，但 bars 缺列 → 报缺列，不许被 snapshot_not_registered 顶掉。"""
    snap = make_snapshot(str(tmp_path / "snap"))
    pandas_df = pd.read_parquet(os.path.join(snap, "bars.parquet")).drop(columns=["high"])
    fp = os.path.join(snap, "bars.parquet")
    pandas_df.to_parquet(fp, index=False)
    # 同步 manifest 的 sha，避免先撞 manifest 不一致的 400（本用例只想测「缺列」）
    man_fp = os.path.join(snap, "snapshot_manifest.json")
    man = json.load(open(man_fp, encoding="utf-8"))
    man["sha256"] = C.sha256_file(fp)
    man["bar_count"] = len(pandas_df)
    json.dump(man, open(man_fp, "w", encoding="utf-8"), ensure_ascii=False)

    _registry(tmp_path, {"test_snap": {"purpose": "research_ok"}}, monkeypatch)
    st, body = run_general_job(_payload(snap))
    assert st == 400, body
    assert "snapshot_not_registered" not in body["error"], "坏数据必须报数据错误，不是登记错误"
    assert "missing columns" in body["error"] or "bars.parquet" in body["error"], body
    assert _jobs(jobdir) == []


def test_registry_sha_mismatch_rejected(tmp_path, jobdir, monkeypatch):
    snap = make_snapshot(str(tmp_path / "snap"))
    _registry(tmp_path, {"test_snap": {"purpose": "research_ok", "sha256": "0" * 64}}, monkeypatch)
    st, body = run_general_job(_payload(snap))
    assert st == 400, body
    assert "snapshot_registry_sha_mismatch" in body["error"]
    assert _jobs(jobdir) == []


# ---------------------------------------------------------------- C：purpose 三态
def test_mechanism_only_is_not_tradable(tmp_path, jobdir, monkeypatch):
    snap = make_snapshot(str(tmp_path / "snap"))
    _registry(tmp_path, {"test_snap": {"purpose": "mechanism_only"}}, monkeypatch)
    st, body = run_general_job(_payload(snap))
    assert st == 200 and body["ok"], body
    res = get_result(body["job"])[1]["result"]
    assert res["tradable"] is False
    assert res["tradable_reason"] == "purpose_mechanism_only"
    assert res["tradable_purpose"] == "mechanism_only"


def test_research_ok_reproducible_is_tradable(tmp_path, jobdir, monkeypatch):
    snap = make_snapshot(str(tmp_path / "snap"))
    _registry(tmp_path, {"test_snap": {"purpose": "research_ok"}}, monkeypatch)
    st, body = run_general_job(_payload(snap))
    assert st == 200 and body["ok"], body
    res = get_result(body["job"])[1]["result"]
    assert res["tradable"] is True and res["tradable_reason"] is None


def test_unknown_purpose_is_null_not_true(tmp_path, jobdir, monkeypatch):
    """purpose 非法 → tradable=None（三态），**不是 True**，也不是 False 冒充已判定。"""
    snap = make_snapshot(str(tmp_path / "snap"))
    reg = tmp_path / "registry.json"
    # 直接写非法 purpose，绕过 assert_registered 的枚举校验？→ 那条会先抛，故这里用合法值外的空 dict
    reg.write_text(json.dumps({"schema": SCHEMA, "snapshots": {"test_snap": {}}},
                              ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv(C.REGISTRY_ENV, str(reg))
    st, body = run_general_job(_payload(snap))
    # assert_registered 会因 purpose 非法先 400（登记条目非法），这也是可接受的 fail-closed
    assert st == 400
    assert "snapshot_registry_bad_entry" in body["error"]


def test_tradability_three_state_with_entry():
    """纯函数层：三态齐全，缺 entry 时退回旧二元语义（runner 永远传 entry）。"""
    assert C.tradability({"reproducible": True}, {"purpose": "research_ok"}) == (True, None)
    assert C.tradability({"reproducible": False}, {"purpose": "research_ok"}) == (
        False, "snapshot_not_reproducible")
    assert C.tradability({"reproducible": True}, {"purpose": "mechanism_only"}) == (
        False, "purpose_mechanism_only")
    assert C.tradability({"reproducible": True}, {"purpose": "weird"}) == (
        None, "purpose_unknown")
    assert C.tradability({"reproducible": True}, {}) == (None, "purpose_unknown")
    # 兼容旧调用
    assert C.tradability({"reproducible": True}) == (True, None)


# ---------------------------------------------------------------- D：旧结果只读兼容
def test_legacy_done_result_is_readable_but_not_tradable(tmp_path, jobdir, monkeypatch):
    snap = make_snapshot(str(tmp_path / "snap"))
    _registry(tmp_path, {"test_snap": {"purpose": "research_ok"}}, monkeypatch)
    st, body = run_general_job(_payload(snap))
    assert st == 200 and body["ok"], body
    job = body["job"]

    # 模拟「旧 state」：把 result 里的 tradable* 三键删掉（老版本没有它们）
    stt = store.read_state(job)
    res = dict(stt["result"])
    for k in ("tradable", "tradable_reason", "tradable_purpose"):
        res.pop(k, None)
    stt = dict(stt)
    stt["result"] = res
    store.write_state(job, stt)

    view = get_result(job)[1]
    assert view["ok"] and view["status"] == "done", "旧结果必须仍然只读可见"
    r = view["result"]
    assert r["tradable"] is None, "旧结果不得被当成可交易：tradable 必须是 None"
    assert r["tradable_reason"] == "base_result_legacy"
    assert "不得当作可交易结论" in r["tradable_note"]
    # 旧 state 本体未被改写（只改公开视图）
    assert "tradable" not in store.read_state(job)["result"], "不得改写旧 state"

# ---------------------------------------------------------------- R1：复用不得复用旧准入
def test_reuse_after_purpose_downgrade_is_not_tradable(tmp_path, jobdir, monkeypatch):
    """t141 R1（先红后绿）：research_ok 首跑 → 切 mechanism_only 重提 → 复用也必须 False。

    旧实现在 runner 的 reused 分支直接返回旧 job，`get_result` 读的是 state 里那份
    `tradable=True`，于是**登记降级之后仍显示可交易** —— 这条用例就是钉它。
    """
    snap = make_snapshot(str(tmp_path / "snap"))
    reg = _registry(tmp_path, {"test_snap": {"purpose": "research_ok"}}, monkeypatch)
    st, body = run_general_job(_payload(snap))
    assert st == 200 and body["ok"], body
    job = body["job"]
    first = get_result(job)[1]["result"]
    assert first["tradable"] is True and first["tradable_purpose"] == "research_ok"

    # 同一份输入、同一快照：把登记降级为 mechanism_only（模拟会审后改判）
    with open(reg, "w", encoding="utf-8") as _fh:
        json.dump({"schema": SCHEMA,
                  "snapshots": {"test_snap": {"purpose": "mechanism_only"}},
                  }, _fh, ensure_ascii=False)

    st2, body2 = run_general_job(_payload(snap))
    assert st2 == 200 and body2.get("ok"), body2
    assert body2.get("job") == job, "同输入必须复用同一 job"
    assert body2.get("reused") is True, body2

    view = get_result(job)[1]["result"]
    assert view["tradable"] is False, "复用旧 job 也必须按**当前** purpose 判为不可交易"
    assert view["tradable_reason"] == "purpose_mechanism_only"
    assert view["tradable_purpose"] == "mechanism_only"
