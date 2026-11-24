# -*- coding: utf-8 -*-
"""缠论动作位（I3 的最小闭环）· 动作流水 append-only。

## 为什么单独一个模块，而不是塞进 api_chanlun_domain.py

`api_chanlun_domain.py` 的模块 docstring 写死了它的施工边界：

    边界（施工单 §6）
    · 不做动作位（I3）… · 页面只读现有产物，**不写任何文件**、不接受 qs 输入

I1b 施工时把动作位划到了 I3，并让这 4 个页面保持纯只读。
所以动作位在这里独立实现，**不破坏那个边界**：只读页面继续只读，
写入走本模块 + 独立端点。

## 设计约束（来自规划 v1 §5.2 / v1.1 §5 步 5）

1. **动作落新文件，不碰现有账本**
   → `quant_backtest/data/chanlun_actions.jsonl`，append-only，只增不改。
   → 不写 `chanlun_paper.json`、不写 `chanlun_pool.jsonl`、不写 `chanlun_learn/*`。

2. **每次动作可回溯到 `sig_day + code`**
   → 这两项是必填；缺任一项直接拒收（400），不允许产生无法回溯的孤儿动作。

3. **无动作时不出现空按钮**
   → 页面侧只在有 `code` 且 `detect_date` 的行上渲染按钮；本模块不生成 UI。

## 端点

    POST /api/chanlun/action
    body: {"kind": "watch|shadow|ignore", "code": "...", "sig_day": "YYYY-MM-DD",
           "name": "...", "sig": "...", "reason": "...", "source_page": "today|radar"}
    200: {"ok": true, "record": {...}}
    400: {"ok": false, "error": "..."}

    GET /api/chanlun/action?limit=N
    200: {"ok": true, "count": N, "items": [...]}   # 最近 N 条（倒序）

鉴权：`/api/chanlun/action` 已登记进 `portal_api._MUTATION_POSTS`。
本机请求（127.0.0.1）由 `_check_portal_token` 直接放行；反代/局域网需 X-Portal-Token。
"""

from __future__ import annotations

import io
import json
import os
import time

from api_common import QBT_DIR

# 动作流水：只增不改。与 chanlun_pool.jsonl / chanlun_paper.json 同级但独立。
ACTIONS_PATH = os.path.join(QBT_DIR, "data", "chanlun_actions.jsonl")

# 三档动作（规划 v1 §5.1「加入观察 | 加入影子仓 | 忽略并记因」）
KINDS = ("watch", "shadow", "ignore")

# 中文标签，供页面与回读展示（不在别处重复定义）
KIND_LABELS = {
    "watch": "加入观察",
    "shadow": "加入影子仓",
    "ignore": "忽略并记因",
}

_PAGE_SOURCES = ("today", "radar", "action", "learn", "")

# 单条 reason 的长度上限：防止把整段网页贴进流水
_MAX_REASON = 500


class ActionError(ValueError):
    """动作入参非法（缺回溯键 / 未知动作 / 长度越界）。"""


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+08:00")


def _clip(s: object, n: int) -> str:
    v = "" if s is None else str(s).strip()
    return v[:n]


def normalize(payload: dict) -> dict:
    """把请求体规整成待写入的记录；非法则抛 ActionError。

    纯函数：不写盘、不读环境，便于单测。
    """
    if not isinstance(payload, dict):
        raise ActionError("body 必须是 JSON 对象")

    kind = _clip(payload.get("kind"), 16)
    if kind not in KINDS:
        raise ActionError("未知动作 %r（允许：%s）" % (kind, " / ".join(KINDS)))

    code = _clip(payload.get("code"), 32)
    sig_day = _clip(payload.get("sig_day"), 10)
    # 可回溯性：缺任一项都拒收 —— 规划 §5.2 验收「每次动作可回溯到 sig_day + code」
    if not code:
        raise ActionError("缺 code（动作必须可回溯到具体标的）")
    if not sig_day or len(sig_day) != 10 or sig_day[4] != "-" or sig_day[7] != "-":
        raise ActionError("缺 sig_day 或格式非 YYYY-MM-DD（动作必须可回溯到信号日）")

    source_page = _clip(payload.get("source_page"), 16)
    if source_page not in _PAGE_SOURCES:
        raise ActionError("source_page 非法：%r" % source_page)

    return {
        "ts": _now_iso(),
        "kind": kind,
        "kind_label": KIND_LABELS[kind],
        "code": code,
        "name": _clip(payload.get("name"), 64),
        "sig": _clip(payload.get("sig"), 32),
        "sig_day": sig_day,
        "reason": _clip(payload.get("reason"), _MAX_REASON),
        "source_page": source_page,
    }


def append_action(payload: dict) -> dict:
    """校验并追加一条动作流水；返回写入的记录。"""
    rec = normalize(payload)
    d = os.path.dirname(ACTIONS_PATH)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    line = json.dumps(rec, ensure_ascii=False, sort_keys=False)
    with io.open(ACTIONS_PATH, "a", encoding="utf-8", newline="\n") as f:
        f.write(line + "\n")
    return rec


def read_actions(limit: int = 20) -> list:
    """读最近 limit 条（倒序）；文件不存在返回空表。只读。"""
    try:
        limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        limit = 20
    if not os.path.exists(ACTIONS_PATH):
        return []
    out = []
    try:
        with io.open(ACTIONS_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:  # noqa: BLE001 - 单行坏掉不拖垮整表
                    continue
    except OSError:
        return []
    return list(reversed(out[-limit:]))


def count_actions() -> dict:
    """按动作类型计数（供 /chanlun/action 顶部统计）。"""
    by_kind = {k: 0 for k in KINDS}
    total = 0
    for r in read_actions(limit=500):
        total += 1
        k = r.get("kind")
        if k in by_kind:
            by_kind[k] += 1
    return {"total": total, "by_kind": by_kind}


def handle_post(handler, path: str, raw_body: bytes) -> bool:
    """处理 POST。返回 True 表示已应答；False 表示不是本模块的路径。"""
    if path != "/api/chanlun/action":
        return False
    try:
        payload = json.loads((raw_body or b"{}").decode("utf-8"))
    except Exception:  # noqa: BLE001
        _json(handler, 400, {"ok": False, "error": "bad json"})
        return True
    try:
        rec = append_action(payload)
    except ActionError as e:
        _json(handler, 400, {"ok": False, "error": str(e)})
        return True
    except OSError as e:
        _json(handler, 500, {"ok": False, "error": "写流水失败: %s" % e})
        return True
    _json(handler, 200, {"ok": True, "record": rec})
    return True


def handle_get(handler, path: str, qs: str = "") -> bool:
    """处理 GET（回读流水）。返回 True 表示已应答。"""
    if path != "/api/chanlun/action":
        return False
    limit = 20
    if qs:
        for part in qs.split("&"):
            if part.startswith("limit="):
                try:
                    limit = int(part[6:])
                except ValueError:
                    pass
    items = read_actions(limit=limit)
    _json(handler, 200, {"ok": True, "count": len(items), "items": items})
    return True


def _json(handler, code: int, obj: dict) -> None:
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


__all__ = [
    "ACTIONS_PATH",
    "KINDS",
    "KIND_LABELS",
    "ActionError",
    "normalize",
    "append_action",
    "read_actions",
    "count_actions",
    "handle_post",
    "handle_get",
]
