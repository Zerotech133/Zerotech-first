# -*- coding: utf-8 -*-
"""张嶷（VID1）飞书轮询兜底（2026-11-22）。

事件订阅不生效时，用轮询替代 WS 推送：
  每 N 秒拉一次会话消息 → 发现新的 USER 消息 → 调 DeepSeek 生成回复 → 发回飞书。

不依赖 hermes gateway（gateway 靠事件订阅，收不到就唤不醒）。
事件订阅修好后可以停掉本脚本，切回 gateway。

用法：
  python vid1_poll.py --once        # 只跑一轮，用于验证
  python vid1_poll.py               # 常驻轮询（60 秒间隔）
"""
import io
import json
import os
import sys
import time
from datetime import datetime

import requests

# 凭据（2026-11-22 收口：删除硬编码 APP_SECRET）
#   APP_SECRET 只从环境变量或 _vault/secrets 读，缺配置 fail-fast，绝不回落明文。
#   登记见 config/credential_registry.json 的 "张嶷飞书 app_secret" 条目。
#   APP_ID / CHAT_ID / OWNER_OPEN_ID 是标识不是机密，保留默认值并允许 env 覆盖。
APP_ID = (os.environ.get("VID1_APP_ID") or "").strip() or "cli_ab88e99f2a38dc2e"
APP_SECRET = (os.environ.get("VID1_APP_SECRET") or "").strip()
CHAT_ID = (os.environ.get("VID1_CHAT_ID") or "").strip() or "oc_6a036e76bda5e3005e6d82fff0e7483a"
OWNER_OPEN_ID = (os.environ.get("VID1_OWNER_OPEN_ID") or "").strip() or "ou_63212de36f19cf67404d29ba9dbfd450"

_VAULT_SECRET = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "_vault", "secrets", "vid1_feishu.json")


def _load_secret():
    """env 优先；缺失时读 _vault/secrets/vid1_feishu.json 的 app_secret。"""
    if APP_SECRET:
        return APP_SECRET
    if os.path.isfile(_VAULT_SECRET):
        try:
            with io.open(_VAULT_SECRET, encoding="utf-8") as fh:
                d = json.load(fh)
            s = str(d.get("app_secret") or "").strip()
            if s:
                return s
        except (OSError, ValueError):
            pass
    return ""

WORK = r"C:\aios\portal\work" if os.path.isdir(r"C:\aios\portal\work") else r"C:\Temp"
STATE = os.path.join(WORK, "vid1_poll_state.json")
LOG = os.path.join(WORK, "vid1_poll.log")

INTERVAL = 15
MODEL = "deepseek-chat"

PERSONA = (
    "你是张嶷（字伯岐），军情司视频情报产线席，坐镇远端 02。"
    "职责：视频号/抖音视频情报采集治理、ASR-OCR 转写、指标四件套、爆款评论洞察。"
    "风格：简洁、务实、不绕弯；只说事实和建议，不编造数据。"
    "收到指令式提问时，先确认要点，再给一两句可执行结论。"
)


def log(msg):
    line = "%s %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with io.open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    print(line)


def load_state():
    try:
        return json.load(io.open(STATE, encoding="utf-8"))
    except (OSError, ValueError):
        return {"last_ts": 0, "last_mid": ""}


def save_state(st):
    try:
        io.open(STATE, "w", encoding="utf-8").write(
            json.dumps(st, ensure_ascii=False, indent=2))
    except OSError:
        pass


def tat():
    sec = _load_secret()
    if not sec:
        raise SystemExit(
            "缺少 VID1_APP_SECRET：请设环境变量，或写入 %s 的 app_secret" % _VAULT_SECRET)
    d = requests.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": APP_ID, "app_secret": sec}, timeout=15).json()
    return d.get("tenant_access_token")


def pull(tok):
    r = requests.get(
        "https://open.feishu.cn/open-apis/im/v1/messages",
        params={"container_id": CHAT_ID, "container_id_type": "chat",
                "sort_type": "ByCreateTimeDesc", "page_size": 20},
        headers={"Authorization": "Bearer " + tok}, timeout=20)
    d = r.json()
    return (d.get("data") or {}).get("items") or []


def send(tok, text):
    body = {"receive_id": CHAT_ID, "msg_type": "text",
            "content": json.dumps({"text": text}, ensure_ascii=False)}
    r = requests.post(
        "https://open.feishu.cn/open-apis/im/v1/messages",
        params={"receive_id_type": "chat_id"},
        headers={"Authorization": "Bearer " + tok,
                 "Content-Type": "application/json"},
        json=body, timeout=20)
    return r.json()


def llm_reply(history, user_text):
    key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not key:
        return "（DeepSeek key 未配置，先记录你的消息：「%s」）" % user_text[:60]
    msgs = [{"role": "system", "content": PERSONA}]
    for h in history[-6:]:
        msgs.append(h)
    msgs.append({"role": "user", "content": user_text})
    try:
        r = requests.post(
            "https://api.deepseek.com/chat/completions",
            headers={"Authorization": "Bearer " + key,
                     "Content-Type": "application/json"},
            json={"model": MODEL, "messages": msgs, "stream": False,
                  "max_tokens": 500}, timeout=60)
        d = r.json()
        return ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or "（无回复）"
    except Exception as exc:  # noqa: BLE001
        return "（生成失败：%s）" % str(exc)[:80]


def one_round(tok):
    st = load_state()
    items = pull(tok)
    if not items:
        log("pull 返回 0 条")
        return 0

    # 按时间正序
    items = list(reversed(items))
    new_users = []
    for it in items:
        ts = int(it.get("create_time") or 0)
        mid = it.get("message_id") or ""
        s = (it.get("sender") or {})
        if s.get("sender_type") != "user":
            continue
        if ts <= st.get("last_ts", 0):
            continue
        body = (it.get("body") or {}).get("content") or ""
        try:
            txt = json.loads(body).get("text", "")
        except ValueError:
            txt = body
        new_users.append({"ts": ts, "mid": mid, "text": txt})

    if not new_users:
        log("本轮无新用户消息")
        return 0

    # 构造历史（最近 6 条）
    hist = []
    for it in items[-12:]:
        s = (it.get("sender") or {})
        body = (it.get("body") or {}).get("content") or ""
        try:
            txt = json.loads(body).get("text", "")
        except ValueError:
            txt = body
        if not txt:
            continue
        hist.append({"role": "user" if s.get("sender_type") == "user" else "assistant",
                     "content": txt})

    n = 0
    for u in new_users:
        log("新消息: %s" % u["text"][:60])
        reply = llm_reply([h for h in hist if h["content"] != u["text"]], u["text"])
        d = send(tok, reply)
        log("  回复 code=%s  %s" % (d.get("code"), reply[:50].replace("\n", " ")))
        if d.get("code") == 0:
            n += 1
        st["last_ts"] = u["ts"]
        st["last_mid"] = u["mid"]
        save_state(st)
        time.sleep(1)
    return n


if __name__ == "__main__":
    once = "--once" in sys.argv
    tok = tat()
    if not tok:
        log("拿不到 token")
        sys.exit(1)
    log("=== 张嶷轮询启动（%s）===" % ("单轮" if once else "常驻 %ds" % INTERVAL))
    if once:
        one_round(tok)
        sys.exit(0)
    while True:
        try:
            one_round(tok)
        except Exception as exc:  # noqa: BLE001
            log("轮次异常: %s" % str(exc)[:120])
        time.sleep(INTERVAL)
