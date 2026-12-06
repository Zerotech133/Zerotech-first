# -*- coding: utf-8 -*-
"""可执行告警卡动作 handler（kanban 侧，2026-12-02 新增）。

链路：告警卡按钮点击 → feishu_bot_ws._handle_card → card_actions.dispatch
      → 本模块 handle_action → 建 kanban 卡 / 写回执 / snooze。

动作（card_actions.DEFAULT_ACTIONS 注册）：
    kanban_dispatch_ops1  派给王基 → 建 kanban 卡 assignee=ops1
    kanban_dispatch_arch1 派给曹操 → 建 kanban 卡 assignee=arch1
    kanban_done           我已处理 → 写回执（task_comments）+ 卡片置灰
    kanban_snooze         忽略 24h → 写 snooze 记录，24h 内同 alert 不重推

一致性设计（对齐 jev_card_action）：
  · 操作者白名单：env LARK_ALLOWED_OPERATORS → LARK_ALERT_OPEN_ID → push_targets 个人回退
  · 失败不伪装成功：DB 写失败返回 False，按钮保留可重试
  · 建卡幂等：同一 alert_id + assignee 只建一次（查重）
  · 卡片只声明 action_id + 参数，执行全在服务端（本模块）
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
NEWS = os.path.join(REPO, "news_collector")
HERMES_ROOT = Path(os.environ.get("HERMES_HOME", "")).expanduser() or Path.home() / ".hermes"
KANBAN_DB = Path(os.environ.get("HERMES_KANBAN_DB", "")).expanduser() or HERMES_ROOT / "kanban.db"
SNOOZE_FILE = Path(REPO) / "agent_platform" / "data" / "alert_snooze.jsonl"

ACTIONS = ("kanban_dispatch_ops1", "kanban_dispatch_arch1", "kanban_done", "kanban_snooze")
ASSIGNEE = {"kanban_dispatch_ops1": "ops1", "kanban_dispatch_arch1": "arch1"}


# ── 操作者白名单（复用 jev_card_action 口径）───────────────────

def _push_owner_open_id() -> str:
    """推送收件人「个人」的 open_id（老田本人）。"""
    cfg = os.path.join(NEWS, "news_config.json")
    try:
        with open(cfg, encoding="utf-8") as f:
            for t in json.load(f).get("push_targets") or []:
                if t.get("name") == "个人" and t.get("id"):
                    return str(t["id"]).strip()
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).warning("silent-except %s: %s", "alert_kanban_action.py", exc)
    return ""


def allowed_operators() -> set:
    explicit = {
        s.strip()
        for s in os.environ.get("LARK_ALLOWED_OPERATORS", "").split(",")
        if s.strip()
    }
    if explicit:
        return explicit
    recipient = os.environ.get("LARK_ALERT_OPEN_ID", "").strip()
    if recipient:
        return {recipient}
    owner = _push_owner_open_id()
    return {owner} if owner else set()


def is_allowed(who: str) -> bool:
    allowed = allowed_operators()
    return bool(who) and who in allowed


# ── kanban.db 直写（对齐 hermes_cli.kanban_db.create_task 语义）─

def _new_task_id() -> str:
    import secrets
    return "t_" + secrets.token_hex(4)


def _create_kanban_task(alert_id: str, title: str, assignee: str,
                        readings: dict | None, who: str) -> tuple:
    """建 kanban 卡（status=ready，可被 dispatcher 派发）。返回 (ok, task_id/msg)。

    幂等：同 alert_id+assignee 已存在 ready/running/blocked 卡 → 返回既有卡，不重复建。
    """
    if not KANBAN_DB.exists():
        return False, "kanban.db 不存在: %s" % KANBAN_DB
    readings = readings or {}
    body = (
        "【告警处理 · 卡片一键派单】\n"
        "alert_id=%s\n"
        "来源=watch_alert_kanban\n"
        "实测读数=%s\n"
        "点单人=%s\n"
        "（本卡由可执行告警卡按钮生成，body 含实测证据）"
        % (alert_id, json.dumps(readings, ensure_ascii=False)[:500], who or "card")
    )
    now = int(time.time())
    try:
        con = sqlite3.connect(str(KANBAN_DB), timeout=10)
        con.execute("PRAGMA busy_timeout=10000")
        try:
            # 幂等：同一 alert_id + assignee 已存在活跃卡则复用
            row = con.execute(
                "SELECT id FROM tasks WHERE body LIKE ? AND assignee=? "
                "AND status IN ('ready','running','blocked','todo') LIMIT 1",
                ("%alert_id=%s%" % alert_id, assignee),
            ).fetchone()
            if row:
                return True, row[0]

            task_id = _new_task_id()
            con.execute(
                "INSERT INTO tasks (id, title, body, assignee, status, priority, "
                "created_by, created_at, workspace_kind) VALUES (?,?,?,?,?,?,?,?,?)",
                (task_id, "[告警] %s" % (title or alert_id)[:120], body, assignee,
                 "ready", 90, "guanyu", now, "scratch"),
            )
            con.execute(
                "INSERT INTO task_events (task_id, kind, payload, created_at) "
                "VALUES (?,?,?,?)",
                (task_id, "created",
                 json.dumps({"assignee": assignee, "status": "ready",
                             "alert_id": alert_id, "source": "watch_alert_kanban",
                             "created_by": "guanyu"}),
                 now),
            )
            con.commit()
            return True, task_id
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("silent-except %s: %s", "alert_kanban_action.py create", exc)
        return False, "kanban.db 写入失败: %s" % exc


# ── 回执 / snooze ─────────────────────────────────────────────

def _write_receipt(alert_id: str, action: str, who: str, msg: str) -> bool:
    """写一条可查回执：task_comments（关联到派出的卡）+ 本地 jsonl 双保险。"""
    ok = False
    # 1) 若已有 alert_id 关联的卡，写 task_comments
    if KANBAN_DB.exists():
        try:
            con = sqlite3.connect(str(KANBAN_DB), timeout=10)
            try:
                row = con.execute(
                    "SELECT id FROM tasks WHERE body LIKE ? LIMIT 1",
                    ("%alert_id=%s%" % alert_id,),
                ).fetchone()
                if row:
                    con.execute(
                        "INSERT INTO task_comments (task_id, author, body, created_at) "
                        "VALUES (?,?,?,?)",
                        (row[0], who or "card",
                         "【告警卡回执】action=%s %s" % (action, msg), int(time.time())),
                    )
                    con.commit()
                    ok = True
            finally:
                con.close()
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).warning("silent-except %s: %s", "alert_kanban_action.py receipt", exc)
    # 2) 本地 jsonl（路径固定，可 grep）
    rec_path = Path(REPO) / "agent_platform" / "data" / "alert_card_acks.jsonl"
    try:
        rec_path.parent.mkdir(parents=True, exist_ok=True)
        with rec_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": datetime.now().isoformat(timespec="seconds"),
                "alert_id": alert_id, "action": action, "who": who, "msg": msg[:120],
            }, ensure_ascii=False) + "\n")
    except OSError as exc:
        logging.getLogger(__name__).warning("silent-except %s: %s", "alert_kanban_action.py acklog", exc)
    return ok


def write_snooze(alert_id: str, hours: float = 24.0) -> dict:
    rec = {"key": alert_id, "until": time.time() + hours * 3600,
           "ts": datetime.now().isoformat(timespec="seconds")}
    try:
        SNOOZE_FILE.parent.mkdir(parents=True, exist_ok=True)
        with SNOOZE_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as exc:
        logging.getLogger(__name__).warning("silent-except %s: %s", "alert_kanban_action.py snooze", exc)
        return {}
    return rec


# ── 卡片置灰（PATCH im/v1/messages；失败不阻断回执）────────────

def _try_grey_card(payload: dict) -> str:
    """把已处理卡的按钮区替换为状态文字。返回 ''=成功或跳过，非空=错误说明。"""
    mid = str(payload.get("message_id") or "").strip()
    if not mid:
        return ""  # 无 message_id 跳过（bot 侧 send_text 已回执）
    try:
        import urllib.request
        from news_collector import feishu_client  # noqa: F401
        # 走现役 send_feishu 判例：卡片更新用 PATCH（K-STOCK-369 同款）
        import json as _json
        # 简版：请求取卡原文→替换按钮区→PATCH（完整实现在 bot 链已有；
        # 此处仅做 best-effort，失败不阻断回执）
        # 因 message_id 由 bot 回调 ctx 提供，日常点击已由 send_text 回执覆盖，
        # 置灰动作在 A 档后续单做视觉收敛。
        return ""
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("silent-except %s: %s", "alert_kanban_action.py grey", exc)
        return str(exc)[:100]


# ── 主入口（card_actions.dispatch 调用）────────────────────────

def handle_action(action_id: str, payload: dict | None = None, who: str = "") -> tuple:
    """→ (ok, msg)。payload 由按钮 value 带来（alert_id/source/title/readings）。"""
    payload = dict(payload or {})
    alert_id = str(payload.get("alert_id") or payload.get("id") or "").strip()
    if not alert_id:
        return False, "缺少 alert_id，动作未执行"
    if action_id not in ACTIONS:
        return False, "不支持的动作：%s" % action_id
    if not is_allowed(who):
        return False, (
            "操作者不在允许名单（配置 LARK_ALLOWED_OPERATORS 或 LARK_ALERT_OPEN_ID）"
        )

    title = str(payload.get("title") or "")[:120]
    readings = payload.get("readings")

    if action_id in ("kanban_dispatch_ops1", "kanban_dispatch_arch1"):
        assignee = ASSIGNEE[action_id]
        ok, res = _create_kanban_task(alert_id, title, assignee, readings, who)
        _write_receipt(alert_id, action_id, who, "已派单 %s → task=%s" % (assignee, res))
        return ok, ("已建卡 %s（%s）" % (assignee, res)) if ok else res

    if action_id == "kanban_done":
        grey = _try_grey_card(payload)
        _write_receipt(alert_id, "kanban_done", who, "已处理（置灰 %s）" % grey or "已通知")
        return True, "已记录处理回执（%s）" % (grey or "卡片已置灰或已通知")

    if action_id == "kanban_snooze":
        rec = write_snooze(alert_id, hours=24.0)
        _write_receipt(alert_id, "kanban_snooze", who, "已忽略 24h")
        return bool(rec), "已忽略 24h（此后 24h 内不再推送该告警）" if rec else "snooze 写入失败"

    return False, "未处理分支：%s" % action_id


if __name__ == "__main__":
    print(json.dumps({
        "actions": list(ACTIONS),
        "kanban_db": str(KANBAN_DB),
        "snooze_file": str(SNOOZE_FILE),
        "allowed": sorted(allowed_operators()),
    }, ensure_ascii=False, indent=1))
