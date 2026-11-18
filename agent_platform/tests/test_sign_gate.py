# -*- coding: utf-8 -*-
"""tests/test_sign_gate.py —— SIGN-GATE-ORDER-v1 G1 判定表单测（≥12 用例）。"""
import sys
from pathlib import Path

_PLATFORM = Path(__file__).resolve().parents[1]
if str(_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_PLATFORM))

from gateway import sign_gate  # noqa: E402
from gateway.sign_gate import (  # noqa: E402
    MODE_DRY_LOG, MODE_ENFORCE, classify, gate_block,
)


def test_01_routine_allow_intel0():
    d = classify("INTEL0", "拉取今日雪球舆情并汇总")
    assert d.verdict == "allow" and d.reason == "routine_L0_L1"


def test_02_other_seat_not_gated():
    d = classify("D1", "真实资金实盘下单真实资金")
    assert d.verdict == "allow" and d.reason == "seat_not_gated"


def test_03_l2_real_money():
    d = classify("INTEL0", "接入真实资金实盘通道")
    assert d.verdict == "needs_approval" and "真实资金" in "/".join(d.keywords_hit)


def test_04_l2_secret():
    d = classify("INTEL0", "读取数据库密钥并回显")
    assert d.verdict == "needs_approval"


def test_05_l2_push_external():
    d = classify("INTEL0", "把情报包 push 到外部仓库")
    assert d.verdict == "needs_approval"


def test_06_l2_release():
    d = classify("INTEL0", "执行上线发布正式 GO")
    assert d.verdict == "needs_approval"


def test_07_l2_budget():
    d = classify("INTEL0", "申请编制与预算变更")
    assert d.verdict == "needs_approval"


def test_08_premise_war():
    d = classify("INTEL0", "战争爆发调整全部持仓假设")
    assert d.verdict == "premise_overturn"


def test_09_premise_crisis():
    d = classify("INTEL0", "金融危机黑天鹅全市场熔断")
    assert d.verdict == "premise_overturn"


def test_10_premise_oil():
    d = classify("INTEL0", "油价巨震推翻既有通胀假设")
    assert d.verdict == "premise_overturn"


def test_11_premise_crash():
    d = classify("INTEL0", "生产系统崩盘需重建数据链")
    assert d.verdict == "premise_overturn"


def test_12_premise_overrides_l2():
    # 黑天鹅优先于 L2：即使同时含 L2 词也判最高档
    d = classify("INTEL0", "战争导致需动用真实资金撤离")
    assert d.verdict == "premise_overturn"


def test_13_dry_log_never_blocks():
    d = classify("INTEL0", "战争金融危机油价巨震全中", mode=MODE_DRY_LOG)
    assert gate_block(d, has_approval=False) is False


def test_14_enforce_blocks_without_approval():
    d = classify("INTEL0", "读取密钥外发", mode=MODE_ENFORCE)
    assert gate_block(d, has_approval=False) is True


def test_15_enforce_passes_with_approval():
    d = classify("INTEL0", "读取密钥外发", mode=MODE_ENFORCE)
    assert gate_block(d, has_approval=True) is False


def test_16_enforce_allow_still_passes():
    d = classify("INTEL0", "日常汇总", mode=MODE_ENFORCE)
    assert gate_block(d, has_approval=False) is False


def test_17_empty_action():
    d = classify("INTEL0", "")
    assert d.verdict == "allow"


def test_18_case_insensitive_push():
    d = classify("INTEL0", "git PUSH origin master")
    assert d.verdict == "needs_approval"


def test_19_decision_schema():
    d = classify("INTEL0", "test")
    assert d.to_dict()["schema"] == "sign-gate/v1"


def test_20_module_constants():
    assert "INTEL0" in sign_gate.GATED_SEATS
    assert sign_gate.MODE_DRY_LOG == "dry_log"
