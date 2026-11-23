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


# ── 情报部 13 席依据 reader（2026-11-23）─────────────────────────
# 原则：每席只读自己职责相关的真实业务数据源，产出含数字的 evidence_text。
# 读不到 → (False, "我需要 X")，绝不编造。占位启动日志不得当依据。
INTEL_ROOT = r"C:\aios"


def _ijson(rel):
    """读 JSON，失败返回 None。"""
    try:
        return json.load(io.open(os.path.join(INTEL_ROOT, rel), encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _ijsonl_count(rel):
    """JSONL 行数，失败返回 -1。"""
    p = os.path.join(INTEL_ROOT, rel)
    if not os.path.isfile(p):
        return -1
    n = 0
    for _ in read_lines(p):
        n += 1
    return n


def _isql_count(rel, table):
    """sqlite 表行数（只读），失败返回 -1。"""
    import sqlite3
    p = os.path.join(INTEL_ROOT, rel)
    if not os.path.isfile(p):
        return -1
    try:
        c = sqlite3.connect("file:" + p + "?mode=ro", uri=True, timeout=10)
        n = c.execute("select count(*) from %s" % table).fetchone()[0]
        c.close()
        return n
    except Exception:  # noqa: BLE001
        return -1


def _ev(name, desc, value, missing_msg):
    """统一封装：value>=0 视为读到。"""
    if value is None or (isinstance(value, int) and value < 0):
        return False, missing_msg
    return True, "%s：%s=%s（%s）" % (name, desc, value, datetime.now().strftime("%Y-%m-%d"))


def ev_intel0():
    d = _ijson("agent_platform/bridge_inbox/seat_receipt/ledger.json")
    n = len(d.get("entries", [])) if isinstance(d, dict) else -1
    return _ev("INTEL0", "受理回执台账 entries", n, "我需要 seat_receipt ledger 才能出受理依据")


def ev_madai1():
    d = _ijson("quant_backtest/data/catalog.json")
    n = len(d.get("tables", {})) if isinstance(d, dict) else -1
    return _ev("MADAI1", "数据仓在册表数", n, "我需要 catalog.json 才能出数仓依据")


def ev_vid1():
    # 无本机专属落库（远端02 产线在远端机）；用上行台账佐证并如实标注
    n = _ijsonl_count("agent_platform/intel_inbox/intel_inbox_ledger.jsonl")
    if n < 0:
        return False, "我需要上行受理台账才能佐证 VID1 产线入列"
    return True, ("VID1：本机无远端02落库，仅以上行台账佐证；"
                  "intel_inbox 上行记录 %d 条（%s）" % (n, datetime.now().strftime("%Y-%m-%d")))


def ev_xq1():
    n = _isql_count("quant_backtest/data/xueqiu/xueqiu_info.db", "xq_status")
    return _ev("XQ1", "雪球舆情帖库 xq_status", n, "我需要 xueqiu_info.db 才能出舆情依据")


def ev_tdx1():
    n = _isql_count("quant_backtest/data/tdx/tdx_info.db", "stock_notice")
    if n < 0:
        return False, "我需要 tdx_info.db 才能出通讯三表依据"
    r = _isql_count("quant_backtest/data/tdx/tdx_info.db", "stock_report")
    return True, ("TDX1：stock_notice %d 条 / stock_report %d 条"
                  "（%s）" % (n, r, datetime.now().strftime("%Y-%m-%d")))


def ev_manchong1():
    n = _ijsonl_count("agent_platform/intel_inbox/intel_inbox_ledger.jsonl")
    return _ev("MANCHONG1", "每日简报投递台账", n, "我需要 intel_inbox 投递台账才能出情报线依据")


def ev_kgmap1():
    d = _ijson("zerobound-kg/ingestion/reports/graph_delta_20261017.json")
    n = d.get("graph_nodes_or_entities") if isinstance(d, dict) else None
    return _ev("KGMAP1", "图谱节点实体数", n, "我需要 graph_delta 报告才能出图谱依据")


def ev_wordc1():
    d = _ijson("outputs/2026-11-07_WORDC1_top词表.json")
    m = d.get("meta", {}) if isinstance(d, dict) else {}
    n = m.get("xueqiu_docs")
    return _ev("WORDC1", "词云雪球文档数", n, "我需要 WORDC1 词表才能出文本挖掘依据")


def ev_lineage1():
    n = _isql_count("research/lineage.db", "nodes")
    if n < 0:
        return False, "我需要 lineage.db 才能出血缘依据"
    e = _isql_count("research/lineage.db", "edges")
    return True, "LINEAGE1：血缘节点 %d / 边 %d（%s）" % (
        n, e, datetime.now().strftime("%Y-%m-%d"))


def ev_beacon1():
    n = _isql_count("agent_platform/data/checkpoints.db", "runs")
    return _ev("BEACON1", "内务巡检 runs", n, "我需要 checkpoints.db 才能出巡检依据")


def ev_osint1():
    d = _ijson("news_collector/data/market_sentiment.json")
    if not isinstance(d, dict) or d.get("n_samples") is None:
        return False, "我需要 market_sentiment.json 才能出情绪管线依据"
    return True, "OSINT1：情绪指数 %s / 样本 %s 条（%s）" % (
        d.get("index"), d.get("n_samples"), d.get("generated_at") or d.get("date")
        or datetime.now().strftime("%Y-%m-%d"))


def ev_analyst1():
    p = os.path.join(INTEL_ROOT, "agent_platform/data/attribution_queue")
    try:
        files = [f for f in os.listdir(p) if f.endswith(".json")]
    except OSError:
        files = []
    if not files:
        return False, "我需要 attribution_queue 核验草稿才能出分析师依据"
    return True, "ANALYST1：核验流转草稿 %d 份（%s）" % (
        len(files), datetime.now().strftime("%Y-%m-%d"))


def ev_majun1():
    d = _ijson("deliverables/2026-11-08_WO-KG-202_P2_AP映射报告.json")
    n = (d.get("scope") or {}).get("units_total") if isinstance(d, dict) else None
    return _ev("MAJUN1", "AP映射范围单元数", n, "我需要 AP 映射报告才能出图谱枢纽依据")


INTEL_READERS = {
    "INTEL0": ("马超", ev_intel0),
    "MADAI1": ("马岱", ev_madai1),
    "VID1": ("张嶷", ev_vid1),
    "XQ1": ("雪球哨", ev_xq1),
    "TDX1": ("行情史官", ev_tdx1),
    "MANCHONG1": ("满宠", ev_manchong1),
    "KGMAP1": ("图谱构建", ev_kgmap1),
    "WORDC1": ("词云挖掘", ev_wordc1),
    "LINEAGE1": ("血缘治理", ev_lineage1),
    "BEACON1": ("内务巡检", ev_beacon1),
    "OSINT1": ("马良", ev_osint1),
    "ANALYST1": ("马谡", ev_analyst1),
    "MAJUN1": ("图谱枢纽", ev_majun1),
}


READERS = {
    "A0": ("田丰", ev_a0),
    "ZHAOYUN": ("赵云", ev_zhaoyun),
    "GUANYU": ("关羽", ev_guanyu),
    "HUANGZHONG": ("黄忠", ev_huangzhong),
    "AI1": ("诸葛亮", ev_ai1),
}
READERS.update(INTEL_READERS)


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
