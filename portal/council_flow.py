# -*- coding: utf-8 -*-
"""议事决议自动流转（2026-11-22）。

用户要的：「一通过就完成所有流转来解决问题」「开完会之后不要顶着人」。

流转分四类（按议题性质自动选）：
  派单类  → 写 bridge_inbox 派单文件（承接席自动接）
  通知类  → 飞书发通知（相关群/人）
  记账类  → 落 jsonl 台账（可审计）
  需人决策 → 只有 P0 和「被否决」才发给人

关键设计：**默认全自动**。人只在两种情况下被打扰：
  ① P0 议题
  ② 有人行使否决权

用法：
  python council_flow.py --chat <id>            # 读最新决议并流转
  python council_flow.py --chat <id> --dry      # 只看会做什么
"""
import io
import json
import os
import re
import sys
from datetime import datetime

import requests

BASE = r"C:\Users\t\.hermes\profiles"
WORK = r"C:\aios\portal\work"
CSTATE = os.path.join(WORK, "council")
LEDGER = os.path.join(WORK, "council_ledger.jsonl")
INBOX = r"C:\aios\agent_platform\bridge_inbox\inbox"

# 议题性质 → 流转方式（按关键词识别）
FLOW_RULES = [
    (("派单", "指派", "谁做", "承接", "执行"), "dispatch"),
    (("通知", "告知", "同步", "公告"), "notify"),
    (("记账", "台账", "登记", "留档"), "ledger"),
]
DEFAULT_FLOW = "ledger"     # 没识别出性质时，默认只记账（最安全）


def read(p):
    try:
        return io.open(p, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def creds(prof="tianfeng"):
    e = read(os.path.join(BASE, prof, ".env"))
    a = re.search(r"(?m)^FEISHU_APP_ID=(\S+)", e)
    s = re.search(r"(?m)^FEISHU_APP_SECRET=(\S+)", e)
    return (a.group(1) if a else None), (s.group(1) if s else None)


def tat(prof="tianfeng"):
    a, s = creds(prof)
    return requests.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": a, "app_secret": s}, timeout=15).json().get("tenant_access_token")


def send(chat_id, text):
    tok = tat()
    body = {"receive_id": chat_id, "msg_type": "text",
            "content": json.dumps({"text": text}, ensure_ascii=False)}
    return requests.post(
        "https://open.feishu.cn/open-apis/im/v1/messages",
        params={"receive_id_type": "chat_id"},
        headers={"Authorization": "Bearer " + tok,
                 "Content-Type": "application/json"},
        json=body, timeout=20).json()


def load_state(chat_id):
    p = os.path.join(CSTATE, chat_id.replace("/", "_") + ".json")
    try:
        return json.load(io.open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def which_flow(topic):
    for kws, flow in FLOW_RULES:
        if any(k in (topic or "") for k in kws):
            return flow
    return DEFAULT_FLOW


def needs_human(state, level="P1"):
    """是否需要打搅人。只有两种：P0 或被否决。"""
    res = state.get("result") or {}
    if level == "P0":
        return True, "P0 议题"
    if res.get("vetoed_by"):
        return True, "%s 行使否决" % res["vetoed_by"]
    if state.get("status") == "needs_rethink":
        return True, "全票一致，需人工判断是否真要开"
    return False, ""


def do_dispatch(state, dry=False):
    """派单：写 bridge_inbox 文件（承接席的 inbox_watch 会接）。"""
    topic = state.get("topic", "")
    cid = state.get("chat_id", "")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = "council_%s_%s.json" % (cid[-8:], ts)
    body = {
        "schema": "zb.bridge_dispatch.v1",
        "kind": "council_decision",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "chat_id": cid,
        "topic": topic,
        "result": state.get("result") or {},
        "note": "由议事决议自动派发；承接席按本部门职责执行",
    }
    if dry:
        return {"action": "dispatch", "would_write": os.path.join(INBOX, fname)}
    try:
        os.makedirs(INBOX, exist_ok=True)
        io.open(os.path.join(INBOX, fname), "w", encoding="utf-8").write(
            json.dumps(body, ensure_ascii=False, indent=2))
        return {"action": "dispatch", "wrote": os.path.join(INBOX, fname)}
    except OSError as exc:
        return {"action": "dispatch", "error": str(exc)[:100]}


def do_notify(state, dry=False):
    """通知：往议事群发一条决议通知。"""
    topic = state.get("topic", "")
    res = state.get("result") or {}
    text = "【已流转】%s\n同意 %s / 反对 %s / 弃权 %s → %s" % (
        topic, res.get("agree", 0), res.get("reject", 0),
        res.get("abstain", 0), state.get("status"))
    if dry:
        return {"action": "notify", "would_send": text[:80]}
    d = send(state.get("chat_id", ""), text)
    return {"action": "notify", "code": d.get("code")}


def do_ledger(state, dry=False):
    """记账：追加到 council_ledger.jsonl。"""
    rec = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "chat_id": state.get("chat_id"),
        "topic": state.get("topic"),
        "status": state.get("status"),
        "result": state.get("result") or {},
        "votes": {k: {"agent_id": v.get("agent_id"), "stance": v.get("stance"),
                      "evidence": v.get("evidence", "")[:80]}
                  for k, v in (state.get("votes") or {}).items()},
    }
    if dry:
        return {"action": "ledger", "would_append": rec["topic"]}
    try:
        os.makedirs(WORK, exist_ok=True)
        with io.open(LEDGER, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return {"action": "ledger", "appended": True}
    except OSError as exc:
        return {"action": "ledger", "error": str(exc)[:100]}


def flow(chat_id, dry=False, level="P1"):
    """读最新决议 → 按性质流转 → 返回动作清单。"""
    st = load_state(chat_id)
    if not st:
        return {"ok": False, "why": "无议题状态"}
    status = st.get("status")
    if status not in ("passed", "vetoed", "needs_rethink", "rejected"):
        return {"ok": False, "why": "议题尚未结束（status=%s）" % status}

    topic = st.get("topic", "")
    kind = "passed" if status == "passed" else "blocked"

    actions = []
    # ① 记账永远做（无论结果）
    actions.append(do_ledger(st, dry))

    # ② 通过 → 按性质派单或通知
    if status == "passed":
        f = which_flow(topic)
        if f == "dispatch":
            actions.append(do_dispatch(st, dry))
        elif f == "notify":
            actions.append(do_notify(st, dry))
        else:
            actions.append({"action": "ledger-only", "note": "未识别性质，只记账"})

    # ③ 需要人 → 额外发一条给人
    need, why = needs_human(st, level)
    if need:
        if not dry:
            send(chat_id, "【需要你】%s\n原因：%s\n状态：%s" % (topic, why, status))
        actions.append({"action": "escalate_to_human", "why": why})

    return {"ok": True, "topic": topic, "status": status,
            "kind": kind, "actions": actions}


if __name__ == "__main__":
    args = sys.argv[1:]
    chat = None
    for i, a in enumerate(args):
        if a == "--chat" and i + 1 < len(args):
            chat = args[i + 1]
    if not chat:
        print(__doc__)
        sys.exit(2)
    level = "P1"
    for i, a in enumerate(args):
        if a == "--level" and i + 1 < len(args):
            level = args[i + 1]
    r = flow(chat, dry="--dry" in args, level=level)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    sys.exit(0 if r.get("ok") else 1)
