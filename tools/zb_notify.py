# -*- coding: utf-8 -*-
"""tools/zb_notify.py —— 治理通知跨地出口（AGENT-MAILBOX 配套）。

供 mailbox_digest.py / sign_gate 等共用：通知在投递 bridge 后，可选转发到
跨地通道，让多地电脑与手机即时收到。

配置：agent_platform/data/notify_zb.json（无此文件 = 未启用，静默跳过）：
  {"mode": "feishu_app"}                              # 飞书 OpenAPI 直发本人（复用
                                                      # news_collector/send_feishu 既有
                                                      # app 凭据 ~/.lark-cli/config.json，
                                                      # 零额外配置，推荐默认）
  {"mode": "feishu", "webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/xxx"}
                                                      # 飞书自定义机器人（发群）
  {"mode": "telegram", "bot_token": "...", "chat_id": "...",
   "proxy": "http://127.0.0.1:7890"}                # Telegram 直发
  {"mode": "zb_webhook", "public_id": "...",
   "secret_token": "...", "chat_id": 0}             # 零界 endpoint 转发

纪律：
  - 失败不阻塞主流程（通知是旁路）：返回 {"ok": false, "skipped": ...}；
  - 零写敏感信息到日志（token/webhook 只记尾 4 位）；
  - trust_env=False 显式直连/走指定代理（判例 #26），不吃环境代理劫持。
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

_PLATFORM = Path(__file__).resolve().parents[1]
CFG = _PLATFORM / "agent_platform" / "data" / "notify_zb.json"
TELEGRAM_API = "https://api.telegram.org/bot%s/sendMessage"
ZB_WEBHOOK = "http://127.0.0.1:3100/api/chat-webhooks/%s/telegram"


def _load_cfg() -> dict | None:
    try:
        return json.loads(CFG.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except Exception:  # noqa: BLE001
        return {"mode": "broken"}


def _post(url: str, payload: dict, proxy: str | None, headers: dict | None):
    """直连或显式代理的 POST（不吃环境代理变量）。"""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handlers = []
    if proxy:
        handlers = [urllib.request.ProxyHandler(
            {"http": proxy, "https": proxy})]
    else:
        handlers = [urllib.request.ProxyHandler({})]  # 显式直连
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/json", **(headers or {})})
    with opener.open(req, timeout=15) as r:
        return r.status, r.read(300).decode("utf-8", "replace")


def _tail(token: str) -> str:
    return ("..." + token[-4:]) if token and len(token) > 4 else "(short)"


def _flow(kind: str, ok: bool, channel: str = "zb_notify") -> None:
    """2026-11-21 纳管：feishu/telegram 两个分支是外部直发，至少要在
    统一流水里留痕。失败静默 —— 记账不能反过来阻塞发送。
    2026-12-01：channel 显式化（telegram 分支记 channel="telegram"），
    账本上按通道可查。"""
    try:
        import sys as _s

        _root = str(_PLATFORM)
        if _root not in _s.path:
            _s.path.insert(0, _root)
        import push_flow

        push_flow.record(kind, channel, "external", 1, bool(ok))
    except Exception:  # noqa: BLE001
        pass


def send(title: str, body: str) -> dict:
    """发一条跨地通知。返回 {ok, skipped?, mode?, detail?}。"""
    cfg = _load_cfg()
    if cfg is None:
        return {"ok": True, "skipped": "no_config",
                "note": "notify_zb.json 不存在=未启用（旁路，不影响主流程）"}
    mode = str(cfg.get("mode") or "")
    title_l = title.strip()[:60]
    body_l = body.strip()
    text = ("%s\n%s" % (title, body))[:3900]  # telegram 上限 4096
    try:
        if mode == "feishu_app":
            # 复用推送中台既有通道：OpenAPI 直发本人（app 凭据
            # ~/.lark-cli/config.json，与 8097 守护同链路）。零额外配置。
            sys.path.insert(0, str(_PLATFORM / "news_collector"))
            from send_feishu import send_text as _sf_send  # noqa: WPS433
            ok = bool(_sf_send("%s\n%s" % (title_l, body_l)))
            return {"ok": ok, "mode": "feishu_app",
                    "detail": "openapi/lark-cli 双通道（send_feishu）"}
        if mode == "feishu":
            hook = str(cfg.get("webhook") or "")
            if not hook.startswith("https://open.feishu.cn/"):
                return {"ok": False, "skipped": "incomplete_config",
                        "detail": "webhook 缺或非飞书开放平台地址"}
            # 飞书自定义机器人：富文本 post 消息（标题加粗 + 正文换行保留）
            lines = [l for l in body_l.split("\n") if l.strip()][:20]
            content = [[{"tag": "text", "text": "%s\n" % title_l}]]
            content.append([{"tag": "text", "text": "\n".join(lines)}])
            status, resp = _post(hook, {"msg_type": "post", "content": {
                "post": {"zh_cn": {"title": title_l, "content": content}}}},
                cfg.get("proxy"))
            ok = 200 <= status < 300 and '"StatusCode":0' in resp.replace(" ", "")
            _flow("feishu:webhook", ok)
            return {"ok": ok, "mode": "feishu", "status": status,
                    "detail": resp[:120]}
        if mode == "telegram":
            token = str(cfg.get("bot_token") or "")
            chat_id = str(cfg.get("chat_id") or "")
            if not token or not chat_id:
                return {"ok": False, "skipped": "incomplete_config",
                        "detail": "bot_token/chat_id 缺"}
            status, resp = _post(TELEGRAM_API % token,
                                 {"chat_id": chat_id, "text": text},
                                 cfg.get("proxy"))
            _tg_ok = 200 <= status < 300
            _flow("telegram:message", _tg_ok, "telegram")
            return {"ok": _tg_ok, "mode": "telegram",
                    "status": status, "detail": resp[:120]}
        if mode == "zb_webhook":
            pub = str(cfg.get("public_id") or "")
            if not pub:
                return {"ok": False, "skipped": "incomplete_config",
                        "detail": "public_id 缺"}
            # 模仿 Telegram update（零界按 provider 验签 secret_token）
            payload = {
                "update_id": int(__import__("time").time()),
                "message": {
                    "message_id": int(__import__("time").time()) % 10**6,
                    "date": int(__import__("time").time()),
                    "chat": {"id": cfg.get("chat_id") or 0,
                             "type": "private"},
                    "from": {"id": cfg.get("chat_id") or 0,
                             "is_bot": False,
                             "first_name": "LegionOps"},
                    "text": text,
                },
            }
            status, resp = _post(ZB_WEBHOOK % pub, payload, None,
                                 {"X-Telegram-Bot-Api-Secret-Token":
                                  str(cfg.get("secret_token") or "")})
            return {"ok": 200 <= status < 300, "mode": "zb_webhook",
                    "status": status, "detail": resp[:120]}
        return {"ok": False, "skipped": "unknown_mode", "detail": mode}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "mode": mode,
                "detail": "%s: %s" % (type(exc).__name__, str(exc)[:120])}


if __name__ == "__main__":
    # CLI 自检：python tools/zb_notify.py "标题" "正文"
    t = sys.argv[1] if len(sys.argv) > 1 else "[治理通知] 自检"
    b = sys.argv[2] if len(sys.argv) > 2 else "zb_notify CLI 烟雾测试"
    print(json.dumps(send(t, b), ensure_ascii=False, indent=1))
