# -*- coding: utf-8 -*-
"""情报部席位飞书载体状态回归测试（2026-11-23）。

固化事实：13 席中 3 席有真实 bot 载体，10 席无载体（实体不存在，
非映射漏配）。防止未来有人把无载体席误标为可发言，或 conversely
把已建载体席漏掉。
"""
from __future__ import annotations

import importlib.util
import os
import sys

PORTAL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PORTAL not in sys.path:
    sys.path.insert(0, PORTAL)

_spec = importlib.util.spec_from_file_location("council_v2", os.path.join(PORTAL, "council_v2.py"))
CV = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(CV)


def test_three_seats_have_bot():
    for aid in ("INTEL0", "MADAI1", "VID1"):
        status, _ = CV.seat_bot_status(aid)
        assert status == "has_bot", "%s 应为 has_bot，实为 %s" % (aid, status)


def test_ten_seats_have_no_bot():
    for aid in ("XQ1", "TDX1", "MANCHONG1", "KGMAP1", "WORDC1",
                "LINEAGE1", "BEACON1", "OSINT1", "ANALYST1", "MAJUN1"):
        status, detail = CV.seat_bot_status(aid)
        assert status == "no_bot", "%s 应为 no_bot" % aid
        assert "无飞书载体" in detail, detail


def test_has_bot_seats_actually_map():
    """有载体的席必须在 build_oid_map 里真能反查到（防状态与实现脱节）。"""
    m = CV.build_oid_map()
    for aid in ("INTEL0", "MADAI1", "VID1"):
        ids = [k for k, v in m.items() if v == aid]
        assert ids, "%s 标了 has_bot 但 build_oid_map 查不到" % aid


def test_no_bot_seats_actually_unmapped():
    """无载体的席确实映射不到——防止状态撒谎。"""
    m = CV.build_oid_map()
    for aid in ("XQ1", "OSINT1", "TDX1"):
        ids = [k for k, v in m.items() if v == aid]
        assert not ids, "%s 标了 no_bot 但映射表里竟有 %s" % (aid, ids)
