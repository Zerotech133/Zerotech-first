# -*- coding: utf-8 -*-
"""议事依据读取器：给 5 个监督席提供「发言前必须读」的数据（2026-11-22）。

设计原则：
  ① 每席一个 reader，返回 (ok, evidence_text)
  ② evidence_text 必须含真实数字（能过 evidence_ok 的校验）
  ③ 读不到 → (False, "我需要 X 数据")，不许编
  ④ 只读本地文件，不调外部 API（避免慢与不稳定）

五席职责（来自 hr/resume.yaml + SOUL.md）：
  A0 田丰      最优决策与仲裁、多 AI 编排       → 全局连接/派单积压
  ZHAOYUN 赵云  进化官：对照实验 + 监督整改      → 决议历史/未闭环工单
  GUANYU 关羽   代码审计，只出报告与工单        → 错误日志/工单
  HUANGZHONG 黄忠 验收官：只验不改，证据不足即 OBSERVE → 回执/证据链
  AI1 诸葛亮   方法论：登记/调用/评测/复盘      → 议题数/决议数/活跃度

用法：
  python council_evidence.py --seat A0
  python council_evidence.py --seat all
"""
import io
import json
import os
import re
import sys
from datetime import datetime, timedelta

HOME = r"C:\Users\t\.hermes"
WORK = r"C:\aios\portal\work"
INBOX = r"C:\aios\agent_platform\bridge_inbox\inbox"
PROFILES = os.path.join(HOME, "profiles")


def read(p, tail=None):
    try:
        t = io.open(p, encoding="utf-8", errors="replace").read()
        return t[-tail:] if tail else t
    except OSError:
        return ""


def read_lines(p):
    try:
        return io.open(p, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        return []


def jsonl(p):
    out = []
    for line in read_lines(p):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


# ── 通用统计 ─────────────────────────────────────────────
def log_stats(path, hours=24):
    """日志在某时间窗内的行数与 ERROR 数。"""
    lines = read_lines(path)
    if not lines:
        return None
    cutoff = datetime.now() - timedelta(hours=hours)
    total = 0
    errs = 0
    for ln in lines:
        m = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", ln)
        if not m:
            continue
        try:
            ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if ts < cutoff:
            continue
        total += 1
        if " ERROR " in ln or " CRITICAL " in ln:
            errs += 1
    return {"total": total, "errors": errs, "lines_all": len(lines)}


# ── 五个 reader ──────────────────────────────────────────

def ev_a0():
    """田丰：全局连接态势 + 派单积压。"""
    gw = log_stats(os.path.join(HOME, "logs", "gateway.log"), 24)
    inbox_n = 0
    try:
        inbox_n = len([f for f in os.listdir(INBOX) if not f.startswith(".")])
    except OSError:
        pass
    ledger = jsonl(os.path.join(WORK, "council_ledger.jsonl"))
    passed = sum(1 for x in ledger if x.get("status") == "passed")

    if not gw:
        return False, "我需要 gateway.log 才能判断全局连接态势"
    ev = "gateway 近 24h 日志 %d 行、ERROR %d 条；bridge_inbox 积压 %d 项；议事台账 %d 条决议（通过 %d）" % (
        gw["total"], gw["errors"], inbox_n, len(ledger), passed)
    return True, ev


def ev_zhaoyun():
    """赵云：对照实验记录 + 未闭环整改。"""
    ledger = jsonl(os.path.join(WORK, "council_ledger.jsonl"))
    needs = sum(1 for x in ledger if x.get("status") in ("needs_rethink", "vetoed"))
    # 未闭环工单 = inbox 里超过 24h 没动的
    stale = 0
    now = datetime.now().timestamp()
    try:
        for f in os.listdir(INBOX):
            if f.startswith("."):
                continue
            p = os.path.join(INBOX, f)
            try:
                if now - os.path.getmtime(p) > 86400:
                    stale += 1
            except OSError:
                pass
    except OSError:
        pass
    # 各 profile 日志活跃度（近 6h 有写的算活）
    active = 0
    total_prof = 0
    if os.path.isdir(PROFILES):
        for prof in os.listdir(PROFILES):
            lp = os.path.join(PROFILES, prof, "logs", "agent.log")
            if not os.path.isfile(lp):
                continue
            total_prof += 1
            try:
                if now - os.path.getmtime(lp) < 6 * 3600:
                    active += 1
            except OSError:
                pass

    ev = ("议事台账 %d 条（需复评/否决 %d）；bridge_inbox 超 24h 未动 %d 项；"
          "profile 日志近 6h 活跃 %d/%d") % (len(ledger), needs, stale, active, total_prof)
    if total_prof == 0:
        return False, "我需要各 profile 的 agent.log 才能判断活跃度"
    return True, ev


def ev_guanyu():
    """关羽：错误日志 + 工单。"""
    gw = log_stats(os.path.join(HOME, "logs", "gateway.log"), 24)
    if not gw:
        return False, "我需要 gateway.log 才能统计错误"
    # 最近 24h 的 ERROR 样本
    lines = read_lines(os.path.join(HOME, "logs", "gateway.log"))
    cutoff = (datetime.now() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    errs = [ln for ln in lines if ln[:19] >= cutoff and " ERROR " in ln]
    kinds = {}
    for ln in errs:
        m = re.search(r"ERROR ([\w\.]+):", ln)
        k = m.group(1) if m else "other"
        kinds[k] = kinds.get(k, 0) + 1
    top = sorted(kinds.items(), key=lambda x: -x[1])[:3]
    detail = "、".join("%s×%d" % (k, v) for k, v in top) if top else "无"
    ev = "gateway 近 24h ERROR %d 条（%s），日志总 %d 行" % (
        gw["errors"], detail, gw["lines_all"])
    return True, ev


def ev_huangzhong():
    """黄忠：验收证据链。"""
    ledger = jsonl(os.path.join(WORK, "council_ledger.jsonl"))
    # 有证据的决议 vs 无证据
    with_ev = 0
    no_ev = 0
    for rec in ledger:
        for v in (rec.get("votes") or {}).values():
            if (v.get("evidence") or "").strip():
                with_ev += 1
            else:
                no_ev += 1
    # 派单回执
    receipts = 0
    try:
        for f in os.listdir(INBOX):
            if "receipt" in f.lower():
                receipts += 1
    except OSError:
        pass
    ev = "议事决议 %d 条；带依据表态 %d 条 / 无依据 %d 条；派单回执 %d 份" % (
        len(ledger), with_ev, no_ev, receipts)
    if len(ledger) == 0 and receipts == 0:
        return False, "我需要议事台账与派单回执才能做验收判定"
    return True, ev


def ev_ai1():
    """诸葛亮：方法论可评测性。"""
    q = jsonl(os.path.join(WORK, "council_queue.jsonl"))
    led = jsonl(os.path.join(WORK, "council_ledger.jsonl"))
    by_level = {}
    for x in q:
        by_level[x.get("level", "?")] = by_level.get(x.get("level", "?"), 0) + 1
    lv = " ".join("%s=%d" % (k, v) for k, v in sorted(by_level.items())) or "无"
    status_count = {}
    for x in led:
        s = x.get("status", "?")
        status_count[s] = status_count.get(s, 0) + 1
    st = " ".join("%s=%d" % (k, v) for k, v in sorted(status_count.items())) or "无"
    ev = "队列 %d 条（分级：%s）；台账 %d 条（结论：%s）" % (len(q), lv, len(led), st)
    if len(q) == 0 and len(led) == 0:
        return False, "我需要议事队列与台账才能评估方法论落地情况"
    return True, ev


READERS = {
    "A0": ("田丰", ev_a0),
    "ZHAOYUN": ("赵云", ev_zhaoyun),
    "GUANYU": ("关羽", ev_guanyu),
    "HUANGZHONG": ("黄忠", ev_huangzhong),
    "AI1": ("诸葛亮", ev_ai1),
}


def read_evidence(agent_id):
    """返回 (ok, evidence_text)。"""
    item = READERS.get(str(agent_id).upper())
    if not item:
        return False, "未登记席位：%s" % agent_id
    try:
        return item[1]()
    except Exception as exc:  # noqa: BLE001
        return False, "读取异常：%s" % str(exc)[:80]


if __name__ == "__main__":
    args = sys.argv[1:]
    seat = "all"
    for i, a in enumerate(args):
        if a == "--seat" and i + 1 < len(args):
            seat = args[i + 1]

    ids = list(READERS) if seat == "all" else [seat.upper()]
    print("=" * 76)
    print("议事依据读取（%s）" % datetime.now().strftime("%Y-%m-%d %H:%M"))
    print("=" * 76)
    for aid in ids:
        cn = READERS.get(aid, ("?",))[0]
        ok, ev = read_evidence(aid)
        print("\n[%s %s] %s" % (aid, cn, "✓ 有依据" if ok else "✗ 读不到"))
        print("  %s" % ev)
