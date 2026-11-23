# -*- coding: utf-8 -*-
"""情报部 13 席议事依据 reader 回归测试（2026-11-23）。

契约：情报体系 13 席每席都能从自己的真实业务数据源读出依据，
且该依据能通过 council_v2.evidence_ok 闸门（含数字、非套话、≥12 字）。

防退化：新增/修改 reader 后若某席读不到源或依据退化成套话，本测试立即红。
"""
from __future__ import annotations

import importlib.util
import os
import re
import sys

PORTAL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PORTAL not in sys.path:
    sys.path.insert(0, PORTAL)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CE = _load("council_evidence", os.path.join(PORTAL, "council_evidence.py"))
CV = _load("council_v2", os.path.join(PORTAL, "council_v2.py"))

INTEL_SEATS = [
    "INTEL0", "MADAI1", "VID1", "XQ1", "TDX1", "MANCHONG1", "KGMAP1",
    "WORDC1", "LINEAGE1", "BEACON1", "OSINT1", "ANALYST1", "MAJUN1",
]


def test_all_13_seats_registered():
    for seat in INTEL_SEATS:
        assert seat in CE.READERS, "席位未登记: %s" % seat
        assert seat in CE.INTEL_READERS, "席位未进 INTEL_READERS: %s" % seat


def test_all_13_seats_read_real_evidence():
    for seat in INTEL_SEATS:
        ok, ev = CE.read_evidence(seat)
        assert ok, "席位读不到依据: %s -> %s" % (seat, ev)
        assert ev and len(ev) >= 12, "依据过短: %s -> %r" % (seat, ev)


def test_all_13_evidence_passes_council_gate():
    for seat in INTEL_SEATS:
        ok, ev = CE.read_evidence(seat)
        assert ok, seat
        passed, why = CV.evidence_ok(ev)
        assert passed, "依据未过闸门 %s: %s | %s" % (seat, why, ev)


def test_evidence_contains_real_digits():
    """依据必须含真实数字，防止模板启动日志/套话蒙混。"""
    for seat in INTEL_SEATS:
        ok, ev = CE.read_evidence(seat)
        assert ok, seat
        assert re.search(r"\d", ev), "依据无数字: %s -> %s" % (seat, ev)


def test_legacy_5_supervisors_still_work():
    """向后兼容：原有 5 个监督席 reader 不受影响。"""
    for seat in ("A0", "ZHAOYUN", "GUANYU", "HUANGZHONG", "AI1"):
        assert seat in CE.READERS, seat
