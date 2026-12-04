# -*- coding: utf-8 -*-
"""data_hub.ingest 四道闸的用例。

守的是 2026-11-26 审计出来/修过的缺陷：
    · 闸② check_rows 曾被 scan_inbox 漏调 → 预判说 ready、真投递才拒
    · register_catalog 曾漏写 verification_status → 重投后变 None
    · manifest 必填字段 / 空 producer / 不安全名字
    · 幂等闸的三种模式（new / 替换 / 拒绝）

不碰生产仓：所有路径由 sandbox fixture 指到 tmp_path。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pandas as pd
import pytest

import data_hub.ingest as I

# ───────────────────────────── fixtures ─────────────────────────────


@pytest.fixture()
def sb(tmp_path, monkeypatch):
    """把 ingest 的所有路径常量指到 tmp_path，避免碰生产仓。"""
    data = tmp_path / "qb" / "data"
    inbox = data / "_inbox"
    curated = data / "_curated"
    inbox.mkdir(parents=True)
    curated.mkdir(parents=True)
    cat = data / "catalog.json"
    cat.write_text(json.dumps({"version": 1, "tables": {}, "aliases": {}}),
                   encoding="utf-8")
    ds_cat = tmp_path / "data_catalog.yaml"
    ds_cat.write_text("datasets: []\n", encoding="utf-8")

    monkeypatch.setattr(I, "REPO", tmp_path)
    monkeypatch.setattr(I, "DATA_ROOT", data)
    monkeypatch.setattr(I, "INBOX", inbox)
    monkeypatch.setattr(I, "CURATED", curated)
    monkeypatch.setattr(I, "CATALOG_FILE", cat)
    monkeypatch.setattr(I, "DATASET_CATALOG", ds_cat)
    return SimpleNamespace(inbox=inbox, curated=curated, cat=cat, tmp=tmp_path)


GOOD_MANIFEST = {
    "dataset": "ds1", "team": "t1", "domain": "alt", "freq": "D",
    "date_col": "trade_date", "key_cols": ["sid"],
    "producer": "验收", "upstream": "构造", "description": "用例数据",
    "rows": 2,
}


def make_case(sb, *, team="t1", dataset="ds1", manifest=None, rows=2,
              key_null=False):
    """造一个收件箱投递。"""
    d = sb.inbox / team / dataset
    d.mkdir(parents=True, exist_ok=True)
    ids = ["A%d" % (i + 1) for i in range(rows)]
    if key_null and rows >= 2:
        ids[1] = None
    pd.DataFrame({
        "sid": ids,
        "trade_date": ["2026112%d" % (i + 1) for i in range(rows)],
        "v": [float(i) for i in range(rows)],
    }).to_parquet(d / "data.parquet", index=False)
    m = dict(GOOD_MANIFEST)
    m.update({"team": team, "dataset": dataset, "rows": rows})
    if manifest:
        m.update(manifest)
    (d / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    return d, m


# ───────────────────────────── 闸① 契约 ─────────────────────────────


@pytest.mark.parametrize("field", list(I.REQUIRED_FIELDS))
def test_manifest_requires_each_field(field):
    """9 个必填字段，每缺一个都要拒。"""
    m = dict(GOOD_MANIFEST)
    del m[field]
    with pytest.raises(I.Reject) as ei:
        I.validate_manifest(m)
    assert "缺必填字段" in str(ei.value)
    assert field in str(ei.value)


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_blank_producer_rejected(blank):
    """producer 是定责字段，空白等同缺失。"""
    m = dict(GOOD_MANIFEST, producer=blank)
    with pytest.raises(I.Reject) as ei:
        I.validate_manifest(m)
    assert "producer" in str(ei.value)


@pytest.mark.parametrize("bad", ["Team1", "t/1", "t\\1", "../t", "_t", "t 1", "T"])
def test_unsafe_team_rejected(bad):
    """team/dataset 只允许小写字母数字下划线连字符。"""
    m = dict(GOOD_MANIFEST, team=bad)
    with pytest.raises(I.Reject) as ei:
        I.validate_manifest(m)
    assert "只允许小写字母" in str(ei.value)


def test_valid_manifest_passes():
    """正向对照：合法 manifest 不该被拒。"""
    I.validate_manifest(dict(GOOD_MANIFEST))     # 不抛即通过


# ───────────────────────────── 闸② 可读 ─────────────────────────────


def test_check_rows_mismatch():
    df = pd.DataFrame({"sid": ["a", "b"]})
    m = dict(GOOD_MANIFEST, rows=999)
    with pytest.raises(I.Reject) as ei:
        I.check_rows(df, m, __import__("pathlib").Path("x.parquet"))
    assert "闸②" in str(ei.value)
    assert "999" in str(ei.value)


def test_check_rows_match_passes():
    """正向对照：行数对上不该拒。"""
    df = pd.DataFrame({"sid": ["a", "b"]})
    I.check_rows(df, dict(GOOD_MANIFEST, rows=2), __import__("pathlib").Path("x.parquet"))


def test_check_rows_no_declared_passes():
    """manifest 不写 rows 时跳过对账。"""
    df = pd.DataFrame({"sid": ["a"]})
    m = dict(GOOD_MANIFEST)
    del m["rows"]
    I.check_rows(df, m, __import__("pathlib").Path("x.parquet"))


# ───────────────────────────── 闸③ 质量 ─────────────────────────────


def test_check_quality_null_key():
    df = pd.DataFrame({"sid": ["a", None], "trade_date": ["20261120", "20261121"]})
    with pytest.raises(I.Reject) as ei:
        I.check_quality(df, dict(GOOD_MANIFEST))
    assert "sidx" not in str(ei.value)      # 别串列名
    assert "sid" in str(ei.value)


def test_check_quality_clean_passes():
    """正向对照：干净数据不该拒。"""
    df = pd.DataFrame({"sid": ["a", "b"], "trade_date": ["20261120", "20261121"]})
    verdict = I.check_quality(df, dict(GOOD_MANIFEST))
    assert verdict["ok"] is True


# ───────────────────────────── 闸④ 幂等 ─────────────────────────────


def test_idempotent_new(sb):
    assert I.check_idempotent(sb.curated / "t1" / "ds1", replace=False) == "new"


def test_idempotent_existing_rejected(sb):
    d = sb.curated / "t1" / "ds1"
    d.mkdir(parents=True)
    (d / "part_0000.parquet").write_bytes(b"x")
    with pytest.raises(I.Reject) as ei:
        I.check_idempotent(d, replace=False)
    assert "闸④" in str(ei.value)
    assert "--replace" in str(ei.value)


def test_idempotent_existing_with_replace(sb):
    """正向对照：显式 --replace 时返回 replace 而不是抛。"""
    d = sb.curated / "t1" / "ds1"
    d.mkdir(parents=True)
    (d / "part_0000.parquet").write_bytes(b"x")
    assert I.check_idempotent(d, replace=True) == "replace"


# ───────────────────────────── 端到端 ─────────────────────────────


def test_ingest_returns_expected_keys(sb):
    make_case(sb)
    res = I.ingest("t1/ds1")
    assert res["status"] == "accepted"
    for k in ("dataset", "team", "rows", "dest", "part", "receipt"):
        assert k in res, "缺返回键 %s" % k
    assert res["rows"] == 2


def test_ingest_registers_verification_status(sb):
    """2026-11-26 修过的缺陷：register_catalog 曾漏写 verification_status。"""
    make_case(sb)
    I.ingest("t1/ds1")
    cat = json.loads(sb.cat.read_text(encoding="utf-8"))
    e = cat["tables"]["t1__ds1"]
    assert e.get("verification_status") == "verified", \
        "重投后状态变 None 的旧缺陷复发"
    assert e.get("curated") is True
    assert e.get("rows") == 2


def test_ingest_twice_requires_replace(sb):
    """连投两次同名数据集：第二次必须撞闸④。

    注意：第一次成功后源目录会被移到 `_inbox/_accepted/`（血缘留档），
    所以第二次投递**必须先重新造一份收件箱**，否则撞的是「入口不存在」
    而不是闸④ —— 第一版用例就错在这里，报的是「入口: 收件箱根目录是 ...」。
    """
    make_case(sb)
    I.ingest("t1/ds1")

    make_case(sb)                       # 再交一份（同名）
    with pytest.raises(I.Reject) as ei:
        I.ingest("t1/ds1")
    assert "闸④" in str(ei.value)

    make_case(sb)
    res = I.ingest("t1/ds1", replace=True)
    assert res["status"] == "accepted"


def test_source_moved_to_accepted_after_success(sb):
    """成功后源目录必须移到 _accepted 留档，不能删（血缘要能追到原始件）。"""
    d, _ = make_case(sb)
    assert d.exists()
    I.ingest("t1/ds1")
    assert not d.exists(), "源目录应被移走"
    acc = sb.inbox / "_accepted"
    moved = list(acc.iterdir()) if acc.exists() else []
    assert moved, "_accepted 里应有留档"
    assert any((p / "manifest.json").exists() or p.name.endswith(".json")
               for p in moved), "留档里应能看到原始件"


# ────────────────── 关键：预判与真跑必须同口径 ──────────────────


def _scan_status(sb, team, dataset):
    for r in I.scan_inbox():
        if r["team"] == team and r["dataset"] == dataset:
            return r
    return None


@pytest.mark.parametrize("case_kw,expect_gate", [
    ({"manifest": {"producer": ""}}, "闸①"),
    ({"manifest": {"rows": 999}}, "闸②"),
    ({"key_null": True}, "闸③"),
])
def test_scan_and_ingest_agree(sb, case_kw, expect_gate):
    """2026-11-26 修过的缺陷：scan_inbox 曾漏闸②，预判 ready 而真跑 rejected。

    本用例对三道能在预检里跑的闸逐个断言：预检结论与真跑必须一致。
    """
    make_case(sb, **case_kw)
    scanned = _scan_status(sb, "t1", "ds1")
    assert scanned is not None, "收件箱里没有这条"
    assert scanned["status"] == "will_reject", \
        "预检说 ready，但真跑会拒 —— 预判漏了闸"
    assert expect_gate in (scanned.get("gate") or ""), \
        "预检归到 %s，预期 %s" % (scanned.get("gate"), expect_gate)

    with pytest.raises(I.Reject) as ei:
        I.ingest("t1/ds1")
    assert expect_gate in ei.value.gate


def test_scan_ready_matches_ingest_accepted(sb):
    """正向对照：预检 ready 的必须真能投进去，否则预判在说谎。"""
    make_case(sb)
    scanned = _scan_status(sb, "t1", "ds1")
    assert scanned["status"] == "ready"
    res = I.ingest("t1/ds1")
    assert res["status"] == "accepted"


def test_rejected_input_stays_in_inbox(sb):
    """被拒的输入必须原样留在收件箱，不能被移走或删掉。"""
    d, _ = make_case(sb, manifest={"producer": ""})
    before = sorted(p.name for p in d.iterdir())
    with pytest.raises(I.Reject):
        I.ingest("t1/ds1")
    after = sorted(p.name for p in d.iterdir())
    assert d.exists()
    assert before == after, "被拒后收件箱内容变了"


# ───────────────── CMP-483：dataset 级登记不得写坏 data_catalog.yaml ─────────────────


REAL_HEADER = (
    "# 数据册 · 治理变更注释头（CMP-483 回归用）\n"
    "version: 12\n"
    "resources:\n"
    "  - id: kg_graph\n"
    "    kind: neo4j\n"
    "datasets:\n"
    "  - dataset_id: ts_adj_factor\n"
    "    domain: 接口数据\n"
    "    label: tushare.adj_factor\n"
    "    kind: dir\n"
    "    path: quant_backtest\\data\\tushare\\adj_factor\n"
    "    owner: DATA1\n"
    "    registered: true\n"
    "    exposed: false\n"
    "    access: read_only\n"
)


def _yaml_load(text):
    import yaml
    return yaml.safe_load(text)


def test_register_appends_entry_without_reformatting(sb):
    """CMP-483：新增一条只追加在 datasets 段末，原文件字节作为前缀原样保留。"""
    ds_cat = sb.tmp / "data_catalog.yaml"
    ds_cat.write_bytes(REAL_HEADER.encode("utf-8"))

    make_case(sb)
    assert I.ingest("t1/ds1")["status"] == "accepted"

    after = ds_cat.read_text(encoding="utf-8")
    # 1) 原有内容一字不改（只允许在末尾追加）
    assert after.startswith(REAL_HEADER), "原有字节被动过（应只追加）"
    # 2) 结构契约：注释头、resources 的 2 空格 - id: 缩进不动
    assert after.lstrip().startswith("#"), "注释头被冲掉"
    assert after.count("\n  - id: ") == 1, "resources 的 2 空格缩进契约被破坏"
    assert "\n- id: " not in after, "出现 safe_dump 的 0 缩进列表"
    assert "dataset_id: ts_adj_factor" in after
    # 3) 只多出预期的新条目，且走 dataset_id（不是 id）
    assert after.count("dataset_id:") == 2, "应只新增 1 条 dataset_id 条目"
    assert after.count("\n  - dataset_id: ds1") == 1
    doc = _yaml_load(after)
    ids = [e.get("dataset_id") for e in doc["datasets"]]
    assert ids == ["ts_adj_factor", "ds1"], ids
    assert len(doc["resources"]) == 1


def test_register_entry_schema_matches_datasets(sb):
    """CMP-483：新增条目字段与 datasets 段一致，owner 不留空壳，domain 落资产域。"""
    ds_cat = sb.tmp / "data_catalog.yaml"
    ds_cat.write_text("datasets: []\n", encoding="utf-8")

    assert I.register_dataset_catalog("t1", "ds1", dict(GOOD_MANIFEST)) is True
    doc = _yaml_load(ds_cat.read_text(encoding="utf-8"))
    e = doc["datasets"][0]
    for k in ("dataset_id", "domain", "label", "kind", "path",
              "owner", "registered", "exposed", "access"):
        assert e.get(k) not in (None, ""), "缺字段或空壳：%s" % k
    assert e["dataset_id"] == "ds1"
    assert e["kind"] == "dir"
    assert e["owner"] == "T1"            # manifest 无 owner → team 大写兜底
    assert e["domain"] == "接口数据"      # alt → 接口数据
    assert e["access"] == "read_only"
    assert "id" not in e, "不得再写旧的 id 键"


def test_register_idempotent_no_rewrite(sb):
    """CMP-483：重投同一数据集字段未变 → 不重复追加、不重复改写（字节不变）。"""
    ds_cat = sb.tmp / "data_catalog.yaml"
    ds_cat.write_bytes(REAL_HEADER.encode("utf-8"))

    assert I.register_dataset_catalog("t1", "ds1", dict(GOOD_MANIFEST)) is True
    first = ds_cat.read_bytes()
    assert I.register_dataset_catalog("t1", "ds1", dict(GOOD_MANIFEST)) is True
    second = ds_cat.read_bytes()
    assert first == second, "幂等失败：第二次登记改写了文件"
    assert first.decode("utf-8").count("\n  - dataset_id: ds1") == 1


def test_ingest_twice_idempotent_for_catalog(sb):
    """CMP-483：同一数据集 ingest 两次（--replace），catalog 不重复追加。"""
    ds_cat = sb.tmp / "data_catalog.yaml"
    ds_cat.write_bytes(REAL_HEADER.encode("utf-8"))

    make_case(sb)
    I.ingest("t1/ds1")
    first = ds_cat.read_bytes()
    make_case(sb)
    I.ingest("t1/ds1", replace=True)
    assert ds_cat.read_bytes() == first, "重投改写了 data_catalog"
    assert ds_cat.read_text(encoding="utf-8").count("dataset_id: ds1") == 1


def test_register_cross_team_collision_skips(sb):
    """CMP-483：不同 team 用同名 dataset_id → 不覆盖别队登记，返回 False。"""
    ds_cat = sb.tmp / "data_catalog.yaml"
    ds_cat.write_bytes(REAL_HEADER.encode("utf-8"))
    assert I.register_dataset_catalog("t1", "ds1", dict(GOOD_MANIFEST)) is True
    before = ds_cat.read_bytes()
    assert I.register_dataset_catalog("t2", "ds1", dict(GOOD_MANIFEST)) is False
    assert ds_cat.read_bytes() == before, "跨 team 冲突时不得改写文件"


def test_register_kill_switch_skips(sb, monkeypatch):
    """CMP-483：kill-switch 关闭时不写盘（保留应急停写能力）。"""
    ds_cat = sb.tmp / "data_catalog.yaml"
    ds_cat.write_bytes(REAL_HEADER.encode("utf-8"))
    monkeypatch.setattr(I, "REGISTER_DATASET_CATALOG_ENABLED", False)
    assert I.register_dataset_catalog("t1", "ds1", dict(GOOD_MANIFEST)) is False
    assert ds_cat.read_bytes().decode("utf-8") == REAL_HEADER


def test_register_skips_when_ruamel_missing(sb, monkeypatch):
    """CMP-483：ruamel 不可用 → 安全跳过（返回 False），绝不回退 safe_dump。"""
    import sys
    ds_cat = sb.tmp / "data_catalog.yaml"
    ds_cat.write_bytes(REAL_HEADER.encode("utf-8"))
    monkeypatch.setitem(sys.modules, "ruamel.yaml", None)
    assert I.register_dataset_catalog("t1", "ds1", dict(GOOD_MANIFEST)) is False
    assert ds_cat.read_bytes().decode("utf-8") == REAL_HEADER
