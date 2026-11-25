# -*- coding: utf-8 -*-
"""intel0_v4_seat_executors — v4 A1 真实席位执行器（execute_hook 实现，2026-11-25 施工）。

职责：把调度器的"占位执行"替换为席位真实执行。本轮接入 ANALYST1（马谡）的
雷科式归因流水线（tools/jev_attribute.py，马谡工作流 v0.1）。

纪律：
  1. 街亭判不破坏：ANALYST1 出策不执行——本执行器只产证据底稿草稿，
     结论位留 ANALYST1、人工批 status 的责任书 07 流程不变。
  2. 产物真实性：artifact 内容 = 归因报告路径 + 摘要 + 证据计数（真源文件路径可回溯），
     不再是"调度器占位产物"。
  3. 领域无关框架 + 领域注册表：执行器按 (domain_id, task_type) 注册，
     未注册组合回落调度器占位（不猜测）。
  4. 失败不吞：执行异常抛给调度器（dispatcher 会标 FAILED 留痕，不静默）。

A2 输入源自动化：本文件同时提供 daily_input_post()——按日期幂等 correlation_id
向 /api/intel0/v4/tasks POST 晨报归因任务（定时器调，correlation_id=日期天然防重）。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

AISO = Path(r"C:/aios")
PYTHON = r"C:/Program Files/Python311/python.exe"
_SHANGHAI = timezone(timedelta(hours=8))

# 执行器注册表：(domain_id, task_type) -> executor(task, config) -> dict|None
EXECUTORS: dict = {}


def register(domain_id: str, task_type: str):
    """装饰器注册执行器。"""
    def deco(fn):
        EXECUTORS[(domain_id, task_type)] = fn
        return fn
    return deco


def build_hook():
    """生成调度器 execute_hook（装配注册表）。"""

    def hook(task: dict, config: dict) -> Optional[dict]:
        key = (task.get("domain_id") or "", task.get("task_type") or "")
        fn = EXECUTORS.get(key)
        if fn is None:
            return None  # 未注册组合 → 调度器占位（不猜测）
        return fn(task, config)

    return hook


# ── ANALYST1 雷科式归因（jev 域 analyze 段）─────────────────

_STOCK_RE = re.compile(r"\b((?:6|0|3|4|8)\d{5}|92\d{3})\b")


def _extract_code(payload: dict) -> Optional[str]:
    """从契约 payload 提取股票代码（title/content/objective 里找 6 位数字）。"""
    for field in ("title", "content", "objective"):
        text = str(payload.get(field) or "")
        for m in _STOCK_RE.finditer(text):
            return m.group(0)
    return None


@register("jev", "analyze")
def jev_analyze(task: dict, config: dict) -> Optional[dict]:
    """ANALYST1 归因执笔：雷科式归因（jev_attribute.py --report）。

    适用条件：payload 中含股票代码；无代码回落占位（归因必须先有标的）。
    """
    try:
        payload = json.loads(task.get("payload_json") or "{}").get("payload", {})
    except Exception:
        payload = {}
    code = _extract_code(payload)
    if not code:
        return None  # 无标的：占位（报告类归因需要代码）

    days = 30
    m = re.search(r"(\d+)\s*日", str(payload.get("title") or "") + str(payload.get("objective") or ""))
    if m:
        try:
            days = min(int(m.group(1)), 90)
        except ValueError:
            pass

    result = subprocess.run(
        [PYTHON, str(AISO / "tools/jev_attribute.py"), code, "--days", str(days), "--report"],
        capture_output=True, text=True, cwd=str(AISO), timeout=280,
    )
    if result.returncode != 0:
        raise RuntimeError("jev_attribute 退出码 %d: %s" % (result.returncode, result.stderr[-200:]))

    # 解析产物真源路径（stdout 的 JSON._output）
    out_path = ""
    for line in result.stdout.splitlines():
        line = line.strip().rstrip(",")
        if '"_output"' in line:
            out_path = line.split('":')[-1].strip().strip('"')
            break
    report_md = str(AISO / f"deliverables/attributions/{code}_{datetime.now(_SHANGHAI).strftime('%Y%m%d')}_报告.md")
    summary = ""
    try:
        md = Path(report_md).read_text(encoding="utf-8")
        m2 = re.search(r"\| 行情 \|(.*?)\|", md)
        summary = m2.group(1).strip() if m2 else ""
    except Exception:
        pass

    return {
        "executor": "ANALYST1/jev_attribute",
        "code": code,
        "days": days,
        "json_output": out_path,
        "report_md": report_md,
        "summary": summary,
        "raw_tail": result.stdout[-300:],
    }


# ── A2：每日晨报归因任务自动提交 ───────────────────────────

# 观察池：600337 重整草案窗口（首批）；300264 佳创视讯 G1 债务/*ST 同构；
# G2 四只可转债下修票（603125 常青科技 / 603180 金牌家居 / 688484 南芯科技 / 603339 四方科技）
# （老田 2026-11-25 勾选"扩 G1"、"扩 G2"；依据 INTEL0_6329快照判读质量与A2扩池候选_20261125.md §3.2）
WATCH_CODES = ("600337", "300264", "603125", "603180", "688484", "603339")
PORTAL = "http://127.0.0.1:8091/api/intel0/v4/tasks"


def daily_input_post(codes=None) -> list:
    """A2 输入源自动化：为每只观察票 POST 每日归因任务。

    correlation_id = f"daily-{code}-{YYYYMMDD}" —— 日期幂等天然防重。
    返回每票的提交结果（含幂等命中）。
    """
    results = []
    today = datetime.now(_SHANGHAI).strftime("%Y%m%d")
    for code in (codes or WATCH_CODES):
        corr = "daily-%s-%s" % (code, today)
        body = json.dumps({
            "domain_id": "jev", "source_type": "api",
            "correlation_id": corr,
            "requested_by": "seat-executor:daily-input",
            "payload": {
                "title": f"每日归因 · {code}（近30日）",
                "content": f"A2 自动输入源：{code} 晨报归因任务，由定时器提交",
                "objective": "近30日行情驱动归因（雷科式五段式）",
                "output_format": "md", "lang": "zh", "priority": "normal",
                "budget_tokens": 2000, "deadline": "2099-12-31T00:00:00+08:00",
            },
        }, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(PORTAL, data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                obj = json.loads(r.read().decode("utf-8"))
                results.append({"code": code, "corr": corr, "ok": obj.get("ok"),
                                "idempotent": obj.get("idempotent"),
                                "tasks": len(obj.get("tasks") or [])})
        except Exception as exc:
            results.append({"code": code, "corr": corr, "ok": False, "error": str(exc)[:120]})
    return results


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "--daily-input":
        # A2：定时器调用（每日一轮，幂等防重）
        print(json.dumps(daily_input_post(), ensure_ascii=False))
        return 0
    if mode == "--selftest":
        # 自检：注册表 + 代码提取
        assert ("jev", "analyze") in EXECUTORS
        assert _extract_code({"title": "每日归因 · 600337（近30日）"}) == "600337"
        assert _extract_code({"title": "无代码标题"}) is None
        hook = build_hook()
        assert hook({"domain_id": "jev", "task_type": "analyze", "payload_json": "{}"}, {}) is None  # 无标的占位
        # 干跑真实执行分支：mock subprocess，捕获变量拼写/路径拼接类 NameError
        import unittest.mock as _mock
        class _FakeResult:
            returncode = 0
            stdout = '{"_output": "fake.json"}' + chr(10)
            stderr = ''
        _task = {"domain_id": "jev", "task_type": "analyze",
                 "payload_json": json.dumps({"payload": {
                     "title": "每日归因 · 600337（近30日）", "content": "selftest", "objective": ""}})}
        with _mock.patch.object(subprocess, "run", return_value=_FakeResult()):
            _r = jev_analyze(_task, {})
        assert _r and _r.get("executor") == "ANALYST1/jev_attribute", _r
        assert _r.get("code") == _extract_code({"title": "每日归因 · 600337（近30日）"}), _r
        assert str(_r.get("report_md", "")).startswith(str(AISO)), _r
        print(json.dumps({"executors": sorted(str(k) for k in EXECUTORS),
                          "selftest": "PASS", "dryrun_executor": True}, ensure_ascii=False))
        return 0
    print("usage: --daily-input | --selftest")
    return 1


if __name__ == "__main__":
    sys.exit(main())
