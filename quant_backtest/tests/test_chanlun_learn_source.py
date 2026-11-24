# -*- coding: utf-8 -*-
"""chanlun_learn_source 的回归用例（2026-11-25 审计发现 3 个缺陷）。

缺陷来源：I4 数据源切换（静态 ledger JSON → chanlun_pool.jsonl）。
审计方法：四类高危点（默认拒绝/例外规则/派生状态/异常分支）。

三个缺陷：
  D1 load_ledger 的未知 source 静默走 auto（拼错参数名要立刻报错，不能静默降级）
  D2 auto 两侧都没有可用数据时返回空表（空表会被当成「今天没信号」）
  D3 pool_as_ledger_shape 喂 None 时崩 AttributeError（脏数据应跳过不崩）

每个缺陷一条用例；另加正向用例守住映射规则（状态机：6 种 type + 4 种 reg）。
"""
import json
import os
import sys

import pytest

QB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if QB not in sys.path:
    sys.path.insert(0, QB)

import chanlun_learn_source as S  # noqa: E402


# ── 缺陷 D1：未知 source 必须报错 ─────────────────────────────────
def test_unknown_source_raises(tmp_path):
    """D1：source='bogus' 应抛 ValueError，不得静默降级为 auto。

    修前实测：返回 (doc, 'source=auto → pool(...)') —— 拼错参数名完全看不出来。
    """
    old = tmp_path / "ledger.json"
    old.write_text(json.dumps({"days": {"20260101": {"regime": None, "actions": []}}}),
                   encoding="utf-8")
    with pytest.raises(ValueError, match="未知 source|source"):
        S.load_ledger(str(old), source="bogus", pool_path=None)


def test_known_sources_still_work(tmp_path):
    """正向对照：三个合法 source 都要能用（防止「一律 raise」也能过 D1）。"""
    old = tmp_path / "ledger.json"
    old.write_text(json.dumps({"days": {"20260101": {"regime": "up", "actions": []}}}),
                   encoding="utf-8")
    pool = tmp_path / "pool.jsonl"
    pool.write_text(json.dumps({"code": "000001.SZ", "type": "1买",
                                "detect_date": "2026-11-23", "reg": "down"},
                               ensure_ascii=False) + "\n", encoding="utf-8")

    for src in ("json", "pool", "auto"):
        doc, note = S.load_ledger(str(old), source=src, pool_path=str(pool))
        assert doc["days"], "%s 应返回非空 days" % src
        assert note, "%s 应有说明" % src


# ── 缺陷 D2：两侧都空必须报错 ─────────────────────────────────────
def test_both_sources_empty_raises(tmp_path):
    """D2：两侧都不可用时抛错，不得返回空表。

    空表到了 l1_run 会表现成「今天没信号」，与「数据源坏了」混为一谈。
    """
    old = tmp_path / "ledger.json"
    old.write_text(json.dumps({"days": {}}), encoding="utf-8")
    pool = tmp_path / "nope.jsonl"          # 不存在

    with pytest.raises(Exception) as ei:
        S.load_ledger(str(old), source="auto", pool_path=str(pool))
    assert "空" in str(ei.value) or "empty" in str(ei.value).lower() or "可用" in str(ei.value), \
        "错误信息应说明「无可用数据」，实际：%s" % ei.value


def test_one_side_empty_still_works(tmp_path):
    """正向对照：一侧空、另一侧有数据时仍需正常返回（不能一律 raise）。"""
    old = tmp_path / "ledger.json"
    old.write_text(json.dumps({"days": {}}), encoding="utf-8")   # 空
    pool = tmp_path / "pool.jsonl"
    pool.write_text(json.dumps({"code": "000001.SZ", "type": "1买",
                                "detect_date": "2026-11-23"}, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    doc, note = S.load_ledger(str(old), source="auto", pool_path=str(pool))
    assert doc["days"], "应选中非空的 pool"
    assert "pool" in note


# ── 缺陷 D3：脏行（含 None）必须跳过不崩 ──────────────────────────
def test_dirty_rows_are_skipped_not_crash():
    """D3：pool_as_ledger_shape 喂 None / 缺键 / 未知 type 时跳过，不得崩。

    修前实测：AttributeError: 'NoneType' object has no attribute 'get'
    """
    dirty = [
        {"code": "000001.SZ", "type": "3买", "detect_date": "2026-11-23", "reg": "down"},
        {"code": "", "type": "1买", "detect_date": "2026-11-23"},           # 缺 code
        {"code": "000002.SZ", "type": "1买", "detect_date": ""},             # 缺 day
        {"code": "000003.SZ", "type": "未知", "detect_date": "2026-11-23"}, # 未知 type
        {"type": "1买", "detect_date": "2026-11-23"},                        # 缺 code 键
        {},                                                                   # 全空
        None,                                                                 # None
        "not-a-dict",                                                         # 非 dict
        [1, 2, 3],                                                            # list
    ]
    out = S.pool_as_ledger_shape(dirty)
    assert out["days"], "至少要保留第一条合法数据"
    n = sum(len(v["actions"]) for v in out["days"].values())
    assert n == 1, "只有第一条合法，实际记录 %d 条" % n


# ── 映射规则（状态机：6 种 type × 4 种 reg）────────────────────────
@pytest.mark.parametrize("sig_type,expect_act", [
    ("1买", "sig_buy"), ("2买", "sig_buy"), ("3买", "sig_buy"),
    ("1卖", "sig_sell"), ("2卖", "sig_sell"), ("3卖", "sig_sell"),
])
def test_all_six_signal_types_mapped(sig_type, expect_act):
    """6 种信号类型 → 2 个动作方向，逐个断言（不能只测一种）。"""
    out = S.pool_as_ledger_shape([
        {"code": "000001.SZ", "type": sig_type, "detect_date": "2026-11-23"}])
    acts = out["days"]["20261123"]["actions"]
    assert len(acts) == 1
    assert acts[0]["type"] == expect_act, "%s 应映射为 %s" % (sig_type, expect_act)
    assert acts[0]["stock"] == "000001.SZ"


@pytest.mark.parametrize("reg", ["up", "down", "flat"])
def test_regime_mapped_from_reg(reg):
    """reg → regime 逐个断言。"""
    out = S.pool_as_ledger_shape([
        {"code": "000001.SZ", "type": "1买", "detect_date": "2026-11-23", "reg": reg}])
    assert out["days"]["20261123"]["regime"] == reg


def test_regime_none_when_reg_missing():
    """reg 缺失时 regime=None（不编造）。"""
    out = S.pool_as_ledger_shape([
        {"code": "000001.SZ", "type": "1买", "detect_date": "2026-11-23"}])
    assert out["days"]["20261123"]["regime"] is None


# ── 日期归一（与 l1_run 的口径一致性）──────────────────────────────
@pytest.mark.parametrize("raw,expect", [
    ("2026-11-23", "20261123"),
    ("20261123", "20261123"),
    ("2026-11-23T10:00:00+08:00", "20261123"),
    (20261123, "20261123"),
    ("", ""),
    (None, ""),
    ("2026/11/23", ""),      # 斜杠不认
    ("2026-1-2", ""),        # 非补零不认
    ("abc", ""),
])
def test_d8_normalization(raw, expect):
    """日期归一：必须与 closes 的 int 8 位键口径一致，否则 win_days 会空。"""
    assert S._d8(raw) == expect


def test_days_keys_are_eight_digit():
    """回归：pool 的 10 位日期必须落成 8 位键（否则 l1_run L351 字符串比较会全空）。"""
    out = S.pool_as_ledger_shape([
        {"code": "000001.SZ", "type": "1买", "detect_date": "2026-11-23"}])
    key = list(out["days"].keys())[0]
    assert len(key) == 8 and key.isdigit(), "键必须是 8 位数字，实际 %r" % key
