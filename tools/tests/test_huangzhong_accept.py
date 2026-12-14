# -*- coding: utf-8 -*-
"""tools/huangzhong_accept.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 7 个文件）。

590 行的验收官出单器（PASS / REJECT / OBSERVE 三态）。它有 2 条历史修复注释，
按「注释密度」排序全仓第一（0.339%）。

两条历史修复就是本文件的主线：
  L32  2026-11-19 基线存量失败分类登记 —— 判定从「基线有没有失败」改为
       「本次有没有新增失败」。要解决的问题：基线本来就红着的存量失败，
       不该每次都把验收卡成 REJECT。
  L459 2026-11-21 登记抵扣失效要在**报告正文**里看得见（不是只躺在 evidence dict 里）。

锁定九类判据：
  1. _verdict 的三态分层：REJECT 只由「已观测到的新增失败」或「红队通过率不足」
     触发；OBSERVE 是证据不可用/超龄/收集失败；**error>0 本身永不构成 REJECT**
  2. 硬失败与超龄的关系：硬失败不因证据过期失效，过期只影响「能否判 PASS」
  3. _registry_applies 的快照双条件（generated_at + failed 都要对上）
  4. _baseline_blocked 区分 error（收集失败，数量证据不可用）与 failed（真失败）
  5. _parse_ts 的六种输入形态 + clock drift 归零
  6. _freshness 的两级回退（generated_at → mtime → None）
  7. _count 的容错（脏值按 0，不抛）
  8. _scope 的三态（explicit / mixed / default_latest）
  9. _nonneg_hours 的参数校验

所有用例都是纯函数级：_verdict 的 docstring 明写「不读盘，测试可直接传构造的证据对象」。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import huangzhong_accept as HA  # noqa: E402

UTC = dt.timezone.utc


# ------------------------------------------------------------------------ _count
@pytest.mark.parametrize("v,expect", [
    (0, 0), (5, 5), ("7", 7), (3.9, 3),
    (None, 0), ("", 0), ("abc", 0), (-5, 0), (True, 1),
])
def test_count_tolerant(v, expect):
    """缺字段/脏值按 0，不抛异常。负数夹到 0（计数不可能为负）。"""
    assert HA._count(v) == expect


# --------------------------------------------------------------------- _parse_ts
def test_parse_ts_iso_with_offset():
    assert HA._parse_ts("2026-11-29T10:00:00+08:00").utcoffset() == dt.timedelta(hours=8)


def test_parse_ts_z_suffix_is_utc():
    got = HA._parse_ts("2026-11-29T02:00:00Z")
    assert got is not None and got.utcoffset() == dt.timedelta(0)


@pytest.mark.parametrize("raw", [
    "2026-11-29 10:00:00",     # 空格 + 秒
    "2026-11-29T10:00:00",     # T + 秒（无时区）
    "2026-11-29 10:00",        # 空格 + 分
    "2026-11-29",              # 只有日期
])
def test_parse_ts_common_formats(raw):
    got = HA._parse_ts(raw)
    assert got is not None and got.tzinfo is not None   # 无时区按本机时区补齐


def test_parse_ts_epoch_seconds():
    got = HA._parse_ts(1795940518)
    assert got is not None and got.tzinfo == UTC


@pytest.mark.parametrize("bad", [None, "", "   ", "not-a-date", True, False, [], {}])
def test_parse_ts_invalid(bad):
    assert HA._parse_ts(bad) is None


def test_parse_ts_bool_rejected_not_treated_as_epoch():
    """bool 是 int 的子类 —— 若不先拦，True 会被当成 epoch 1 秒。"""
    assert HA._parse_ts(True) is None


# -------------------------------------------------------------------- _freshness
def test_freshness_from_generated_at(tmp_path):
    f = tmp_path / "e.json"
    f.write_text("{}", encoding="utf-8")
    now = dt.datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
    r = HA._freshness(f, "2026-11-29T06:00:00+00:00", 48, now=now)
    assert r["age_source"] == "generated_at"
    assert r["age_hours"] == 6.0
    assert r["stale"] is False
    assert r["max_age_hours"] == 48.0


def test_freshness_falls_back_to_mtime(tmp_path):
    """generated_at 不可解析 → 用文件 mtime 计龄，并标明 age_source=mtime。"""
    f = tmp_path / "e.json"
    f.write_text("{}", encoding="utf-8")
    now = dt.datetime.now(UTC) + dt.timedelta(hours=1)
    r = HA._freshness(f, "垃圾时间", 48, now=now)
    assert r["age_source"] == "mtime"
    assert r["age_hours"] is not None


def test_freshness_no_source_returns_unknown(tmp_path):
    """文件不存在且 generated_at 不可解析 → age_hours=None、stale=None（不可判定）。"""
    r = HA._freshness(tmp_path / "nope.json", None, 48, now=dt.datetime.now(UTC))
    assert r["age_hours"] is None
    assert r["stale"] is None
    assert r["age_source"] is None


def test_freshness_future_clock_drift_clamped_to_zero(tmp_path):
    """证据生成时间晚于本机时钟（时钟漂移）→ 按 0 处理，不误判超龄。"""
    f = tmp_path / "e.json"
    f.write_text("{}", encoding="utf-8")
    now = dt.datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
    r = HA._freshness(f, "2026-11-30T12:00:00+00:00", 48, now=now)
    assert r["age_hours"] == 0.0
    assert r["stale"] is False


def test_freshness_boundary_is_strict_greater(tmp_path):
    """age == max_age 不算超龄（严格大于才算）。"""
    f = tmp_path / "e.json"
    f.write_text("{}", encoding="utf-8")
    now = dt.datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
    r = HA._freshness(f, "2026-11-27T12:00:00+00:00", 48, now=now)
    assert r["age_hours"] == 48.0
    assert r["stale"] is False


# -------------------------------------------------------------------- _is_stale
def test_is_stale_recomputes_from_age_hours():
    """有 age_hours 时用本次上限重算 —— 支持显式放宽/收紧。"""
    ev = {"age_hours": 30, "stale": True}      # 证据自带 stale=True（按旧上限算的）
    assert HA._is_stale(ev, 48) is False       # 新上限 48 → 不超龄
    assert HA._is_stale(ev, 24) is True


def test_is_stale_falls_back_to_flag():
    assert HA._is_stale({"stale": True}, 48) is True
    assert HA._is_stale({"stale": False}, 48) is False


def test_is_stale_unknown_age_and_flag_is_false():
    assert HA._is_stale({"age_hours": None, "stale": None}, 48) is False


# --------------------------------------------------------------- _known_registry
def test_known_registry_missing_file_not_ok(tmp_path):
    """缺失 → ok=False，判定退回旧行为（不静默放水）。"""
    r = HA._known_registry(tmp_path / "nope.json")
    assert r["ok"] is False and r["count"] is None
    assert "FileNotFoundError" in r["reason"]


def test_known_registry_bad_json_not_ok(tmp_path):
    p = tmp_path / "k.json"
    p.write_text("{not json", encoding="utf-8")
    r = HA._known_registry(p)
    assert r["ok"] is False
    assert "JSONDecodeError" in r["reason"]


def test_known_registry_no_categories_not_ok(tmp_path):
    p = tmp_path / "k.json"
    p.write_text(json.dumps({"foo": 1}), encoding="utf-8")
    r = HA._known_registry(p)
    assert r["ok"] is False
    assert "categories" in r["reason"]


def test_known_registry_categories_not_object_not_ok(tmp_path):
    p = tmp_path / "k.json"
    p.write_text(json.dumps({"categories": [1, 2]}), encoding="utf-8")
    assert HA._known_registry(p)["ok"] is False


def test_known_registry_counts_all_list_values(tmp_path):
    p = tmp_path / "k.json"
    p.write_text(json.dumps({
        "categories": {"a": [1, 2, 3], "b": [4], "c": "not-a-list"},
        "baseline_snapshot": {"generated_at": "X", "failed": 4},
    }), encoding="utf-8")
    r = HA._known_registry(p)
    assert r["ok"] is True
    assert r["count"] == 4                    # c 不是 list，跳过
    assert r["snapshot"]["failed"] == 4


def test_known_registry_snapshot_defaults_to_empty(tmp_path):
    p = tmp_path / "k.json"
    p.write_text(json.dumps({"categories": {}}), encoding="utf-8")
    assert HA._known_registry(p)["snapshot"] == {}


# ------------------------------------------------------------- _registry_applies
def _snap(gen, failed):
    return {"snapshot": {"generated_at": gen, "failed": failed}}


def test_registry_applies_both_match():
    assert HA._registry_applies({"generated_at": "X", "failed": 3}, _snap("X", 3)) is True


def test_registry_applies_generated_at_mismatch():
    """快照换了一份 → 存量失败集合可能变了 → 抵扣失效。"""
    assert HA._registry_applies({"generated_at": "Y", "failed": 3}, _snap("X", 3)) is False


def test_registry_applies_failed_mismatch():
    assert HA._registry_applies({"generated_at": "X", "failed": 4}, _snap("X", 3)) is False


def test_registry_applies_non_int_failed():
    assert HA._registry_applies({"generated_at": "X", "failed": "abc"}, _snap("X", 3)) is False


def test_registry_applies_missing_snapshot():
    assert HA._registry_applies({"generated_at": "X", "failed": 0}, {}) is False


# ------------------------------------------------- B 规则（2026-12-14 t_ff537ae3）
def _base_with_nodes(nodes, prev=None, **kw):
    d = _base(**kw)
    d["failure_nodes"] = set(nodes)
    d["prev_failure_nodes"] = set(prev) if prev is not None else set()
    return d


def test_registry_applies_b_node_subset_ignores_timestamp():
    """B 规则：基线失败 node ⊆ 登记册 node → 登记生效，哪怕时间戳/计数全变。"""
    base = _base_with_nodes(["a::t1", "a::t2"], generated_at="2026-12-13T20:00:01+08:00", failed=13)
    reg = {"ok": True, "count": 2, "categories": {"known": ["a::t1", "a::t2"], "env": [], "flaky": []},
           "nodes": {"a::t1", "a::t2"}, "snapshot": {"generated_at": "2026-11-21T06:28:59+08:00", "failed": 0}}
    assert HA._registry_applies(base, reg) is True


def test_registry_applies_b_node_not_subset_reject():
    """B 规则：基线新增 node 不在登记册 → 登记不生效（真新增，必须拒/挂起）。"""
    base = _base_with_nodes(["a::t1", "a::t2", "b::new"], generated_at="2026-12-13T20:00:01+08:00", failed=13)
    reg = {"ok": True, "count": 2, "categories": {"known": ["a::t1", "a::t2"], "env": [], "flaky": []},
           "nodes": {"a::t1", "a::t2"}, "snapshot": {"generated_at": "2026-11-21T06:28:59+08:00", "failed": 0}}
    assert HA._registry_applies(base, reg) is False


def test_registry_applies_b_empty_registry_not_applies():
    """登记册一个 node 都没登记：空集合 ⊆ 任何集合会静默放水 → 必须显式不生效。"""
    base = _base_with_nodes(["a::t1"], generated_at="2026-12-13T20:00:01+08:00", failed=13)
    reg = {"ok": True, "count": 0, "categories": {"known": [], "env": [], "flaky": []},
           "nodes": set(), "snapshot": {"generated_at": "2026-11-21T06:28:59+08:00", "failed": 0}}
    assert HA._registry_applies(base, reg) is False


def test_known_registry_collects_dict_and_str_nodes(tmp_path):
    """登记册 categories 混存 dict（node 字段）与 str 条目 → nodes 集合都收。"""
    p = tmp_path / "k.json"
    p.write_text(json.dumps({
        "categories": {"known": [{"node": "x::t1"}, "y::t2"], "env": [], "flaky": []},
        "baseline_snapshot": {"generated_at": "X", "failed": 2},
    }), encoding="utf-8")
    r = HA._known_registry(p)
    assert r["ok"] is True and r["count"] == 2
    assert r["nodes"] == {"x::t1", "y::t2"}


def test_known_registry_sync_rule_passthrough(tmp_path):
    p = tmp_path / "k.json"
    p.write_text(json.dumps({
        "categories": {}, "sync_rule": "node_subset_b",
        "baseline_snapshot": {"generated_at": "X", "failed": 0},
    }), encoding="utf-8")
    assert HA._known_registry(p)["sync_rule"] == "node_subset_b"


# ------------------------------------------------- 跨提交漂移挂起（B 规则，t_ff537ae3）
def test_cross_commit_drift_suspends_when_same_as_prev():
    """失败集合与上一基线相同（12-12→12-13 同为 13 条）→ 挂起，不误拒。"""
    nodes = ["a::t1", "a::t2"]
    base = _base_with_nodes(nodes, prev=nodes, failed=13, error=0,
                            known_registered=None, known_registry_mismatch={})
    drift = HA._cross_commit_drift(base)
    assert drift["suspended"] is True
    assert "跨提交漂移" in drift["reason"]


def test_cross_commit_drift_not_suspended_when_new_node():
    """基线与上一基线相比出现新 node → 不挂起（真新增）。"""
    base = _base_with_nodes(["a::t1", "b::new"], prev=["a::t1"], failed=14, error=0,
                            known_registered=None, known_registry_mismatch={})
    assert HA._cross_commit_drift(base)["suspended"] is False


def test_cross_commit_drift_no_prev_not_suspended():
    """无上一基线数据 → 不挂起（无法证明漂移，保守按新增）。"""
    base = _base_with_nodes(["a::t1"], prev=None, failed=13, error=0,
                            known_registered=None, known_registry_mismatch={})
    assert HA._cross_commit_drift(base)["suspended"] is False


def test_verdict_drift_is_observe_not_reject():
    """跨提交漂移（失败集合 ⊆ 上一基线）→ OBSERVE 挂起，不是 REJECT。"""
    nodes = ["a::t1", "a::t2"]
    base = _base_with_nodes(nodes, prev=nodes, failed=13, error=0,
                            known_registered=None, known_registry_mismatch={})
    v, why = HA._verdict(base, _rt())
    assert v == "OBSERVE"
    assert any("跨提交漂移" in w and "挂起" in w for w in why)


def test_verdict_true_new_node_still_reject():
    """基线与上一基线相比新增 node（登记册未含）→ 仍 REJECT（真新增）。"""
    mm = {"baseline_generated_at": "2026-12-13T20:00:01+08:00", "baseline_failed": 14,
          "registry_generated_at": "2026-11-21T06:28:59+08:00", "registry_failed": 0}
    base = _base_with_nodes(["a::t1", "b::new"], prev=["a::t1"], failed=14, error=0,
                            known_registered=None, known_registry_mismatch=mm)
    v, why = HA._verdict(base, _rt())
    assert v == "REJECT"
    assert any("按未登记新增处理" in w for w in why)


def test_verdict_drift_but_redteam_low_rate_still_reject():
    """红队率不足是独立硬信号：漂移挂起（OBSERVE）时红队不足仍 REJECT。"""
    nodes = ["a::t1"]
    base = _base_with_nodes(nodes, prev=nodes, failed=13, error=0,
                            known_registered=None, known_registry_mismatch={})
    v, why = HA._verdict(base, _rt(pass_rate=0.5))
    assert v == "REJECT"
    assert any("红队通过率" in w for w in why)


# ------------------------------------------------------------- _baseline_blocked
def test_baseline_blocked_not_ok():
    assert HA._baseline_blocked({"ok": False}) == "baseline_unavailable"


def test_baseline_blocked_collect_error():
    """error>0 = pytest 收集/导入失败，被测模块根本没跑起来 → 数量证据不可用。"""
    assert HA._baseline_blocked({"ok": True, "error": 2}) == "baseline_collect_error"


def test_baseline_blocked_failed_only_is_usable():
    """failed>0 = 测试跑了并且失败 → 可用于判「是否新增」，不算 blocked。"""
    assert HA._baseline_blocked({"ok": True, "failed": 5, "error": 0}) is None


def test_baseline_blocked_clean():
    assert HA._baseline_blocked({"ok": True, "failed": 0, "error": 0}) is None


# ---------------------------------------------------------------------- _verdict
def _base(**kw):
    d = {"ok": True, "failed": 0, "error": 0, "age_hours": 1.0, "stale": False,
         "generated_at": "2026-11-29T00:00:00+00:00", "source": "explicit"}
    d.update(kw)
    return d


def _rt(**kw):
    d = {"ok": True, "pass_rate": 1.0, "age_hours": 1.0, "stale": False,
         "source": "explicit"}
    d.update(kw)
    return d


def test_verdict_pass_when_all_clean():
    v, why = HA._verdict(_base(), _rt())
    assert v == "PASS" and why == []


def test_verdict_reject_on_unregistered_failures():
    """failed>0 且无登记 → 全部按新增处理 → REJECT。"""
    v, why = HA._verdict(_base(failed=3, known_registered=None), _rt())
    assert v == "REJECT"
    assert any("无 known_failures 登记" in w for w in why)


def test_verdict_reject_mentions_registry_mismatch():
    """2026-12-14 B 规则：登记册未含失败 node（集合 ⊄），且不在上一基线 → 按未登记新增处理。"""
    mm = {"baseline_generated_at": "2026-11-29T00:00:00+00:00", "baseline_failed": 3,
          "registry_generated_at": "2026-11-20T00:00:00+00:00", "registry_failed": 3}
    v, why = HA._verdict(_base(failed=3, known_registered=None,
                               known_registry_mismatch=mm,
                               failure_nodes={"a::t1", "a::t2", "b::new"},
                               prev_failure_nodes={"a::t1", "a::t2"}), _rt())
    assert v == "REJECT"
    assert any("登记册未含这些失败 node" in w and "按未登记新增处理" in w for w in why)


def test_verdict_collect_error_alone_is_observe_not_reject():
    """error>0 本身永不构成 REJECT —— 它只说明「无法判定」。"""
    v, why = HA._verdict(_base(failed=0, error=4), _rt())
    assert v == "OBSERVE"
    assert any("无法判定" in w for w in why)


def test_verdict_hard_failure_wins_over_collect_error():
    """failed 有新增 且 error>0 时仍 REJECT：已观测到的失败是真信号。"""
    v, why = HA._verdict(_base(failed=3, error=4), _rt())
    assert v == "REJECT"
    assert any("新增" in w for w in why)
    # 收集失败要写进理由，说明覆盖范围，但不降级
    assert any("部分测试未执行" in w or "只覆盖已执行部分" in w for w in why)


def test_verdict_baseline_not_ok_is_observe():
    v, why = HA._verdict({"ok": False, "error": "FileNotFoundError: x"}, _rt())
    assert v == "OBSERVE"
    assert any("测试基线缺失/不可读" in w for w in why)


def test_verdict_redteam_missing_is_observe():
    v, why = HA._verdict(_base(), {"ok": False, "error": "missing"})
    assert v == "OBSERVE"
    assert any("红队报告缺失" in w for w in why)


def test_verdict_redteam_low_rate_is_reject():
    v, why = HA._verdict(_base(), _rt(pass_rate=HA.MIN_REDTEAM_RATE - 0.01))
    assert v == "REJECT"
    assert any("红队通过率" in w for w in why)


def test_verdict_redteam_rate_at_threshold_passes():
    """恰好等于阈值不算不足（严格小于才 REJECT）。"""
    v, _ = HA._verdict(_base(), _rt(pass_rate=HA.MIN_REDTEAM_RATE))
    assert v == "PASS"


def test_verdict_redteam_rate_none_is_observe():
    v, why = HA._verdict(_base(), _rt(pass_rate=None))
    assert v == "OBSERVE"
    assert any("缺 pass_rate" in w for w in why)


def test_verdict_stale_baseline_is_observe():
    v, why = HA._verdict(_base(age_hours=999.0), _rt())
    assert v == "OBSERVE"
    assert any("基线证据超龄" in w for w in why)


def test_verdict_hard_failure_survives_staleness():
    """硬失败不因证据过期失效；过期只影响「能否判 PASS」。"""
    v, why = HA._verdict(_base(failed=3, age_hours=999.0), _rt())
    assert v == "REJECT"
    assert any("超龄" in w for w in why)      # 超龄理由仍要写出来


def test_verdict_explicit_max_age_widens_tolerance():
    """显式放宽上限后，同样的 30 小时证据不再超龄。"""
    v1, _ = HA._verdict(_base(age_hours=30.0), _rt(age_hours=30.0), max_age_hours=24)
    v2, _ = HA._verdict(_base(age_hours=30.0), _rt(age_hours=30.0), max_age_hours=48)
    assert v1 == "OBSERVE"
    assert v2 == "PASS"


def test_verdict_unknown_age_actually_passes():
    """已知怪行为（文档与代码不符）：_freshness 的 docstring 说「年龄不可判定 →
    由判定层转 OBSERVE」，但 _is_stale 在 age_hours 与 stale 都为 None 时返回 False，
    于是 _verdict 不产生任何 soft 理由 → **直接 PASS**。

    生产上大概率不可达：stale=None 只在「generated_at 不可解析 且 文件不存在」时出现，
    而文件不存在会让 _load_evidence 先给 ok=False → 走 baseline_unavailable → OBSERVE。
    但仍锁住：将来若有不检查 ok 的加载器造出 (ok=True, age_hours=None)，
    未知年龄会静默变成 PASS。改 _is_stale 前先看这条。
    """
    v, why = HA._verdict(_base(age_hours=None, stale=None),
                         _rt(age_hours=None, stale=None))
    assert v == "PASS", "实际行为：未知年龄不阻断 PASS"
    assert why == []


def test_verdict_unknown_age_does_not_hide_hard_failure():
    """未知年龄虽不阻断 PASS，但也拦不住硬失败 —— 有新增失败照样 REJECT。"""
    v, _ = HA._verdict(_base(failed=3, age_hours=None, stale=None),
                       _rt(age_hours=None, stale=None))
    assert v == "REJECT"


def test_verdict_dead_path_note_still_returns_consistent_reasons():
    """_verdict 自注的死路径（L363-369）：_registry_applies 要求 failed==snapshot.failed，
    所以 registered 与 snapshot.failed 恒等、effective 恒 ≤0，「新增 N」分支进不来。

    锁住现状：给了 known_registered 但 failed 相等时，走的是「无登记」措辞之外的分支吗？
    实际因为 effective = max(0, failed - registered) = 0，两个分支都不进 → 不产生硬理由。
    """
    v, why = HA._verdict(_base(failed=3, known_registered=3), _rt())
    assert v == "PASS", "failed 全部已登记 → 无新增 → 不硬失败"
    assert why == []


# ------------------------------------------------------------------------ _scope
def test_scope_both_explicit():
    assert HA._scope(_base(source="explicit"), _rt(source="explicit"))[0] == "explicit"


def test_scope_both_default():
    s, detail = HA._scope(_base(source="default"), _rt(source="default"))
    assert s == "default_latest"
    assert detail == {"baseline": "default", "redteam": "default"}


def test_scope_mixed():
    assert HA._scope(_base(source="explicit"), _rt(source="default"))[0] == "mixed"


def test_scope_missing_source_falls_back_to_default():
    s, detail = HA._scope({}, {})
    assert s == "default_latest"
    assert detail["baseline"] == "default"


# ---------------------------------------------------------------------- _fmt_int
@pytest.mark.parametrize("v,expect", [(3, "3"), (0, "0"), (None, "?"), ("7", "7")])
def test_fmt_int(v, expect):
    assert HA._fmt_int(v) == expect


# ----------------------------------------------------------------- _nonneg_hours
@pytest.mark.parametrize("text,expect", [("48", 48.0), ("0", 0.0), ("0.5", 0.5)])
def test_nonneg_hours_ok(text, expect):
    assert HA._nonneg_hours(text) == expect


@pytest.mark.parametrize("bad", ["abc", "", None])
def test_nonneg_hours_rejects_non_numeric(bad):
    with pytest.raises(Exception):
        HA._nonneg_hours(bad)


def test_nonneg_hours_rejects_negative():
    with pytest.raises(Exception):
        HA._nonneg_hours("-1")


# ------------------------------------------------------- _collect_error_reason
def test_collect_error_reason_says_cannot_judge():
    r = HA._collect_error_reason({"error": 3, "failed": 5})
    assert "无法判定" in r and "需先修基线" in r
    assert "3" in r and "5" in r


# ------------------------------------------------------------- _stale_reason
def test_stale_reason_with_age():
    r = HA._stale_reason("基线", {"age_hours": 100.0, "generated_at": "X"}, 48)
    assert "基线证据超龄" in r and "100.0" in r and "X" in r


def test_stale_reason_without_age():
    r = HA._stale_reason("红队", {"age_hours": None, "generated_at": ""}, 48)
    assert "年龄不可判定" in r and "-" in r     # 空 generated_at 显示成 "-"
