# -*- coding: utf-8 -*-
"""events._master_events_file / read 性能优化回归测试（2026-12-07）。

背景：原实现每次 emit/read 都 spawn git rev-parse（沙箱实测 ~10s/次），
23 个模块调 emit——写 9 条巡检日志白等 90 秒。改为进程内缓存 + 尾部读后，
同一进程只解析一次；read(limit=N) 只读尾部窗口。

红线：全程 monkeypatch subprocess.run 为替身——不真实 spawn git，测试 <1s
（否则拖慢 test-gate 钩子，反而制造新卡点）。
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import events  # noqa: E402


@pytest.fixture(autouse=True)
def _no_spawn(monkeypatch):
    """把 git rev-parse 换成替身：缓存测试不再真实 spawn（原版 307s → <1s）。"""
    calls = []

    def fake_run(args, **kw):
        calls.append(args)
        r = subprocess.CompletedProcess(args, 0)
        r.stdout = str(TOOLS.parent / ".git")
        r.stderr = ""
        return r

    original = events._master_events_file  # 保存原函数：用例内可能 monkeypatch 掉它
    monkeypatch.setattr("subprocess.run", fake_run)
    original.cache_clear()
    yield calls
    original.cache_clear()


def test_path_stable_and_cached(_no_spawn):
    """同一进程只解析一次，返回路径稳定指向 dev_events.jsonl。"""
    p1 = events._master_events_file()
    p2 = events._master_events_file()
    assert p1 == p2 and p1.name == "dev_events.jsonl"
    assert len(_no_spawn) == 1, "二次调用不应再 spawn git"


def test_cache_clear_forces_resolve(_no_spawn):
    """cache_clear 后可重新解析（跨进程/测试隔离语义保留）。"""
    events._master_events_file()
    events._master_events_file.cache_clear()
    events._master_events_file()
    assert len(_no_spawn) == 2


def test_read_tail_matches_full(tmp_path, monkeypatch):
    """带 limit 的尾部读与全量读尾部一致（不丢记录、不串半行）。"""
    sample = [{"ts": "2026-12-07 10:00:%02d" % i, "day": "2026-12-07",
               "kind": "patrol_verdict", "detail": "x" * 100}
              for i in range(50)]
    fake_file = tmp_path / "dev_events.jsonl"
    fake_file.write_text("\n".join(json.dumps(x) for x in sample) + "\n",
                         encoding="utf-8")
    monkeypatch.setattr(events, "_master_events_file", lambda: fake_file)
    tail = events.read(limit=10)
    full = events.read()
    assert len(tail) == 10
    assert tail == full[-10:]


def test_read_unlimited_keeps_all(tmp_path, monkeypatch):
    """无 limit 保持原语义：读全量。"""
    sample = [{"ts": "t%d" % i} for i in range(20)]
    fake_file = tmp_path / "dev_events.jsonl"
    fake_file.write_text("\n".join(json.dumps(x) for x in sample) + "\n",
                         encoding="utf-8")
    monkeypatch.setattr(events, "_master_events_file", lambda: fake_file)
    assert len(events.read()) == 20
