# -*- coding: utf-8 -*-
"""chief_patrol.today_events_count 尾部读优化测试（2026-12-07）。

红线：全程 tmp_path 替身文件——不碰生产 20MB 日志、不 spawn git。
"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
for p in (str(TOOLS), str(TOOLS.parent / "portal")):
    if p not in sys.path:
        sys.path.insert(0, p)

import chief_patrol as cp  # noqa: E402


def _make_events(tmp_path, today, today_n, old_n=5):
    lines = []
    for i in range(old_n):
        lines.append(json.dumps({"ts": "2026-12-06 08:00:%02d" % i,
                                 "detail": "old"}, ensure_ascii=False))
    for i in range(today_n):
        lines.append(json.dumps({"ts": "%s 10:00:%02d" % (today, i),
                                 "detail": "today"}, ensure_ascii=False))
    p = tmp_path / "dev_events.jsonl"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def test_tail_count_matches_full(tmp_path, monkeypatch):
    """尾部倒序计数与全量计数一致（今日 1200 条，历史 5 条）。"""
    today = time.strftime("%Y-%m-%d")
    p = _make_events(tmp_path, today, 1200, old_n=5)
    monkeypatch.setattr(cp, "EVENTS", p)
    assert cp.today_events_count() == cp.today_events_count_full(today) == 1200


def test_no_today_events(tmp_path, monkeypatch):
    """全为历史事件 → 计数 0，回退路径也 0。"""
    today = time.strftime("%Y-%m-%d")
    p = _make_events(tmp_path, "2026-12-05", 0, old_n=20)
    monkeypatch.setattr(cp, "EVENTS", p)
    assert cp.today_events_count() == cp.today_events_count_full(today) == 0


def test_empty_file(tmp_path, monkeypatch):
    """空文件不抛异常（silent-except 纪律）。"""
    p = tmp_path / "dev_events.jsonl"
    p.write_text("", encoding="utf-8")
    monkeypatch.setattr(cp, "EVENTS", p)
    assert cp.today_events_count() == 0
