# -*- coding: utf-8 -*-
"""J-01 媒体滞后时钟门禁（2026-11-13）。

锁三条：
1. **零联网**（AST 级）—— 采集与渲染物理隔离（判例 #30/#33 同族）。它是分析器，
   不是采集器；一旦 import requests/urllib/socket，就会被拿去做实时抓取。
2. **两闸都报** —— 判 not_buildable 时必须同时列出 sample 与 placebo 两道墙，
   只报一个会掩盖另一道（判例 #43 的同一类错误：把多条理由压成一个结论）。
3. **退出码恒 0** —— 业务结论（不可建）不是任务失败，否则计划任务里
   「正常判不可建」与「脚本崩了」会压成同一个信号。
"""
from __future__ import annotations

import ast
import io
import os
import sys

PORTAL = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(PORTAL, "tools")
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

import jev_media_lag as M  # noqa: E402


def test_module_is_offline():
    """静态锁：源码不得出现网络库。注释里提到不算，只查 import 与调用。"""
    src = io.open(os.path.join(TOOLS, "jev_media_lag.py"), encoding="utf-8").read()
    tree = ast.parse(src)
    banned = {"requests", "urllib", "urllib2", "urllib3", "httpx", "socket",
              "aiohttp", "http.client"}
    used = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                used.add(a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            used.add(node.module.split(".")[0])
    hit = sorted(used & banned)
    assert not hit, "分析器不得联网（判例 #30）：出现 %r" % hit


def test_verdict_reports_both_gates():
    """样本不足 + 安慰剂也不显著 → 两道理由都要在，不能只报一个。"""
    v, reasons = M._verdict(131, 0.62)
    assert v == "not_buildable"
    assert reasons == ["sample", "placebo"]


def test_verdict_sample_only():
    """样本不足但置换检验显著 —— 仍然不可建，且不许把 placebo 记为不通过。"""
    v, reasons = M._verdict(131, 0.040)
    assert v == "not_buildable"
    assert reasons == ["sample"]


def test_verdict_placebo_only():
    """样本够但配对与随机无异 —— 这才是「有数据但没信息」。"""
    v, reasons = M._verdict(500, 0.62)
    assert v == "not_buildable"
    assert reasons == ["placebo"]


def test_verdict_built_needs_both():
    assert M._verdict(500, 0.01)[0] == "built"
    # 边界：n 恰好等于闸值算通过
    assert M._verdict(200, 0.01)[0] == "built"
    assert M._verdict(199, 0.01)[0] == "not_buildable"


def test_min_independent_matches_plan():
    """计划里写死的最小样本闸是 200，代码不许悄悄改。"""
    assert M.MIN_INDEPENDENT == 200


def test_session_filter_matches_case25():
    """intraday 口径（判例 #25）：09:15–11:30 ∪ 13:00–15:05。"""
    ok = ["2026-11-10 09:15", "2026-11-10 11:30", "2026-11-10 13:00",
          "2026-11-10 15:05"]
    bad = ["2026-11-10 09:14", "2026-11-10 12:00", "2026-11-10 15:06",
           "2026-11-10 08:00"]
    for t in ok:
        assert M._in_session(t), t
    for t in bad:
        assert not M._in_session(t), t


def test_quote_regex_hits_price_reports():
    """行情播报必须命中（判例 #39）——这些是价格复述，不是消息。"""
    for t in ("XX涨停", "半导体板块盘初调整", "某股涨停封板", "两市收盘",
              "该股盘中拉升"):
        assert M.QUOTE_RE.search(t), t
    for t in ("公司签订重大合同", "董事长辞职", "定增获证监会批复"):
        assert not M.QUOTE_RE.search(t), t
