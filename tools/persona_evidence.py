#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""分身证据解析（主公分身 · 第 9 个 tab）.

把一条 evidence 字典变成前端可直接展示的文本：

    dialog   -> {"kind": "对话",   "text": "第 N 轮：<原话>"}
    dispatch -> {"kind": "派单",   "text": "D-xxx · status · desc 前 30 字"}
                查无此单 -> {"kind": "派单", "text": "D-xxx · 账本中查无此单", "missing": true}
    code     -> {"kind": "代码",   "text": "path:line · note"}

数据契约：docs/ops/2026-11-28_分身数据契约_v1.md §三。

设计约束
--------
1. 只读。本模块绝不写账本（派单账本 append-only 由 dispatch_task 负责）。
2. 不依赖 tools/dispatch_task.py：后者在 import 期会拉起 grade_approvals
   与 build_console_data（重、且带副作用），而这里只要「折叠出当前状态」。
   折叠语义与 dispatch_task.fold 保持一致（proposed/approved/dispatched/
   accepted/done/rejected 推进状态；urged/escalated/reported 只是旁注）。
3. 查不到就是查不到：dispatch 单号不存在时返回 missing=true，不猜、
   不回退成「状态未知」，避免界面把「账本里没有这条」显示成「这条没状态」。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

REPO = Path(__file__).resolve().parents[1]
QUEUE = REPO / "work" / "p1" / "dispatch_queue.jsonl"

# 与 tools/dispatch_task.py 的 STATUS_ORDER 同序（此处只用于折叠，不排序展示）
STATUS_ORDER = ["proposed", "approved", "dispatched", "accepted", "done", "rejected"]

# 会推进状态的事件；其余（urged / escalated / reported / …）都是旁注
ADVANCING = ("proposed", "approved", "dispatched", "accepted", "done", "rejected")

# fold 缓存：路径 + mtime + size 决定是否复用，避免 resolve_all 里逐条重读
_FOLD_CACHE: dict[str, tuple[tuple[float, int], dict]] = {}


# --------------------------------------------------------------------------- #
# 派单账本折叠
# --------------------------------------------------------------------------- #
def fold(path: str | Path | None = None) -> dict[str, dict]:
    """把 dispatch_queue.jsonl 折叠成 {tid: {tid, status, desc, events, ...}}.

    语义对齐 tools/dispatch_task.fold()：首次出现即锁定的字段（desc/level/
    approver/assignee/…）取第一条带该字段的事件，后续事件只追加进 events，
    并在遇到推进型事件时覆盖 status。
    """
    p = Path(path) if path else QUEUE
    if not p.is_file():
        return {}

    st = p.stat()
    stamp = (st.st_mtime, st.st_size)
    key = str(p)
    cached = _FOLD_CACHE.get(key)
    if cached and cached[0] == stamp:
        return cached[1]

    state: dict[str, dict] = {}
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue  # 坏行跳过：证据展示失败不该让整页 500
        if not isinstance(ev, dict):
            continue
        tid = ev.get("tid")
        if not tid:
            continue
        cur = state.setdefault(tid, {"tid": tid, "events": []})
        cur["events"].append(ev)
        for k in ("desc", "desc_key", "project", "assignee", "dept", "level",
                  "approver", "reasons", "created_at", "ref_task"):
            if k in ev and k not in cur:
                cur[k] = ev[k]
        name = ev.get("event")
        if name in ADVANCING:
            cur["status"] = name
        if ev.get("at"):
            cur["last_at"] = ev["at"]
        cur["last"] = ev

    _FOLD_CACHE[key] = (stamp, state)
    return state


def dispatch_state(ref: str, path: str | Path | None = None) -> dict | None:
    """单号 -> 折叠后的状态；查无此单返回 None。"""
    if not ref:
        return None
    return fold(path).get(str(ref))


def _short(text: Any, n: int = 30) -> str:
    s = "" if text is None else str(text).strip()
    s = " ".join(s.split())  # 换行/多空格压平，防止撑破 chip
    return s if len(s) <= n else s[:n] + "…"


# --------------------------------------------------------------------------- #
# 三种 evidence -> 展示文本
# --------------------------------------------------------------------------- #
def resolve(ev: dict) -> dict:
    """把一条 evidence 变成可展示的文本。未知 kind 原样回显并标记。"""
    if not isinstance(ev, dict):
        return {"kind": "未知", "text": str(ev), "unknown": True}

    kind = str(ev.get("kind") or "").strip()

    if kind == "dialog":
        turn = ev.get("turn")
        quote = str(ev.get("quote") or "").strip()
        if turn is None or turn == "":
            # 契约要求 dialog 带 turn；缺了就照实显示，不编轮次
            return {"kind": "对话", "text": "原话：%s" % quote, "missing_turn": True}
        return {"kind": "对话", "text": "第 %s 轮：%s" % (turn, quote)}

    if kind == "dispatch":
        ref = str(ev.get("ref") or "").strip()
        cur = dispatch_state(ref)
        if cur is None:
            return {"kind": "派单", "text": "%s · 账本中查无此单" % (ref or "(空单号)"),
                    "missing": True}
        status = cur.get("status") or "unknown"
        out = {"kind": "派单",
               "text": "%s · %s · %s" % (ref, status, _short(cur.get("desc"), 30)),
               "status": status}
        # 契约规定的 text 里不出现 note；但 chip 的悬浮提示需要它，单独带出
        if ev.get("note"):
            out["note"] = str(ev["note"])
        return out

    if kind == "code":
        path = str(ev.get("path") or "").strip()
        line = ev.get("line")
        note = str(ev.get("note") or "").strip()
        loc = "%s:%s" % (path, line) if line not in (None, "") else path
        return {"kind": "代码", "text": "%s · %s" % (loc, note) if note else loc}

    return {"kind": "未知", "text": "未支持的 evidence kind：%s" % (kind or "(空)"),
            "unknown": True}


def resolve_all(evs: Iterable[dict]) -> list[dict]:
    """批量解析（只为可读性；fold 结果带缓存，不会每条重读账本）。"""
    return [resolve(ev) for ev in (evs or [])]


# --------------------------------------------------------------------------- #
# 自测：python tools/persona_evidence.py
# --------------------------------------------------------------------------- #
def _selftest() -> int:
    cases = [
        ("dialog", {"kind": "dialog", "turn": 30,
                    "quote": "都已催办还派什么单，应该是找卡点"}),
        ("dispatch-ok", {"kind": "dispatch", "ref": "D-20261125-007",
                         "note": "催3次+升级仍无人批"}),
        ("dispatch-missing", {"kind": "dispatch", "ref": "D-29991231-999"}),
        ("code", {"kind": "code", "path": "tools/build_console_data.py",
                  "line": 1591, "note": "overdue 用了历史值"}),
    ]
    bad = 0
    for label, ev in cases:
        got = resolve(ev)
        print("[%s] %s" % (label, json.dumps(got, ensure_ascii=False)))
        if label == "dispatch-ok" and got.get("missing"):
            print("  !! 期望命中，实际 missing"); bad += 1
        if label == "dispatch-missing" and not got.get("missing"):
            print("  !! 期望 missing，实际命中"); bad += 1
    print("SELFTEST", "PASS" if bad == 0 else "FAIL(%d)" % bad)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(_selftest())
