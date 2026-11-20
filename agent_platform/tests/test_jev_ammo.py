# -*- coding: utf-8 -*-
"""tests/test_jev_ammo.py —— JEV-2 弹药库回归锁（真库只读）。"""
import importlib.util
import sys
from pathlib import Path

_PLATFORM = Path(__file__).resolve().parents[1]
if str(_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_PLATFORM))

# 2026-11-20：原来写的是 `from tools.jev_ammo import query`，在 11-20 起让整批 pytest
# 收集中断（ModuleNotFoundError），进而使黄忠验收把「基线生成失败」当成「全部新增失败」，
# 00:15–07:45 连出 33 条 REJECT。
# 根因不是路径写错，而是环境里有另一个常规包 `tools`（C:\项目\zhice-os-v2-...\code\src\tools，
# 带 __init__.py）排在仓根之前；Python 的常规包优先于命名空间包，所以仓根这个没有
# __init__.py 的 tools/ 永远抢不到。jev_ammo 只依赖标准库，按文件路径加载最稳。
_AMMO = _PLATFORM.parent / "tools" / "jev_ammo.py"
_spec = importlib.util.spec_from_file_location("jev_ammo_under_test", str(_AMMO))
_ammo = importlib.util.module_from_spec(_spec)
sys.modules["jev_ammo_under_test"] = _ammo
_spec.loader.exec_module(_ammo)  # noqa: E402

query = _ammo.query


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
