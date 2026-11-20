# -*- coding: utf-8 -*-
"""tools/test_baseline.py 的分母口径 + huangzhong_accept 的「登记抵扣」契约（2026-11-21）。

为什么要有这组用例：这两个文件此前**零直接覆盖**——
`_registry_applies` 的失效分支只在人工读 reason 时被发现，属「结构性看不见」。
本文件把三件事钉住：
  ① parse_summary 记全分母（skipped/xfailed/xpassed/deselected/collected + collected_source）；
  ② 登记册快照不匹配时，**失效必须显式可读**（reason 里带两个 generated_at 和两个 failed）；
  ③ 快照匹配时抵扣真的生效（failed=2 且登记 2 → 不判新增红）。
全程 temp 文件，不碰 agent_platform/data/test_baseline/ 与真实登记册。
"""
import datetime as dt
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TB_PATH = ROOT / "tools" / "test_baseline.py"
ACC_PATH = ROOT / "tools" / "huangzhong_accept.py"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


@pytest.fixture(scope="module")
def tb():
    return _load(TB_PATH, "_tb_contract")


@pytest.fixture(scope="module")
def acc():
    return _load(ACC_PATH, "_acc_contract")


def _now_iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _write_baseline(tmp: Path, failed: int, generated_at: str) -> Path:
    p = tmp / "latest.json"
    p.write_text(json.dumps({
        "ok": failed == 0,
        "generated_at": generated_at,
        "summary": {"passed": 100, "failed": failed, "error": 0,
                    "skipped": 3, "xfailed": 1, "xpassed": 0,
                    "deselected": 6, "collected": 110,
                    "collected_source": "computed"},
    }, ensure_ascii=False), encoding="utf-8")
    return p


def _write_registry(tmp: Path, failed: int, generated_at: str) -> Path:
    p = tmp / "known_failures.json"
    p.write_text(json.dumps({
        "schema": "known_failures/v1",
        "generated_at": generated_at,
        "categories": {"known_failures": ["a::b", "c::d"][:failed]},
        "baseline_snapshot": {"generated_at": generated_at, "failed": failed},
    }, ensure_ascii=False), encoding="utf-8")
    return p


# ── ① 分母口径 ───────────────────────────────────────────────────────────────
def test_parse_summary_records_all_denominator_buckets(tb):
    s = tb.parse_summary(
        "10 passed, 2 xfailed, 1 xpassed, 3 skipped, 1 failed, 4 deselected in 1.0s")
    assert s["passed"] == 10 and s["failed"] == 1 and s["skipped"] == 3
    assert s["xfailed"] == 2 and s["xpassed"] == 1 and s["deselected"] == 4
    # collected 是计算值：10+1+0+3+2+1+4
    assert s["collected"] == 21
    assert s["collected_source"] == "computed"


def test_parse_summary_missing_buckets_default_zero(tb):
    s = tb.parse_summary("121 passed, 6 deselected in 3.03s")
    assert (s["failed"], s["xfailed"], s["xpassed"]) == (0, 0, 0)
    assert s["deselected"] == 6 and s["collected"] == 127


# ── ② 快照不匹配 → 失效必须显式可读 ──────────────────────────────────────────
def test_registry_mismatch_is_explicit(acc, tmp_path, monkeypatch):
    base_ts, reg_ts = _now_iso(), "2026-11-20T20:56:00+08:00"
    baseline = _write_baseline(tmp_path, failed=2, generated_at=base_ts)
    reg = _write_registry(tmp_path, failed=1, generated_at=reg_ts)
    monkeypatch.setattr(acc, "KNOWN_FAILURES", reg)

    ev = acc._load_evidence("baseline", baseline, "explicit", 48.0)
    mm = ev.get("known_registry_mismatch")
    assert mm, "快照不匹配时必须留下结构化字段"
    assert mm["baseline_generated_at"] == base_ts
    assert mm["registry_generated_at"] == reg_ts
    assert mm["baseline_failed"] == 2 and mm["registry_failed"] == 1

    reason = ev.get("known_registry_reason") or ""
    assert "不匹配" in reason
    assert base_ts in reason and reg_ts in reason, "reason 必须带两个 generated_at"
    assert "新增红" in reason and "已修好" in reason, "要提示人判断方向"

    verdict, reasons = acc._verdict(ev, {"ok": False})
    assert verdict == "REJECT"
    joined = "\n".join(reasons)
    assert "抵扣失效" in joined
    assert base_ts in joined and reg_ts in joined
    # 报告正文也要看得见（不能只躺在 evidence dict 里）
    line = acc._evidence_line("测试基线", ev)
    assert "登记抵扣失效" in line and reg_ts in line


# ── ③ 快照匹配 → 抵扣生效，存量失败不算新增 ─────────────────────────────────
def test_registry_match_deducts_registered_failures(acc, tmp_path, monkeypatch):
    ts = _now_iso()
    baseline = _write_baseline(tmp_path, failed=2, generated_at=ts)
    reg = _write_registry(tmp_path, failed=2, generated_at=ts)
    monkeypatch.setattr(acc, "KNOWN_FAILURES", reg)

    ev = acc._load_evidence("baseline", baseline, "explicit", 48.0)
    assert ev.get("known_registry_applies") is True
    assert ev.get("known_registered") == 2
    assert not ev.get("known_registry_mismatch")

    soft = {"ok": True, "pass_rate": 0.95, "total": 100, "passed": 95}
    verdict, reasons = acc._verdict(ev, soft)
    assert verdict != "REJECT", reasons
    assert not any("新增" in r for r in reasons), reasons


# ── ④ 出现了新红 → 快照数字对不上 → 抵扣整体失效（fail-closed） ───────────────
def test_new_failure_invalidates_snapshot_instead_of_partial_deduct(
        acc, tmp_path, monkeypatch):
    """failed 从 2 涨到 3 时，**不是**「扣掉 2 算新增 1」，而是整体抵扣失效。

    这是 `_registry_applies` 的刻意设计（docstring：「对不上…必须退回旧行为」）：
    failed 一变就说明基线换了一份快照，此时再把存量扣掉，会把新红一起吞掉。
    代价是：报不出「新增 N」，只能报「按全部为新增处理」。本用例把这个契约钉住，
    免得以后有人以为是 bug 而改成「只比 generated_at」。
    """
    ts = _now_iso()
    baseline = _write_baseline(tmp_path, failed=3, generated_at=ts)
    reg = _write_registry(tmp_path, failed=2, generated_at=ts)
    monkeypatch.setattr(acc, "KNOWN_FAILURES", reg)

    ev = acc._load_evidence("baseline", baseline, "explicit", 48.0)
    assert ev.get("known_registry_applies") is False
    assert ev.get("known_registered") is None
    mm = ev.get("known_registry_mismatch") or {}
    assert (mm.get("baseline_failed"), mm.get("registry_failed")) == (3, 2)

    verdict, reasons = acc._verdict(ev, {"ok": True, "pass_rate": 0.95})
    assert verdict == "REJECT"
    joined = "\n".join(reasons)
    assert "抵扣失效" in joined and "按全部为新增处理" in joined
    assert "failed=3" in joined and "failed=2" in joined
