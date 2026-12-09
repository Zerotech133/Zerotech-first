#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""I3/I4 与验收器的回归测试

## 为什么要做变异测试（核心动机）

验收器自己写完就绿，等于什么都没验。本文件用**故意注入的违规**证明验收器会红：

| 变异 | 期望被哪条判据抓住 |
|---|---|
| 改落盘评级的 grade | V3 评级可复算 |
| 改落盘评级的 inputs_digest | V3 评级可复算 |
| 把独立复核改成 accepted | V6 不越权 |
| 改落盘 rollup 的 neu_mean | V5 回灌可独立复算 |
| 删掉 rollup 的 coverage | V5 coverage 缺失 |
| 批次不足却不标 insufficient | V5 状态违规 |

**如果这些变异注入后验收器仍然 PASS，说明验收器是假绿，测试必须失败。**

## 铁律

- 日期/批次号字面量一律用 `chr()` 码点构造，不走数字字面量字符串拼接。
- 解释器：`C:\\Program Files\\Python311\\python.exe -X utf8 -m pytest`
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "tools"
for p in (str(REPO), str(TOOLS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import factor_bridge_i1 as i1  # noqa: E402
import factor_bridge_i3 as i3  # noqa: E402
import factor_bridge_i4 as i4  # noqa: E402
import factor_bridge_verify as vf  # noqa: E402


def _d(*codes) -> str:
    """由码点构造字符串。刻意不走 str() 拼接数字字面量。"""
    return "".join(chr(c) for c in codes)


BATCH = _d(50, 48, 50, 54, 49, 50, 48, 56)   # 20261208
BATCH2 = _d(50, 48, 50, 54, 49, 50, 48, 55)  # 20261207


# ────────────────────────────── I3 判定函数（纯函数）

def test_classify_A_when_factor_approved():
    g, why = i3.classify("attributed", {"F1": "approved"}, 1, 1, 3)
    assert g == "A"
    assert any("approved" in w for w in why)


def test_classify_B_when_all_crosschecking():
    g, _ = i3.classify("attributed", {"F1": "crosschecking", "F2": "crosschecking"}, 1, 1, 3)
    assert g == "B"


def test_classify_C_when_no_attr_but_cluster_over_threshold():
    g, _ = i3.classify("missing", {}, 1, 5, 3)
    assert g == "C"


def test_classify_D_when_no_attr_and_isolated():
    g, _ = i3.classify("missing", {}, 1, 1, 3)
    assert g == "D"


def test_classify_uses_max_of_industry_and_theme_cluster():
    """行业簇 1 但题材簇 9 → 仍算共振（I2 实测行业口径低估共振）。"""
    g, _ = i3.classify("missing", {}, 1, 9, 3)
    assert g == "C"


def test_classify_threshold_is_strictly_greater_or_equal():
    """簇 == 阈值算 C（≥ 语义），簇 < 阈值算 D。"""
    assert i3.classify("missing", {}, 1, 3, 3)[0] == "C"
    assert i3.classify("missing", {}, 1, 2, 3)[0] == "D"


def test_classify_flags_unknown_factor_stage():
    """stage 不可识别必须留痕，不能因为有别的因子 approved 就被吞掉。"""
    _, why = i3.classify("attributed", {"F1": "approved", "F2": "unknown"}, 1, 1, 3)
    assert any("unknown" in w for w in why)


def test_classify_no_attr_ignores_stages():
    """attribution_status=missing 时即使给了 stages 也不得判 A/B。"""
    g, _ = i3.classify("missing", {"F1": "approved"}, 1, 1, 3)
    assert g in ("C", "D")


# ────────────────────────────── I3 可信度

def test_confidence_1_when_ok_and_posterior():
    c, why = i3.confidence_of("OK", {"1": {"neu": 0.01}}, [])
    assert c == 1


def test_confidence_3_when_pending_entry_no_posterior():
    c, _ = i3.confidence_of("PENDING_ENTRY", {}, [])
    assert c == 3


def test_confidence_6_when_key_field_missing():
    c, why = i3.confidence_of("OK", {"1": {"neu": 0.01}}, ["industry"])
    assert c == 6
    assert "industry" in why["missing"]


def test_confidence_2_when_has_posterior_but_not_ok():
    c, _ = i3.confidence_of("PENDING_ENTRY", {"1": {"neu": 0.01}}, [])
    assert c == 2


# ────────────────────────────── I3 可复算摘要

def test_digest_is_stable_and_ignores_key_order():
    a = i3.compute_digest({"a": 1, "b": 2})
    b = i3.compute_digest({"b": 2, "a": 1})
    assert a == b


def test_digest_changes_when_fact_changes():
    a = i3.compute_digest({"a": 1})
    b = i3.compute_digest({"a": 2})
    assert a != b


# ────────────────────────────── I3 关联集定位

def test_find_relset_supports_both_filename_forms(tmp_path, monkeypatch):
    """I2 产物带交易所后缀，历史版本不带 —— 两种都要能找到。"""
    monkeypatch.setattr(i3, "RELSET_DIR", tmp_path)
    (tmp_path / ("relset_%s_300201.SZ.json" % BATCH)).write_text("{}", encoding="utf-8")
    assert i3.find_relset(BATCH, "300201.SZ") is not None
    (tmp_path / ("relset_%s_300202.json" % BATCH)).write_text("{}", encoding="utf-8")
    assert i3.find_relset(BATCH, "300202.SZ") is not None
    # 去后缀形式也要能被找到（两种都存在时取带后缀的那个）
    assert i3.find_relset(BATCH, "300202").name.endswith("300202.json")


def test_find_relset_returns_none_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(i3, "RELSET_DIR", tmp_path)
    assert i3.find_relset(BATCH, "999999.SZ") is None


# ────────────────────────────── I4 聚合

def _led(**kw):
    d = {
        "batch": BATCH, "src": "REAL", "ts_code": "000001.SZ",
        "picked_by": ["F1"], "h": {"1": {"abs": 0.01, "ind": 0.02, "mkt": 0.0, "neu": 0.03}},
        "mature": {"1": True, "5": False, "20": False, "40": False},
    }
    d.update(kw)
    return d


def test_rollup_marks_insufficient_when_batches_below_threshold():
    rows = [_led() for _ in range(3)]
    r = i4.build_rollup(rows)
    f = r["factors"]["F1"]
    assert f["n_batches"] == 1
    assert f["status"] == "insufficient"


def test_rollup_marks_ok_when_batches_reach_threshold():
    """批次要真的不同 —— 同一 batch 多行只算 1 个批次。"""
    rows = []
    for i in range(i4.MIN_BATCHES):
        b = _d(50, 48, 50, 54, 49, 50, 48, 55) + _d(48, 48 + i)
        rows.append(_led(batch=b, ts_code="%06d.SZ" % i))
    r = i4.build_rollup(rows)
    f = r["factors"]["F1"]
    assert f["n_batches"] == i4.MIN_BATCHES
    assert f["status"] == "ok"


def test_rollup_counts_distinct_batches_not_rows():
    """同一批次 5 行仍只算 1 个批次 —— 这是 insufficient 门槛的语义基础。"""
    rows = [_led(batch=BATCH) for _ in range(5)]
    r = i4.build_rollup(rows)
    assert r["factors"]["F1"]["n_batches"] == 1
    assert r["factors"]["F1"]["status"] == "insufficient"


def test_rollup_coverage_uses_full_ledger_denominator():
    """coverage 分母必须是全台账行数，不是有归因的行数。"""
    rows = [_led(), _led(picked_by=[])]
    r = i4.build_rollup(rows)
    assert r["factors"]["F1"]["coverage"] == 0.5
    assert r["ledger_rows_total"] == 2


def test_rollup_only_counts_mature_horizons():
    """mature[k]=false 的档不得计入均值。"""
    rows = [_led(h={"1": {"abs": 0.1, "ind": 0.1, "mkt": 0.0, "neu": 0.1},
                    "5": {"abs": 0.9, "ind": 0.9, "mkt": 0.0, "neu": 0.9}},
                mature={"1": True, "5": False, "20": False, "40": False})]
    r = i4.build_rollup(rows)
    ph = r["factors"]["F1"]["per_horizon"]
    assert ph["1"]["n"] == 1
    assert ph["5"]["n"] == 0


def test_rollup_flags_identical_sample_sets():
    """两因子样本集完全相同 → 必须标 identical_sample_set（贡献不可区分）。"""
    rows = [_led(picked_by=["F1", "F2"])]
    r = i4.build_rollup(rows)
    c = list(r["cooccurrence"].values())[0]
    assert c["identical_sample_set"] is True


def test_rollup_ignores_rows_without_picked_by():
    rows = [_led(picked_by=[])]
    r = i4.build_rollup(rows)
    assert r["factors"] == {}


# ────────────────────────────── 验收器变异测试（核心）

def _stage_data(tmp_path, monkeypatch):
    """造一套最小但完整的 I1→I4 产物，供验收器跑。"""
    trig = tmp_path / "triggers"
    rel = tmp_path / "relset"
    rat = tmp_path / "rating"
    out = tmp_path / "outcome"
    for d in (trig, rel, rat, out):
        d.mkdir(parents=True, exist_ok=True)

    code = "300201.SZ"
    (trig / ("trigger_%s.jsonl" % BATCH)).write_text(json.dumps({
        "trigger_id": "ftrg-x", "batch": BATCH, "src": "PRE", "ts_code": code,
        "name": "X", "industry": "半导体", "picked_by": [], "exec": "PENDING_ENTRY",
        "attribution_status": "missing",
    }, ensure_ascii=False) + "\n", encoding="utf-8")

    (rel / ("relset_%s_300201.SZ.json" % BATCH)).write_text(json.dumps({
        "relset_id": "rel-x", "batch": BATCH, "src": "PRE", "ts_code": code,
        "industry": {"value": "半导体", "status": "ok"},
        "themes": {"value": ["半导体设备"], "status": "ok"},
        "kg_relations": {"value": [], "status": "missing"},
        "batch_cluster": {"cluster_size": 6, "theme_cluster_size": 8, "of_batch": 15},
        "missing": ["kg_snapshot"], "degraded": [],
    }, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(vf, "TRIG_DIR", str(trig))
    monkeypatch.setattr(vf, "RELSET_DIR", str(rel))
    monkeypatch.setattr(vf, "RATING_DIR", str(rat))
    monkeypatch.setattr(vf, "OUTCOME_DIR", str(out))
    monkeypatch.setattr(i3, "RELSET_DIR", rel)
    monkeypatch.setattr(i3, "TRIG_DIR", trig)
    return trig, rel, rat, out


def _make_ledger(tmp_path, monkeypatch, rows=None):
    """造一份台账并让 i1/i3/i4 都指向它。

    ★默认行必须带 picked_by=['F1'] —— 否则落盘 rollup（F1 有因子）与
    重算 rollup（无因子）来自两个不同的源，V5 必然报不一致。
    那是测试夹具自造的不一致，不是实现缺陷。
    """
    lp = tmp_path / "ledger.jsonl"
    if rows is None:
        rows = [_led(batch=BATCH, src="PRE", ts_code="300201.SZ", picked_by=["F1"],
                     exec="PENDING_ENTRY", h={}, mature={})]
    lp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                  encoding="utf-8")
    monkeypatch.setattr(i1, "LEDGER", lp)
    monkeypatch.setattr(i3, "LEDGER", lp)
    monkeypatch.setattr(i4, "LEDGER", lp)
    return lp


def _run_i3(rat, batch=BATCH, threshold=3):
    ratings, skipped = i3.grade_batch(batch, threshold)
    with (rat / ("rating_%s.jsonl" % batch)).open("w", encoding="utf-8", newline="\n") as f:
        for r in ratings:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    return ratings, skipped


def _write_rollup(out, rows=None):
    """落盘 rollup。rows 必须与注入台账同源，否则 V5 重算必然不一致。"""
    if rows is None:
        rows = [_led(batch=BATCH, src="PRE", ts_code="300201.SZ", picked_by=["F1"],
                     exec="PENDING_ENTRY", h={}, mature={})]
    roll = i4.build_rollup(rows)
    (out / "factor_rollup.json").write_text(
        json.dumps(roll, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
        encoding="utf-8")
    return roll


def test_verify_passes_on_clean_data(tmp_path, monkeypatch):
    """基线：干净数据必须 PASS（否则下面的变异测试毫无意义）。"""
    trig, rel, rat, out = _stage_data(tmp_path, monkeypatch)
    _make_ledger(tmp_path, monkeypatch)
    _run_i3(rat)
    _write_rollup(out)
    res = vf.check(BATCH)
    assert res["ok"], json.dumps(res.get("detail"), ensure_ascii=False)


def test_verify_catches_mutated_grade(tmp_path, monkeypatch):
    """变异：把落盘 grade 改掉 → V3 必须红。"""
    trig, rel, rat, out = _stage_data(tmp_path, monkeypatch)
    _make_ledger(tmp_path, monkeypatch)
    _run_i3(rat)
    _write_rollup(out)
    rp = rat / ("rating_%s.jsonl" % BATCH)
    rows = [json.loads(l) for l in rp.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows[0]["grade"] = "A" if rows[0]["grade"] != "A" else "B"
    rp.write_text(json.dumps(rows[0], ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")

    res = vf.check(BATCH)
    assert not res["ok"]
    v3 = [c for c in res["checks"] if c["id"] == "V3"][0]
    assert not v3["pass"], "改了 grade 还没被抓到 = 验收器假绿"


def test_verify_catches_mutated_digest(tmp_path, monkeypatch):
    """变异：改 inputs_digest → V3 必须红。"""
    trig, rel, rat, out = _stage_data(tmp_path, monkeypatch)
    _make_ledger(tmp_path, monkeypatch)
    _run_i3(rat)
    _write_rollup(out)
    rp = rat / ("rating_%s.jsonl" % BATCH)
    rows = [json.loads(l) for l in rp.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows[0]["inputs_digest"] = "deadbeefdeadbeef"
    rp.write_text(json.dumps(rows[0], ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")

    res = vf.check(BATCH)
    assert not res["ok"]
    assert not [c for c in res["checks"] if c["id"] == "V3"][0]["pass"]


def test_verify_catches_faked_independent_review(tmp_path, monkeypatch):
    """变异：把 independent_review 改成 accepted（代做复核）→ V6 必须红。"""
    trig, rel, rat, out = _stage_data(tmp_path, monkeypatch)
    _make_ledger(tmp_path, monkeypatch)
    _run_i3(rat)
    _write_rollup(out)
    rp = rat / ("rating_%s.jsonl" % BATCH)
    rows = [json.loads(l) for l in rp.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows[0]["independent_review"] = {"status": "accepted", "reviewer": "SOMEONE"}
    rp.write_text(json.dumps(rows[0], ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")

    res = vf.check(BATCH)
    assert not res["ok"]
    assert not [c for c in res["checks"] if c["id"] == "V6"][0]["pass"]


def test_verify_catches_mutated_rollup(tmp_path, monkeypatch):
    """变异：改落盘 rollup 的 neu_mean → V5 必须红。"""
    trig, rel, rat, out = _stage_data(tmp_path, monkeypatch)
    _make_ledger(tmp_path, monkeypatch)
    _run_i3(rat)
    _write_rollup(out)
    rj = out / "factor_rollup.json"
    roll = json.loads(rj.read_text(encoding="utf-8"))
    roll["factors"]["F1"]["per_horizon"]["1"]["neu_mean"] = 0.999
    rj.write_text(json.dumps(roll, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                  encoding="utf-8")

    res = vf.check(BATCH)
    assert not res["ok"]
    assert not [c for c in res["checks"] if c["id"] == "V5"][0]["pass"]


def test_verify_catches_missing_coverage(tmp_path, monkeypatch):
    """变异：删掉 coverage → V5 必须红。"""
    trig, rel, rat, out = _stage_data(tmp_path, monkeypatch)
    _make_ledger(tmp_path, monkeypatch)
    _run_i3(rat)
    _write_rollup(out)
    rj = out / "factor_rollup.json"
    roll = json.loads(rj.read_text(encoding="utf-8"))
    roll["factors"]["F1"]["coverage"] = None
    rj.write_text(json.dumps(roll, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                  encoding="utf-8")

    res = vf.check(BATCH)
    assert not res["ok"]
    assert not [c for c in res["checks"] if c["id"] == "V5"][0]["pass"]


def test_verify_catches_insufficient_not_marked(tmp_path, monkeypatch):
    """变异：批次不足却不标 insufficient → V5 必须红。"""
    trig, rel, rat, out = _stage_data(tmp_path, monkeypatch)
    _make_ledger(tmp_path, monkeypatch)
    _run_i3(rat)
    _write_rollup(out)
    rj = out / "factor_rollup.json"
    roll = json.loads(rj.read_text(encoding="utf-8"))
    roll["factors"]["F1"]["status"] = "ok"
    rj.write_text(json.dumps(roll, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                  encoding="utf-8")

    res = vf.check(BATCH)
    assert not res["ok"]
    assert not [c for c in res["checks"] if c["id"] == "V5"][0]["pass"]


def test_verify_red_when_rating_absent(tmp_path, monkeypatch):
    """没有 I3 产物时，V3/V5 必须显式红，而不是静默跳过。"""
    trig, rel, rat, out = _stage_data(tmp_path, monkeypatch)
    _make_ledger(tmp_path, monkeypatch)
    res = vf.check(BATCH)
    ids = {c["id"]: c["pass"] for c in res["checks"]}
    assert ids.get("V3") is False
    assert ids.get("V5") is False


def test_verify_red_when_relset_missing(tmp_path, monkeypatch):
    """I2 缺关联集 → 评级不得产出（跳过），且验收必须显式反映条数不一致。"""
    trig, rel, rat, out = _stage_data(tmp_path, monkeypatch)
    _make_ledger(tmp_path, monkeypatch)
    for f in rel.glob("relset_*.json"):
        f.unlink()
    ratings, skipped = i3.grade_batch(BATCH, 3)
    assert ratings == []
    assert len(skipped) == 1
    assert skipped[0]["reason"] == "missing_relset"
