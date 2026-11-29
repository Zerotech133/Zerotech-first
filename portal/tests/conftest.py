# -*- coding: utf-8 -*-
"""portal 测试默认隔离宿主 watch 环境。

避免 /api/d1/watch-plans 等测试隐式读宿主 status/plan/trigger/alert 路径。
需要验证 env 的用例自行 monkeypatch.setenv。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

# 2026-11-30 诸葛亮：把 tests 目录本身放进 sys.path。
#
# 为什么：pytest.ini 用 `--import-mode=importlib`，此时 tests 目录**不会**自动
# 进 sys.path。`portal/tests/_node_bin.py` 是这三个文件共用的 node 解析模块，
# 它们都在**模块级**写 `from _node_bin import NODE`，于是收集阶段就
# `ModuleNotFoundError: No module named '_node_bin'` ——
# 整份测试文件一条都跑不了（不是个别用例红，是收集中断）。
#
# 另外两个用同一模块的文件写在函数体内，跑到时路径已就绪，所以没暴露。
# 放在 conftest 里一次性修，比逐个改 import 更稳（以后新增文件也不会再犯）。
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

WATCH_ENV_VARS = (
    "WATCH_ALERT_LEDGER_PATH",
    "WATCH_TRIGGER_LEDGER_PATH",
    "WATCH_ENGINE_STATUS_PATH",
    "WATCH_AUTOARM_STATUS_PATH",
    "D1_HANDOFF_LEDGER",
    "D1_WATCH_PLAN_LEDGER",
    "WATCH_ALERT_FEISHU_TARGET",
    "TRADING_BOT_DIR",
)


@pytest.fixture(autouse=True)
def _isolate_watch_env(monkeypatch):
    for name in WATCH_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
