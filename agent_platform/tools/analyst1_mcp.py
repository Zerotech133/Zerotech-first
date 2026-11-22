# -*- coding: utf-8 -*-
"""ANALYST1 (Ma Su / 马谡) read-only MCP server (stdio) for Hermes.

Registration lives in ~/.hermes/config.yaml -> mcp_servers.analyst1:
  command: C:/项目/py312/python.exe
  args:    [-X, utf8, <this file>]
  env:     ZB_PROJECT_ROOT=<repo root>
  enable:  /reload-mcp or restart WebUI 8787; rollback = delete entry + /reload-mcp

Why a separate server instead of changing Hermes global config:
  Hermes global model points at Ollama's OpenAI-compatible /v1 endpoint. The
  qwen3.5 thinking family emits empty content there because "think": false is
  ignored. This server delegates to tools/analyst_judge.py, which uses the
  NATIVE /api/chat endpoint with think:false (case #36). No global config edit,
  no impact on other profiles.

Hard boundaries (charter 07, case A):
  - Never writes verification fields, never approves status. All conclusions
    stay pending; verified/debunked is Lao Tian's gate.
  - No trading advice, no causal claims, no荐股.
  - Missing data is reported as 数据不足, never as 无异常.
  - Every payload carries as_of.
  - Sole side effect: the judgement audit ledger (judge_ledger.jsonl), which
    charter 07 requires; no business data is modified.
"""
from __future__ import annotations

import functools
import importlib.util
import json
import logging
import os
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

LOGGER = logging.getLogger(__name__)
PROTOCOL = "2024-11-05"
REPO = Path(os.environ.get("ZB_PROJECT_ROOT") or Path(__file__).resolve().parents[2])

TOOLS: list[dict[str, Any]] = [
    {
        "name": "analyst_status",
        "description": "马谡链路健康快照：判读台账、核验底表 verification.status 分布、六源 track record、每日复盘。区分『文件齐备』与『链路在跑』；只读；数据不足明示，不写成无异常。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "analyst_budget",
        "description": "今日云端判读额度（calls / prompt tokens / completion tokens）与是否已用尽。只读。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "analyst_judge_dryrun",
        "description": "预览一次判读的分档路由与额度，不发请求、不写台账、不花钱。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "题面文本"},
                "stage": {"type": "string", "enum": ["screen", "judge"],
                          "description": "screen=本地粗筛 / judge=云端判读，默认 judge"},
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
    },
    {
        "name": "analyst_screen",
        "description": "本地 qwen3.5:9b 粗筛，走原生 /api/chat + think:false（绕开 Hermes 全局 /v1 吞正文问题）。默认只回路由不执行；execute=true 才真调，可能占用本地推理最多 300 秒并写审计台账。粗筛永不产生可过闸结论。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "题面文本"},
                "execute": {"type": "boolean", "description": "默认 false；true 才真正调用本地模型"},
            },
            "required": ["prompt"],
            "additionalProperties": False,
        },
    },
    {
        "name": "analyst_track_record",
        "description": "六源 NATO Admiralty 可靠性 track record 原文与回填进度。只读。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "analyst_prompt_preview",
        "description": "从事实表程序生成判读题面（判例 #37：数字不许手写），含互斥集自校验。只读。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "day": {"type": "string", "description": "YYYYMMDD；缺省为当天"},
            },
            "additionalProperties": False,
        },
    },
]


@functools.lru_cache(maxsize=None)
def _module(name: str, rel: str):
    path = REPO / rel
    spec = importlib.util.spec_from_file_location(name, str(path))
    if spec is None or spec.loader is None:
        raise ImportError("cannot build module spec for %s" % path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _judge():
    return _module("analyst_judge_bridge", "tools/analyst_judge.py")


def _prompt():
    return _module("analyst_prompt_build_bridge", "tools/analyst_prompt_build.py")


def _as_of() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _content(obj: Any) -> list[dict[str, str]]:
    return [{"type": "text", "text": json.dumps(obj, ensure_ascii=False)}]


def tool_budget() -> dict[str, Any]:
    return {"ok": True, "as_of": _as_of(), "seat": "ANALYST1",
            "budget": _judge().budget_left(),
            "note": "只统计 cloud 档；本地粗筛不占云端额度"}


def tool_judge_dryrun(prompt: str, stage: str = "judge") -> dict[str, Any]:
    j = _judge()
    if stage not in j.STAGES:
        raise ValueError("unknown stage: %s" % stage)
    if not prompt.strip():
        raise ValueError("题面为空")
    preview = j.judge(prompt, stage, dry_run=True)
    return {"ok": True, "as_of": _as_of(), "preview": preview,
            "conclusion_allowed": False,
            "note": "dry run：未发请求、未写台账、未消耗额度"}


def tool_screen(prompt: str, execute: bool = False) -> dict[str, Any]:
    if not prompt.strip():
        raise ValueError("题面为空")
    if not execute:
        return {"ok": True, "as_of": _as_of(), "executed": False,
                "route": "native /api/chat + think:false (tools/analyst_judge.py)",
                "global_endpoint_avoided": "http://127.0.0.1:11434/v1",
                "note": "execute=true 才真调；本地推理可能占用至多 300 秒",
                "conclusion_allowed": False}
    res = _judge().judge(prompt, "screen")
    return {"ok": bool(res.get("ok")), "as_of": _as_of(), "executed": True,
            "content": res.get("content", ""), "usage": res.get("usage"),
            "finish": res.get("finish"), "elapsed": res.get("elapsed"),
            "conclusion_allowed": False,
            "redline": "粗筛只归集候选与算数，永不产出可过闸结论"}


def tool_track_record() -> dict[str, Any]:
    path = REPO / "docs" / "source_track_record.md"
    if not path.is_file():
        return {"ok": True, "as_of": _as_of(), "available": False,
                "coverage_note": "数据不足：track record 文件不存在"}
    text = path.read_text(encoding="utf-8")
    cells = [ln.split("|")[5].strip() for ln in text.splitlines()
             if ln.startswith("| ") and len(ln.split("|")) >= 9]
    data_rows = [c for c in cells if c.isdigit()]
    uncalibrated = sum(1 for c in data_rows if c == str(len([])))
    if not data_rows:
        state = "数据不足"
    elif uncalibrated == len(data_rows):
        state = "未回填"
    elif uncalibrated:
        state = "部分回填"
    else:
        state = "已回填"
    return {"ok": True, "as_of": _as_of(), "path": str(path),
            "rows": len(data_rows), "uncalibrated_rows": uncalibrated,
            "uncalibrated_ratio": (round(uncalibrated / len(data_rows), 3)
                                   if data_rows else None),
            "state": state, "text": text,
            "coverage_note": "已验证列全 0 表示尚无真实核验样本，不得写成『无异常』"}


def tool_prompt_preview(day: str | None = None) -> dict[str, Any]:
    day = day or datetime.now().strftime("%Y%m%d")
    text = _prompt().turnover_prompt(day)
    return {"ok": True, "as_of": _as_of(), "day": day, "chars": len(text),
            "text": text, "conclusion_allowed": False,
            "note": "题面数字由 data/top_list 事实表程序生成；互斥集自校验不通过即拒绝出题"}


def tool_status() -> dict[str, Any]:
    ledger = _judge().LEDGER
    rows: list[dict[str, Any]] = []
    if ledger.is_file():
        with ledger.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    LOGGER.warning("skip malformed ledger row: %s", exc)
    stamps = [str(r.get("ts", "")) for r in rows if r.get("ts")]
    last_ts = max(stamps) if stamps else None
    idle_days: int | None = None
    if last_ts:
        try:
            idle_days = (datetime.now() - datetime.fromisoformat(last_ts)).days
        except ValueError:
            idle_days = None

    base_dir = REPO / "data" / "rumor_check"
    files = sorted(base_dir.glob("reconciliation_*.json"),
                   key=lambda p: p.stat().st_mtime) if base_dir.is_dir() else []
    last_mtime = (datetime.fromtimestamp(files[-1].stat().st_mtime)
                  .isoformat(timespec="seconds") if files else None)
    status_counts: Counter[str] = Counter()
    codes_total: int | None = None
    base_asof: str | None = None
    sampled_file: str | None = None
    sampled_is_latest: bool | None = None
    best = None
    for path in files:
        try:
            with path.open("r", encoding="utf-8") as fh:
                payload = json.load(fh)
            codes = payload.get("codes") if isinstance(payload, dict) else None
            if not isinstance(codes, list):
                continue
            if best is None or len(codes) > best[0]:
                best = (len(codes), path, payload)
        except (OSError, ValueError) as exc:
            LOGGER.warning("cannot parse rumor base %s: %s", path, exc)
    if best is not None:
        _, sampled, payload = best
        codes = payload.get("codes") or []
        codes_total = len(codes)
        sampled_file = sampled.name
        sampled_is_latest = bool(files) and sampled == files[-1]
        base_asof = payload.get("asof")
        for item in codes:
            if not isinstance(item, dict):
                continue
            v = item.get("verification")
            key = (str((v or {}).get("status") or "缺失")
                   if isinstance(v, dict) else "缺失")
            status_counts.update([key])

    review_root = REPO / "agent_platform" / "data" / "daily_review"
    reviews = sorted(review_root.glob("*/ANALYST1.md")) if review_root.is_dir() else []
    recent: list[dict[str, Any]] = []
    for path in reviews:
        text = path.read_text(encoding="utf-8", errors="replace")
        recent.append({"date": path.parent.name, "idle": "今日无任务" in text})
    idle_streak = 0
    for item in reversed(recent):
        if item["idle"]:
            idle_streak += 1
        else:
            break

    gaps = []
    if not rows:
        gaps.append("判读台账为空")
    if not files:
        gaps.append("核验底表缺失")
    if not reviews:
        gaps.append("每日复盘缺失")
    if best is None:
        gaps.append("底表无结构完整的文件可解析")

    tr = tool_track_record()
    reasons = []
    if idle_days is None or idle_days > len([]):
        reasons.append("判读台账 %s 天无新调用" % (
            idle_days if idle_days is not None else "未知"))
    if idle_streak > len([]):
        reasons.append("每日复盘连续 %d 天『今日无任务』" % idle_streak)
    if tr.get("state") == "未回填":
        reasons.append("六源 track record 全部未回填")
    elif tr.get("state") == "部分回填":
        reasons.append("六源 track record 仍有 %d 行未回填" % tr["uncalibrated_rows"])
    finalized = sum(n for k, n in status_counts.items()
                    if k in ("verified", "debunked"))
    if codes_total and finalized == len([]):
        reasons.append("核验底表 %d 条全停在 pending（无一条过闸）" % codes_total)
    activity_state = "停摆/待领单" if reasons else "在役"

    return {
        "ok": True, "as_of": _as_of(), "seat": "ANALYST1 马谡·军情司",
        "judge_ledger": {"rows": len(rows), "last_ts": last_ts,
                         "idle_days": idle_days},
        "rumor_base": {"files": len(files), "last_mtime": last_mtime,
                       "sampled_file": sampled_file,
                       "sampled_is_latest": sampled_is_latest,
                       "sampling_note": "按 codes 数取结构最完整的一份；最新文件可能是残缺小样",
                       "asof": base_asof, "codes_total": codes_total,
                       "verification_status": dict(status_counts),
                       "finalized": finalized},
        "track_record": {k: v for k, v in tr.items()
                         if k in ("rows", "uncalibrated_rows",
                                  "uncalibrated_ratio", "state", "available")},
        "daily_review": {"recent": recent, "idle_streak": idle_streak,
                         "window": "全部在册日报"},
        "data_coverage": ("数据不足：" + "、".join(gaps)) if gaps else "文件齐备",
        "activity": {"state": activity_state, "reasons": reasons,
                     "note": "文件齐备不等于链路在跑；判据=台账调用+复盘任务+评级回填+过闸数"},
        "coverage_note": ("数据不足：" + "、".join(gaps)) if gaps else
                         "文件齐备；活动面见 activity.state（不等于链路在跑）",
        "trading_permitted": False, "read_only": True,
        "write_scope": "仅判读审计台账 judge_ledger.jsonl；不写 verification、不批 status",
    }


HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "analyst_status": lambda a: tool_status(),
    "analyst_budget": lambda a: tool_budget(),
    "analyst_judge_dryrun": lambda a: tool_judge_dryrun(
        str(a.get("prompt", "")), str(a.get("stage", "judge"))),
    "analyst_screen": lambda a: tool_screen(
        str(a.get("prompt", "")), bool(a.get("execute", False))),
    "analyst_track_record": lambda a: tool_track_record(),
    "analyst_prompt_preview": lambda a: tool_prompt_preview(a.get("day")),
}


def handle(msg: dict[str, Any]) -> dict[str, Any]:
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
            "serverInfo": {"name": "analyst1", "version": "1.0.0"}}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        if name not in HANDLERS:
            return {"jsonrpc": "2.0", "id": mid,
                    "error": {"code": -32602, "message": "unknown tool: %s" % name}}
        try:
            obj = HANDLERS[name](args)
            return {"jsonrpc": "2.0", "id": mid,
                    "result": {"content": _content(obj), "isError": False}}
        except (ValueError, KeyError, OSError, RuntimeError, ImportError,
                TimeoutError) as exc:
            LOGGER.exception("analyst1 tool %s failed", name)
            return {"jsonrpc": "2.0", "id": mid,
                    "result": {"content": _content({
                        "ok": False, "as_of": _as_of(), "tool": name,
                        "error": "%s: %s" % (type(exc).__name__, str(exc)[:300]),
                        "coverage_note": "调用失败，不得写成『无异常』"}),
                        "isError": True}}
    return {"jsonrpc": "2.0", "id": mid,
            "error": {"code": -32601, "message": "method not found: %s" % method}}


def main() -> int:
    # WO-MCP-UTF8-GUARD-20261104: Hermes spawns MCP over pipes; Windows stdout
    # defaults to cp936, which corrupts ensure_ascii=False Chinese text.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if "id" not in msg:  # notification
            continue
        sys.stdout.write(json.dumps(handle(msg), ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
