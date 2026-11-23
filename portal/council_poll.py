# -*- coding: utf-8 -*-
"""零界议事系统 · 通用轮询器（2026-11-22）。

用户选择「混合模式」：事件订阅好的走实时，坏的走轮询，互不冲突。

设计：
  ① 配置驱动：poll_targets.json 列出 (profile, chat_id, 角色, 模式)
  ② 混合判断：每个 bot 的 agent.log 里有近期 Inbound → 视为订阅生效 → 跳过轮询
  ③ 三类响应：
       - 议事指令（@某席 / 请表态 / 暂停 / 终止）→ 转 council_v2
       - 议题发起（"议题：" / "讨论一下"）→ 转 council_v2 --open
       - 普通对话 → DeepSeek 生成回复（带该席人格 + 真实数据依据）
  ④ 幂等：poll_state.json 按 chat 记 last_ts，不重复回复

用法：
  python council_poll.py --once        # 单轮（验证）
  python council_poll.py               # 常驻（默认 15 秒）
  python council_poll.py --status      # 看各 target 状态
"""
import io
import json
import os
import re
import sys
import time
import importlib.util
from datetime import datetime, timedelta

import requests

BASE = r"C:\Users\t\.hermes\profiles"
WORK = r"C:\aios\portal\work"
TARGETS_FILE = os.path.join(WORK, "poll_targets.json")
STATE_FILE = os.path.join(WORK, "poll_state.json")
LOG_FILE = os.path.join(WORK, "council_poll.log")

INTERVAL = 15          # 秒
SUB_FRESH_HOURS = 6    # 日志里 6 小时内有 Inbound → 视为订阅生效
MODEL = "deepseek-chat"

SUB_KEYS = ("Inbound", "inbound", "feishu:dm", "feishu:group", "message received")

# 议事指令关键词
COUNCIL_CMDS = ("请表态", "表决", "暂停", "终止", "我不同意", "开个会", "开盘")
TOPIC_MARKS = ("议题：", "议题:", "讨论一下", "建议事", "开个议题")


# ── 基础设施 ────────────────────────────────────────────
def log(msg):
    line = "%s %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with io.open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    print(line)


def read(p):
    try:
        return io.open(p, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def creds(prof):
    e = read(os.path.join(BASE, prof, ".env"))
    a = re.search(r"(?m)^FEISHU_APP_ID=(\S+)", e)
    s = re.search(r"(?m)^FEISHU_APP_SECRET=(\S+)", e)
    return (a.group(1) if a else None), (s.group(1) if s else None)


_tok_cache = {}


def tat(prof):
    """拿 token（带 100 秒内存缓存）。"""
    now = time.time()
    c = _tok_cache.get(prof)
    if c and now - c[0] < 7000:
        return c[1]
    a, s = creds(prof)
    if not (a and s):
        return None
    try:
        d = requests.post(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            json={"app_id": a, "app_secret": s}, timeout=12).json()
        t = d.get("tenant_access_token")
        if t:
            _tok_cache[prof] = (now, t)
        return t
    except Exception:  # noqa: BLE001
        return None


# ── 中台接管（2026-11-22 · HUB-LEDGER）──────────────────────────────────────
# 目标：所有对外发送优先经 C:\aios_push 的统一出口（PushPlatform），白名单外目标由契约层拒发；
#      中台不可用或拒发时回退原「各席位凭据直发」，保证业务不中断。
#      kind="council:poll" 保留来源语义，便于中台流水回溯。
_HUB_STATE = {"tried": False, "plat": None, "ep": None}


def _hub():
    """惰性初始化中台；失败只记一次日志并永久回退。"""
    if _HUB_STATE["tried"]:
        return _HUB_STATE["plat"], _HUB_STATE["ep"]
    _HUB_STATE["tried"] = True
    try:
        if r"C:\aios_push\src" not in sys.path:
            sys.path.insert(0, r"C:\aios_push\src")
        from aios_push.service import PushPlatform
        from aios_push.config import get_settings
        doc = get_settings().endpoints_doc["endpoints"]
        _HUB_STATE["plat"] = PushPlatform()
        _HUB_STATE["ep"] = {e.get("id"): e.get("name") for e in doc if e.get("enabled")}
        log("hub online: mode=%s endpoints=%d" % (_HUB_STATE["plat"].settings.mode, len(_HUB_STATE["ep"])))
    except Exception as exc:  # noqa: BLE001
        log("hub unavailable, fallback to direct send: %s" % exc)
    return _HUB_STATE["plat"], _HUB_STATE["ep"]


def send_as(prof, chat_id, text):
    # 中台优先（HUB-LEDGER）
    plat, epmap = _hub()
    ep_name = (epmap or {}).get(chat_id)
    if plat and ep_name:
        try:
            r = plat.send(ep_name, "seat." + prof, "text", text, kind="council:poll")
            return {"code": 0, "via": "hub", "mode": r.mode, "endpoint": ep_name,
                    "msg": "hub:%s" % getattr(r, "target_name", ep_name)}
        except Exception as exc:  # noqa: BLE001
            log("hub send denied/failed [%s via seat.%s]: %s -> fallback direct" % (ep_name, prof, exc))
    # 回退：原直发逻辑
    tok = tat(prof)
    if not tok:
        return {"code": -1, "msg": "no token"}
    body = {"receive_id": chat_id, "msg_type": "text",
            "content": json.dumps({"text": text}, ensure_ascii=False)}
    try:
        return requests.post(
            "https://open.feishu.cn/open-apis/im/v1/messages",
            params={"receive_id_type": "chat_id"},
            headers={"Authorization": "Bearer " + tok,
                     "Content-Type": "application/json"},
            json=body, timeout=20).json()
    except Exception as exc:  # noqa: BLE001
        return {"code": -1, "msg": str(exc)[:60]}


def pull(prof, chat_id, size=20):
    tok = tat(prof)
    if not tok:
        return []
    try:
        r = requests.get(
            "https://open.feishu.cn/open-apis/im/v1/messages",
            params={"container_id": chat_id, "container_id_type": "chat",
                    "sort_type": "ByCreateTimeDesc", "page_size": size},
            headers={"Authorization": "Bearer " + tok}, timeout=20)
        items = (r.json().get("data") or {}).get("items") or []
        return list(reversed(items))
    except Exception:  # noqa: BLE001
        return []


def parse_msg(it):
    ts = int(it.get("create_time") or 0)
    s = it.get("sender") or {}
    stype = s.get("sender_type") or ""
    sid = s.get("id") or ""
    body = (it.get("body") or {}).get("content") or ""
    try:
        txt = json.loads(body).get("text", "")
    except ValueError:
        txt = body
    return ts, stype, sid, txt


# ── 状态 ────────────────────────────────────────────────
def load_state():
    try:
        return json.load(io.open(STATE_FILE, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(st):
    os.makedirs(WORK, exist_ok=True)
    io.open(STATE_FILE, "w", encoding="utf-8").write(
        json.dumps(st, ensure_ascii=False, indent=2))


def load_targets():
    try:
        return json.load(io.open(TARGETS_FILE, encoding="utf-8"))
    except (OSError, ValueError):
        return {"targets": []}


# ── 订阅状态判断（混合模式核心）────────────────────────────
_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")


def sub_is_live(prof):
    """该 bot 的事件订阅是否生效。

    判据：近 SUB_FRESH_HOURS 小时内有「带时间戳的 Inbound 行」。
    注意：不能只看 mtime —— 日志文件可能因其他写入而变新，
          但入站记录可能是几天前的历史。
    """
    p = os.path.join(BASE, prof, "logs", "agent.log")
    if not os.path.isfile(p):
        return False
    cutoff = datetime.now() - timedelta(hours=SUB_FRESH_HOURS)
    try:
        lines = io.open(p, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        return False
    for ln in reversed(lines[-3000:]):      # 只看尾部 3000 行，够用
        m = _TS_RE.match(ln)
        if not m:
            continue
        try:
            ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if ts < cutoff:
            return False            # 时间已经早于窗口，后面更早，直接退出
        if any(k in ln for k in SUB_KEYS):
            # 有入站了，但还要看 require_mention：
            # 若为 true，群里未 @ 的消息会被 group_policy_rejected 丢掉，
            # 等于「只能听到 @ 我的」，不能替代轮询。
            e = read(os.path.join(BASE, prof, ".env"))
            m = re.search(r"(?m)^FEISHU_REQUIRE_MENTION=(\S+)", e)
            need_mention = True
            if m:
                need_mention = m.group(1).strip().lower() in ("1", "true", "yes", "on")
            return not need_mention
    return False


# ── 响应生成 ────────────────────────────────────────────
PERSONA_TPL = (
    "你是{cn}，零界数字军团的席位（{role}）。"
    "说话简洁务实，不绕弯，不编造数据。"
    "如果被问到你不掌握的数据，直接说「我需要 X 数据」而不是猜。"
)


def load_persona(prof):
    """从 hr 档案或 SOUL.md 提炼人格一行。"""
    # 尝试找 hr 档案
    hr = r"C:\aios\agent_platform\hr"
    aid = prof.upper()
    t = read(os.path.join(hr, aid, "resume.yaml"))
    cn = ""
    role = ""
    m = re.search(r"(?m)^cn_name:\s*\"?([^\"\n]+)", t)
    if m:
        cn = m.group(1).strip()
    if not cn:
        m = re.search(r"(?m)^name:\s*\"?([^\"\n]+)", t)
        cn = m.group(1).strip() if m else prof
    m = re.search(r"(?m)^self_statement:\s*\"?([^\"\n]+)", t)
    if m:
        role = m.group(1).strip()[:60]
    if not role:
        m = re.search(r"(?m)^role_profile:\s*(\S+)", t)
        role = m.group(1) if m else "执行席"
    return cn or prof, role


def gen_reply(prof, user_text, history):
    """生成回复：优先读真实依据 + LLM；无 key 则结构化回退。"""
    key = os.environ.get("DEEPSEEK_API_KEY", "")
    cn, role = load_persona(prof)

    # 尝试读该席的真实数据（若是监督席）
    evidence = ""
    try:
        spec = importlib.util.spec_from_file_location(
            "ce", r"C:\aios\portal\council_evidence.py")
        ce = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ce)
        ok, ev = ce.read_evidence(prof.upper())
        if ok:
            evidence = ev
    except Exception:  # noqa: BLE001
        pass

    if not key:
        # 无 LLM：结构化回退
        lines = ["收到。「%s」" % user_text[:40]]
        if evidence:
            lines.append("当前我看到的数据：%s" % evidence)
        lines.append("（LLM 未配置，先回执；具体分析需要 DeepSeek key）")
        return "\n".join(lines)

    sys_prompt = PERSONA_TPL.format(cn=cn, role=role)
    if evidence:
        sys_prompt += "\n你当前掌握的真实数据：%s" % evidence

    msgs = [{"role": "system", "content": sys_prompt}]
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
        out = ((d.get("choices") or [{}])[0].get("message") or {}).get("content")
        return out or "（无回复）"
    except Exception as exc:  # noqa: BLE001
        return "（生成失败：%s）" % str(exc)[:80]


def classify(text):
    """判断消息类型：council / topic / chat。"""
    t = text or ""
    if any(k in t for k in COUNCIL_CMDS):
        return "council"
    if any(k in t for k in TOPIC_MARKS):
        return "topic"
    return "chat"


# ── 单轮处理 ────────────────────────────────────────────
def handle_target(tgt, st):
    prof = tgt["prof"]
    chat = tgt["chat"]
    role = tgt.get("role") or prof
    key = "%s|%s" % (prof, chat)

    # 混合模式：订阅生效就跳过
    if tgt.get("mode") == "auto" and sub_is_live(prof):
        return {"prof": prof, "skipped": "sub_live"}

    items = pull(prof, chat)
    if not items:
        return {"prof": prof, "new": 0}

    last_ts = st.get(key, {}).get("last_ts", 0)
    new_msgs = []
    for it in items:
        ts, stype, sid, txt = parse_msg(it)
        if ts <= last_ts:
            continue
        if stype != "user":       # 只处理人类消息
            continue
        if not txt.strip():
            continue
        new_msgs.append({"ts": ts, "sid": sid, "text": txt})

    if not new_msgs:
        return {"prof": prof, "new": 0}

    # 构造历史
    hist = []
    for it in items[-14:]:
        ts, stype, sid, txt = parse_msg(it)
        if not txt:
            continue
        hist.append({"role": "user" if stype == "user" else "assistant",
                     "content": txt})

    replied = 0
    for m in new_msgs:
        kind = classify(m["text"])
        log("  [%s] 新消息(%s): %s" % (role, kind, m["text"][:50]))

        if kind == "topic":
            # 转议题发起
            try:
                spec = importlib.util.spec_from_file_location(
                    "cv", r"C:\aios\portal\council_v2.py")
                cv = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(cv)
                topic = re.sub(r"^(议题[:：]|讨论一下|建议事|开个议题)[\s:：]*", "",
                               m["text"]).strip() or m["text"][:60]
                cv.cmd_open(chat, topic, role)
                replied += 1
            except Exception as exc:  # noqa: BLE001
                log("    ! 发起议题失败: %s" % str(exc)[:80])
        elif kind == "council":
            send_as(prof, chat, "收到议事指令：「%s」。当前议事状态请用 council_v2 --status 查。"
                    % m["text"][:30])
            replied += 1
        else:
            reply = gen_reply(prof, m["text"], hist)
            d = send_as(prof, chat, reply)
            log("    回复 code=%s  %s" % (d.get("code"), reply[:50].replace("\n", " ")))
            if d.get("code") == 0:
                replied += 1

        st.setdefault(key, {})["last_ts"] = m["ts"]
        save_state(st)
        time.sleep(1)

    return {"prof": prof, "role": role, "new": len(new_msgs), "replied": replied}


def one_round():
    targets = load_targets().get("targets") or []
    st = load_state()
    results = []
    for tgt in targets:
        if not tgt.get("enabled", True):
            continue
        try:
            results.append(handle_target(tgt, st))
        except Exception as exc:  # noqa: BLE001
            log("target %s 异常: %s" % (tgt.get("prof"), str(exc)[:100]))
    return results


if __name__ == "__main__":
    args = sys.argv[1:]
    once = "--once" in args

    if "--status" in args:
        targets = load_targets().get("targets") or []
        print("配置 %d 个 target" % len(targets))
        for t in targets:
            live = sub_is_live(t["prof"])
            print("  %-10s %-12s chat=%-16s mode=%-6s 订阅=%s" % (
                t["prof"], t.get("role", ""), t["chat"][-16:],
                t.get("mode", "auto"), "生效(跳过)" if live else "未生效(轮询)"))
        sys.exit(0)

    log("=== 通用轮询器启动（%s）===" % ("单轮" if once else "%ds" % INTERVAL))
    if once:
        r = one_round()
        print(json.dumps(r, ensure_ascii=False, indent=2))
        sys.exit(0)

    while True:
        try:
            one_round()
        except Exception as exc:  # noqa: BLE001
            log("轮次异常: %s" % str(exc)[:120])
        time.sleep(INTERVAL)
