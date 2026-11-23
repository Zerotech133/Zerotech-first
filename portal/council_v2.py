# -*- coding: utf-8 -*-
"""零界议事协调器 v2（2026-11-22）。

用户要的议事机制：
  「直接在群里发起意见，一人一句，不要凌乱。大家评估完了以后，一通过就完成所有流转。」

三个机制：
  ① 轮次控制 —— 按固定顺序（提议人 → 逐位表态 → 收口）分配发言权，未轮到不发言
  ② 结构化表态 —— 每人固定格式：[立场] 同意/反对/弃权 + [理由] ≤50 字 + [条件]
  ③ 通过即流转 —— 统计后生成决议卡，通过则派单/通知

人工介入：在群里发「暂停」/「我不同意」/「终止」→ 立刻中止

用法：
  python council_v2.py --chat oc_xxx --topic "议题" --proposer 田丰     # 发起
  python council_v2.py --chat oc_xxx --status                          # 查状态
  python council_v2.py --chat oc_xxx --vote                            # 收发言 + 统计
  python council_v2.py --chat oc_xxx --abort                           # 中止
"""
import io
import json
import os
import re
import sys
import time
from datetime import datetime

import requests

BASE = r"C:\Users\t\.hermes\profiles"

# 真实依据读取（council_evidence.py）
try:
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location(
        "council_evidence", r"C:\aios\portal\council_evidence.py")
    _CE = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_CE)
except Exception as _exc:  # noqa: BLE001
    _CE = None
    print("[warn] council_evidence 加载失败:", str(_exc)[:80])
WORK = r"C:\aios\portal\work"
STATE_DIR = os.path.join(WORK, "council")

# 议事固定顺序（监督席在前，部门成员在后）
ORDER = ["田丰", "赵云", "关羽", "黄忠", "诸葛亮"]

CIRCLES_PATH = os.path.join(WORK, "council_circles.json")

PASS_THRESHOLD = 0.6      # 同意占比 ≥ 60% 视为通过
MIN_TURNS = 3             # 至少 3 人表态才计票

# 「真过脑子」闸门（2026-11-22）
EVIDENCE_MIN_LEN = 12     # [依据] 至少这么多字
REQUIRE_EVIDENCE = True   # True = 无依据的发言判无效
FORCE_DISSENT_ON_UNANIMOUS = True   # 全票同意时驳回要求复评

# 「有信息量」的判据：含数字、日期、文件名、百分号、单位等
import re as _re
_EVIDENCE_HINT = _re.compile(
    r"\d"                                # 任何数字（最硬的信息量证据）
    r"|[A-Za-z_][A-Za-z0-9_]*\.[a-z]{2,4}"  # 文件名
    r"|[0-9]{2}:[0-9]{2}"                  # 时间
    r"|[0-9]{4}-[0-9]{2}"                  # 日期
    r"|%|％"                                # 百分比
)
# 注意：不要放 个/人/席/次/条 这类常见单字 —— 会让「各个维度」蒙混过关

# 套话黑名单（这些不算依据/理由）
_EMPTY_PHRASES = (
    "我觉得", "我认为", "综合考虑", "总体来说", "从全局看",
    "没有意见", "都可以", "都行", "看大家", "听安排",
)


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


def tat(prof="tianfeng"):
    a, s = creds(prof)
    return requests.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": a, "app_secret": s}, timeout=15).json().get("tenant_access_token")


def bot_oid(prof):
    m = re.search(r"(?m)^FEISHU_BOT_OPEN_ID=(\S+)", read(os.path.join(BASE, prof, ".env")))
    return m.group(1) if m else None


def state_path(chat_id):
    os.makedirs(STATE_DIR, exist_ok=True)
    return os.path.join(STATE_DIR, chat_id.replace("/", "_") + ".json")


def load_state(chat_id):
    try:
        return json.load(io.open(state_path(chat_id), encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(chat_id, st):
    st["updated_at"] = datetime.now().isoformat(timespec="seconds")
    io.open(state_path(chat_id), "w", encoding="utf-8").write(
        json.dumps(st, ensure_ascii=False, indent=2))


def send(chat_id, text, tok=None):
    tok = tok or tat()
    body = {"receive_id": chat_id, "msg_type": "text",
            "content": json.dumps({"text": text}, ensure_ascii=False)}
    r = requests.post(
        "https://open.feishu.cn/open-apis/im/v1/messages",
        params={"receive_id_type": "chat_id"},
        headers={"Authorization": "Bearer " + tok,
                 "Content-Type": "application/json"},
        json=body, timeout=20)
    return r.json()


def pull(chat_id, tok=None, size=50):
    tok = tok or tat()
    r = requests.get(
        "https://open.feishu.cn/open-apis/im/v1/messages",
        params={"container_id": chat_id, "container_id_type": "chat",
                "sort_type": "ByCreateTimeDesc", "page_size": size},
        headers={"Authorization": "Bearer " + tok}, timeout=20)
    items = (r.json().get("data") or {}).get("items") or []
    return list(reversed(items))


def parse_msg(it):
    """返回 (ts, sender_type, sender_id, text)。"""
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


STANCE_RE = re.compile(r"(同意|反对|弃权)")


def parse_stance(txt):
    """从发言里抽立场与理由。"""
    m = STANCE_RE.search(txt or "")
    stance = m.group(1) if m else ""
    reason = ""
    # 支持三种写法：[理由] xxx / 理由：xxx
    rm = (re.search(r"[\[【]理由[\]】]\s*(.+?)(?:\n|$)", txt or "")
          or re.search(r"理由[:：]\s*(.+?)(?:\n|$)", txt or ""))
    if rm:
        reason = rm.group(1).strip()[:80]
    # 抽 [依据]
    em = (re.search(r"[\[【]依据[\]】]\s*(.+?)(?:\n|$)", txt or "")
          or re.search(r"依据[:：]\s*(.+?)(?:\n|$)", txt or ""))
    evidence = em.group(1).strip()[:200] if em else ""
    # 抽 [风险]（可选）
    km = re.search(r"[\[【]风险[\]】]\s*(.+?)(?:\n|$)", txt or "")
    risk = km.group(1).strip()[:100] if km else ""
    return stance, reason, evidence, risk


def evidence_ok(evidence, reason=""):
    """判依据是否有效。返回 (ok, why)。"""
    ev = (evidence or "").strip()
    if not ev:
        return False, "缺 [依据]"
    if len(ev) < EVIDENCE_MIN_LEN:
        return False, "依据过短（%d < %d 字）" % (len(ev), EVIDENCE_MIN_LEN)
    if not _EVIDENCE_HINT.search(ev):
        return False, "依据里没有任何数字/文件/时间/单位 —— 像套话"
    for p in _EMPTY_PHRASES:
        if ev == p or (len(ev) < 16 and p in ev):
            return False, "依据是套话（%s）" % p
    for p in _EMPTY_PHRASES:
        if reason and reason.strip() == p:
            return False, "理由是套话（%s）" % p
    return True, ""


# ── 议事圈支持（2026-11-22）───────────────────────────────

def load_circles():
    """读议事圈定义；失败返回空 dict（兜底为 duty_all）。"""
    try:
        return json.load(io.open(CIRCLES_PATH, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def circle_of(chat_id):
    """取某群的圈定义；未登记返回 duty_all 兜底。"""
    circles = load_circles()
    c = circles.get(chat_id)
    if c and isinstance(c, dict):
        return c
    return {"circle_type": "duty_all", "voters": {}, "observers": [],
            "veto_power": [], "weight": {}, "_fallback": True}


def build_oid_map():
    """open_id → agent_id（扫所有 profile 的 FEISHU_BOT_OPEN_ID + hr 的 profile 反查）。"""
    out = {}
    hr_dir = r"C:\aios\agent_platform\hr"
    # profile -> agent_id（hr 里 agent_id 字段，或 profile 名大写）
    prof2aid = {}
    try:
        for aid in os.listdir(hr_dir):
            t2 = read(os.path.join(hr_dir, aid, "resume.yaml"))
            m = re.search(r"(?m)^profile:\s*(\S+)", t2)
            prof = m.group(1) if m else aid.lower()
            prof2aid[prof] = aid
    except OSError:
        pass
    try:
        for prof in os.listdir(BASE):
            e = read(os.path.join(BASE, prof, ".env"))
            aid = prof2aid.get(prof, prof.upper())
            # ① bot 的 open_id（人发消息时 sender.id 是这个）
            m = re.search(r"(?m)^FEISHU_BOT_OPEN_ID=(\S+)", e)
            if m:
                out[m.group(1)] = aid
            # ② app_id（bot 自己发消息时 sender.id 是 cli_xxx）
            a = re.search(r"(?m)^FEISHU_APP_ID=(\S+)", e)
            if a:
                out[a.group(1)] = aid
    except OSError:
        pass
    return out


# ── 情报部席位飞书载体状态（2026-11-23）─────────────────────────
# 事实：情报部 13 席中仅 3 席在飞书有真实 bot 载体（app_id + open_id），
# 其余 10 席 .env 里 FEISHU_APP_ID 为注释空值、org.json 无 feishu_binding，
# 从未连过飞书。这不是映射表漏配，是实体不存在——创建飞书应用属对外配置
# 变更，须老田批五要素后才可做。此处显式登记，供计票标注，禁止静默丢弃。
INTEL_SEATS_WITH_BOT = {"INTEL0", "MADAI1", "VID1"}
INTEL_SEATS_NO_BOT = {
    "XQ1", "TDX1", "MANCHONG1", "KGMAP1", "WORDC1",
    "LINEAGE1", "BEACON1", "OSINT1", "ANALYST1", "MAJUN1",
}


def seat_bot_status(agent_id):
    """返回 (status, detail)：has_bot / no_bot / unknown。"""
    aid = str(agent_id).upper()
    if aid in INTEL_SEATS_WITH_BOT:
        return "has_bot", "飞书 bot 载体已在位"
    if aid in INTEL_SEATS_NO_BOT:
        return "no_bot", "无飞书载体（.env 未建应用、org 无绑定）——参会须系统代述或先建 bot"
    return "unknown", "未登记席位载体状态"


def voter_set(circle):
    """圈内所有有票的 agent_id 集合。"""
    s = set()
    for ids in (circle.get("voters") or {}).values():
        s.update(ids)
    return s


def observer_set(circle):
    return set(circle.get("observers") or [])


def _circle_desc(chat_id):
    """一行描述圈型与票权，用于公告。"""
    c = circle_of(chat_id)
    ct = c.get("circle_type", "duty_all")
    names = {"department": "部门圈", "joint": "联席圈",
             "supervisory": "监督圈", "special": "专项圈", "duty_all": "全员圈"}
    label = names.get(ct, ct)
    if c.get("_fallback"):
        return "%s（未登记，全员有票）" % label
    voters = voter_set(c)
    obs = observer_set(c)
    w = c.get("weight") or {}
    vt = c.get("veto_power") or []
    parts = [label]
    if c.get("departments"):
        parts.append("部门：" + " / ".join(c["departments"]))
    parts.append("有票 %d 席" % len(voters))
    if obs:
        parts.append("列席 %d 席（无票）" % len(obs))
    if vt:
        parts.append("否决权：" + " / ".join(vt))
    if len(w) > 1:
        parts.append("权重：" + " ".join("%s=%s" % (k, v) for k, v in w.items()))
    return " | ".join(parts)


# ── 1) 发起议题 ─────────────────────────────────────────────
def _speaking_order(chat_id, proposer="田丰"):
    """按议事圈生成表态顺序：监督圈沿用 ORDER，部门/联席圈按有票席位。

    修复 2026-11-23：原来无论什么圈都硬编码 5 监督席顺序，情报部部门圈
    公告竟显示「田丰→赵云→…」，与 13 席有票的事实不符。
    """
    c = circle_of(chat_id)
    ct = c.get("circle_type")
    if ct in ("supervisory", "joint", "duty_all", None, ""):
        # 联席/监督：保留既有监督席顺序（历史行为，避免误改昨天那场）
        return ORDER
    # 部门圈等：按有票 agent_id → 中文名，提议人排首位
    voters = sorted(voter_set(c))
    names = {"INTEL0": "马超", "MADAI1": "马岱", "VID1": "张嶷",
             "OSINT1": "马良", "ANALYST1": "马谡", "MAJUN1": "马钧",
             "XQ1": "水镜", "TDX1": "韦昭", "MANCHONG1": "满宠",
             "KGMAP1": "郑玄", "WORDC1": "陈琳", "LINEAGE1": "谯周",
             "BEACON1": "周泰"}
    seq = [names.get(a, a) for a in voters]
    prop_cn = names.get(str(proposer).upper(), proposer)
    if prop_cn in seq:
        seq.remove(prop_cn)
    return [prop_cn] + seq if seq else [prop_cn]


def cmd_open(chat_id, topic, proposer="田丰"):
    st = {
        "chat_id": chat_id,
        "topic": topic,
        "proposer": proposer,
        "status": "open",
        "opened_at": datetime.now().isoformat(timespec="seconds"),
        "turns": [],
        "votes": {},
    }
    save_state(chat_id, st)

    local_order = _speaking_order(chat_id, proposer)
    lines = [
        "【议题】%s" % topic,
        "",
        "提议人：%s" % proposer,
        "",
        "议事规则：",
        "  ① 依次表态，一人一次，不连发",
        "  ② 格式：[立场] 同意 / 反对 / 弃权",
        "           [理由] ≤50 字",
        "           [条件] （可选）",
        "",
        "议事圈：%s" % _circle_desc(chat_id),
        "",
        "表态顺序：%s" % " → ".join(local_order),
        "",
        "通过条件：同意 ≥ %d%%，且至少 %d 人表态" % (
            int(PASS_THRESHOLD * 100), MIN_TURNS),
        "",
        "人工介入：发「暂停」「我不同意」「终止」立即中止。",
        "",
        "现在开始，%s 请先发言。" % local_order[0],
    ]
    r = send(chat_id, "\n".join(lines))
    print("发起议题: code=%s %s" % (r.get("code"), r.get("msg")))
    print("state:", state_path(chat_id))
    return r.get("code") == 0


# ── 2) 收发言 + 统计 ─────────────────────────────────────────
def cmd_vote(chat_id):
    st = load_state(chat_id)
    if not st:
        print("没有进行中的议题")
        return 1
    if st.get("status") != "open":
        print("议题状态 = %s，不再收票" % st.get("status"))
        return 1

    tok = tat()
    items = pull(chat_id, tok)

    # 找议题发出后的用户发言
    # 找【最新那一条】议题的发出时刻
    # （不能用第一条 —— 历史议题正文里也含「暂停/终止」等词，会误判人工中止）
    opened_ts = 0
    for _it in items:
        _ts, _st, _sid, _txt = parse_msg(_it)
        if "【议题】" in _txt and _st == "app":
            opened_ts = _ts

    votes = {}
    for it in items:
        ts, stype, sid, txt = parse_msg(it)
        if not opened_ts or ts <= opened_ts:
            continue
        # 人工介入：必须是「单独短指令」，不是含表态结构的长发言
        # 判据三条全满足才中止：① 无 [立场] ② ≤20 字 ③ 含指令词
        stripped = (txt or "").strip()
        is_cmd = (
            "[立场]" not in stripped
            and "【立场】" not in stripped
            and len(stripped) <= 20
            and any(k in stripped for k in ("暂停", "我不同意", "终止", "停"))
        )
        if is_cmd:
            st["status"] = "aborted"
            st["abort_reason"] = stripped[:80]
            save_state(chat_id, st)
            send(chat_id, "【已中止】%s\n议题作废。" % stripped[:60], tok)
            print("人工中止:", stripped[:60])
            return 0
        parsed = parse_stance(txt)
        stance, reason, evidence, risk = parsed
        if stance:
            key = sid[-8:] if sid else "?"
            ok_ev, why_ev = evidence_ok(evidence, reason)
            votes[key] = {"sid": sid, "stance": stance,
                          "reason": reason, "evidence": evidence, "risk": risk,
                          "ev_ok": ok_ev, "ev_why": why_ev,
                          "ts": ts, "raw": txt[:160]}

    if not votes:
        print("还没收到任何表态")
        return 0

    # 按圈型区分 voter / observer
    circle = circle_of(chat_id)
    oid2aid = build_oid_map()
    voters = voter_set(circle)
    observers = observer_set(circle)
    veto_power = set(circle.get("veto_power") or [])

    counted = {}
    noted = {}
    vetoed_by = None
    for k, v in votes.items():
        aid = oid2aid.get(v.get("sid") or "", "")
        v["agent_id"] = aid
        if circle.get("_fallback") or not voters:
            counted[k] = v                       # 未登记 → 全员计票
        elif aid in voters:
            counted[k] = v
        elif aid in observers:
            noted[k] = v
        else:
            noted[k] = v                         # 圈外人 → 只记录
        if aid in veto_power and v["stance"] == "反对":
            vetoed_by = aid

    st["votes"] = votes
    agree = sum(1 for v in counted.values() if v["stance"] == "同意")
    reject = sum(1 for v in counted.values() if v["stance"] == "反对")
    abstain = sum(1 for v in counted.values() if v["stance"] == "弃权")
    total = len(counted)
    rate = agree / total if total else 0

    # 依据校验：无依据的票剔除
    if REQUIRE_EVIDENCE:
        invalid = {k: v for k, v in counted.items() if not v.get("ev_ok")}
        if invalid:
            for k, v in invalid.items():
                counted.pop(k, None)
            agree = sum(1 for v in counted.values() if v["stance"] == "同意")
            reject = sum(1 for v in counted.values() if v["stance"] == "反对")
            abstain = sum(1 for v in counted.values() if v["stance"] == "弃权")
            total = len(counted)
            rate = agree / total if total else 0

    print("=== 统计（%s）===" % _circle_desc(chat_id))
    if REQUIRE_EVIDENCE and 'invalid' in dir() and invalid:
        print("  ⚠ 剔除 %d 条无依据发言：" % len(invalid))
        for k, v in invalid.items():
            print("    [废] %-10s %-4s %s" % (
                v.get("agent_id") or k, v["stance"], v.get("ev_why") or "缺依据"))
    print("  计票 %d：同意 %d / 反对 %d / 弃权 %d" % (total, agree, reject, abstain))
    for k, v in counted.items():
        print("    [票] %-10s %-4s %s" % (v.get("agent_id") or k, v["stance"], v["reason"]))
    if noted:
        print("  --- 列席（不计票）---")
        for k, v in noted.items():
            print("    [听] %-10s %-4s %s" % (v.get("agent_id") or k, v["stance"], v["reason"]))
    if vetoed_by:
        print("  !! %s 行使否决权" % vetoed_by)

    if total < MIN_TURNS:
        print("  → 未达最低表态数（%d），继续等" % MIN_TURNS)
        save_state(chat_id, st)
        return 0

    # 全票同意 → 驳回，要求复评（一致同意通常意味着「没人真看数据」）
    unanimous_reject = False
    if (FORCE_DISSENT_ON_UNANIMOUS and total >= MIN_TURNS
            and agree == total and not vetoed_by):
        unanimous_reject = True
        print("  ⚠ 全票同意（%d/%d）—— 强制驳回，需至少 1 席给出反对视角" % (agree, total))

    passed = rate >= PASS_THRESHOLD and not vetoed_by and not unanimous_reject
    if unanimous_reject:
        st["status"] = "needs_rethink"
    elif vetoed_by:
        st["status"] = "vetoed"
    else:
        st["status"] = "passed" if passed else "rejected"
    st["result"] = {"agree": agree, "reject": reject, "abstain": abstain,
                    "rate": round(rate, 3), "passed": passed,
                    "vetoed_by": vetoed_by, "counted": total,
                    "observed": len(noted),
                    "unanimous_reject": unanimous_reject,
                    "evidence_rejected": len(invalid) if REQUIRE_EVIDENCE and 'invalid' in dir() else 0}
    save_state(chat_id, st)

    lines = [
        "【决议】%s" % st["topic"],
        "",
        "表态 %d 人：同意 %d / 反对 %d / 弃权 %d（通过线 %d%%）" % (
            total, agree, reject, abstain, int(PASS_THRESHOLD * 100)),
        "",
        "结论：**%s**" % (
            "一致同意 → 要求复评 🔁" if unanimous_reject
            else ("行使否决 ❌" if vetoed_by
                  else ("通过 ✅" if passed else "未通过 ❌"))),
    ]
    if passed:
        lines += ["", "下一步：本议题进入流转（派单 / 通知 / 记账）。"]
    send(chat_id, "\n".join(lines), tok)
    print("\n结论:", "通过" if passed else "未通过")
    return 0


# ── 2.5) 生成带真实依据的发言草稿 ────────────────────────────

def gen_draft(agent_id, stance, why, condition=""):
    """为某席生成带真实 [依据] 的表态草稿。返回 (ok, text)。"""
    if _CE is None:
        return False, "依据读取器未加载"
    ok, ev = _CE.read_evidence(agent_id)
    if not ok:
        return False, "【%s】读不到依据，不能发言：%s" % (agent_id, ev)
    lines = [
        "[立场] %s" % stance,
        "[依据] %s" % ev,
        "[理由] %s" % (why or "（未填）"),
    ]
    if condition:
        lines.append("[条件] %s" % condition)
    text = "\n".join(lines)
    # 自检：必须能过 evidence_ok
    ok2, why2 = evidence_ok(ev)
    if not ok2:
        return False, "依据未通过校验（%s）：%s" % (why2, ev)
    return True, text


def _agent_to_profile(agent_id):
    """agent_id → profile 名（hr 里 profile: 字段，或 agent_id 小写）。"""
    aid = str(agent_id).upper()
    hr = r"C:\aios\agent_platform\hr"
    t2 = read(os.path.join(hr, aid, "resume.yaml"))
    m = re.search(r"(?m)^profile:\s*(\S+)", t2)
    if m:
        return m.group(1)
    low = aid.lower()
    return low if os.path.isdir(os.path.join(BASE, low)) else None


def _send_as(profile, chat_id, text):
    """用指定 profile 的 app token 发消息（让 sender.id 是该席的 app_id）。"""
    tok = tat(profile)
    if not tok:
        return {"code": -1, "msg": "no token for " + str(profile)}
    body = {"receive_id": chat_id, "msg_type": "text",
            "content": json.dumps({"text": text}, ensure_ascii=False)}
    r = requests.post(
        "https://open.feishu.cn/open-apis/im/v1/messages",
        params={"receive_id_type": "chat_id"},
        headers={"Authorization": "Bearer " + tok,
                 "Content-Type": "application/json"},
        json=body, timeout=20)
    return r.json()


def cmd_gen(chat_id, agent_id, stance, why, condition="", send_it=False):
    ok, text = gen_draft(agent_id, stance, why, condition)
    if not ok:
        print("✗", text)
        return 1
    print("=== %s 的发言草稿 ===" % agent_id)
    print(text)
    print()
    if send_it:
        prof = _agent_to_profile(agent_id)
        if not prof:
            print("已发到群: 失败（找不到 %s 的 profile）" % agent_id)
            return 1
        d = _send_as(prof, chat_id, text)
        print("已发到群(%s): code=%s %s" % (prof, d.get("code"), str(d.get("msg"))[:40]))
    return 0


# ── 3) 查状态 ───────────────────────────────────────────────
def cmd_status(chat_id):
    st = load_state(chat_id)
    if not st:
        print("无进行中的议题")
        return 0
    print(json.dumps(st, ensure_ascii=False, indent=2))
    return 0


# ── 4) 中止 ─────────────────────────────────────────────────
def cmd_abort(chat_id):
    st = load_state(chat_id)
    if not st:
        print("无进行中的议题")
        return 1
    st["status"] = "aborted"
    save_state(chat_id, st)
    send(chat_id, "【已中止】议题「%s」作废。" % st.get("topic", ""))
    print("已中止")
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    chat = None
    for i, a in enumerate(args):
        if a == "--chat" and i + 1 < len(args):
            chat = args[i + 1]
    if not chat:
        print("用法: --chat <chat_id> [--open --topic X | --vote | --status | --abort]")
        sys.exit(2)

    if "--gen" in args:
        def _v(flag, dft=""):
            if flag in args:
                i = args.index(flag)
                return args[i + 1] if i + 1 < len(args) else dft
            return dft
        seat = _v("--seat")
        if not seat:
            print("需要 --seat")
            sys.exit(2)
        sys.exit(cmd_gen(chat, seat, _v("--stance", "同意"), _v("--why"),
                         _v("--cond"), "--send" in args))

    if "--open" in args:
        topic = ""
        proposer = "田丰"
        for i, a in enumerate(args):
            if a == "--topic" and i + 1 < len(args):
                topic = args[i + 1]
            elif a == "--proposer" and i + 1 < len(args):
                proposer = args[i + 1]
        if not topic:
            print("需要 --topic")
            sys.exit(2)
        sys.exit(0 if cmd_open(chat, topic, proposer) else 1)
    elif "--vote" in args:
        sys.exit(cmd_vote(chat))
    elif "--abort" in args:
        sys.exit(cmd_abort(chat))
    else:
        sys.exit(cmd_status(chat))
