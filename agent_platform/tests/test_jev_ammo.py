# -*- coding: utf-8 -*-
"""tests/test_jev_ammo.py —— JEV-2 弹药库回归锁（真库只读）。"""
import sys
from pathlib import Path

_PLATFORM = Path(__file__).resolve().parents[1]
if str(_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_PLATFORM))

from tools.jev_ammo import query  # noqa: E402


def test_query_by_name():
    items, total = query("英伟达", days=7, limit=5)
    assert total > 0
    assert items and items[0]["conf"] is not None
    assert all("title" in i for i in items)


def test_query_sorted_by_conf():
    items, _ = query("英伟达", days=7, limit=10)
    confs = [i["conf"] or 0 for i in items]
    assert confs == sorted(confs, reverse=True)


def test_query_event_filter():
    items, _ = query("英伟达", days=7, event_type="价格", limit=5)
    assert all("价" in str(i["event_cn"]) or "price" in str(i["event_type"]) for i in items)


def test_query_no_hit():
    items, total = query("不存在的公司XYZWVU", days=1)
    assert total == 0 and items == []


def test_fields_complete():
    items, _ = query("英伟达", days=7, limit=1)
    if items:
        i = items[0]
        for k in ("news_id", "title", "ts", "conf", "bias", "impact", "horizon"):
            assert k in i
