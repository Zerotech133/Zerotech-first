# -*- coding: utf-8 -*-
"""议事顺序按圈型生成 + proposer 传递回归测试（2026-11-23）。

修两个 bug：
① CLI --open 漏传 --proposer，任何会都显示"提议人：田丰"；
② 部门圈公告硬编码监督席顺序（田丰→赵云→…），与 13 席有票事实不符。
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

DEPT_CHAT = "oc_5e21fe2049d1dbd579037cde1f40b515"
SUPER_CHAT = "oc_3e6ec115a600627f80e231d79ebee0c4"


def test_department_circle_order_has_13_seats_with_proposer_first():
    order = CV._speaking_order(DEPT_CHAT, "马超")
    assert order[0] == "马超", "提议人应排首位: %s" % order
    assert len(order) == 13, "部门圈应有 13 席顺序: %s" % order
    for name in ("马良", "马谡", "马岱", "满宠", "张嶷"):
        assert name in order, "缺席位 %s: %s" % (name, order)


def test_supervisory_circle_keeps_legacy_order():
    order = CV._speaking_order(SUPER_CHAT, "田丰")
    assert order == ["田丰", "赵云", "关羽", "黄忠", "诸葛亮"], order


def test_cli_passes_proposer():
    """--proposer 必须在 CLI 源码里被解析并传给 cmd_open。"""
    p = os.path.join(PORTAL, "council_v2.py")
    src = open(p, encoding="utf-8").read()
    assert '"--proposer" and i + 1 < len(args)' in src, "CLI 未解析 --proposer"
    assert "cmd_open(chat, topic, proposer)" in src, "CLI 未把 proposer 传给 cmd_open"
