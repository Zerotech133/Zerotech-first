# -*- coding: utf-8 -*-
"""投研派活器：池内标的 → T1/T2/N1/F1 四席位 →（对立时）辩论 → 结构化结果

2026-11-16 WO-RESEARCH-DISPATCH v2：按「菜鸟系统」的 Agent 团队契约补齐三项——
- **C 执行三态**：`normal / debate / degraded`（`no_json`/超时不再混成"席位缺席"）
- **A 结果契约**：`recommendation_level` 五档 + `confidence_score` 0-100 +
  `risk_level` + `time_horizon`（`target_price` 无可靠源时留 null，不编造）
- **B 辩论**：T1↔T2 立场相反时互辩 2 轮，落 `debate_log`，用辩论后立场汇总

参考：`C:\\项目\\_archive\\2026-10-27_code-cleanup\\菜鸟\\菜鸟系统深度研究_选股与情报体系.md`
（`ai_team_role` 的 is_debate_node/debate_partner_key/max_debate_rounds、
 `ai_team_node_execute` 的 execution_mode/debate_log、
 `ai_team_result_summary` 的五档+confidence_score+risk_level+target_price+time_horizon）

边界：不写 PG；不许编造；产出落 `data/research/<date>/<code>.json`；索引按 (code, pool_date) 去重。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLATFORM = REPO / "agent_platform"
DATA = PLATFORM / "data"
OUT_ROOT = DATA / "research"
INDEX = DATA / "research_index.jsonl"
POOL_API = "http://127.0.0.1:8091/api/acad1/pool"

SEATS = ("T1", "T2", "N1", "F1")     # 组织角色：org.json / invest 量化交易部在册
DEBATE_PAIR = ("T1", "T2")          # 多头 ↔ 空头
# FD 是**流程内的裁决步骤**，不是 org 在册席位（2026-11-17 定位）：
# 它没有独立记忆/能力集，本质是多空对立时的一次额外推理，写在这里是为了让
# 日志与产物能标出来源，不占 org 编制、不需要走 ADR-008 的席位变更工单。
FINAL_SEAT = "FD"                   # 对齐菜鸟 final_decision 节点
FINAL_SCHEMA = ("{\"decision_level\":\"STRONG_BUY|BUY|HOLD|SELL|STRONG_SELL\","
                "\"confidence\":0-100,\"decisive_evidence\":[\"...\"],"
                "\"rejected_arguments\":[\"...\"],\"rationale\":\"一句话\"}")
SEAT_SPEC = {
    "T1": ("多头研究员", "只找**支持买入**的证据：结构/量价/资金/催化。没有就直说没有。"),
    "T2": ("空头研究员", "只找**反对买入**的证据：破位/背离/估值/筹码/利空。没有就直说没有。"),
    "N1": ("舆情研究员", "只看情绪面与消息面：热度、一致性、突发消息、监管风险；无数据就说无数据。"),
    "F1": ("基本面研究员", "只看财务与行业：盈利能力、成长、现金流、行业景气；无数据就说无数据。"),
}
SCHEMA = ("{\"stance\":\"bull|bear|neutral|unknown\",\"points\":[\"...\"],"
          "\"risks\":[\"...\"],\"evidence_missing\":[\"...\"],\"verdict\":\"一句话\","
          "\"confidence\":0.0}")
MAX_POINTS = 5
MAX_CHARS_PER_POINT = 80

# 执行三态（对齐菜鸟 ai_team_node_execute.execution_mode）
MODE_NORMAL, MODE_DEBATE, MODE_DEGRADED = "normal", "debate", "degraded"

SEAT_CARD_FILE = {"T1": "t1_bull.md", "T2": "t2_bear.md",
                  "N1": "n1_sentiment.md", "F1": "f1_fundamental.md"}


def log(msg: str) -> None:
    print("%s %s" % (dt.datetime.now().strftime("%H:%M:%S"), msg))


def fetch_pool() -> dict:
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(POOL_API, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def _client():
    sys.path.insert(0, str(PLATFORM))
    from engine import deepseek  # noqa: WPS433
    return deepseek.DeepSeekClient()


def load_cards() -> dict:
    out = {}
    for seat, fn in SEAT_CARD_FILE.items():
        p = PLATFORM / "prompts" / fn
        try:
            txt = p.read_text(encoding="utf-8")
        except OSError:
            continue
        head = next((l.strip() for l in txt.splitlines() if l.strip()), "")
        out[seat] = {"cn_name": seat, "role_cn": head[:80], "charter": txt[:900]}
    return {"agents": out}


def xsec_profile(code: str, timeout: int = 90) -> dict:
    import subprocess
    try:
        r = subprocess.run([sys.executable, "-X", "utf8",
                            str(REPO / "tools" / "xsec_profile.py"), code, "--json"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           encoding="utf-8", errors="replace", timeout=timeout, cwd=str(REPO))
        if r.returncode != 0 or not (r.stdout or "").strip().startswith("{"):
            return {}
        return json.loads(r.stdout)
    except Exception:  # noqa: BLE001
        return {}


def slim_xsec(p: dict) -> dict:
    if not p:
        return {}
    f = p.get("funnel") or {}
    l2 = p.get("line2_kline") or {}
    return {
        "primary": (f.get("primary_hypothesis") or {}).get("primary"),
        "primary_name": (f.get("primary_hypothesis") or {}).get("name"),
        "next_verification": (f.get("primary_hypothesis") or {}).get("next_verification"),
        "ops_hit": {k: (v.get("hit") if isinstance(v, dict) else None)
                    for k, v in (f.get("ops") or {}).items() if isinstance(v, dict)},
        "context": (f.get("ops") or {}).get("context"),
        "kline_last": {k: l2.get(k) for k in
                       ("close", "pos250", "vol20_vs_prev20", "ma20", "ma60", "trend")
                       if l2.get(k) is not None},
    }


def finance_profile(code: str, timeout: int = 90) -> dict:
    """调 tools/finance_profile.py 取基本面画像（本地 tushare，无需联网）。失败返回 {}。"""
    import subprocess
    try:
        r = subprocess.run([sys.executable, "-X", "utf8",
                            str(REPO / "tools" / "finance_profile.py"), code, "--json"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           encoding="utf-8", errors="replace", timeout=timeout, cwd=str(REPO))
        if not (r.stdout or "").strip().startswith("{"):
            return {}
        doc = json.loads(r.stdout)
        return doc if doc.get("available") else {}
    except Exception:  # noqa: BLE001
        return {}


def sentiment_profile(code: str, timeout: int = 90) -> dict:
    """调 tools/sentiment_profile.py 取舆情/关注度信号（本地互动易/户数/资金流）。"""
    import subprocess
    try:
        r = subprocess.run([sys.executable, "-X", "utf8",
                            str(REPO / "tools" / "sentiment_profile.py"), code, "--json"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           encoding="utf-8", errors="replace", timeout=timeout, cwd=str(REPO))
        if not (r.stdout or "").strip().startswith("{"):
            return {}
        doc = json.loads(r.stdout)
        return doc if doc.get("available") else {}
    except Exception:  # noqa: BLE001
        return {}


def slim_sent(p: dict) -> dict:
    if not p:
        return {}
    keep = ("qa", "holders", "moneyflow", "warnings")
    return {k: p[k] for k in keep if p.get(k)}


def events_profile(code: str, timeout: int = 90) -> dict:
    """调 tools/events_profile.py 取近期公告归类（本地 anns_d）。"""
    import subprocess
    try:
        r = subprocess.run([sys.executable, "-X", "utf8",
                            str(REPO / "tools" / "events_profile.py"), code, "--json"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           encoding="utf-8", errors="replace", timeout=timeout, cwd=str(REPO))
        if not (r.stdout or "").strip().startswith("{"):
            return {}
        doc = json.loads(r.stdout)
        return doc if doc.get("available") else {}
    except Exception:  # noqa: BLE001
        return {}


def volume_profile(code: str, timeout: int = 90) -> dict:
    """调 tools/volume_profile.py 取量能画像（TDX 合作伙伴 API）。"""
    import subprocess
    try:
        r = subprocess.run([sys.executable, "-X", "utf8",
                            str(REPO / "tools" / "volume_profile.py"), code, "--json"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           encoding="utf-8", errors="replace", timeout=timeout, cwd=str(REPO))
        if not (r.stdout or "").strip().startswith("{"):
            return {}
        doc = json.loads(r.stdout)
        return doc if doc.get("available") else {}
    except Exception:  # noqa: BLE001
        return {}


def slim_vol(p: dict) -> dict:
    if not p:
        return {}
    out = {}
    d = p.get("daily") or {}
    if d:
        out["daily"] = {k: d.get(k) for k in
                         ("last_date", "close", "pct_chg", "vol_ratio_20", "vol_ma20",
                          "high20", "low20", "breakout_with_volume", "shrink_pullback",
                          "gap_up", "gap_up_pct", "volume_price", "vol_unit")
                         if d.get(k) is not None}
    iv = p.get("intraday") or {}
    if iv:
        out["intraday"] = {k: iv.get(k) for k in
                            ("date", "bars", "open30_share", "close30_share",
                             "am_share", "pm_share", "peak_time", "vol_unit") if iv.get(k) is not None}
    # 判据实测表现必须一起传下去（含 baseline），否则席位会把已证伪的字段名当买点
    sv = p.get("signal_validity") or {}
    if sv:
        out["signal_validity"] = {"baseline_r5_mean_pct": sv.get("baseline_r5_mean_pct"),
                                   "note": sv.get("note"),
                                   "judgements": sv.get("judgements")}
    for k in ("unit_check", "warnings"):
        if p.get(k):
            out[k] = p[k]
    return out


def slim_events(p: dict) -> dict:
    if not p:
        return {}
    keep = ("window_days", "window_count", "last_date", "last_title",
            "by_category", "attention_categories", "recent", "warnings")
    return {k: p[k] for k in keep if p.get(k)}


def slim_fin(p: dict) -> dict:
    """F1/T2 用得上的字段；不含推断值。"""
    if not p:
        return {}
    keep = ("report", "profitability", "growth", "solvency", "cash", "valuation", "basic", "warnings")
    out = {k: p[k] for k in keep if p.get(k)}
    if p.get("trend"):
        out["trend"] = p["trend"][-4:]
    return out


def build_prompt(seat: str, item: dict, card: dict, xsec: dict | None = None,
                 fin: dict | None = None, sent: dict | None = None,
                 events: dict | None = None, vol: dict | None = None) -> tuple[str, str]:
    role, focus = SEAT_SPEC[seat]
    system = (
        "你是数字军团投研席位 %s（%s），岗位：%s。%s\n"
        "硬规则：只用给定材料；材料不足时把缺的东西写进 evidence_missing，**不许编造数字或消息**；"
        "结论必须能被我复核。只输出 JSON，不要代码块、不要解释。"
        % (seat, card.get("cn_name") or seat, card.get("role_cn") or role, focus)
    )
    material = {
        "code": item.get("code"), "name": item.get("name"), "market": item.get("market"),
        "strategy_id": item.get("strategy_id"), "signal": item.get("signal"),
        "score": item.get("score"), "selection_reason": item.get("selection_reason"),
        "data_date": item.get("data_date"), "pool_date": item.get("pool_date"),
        "risk_flags": item.get("risk_flags"),
    }
    if xsec:
        material["xsec_profile"] = xsec
    if fin and seat in ("F1", "T2"):     # 基本面给 F1；T2 需要估值/财报做反证
        material["finance_profile"] = fin
    if sent and seat in ("N1", "T2"):    # 舆情给 N1；T2 也要看资金/关注度
        material["sentiment_profile"] = sent
    if events:                            # 公告对所有席位都相关（事件核验是共同前提）
        material["events_profile"] = events
    if vol and seat in ("T1", "T2"):     # 量能给多空双方（T1 一直喊缺这个）
        material["volume_profile"] = vol
    user = ("标的材料（ACAD1 池条目 + xsec 漏斗报告，均为原始字段）：\n%s\n\n"
            "请按此 JSON 结构输出你的结论：%s\n"
            "篇幅硬约束：points ≤ %d 条、risks ≤ %d 条、evidence_missing ≤ %d 条，"
            "每条 ≤ %d 字；超出会导致解析失败。"
            % (json.dumps(material, ensure_ascii=False), SCHEMA,
               MAX_POINTS, MAX_POINTS, MAX_POINTS, MAX_CHARS_PER_POINT))
    return system, user


def build_debate_prompt(seat: str, item: dict, card: dict, mine: dict, theirs: dict,
                        opponent: str, round_no: int, rounds: int, xsec: dict | None) -> tuple[str, str]:
    """辩论轮：把对方论据摆给对方，要求针对性反驳并可修正立场（对齐菜鸟 debate 节点）。"""
    role, focus = SEAT_SPEC[seat]
    system = (
        "你是数字军团投研席位 %s（%s），岗位：%s。%s\n"
        "现在是第 %d/%d 轮辩论：对手 %s 已给出如下结论。你必须**逐条针对性回应**——"
        "承认对方成立的点、指出你不认同的点及依据；允许据实修改自己的 stance，但不得为了『和稀泥』而改。\n"
        "硬规则：只用给定材料与对方论据；不许编造；只输出 JSON。"
        % (seat, card.get("cn_name") or seat, card.get("role_cn") or role, focus,
           round_no, rounds, opponent)
    )
    material = {
        "code": item.get("code"),
        "my_previous": mine,
        "opponent_previous": theirs,
        "xsec_profile": xsec or {},
    }
    user = ("辩论材料：\n%s\n\n请按此 JSON 结构输出本轮结论：%s\n"
            "篇幅硬约束：points ≤ %d 条、每条 ≤ %d 字。"
            % (json.dumps(material, ensure_ascii=False), SCHEMA, MAX_POINTS, MAX_CHARS_PER_POINT))
    return system, user


def _parse_json(text: str) -> dict | None:
    s = text.strip()
    if s.startswith("```"):
        s = s.split("```")[1] if "```" in s[3:] else s
        s = s.lstrip("json").strip()
    try:
        return json.loads(s)
    except ValueError:
        i, j = s.find("{"), s.rfind("}")
        if i >= 0 and j > i:
            try:
                return json.loads(s[i:j + 1])
            except ValueError:
                return None
        return None


TRANSIENT_MARKS = ("HTTP 0", "timeout", "Timeout", "Connection", "ConnectionError", "EOF")
# empty_reply 单独处理：它不是连接错误也不是 JSON 问题，但常由限流引起，值得重试 1 次
EMPTY_RETRIES = 1


def _is_transient(err: str) -> bool:
    """连接层抖动（不是内容问题）——这类要重试；`no_json` 属内容问题，重试无益。"""
    return any(m in str(err) for m in TRANSIENT_MARKS)


def _call(client, system: str, user: str, model: str, max_tokens: int,
          transport_retries: int = 3, backoff: float = 1.5) -> dict:
    """统一调用 + 三态判定。

    - `normal`：拿到可解析 JSON；
    - `degraded`：有输出但不可用（`no_json`）、或调用失败（`empty_reply`/连接错误）；
    - **连接类错误额外重试**（`transport_retries` 次，指数退避）——2026-11-16 实测
      `DeepSeek 调用失败（HTTP 0: ）` 会把整只标的四席全部打成 UNKNOWN，重跑即恢复，说明是抖动。
    """
    t0 = time.time()
    raw = ""
    err = ""
    attempts = 0
    for _ in range(2):                       # 内容层重试（空回复）
        attempts += 1
        try:
            full = getattr(client, "chat_full", None)
            msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
            if callable(full):
                data = full(msgs, model=model, temperature=judge_temp, max_tokens=max_tokens) or {}
                got = str(data.get("content") or "").strip()
            else:
                got = str(client.chat(msgs, model=model, temperature=judge_temp,
                                      max_tokens=max_tokens) or "").strip()
            if got:
                raw = got          # 非空才覆盖：重试拿到空串不能抹掉上次的截断证据
        except Exception as exc:  # noqa: BLE001
            err = "%s: %s" % (type(exc).__name__, str(exc)[:160])
        if raw and _parse_json(raw):
            break                            # 解析成功才停；有内容但不闭合允许再试一次
        if err and not _is_transient(err):
            break                            # 非连接类错误，重试空回复无意义

    # 空回复：既非连接错误也非解析失败，但常由限流引起 → 给 1 次机会（材料问题则白烧一次，可接受）
    if not raw and not err:
        err = "empty_reply"

    # 连接层错误：退避重试（empty_reply 只 1 次，其余按 transport_retries）
    if not raw and err and (_is_transient(err) or err == "empty_reply"):
        tries = EMPTY_RETRIES if err == "empty_reply" else transport_retries
        for i in range(tries):
            time.sleep(backoff * (2 ** i))
            attempts += 1
            try:
                full = getattr(client, "chat_full", None)
                msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
                if callable(full):
                    data = full(msgs, model=model, temperature=judge_temp, max_tokens=max_tokens) or {}
                    raw = str(data.get("content") or "").strip()
                else:
                    raw = str(client.chat(msgs, model=model, temperature=judge_temp,
                                          max_tokens=max_tokens) or "").strip()
                if raw:
                    err = ""
                    break
            except Exception as exc:  # noqa: BLE001
                err = "%s: %s" % (type(exc).__name__, str(exc)[:160])

    parsed = _parse_json(raw)
    mode = MODE_NORMAL if parsed else MODE_DEGRADED
    out = {"ok": bool(parsed), "mode": mode, "elapsed_ms": int((time.time() - t0) * 1000),
           "raw_head": raw[:200], "result": parsed, "attempts": attempts,
           "error": err or ("" if parsed else ("no_json" if raw else "empty_reply"))}
    if out["ok"] and attempts > 2:
        out["recovered_by_retry"] = True
    return out


def ask_seat(client, seat: str, item: dict, card: dict, model: str, max_tokens: int,
             xsec: dict | None = None, fin: dict | None = None,
             sent: dict | None = None, events: dict | None = None,
             vol: dict | None = None) -> dict:
    system, user = build_prompt(seat, item, card, xsec, fin, sent, events, vol)
    out = _call(client, system, user, model, max_tokens)
    out["seat"] = seat
    out["phase"] = "open"
    return out


def should_debate(t1_stance: str, t2_stance: str, rounds: int) -> bool:
    """辩论触发条件：轮数>0 且 T1/T2 立场正好相反（bull vs bear）。

    同向（如都 bull）或任一方 unknown/neutral 时不辩——避免无意义成本（每轮每只多 2 次调用）。
    """
    return rounds > 0 and {str(t1_stance), str(t2_stance)} == {"bull", "bear"}


# 空头论据类型词表（用于把「基本面差」与「价格已坏」区分开）
# technical 只收「价格结构已坏」的表述：破位/跌破/新低/放量下跌/背离/失守。
# 刻意不收「缩量」「成交量」「支撑」「形态」「止损」——那些多是"缺证据"的说法，不是"已破位"。
SHORT_KW = {
    "valuation": ("PE", "PB", "PS", "估值", "净利率", "毛利", "利润", "ROE",
                  "现金流", "OCF", "营收", "增长", "业绩", "计提", "亏损"),
    "technical": ("破位", "跌破", "新低", "放量下跌", "顶背离", "底背离",
                  "价格背离", "下穿", "失守", "均线下方"),
    "flow": ("资金", "主力", "净流出", "净流入", "筹码", "户数", "换手", "减持"),
}


_NEG_PREFIX = ("无", "未", "缺", "没有", "未见", "不足", "尚未")


def _hit_positive(text: str, kw: str) -> bool:
    """关键词命中且**不是否定语境**（"无破位证据"不能算作技术型空头依据）。"""
    start = 0
    while True:
        i = text.find(kw, start)
        if i < 0:
            return False
        pre = text[max(0, i - 4):i]
        if not any(n in pre for n in _NEG_PREFIX):
            return True
        start = i + len(kw)


def short_types(res: dict) -> set[str]:
    """从席位已给出的论据文本判断它的「空头类型」（不改 prompt，纯文本归类）。

    动机：`bear≥2 → SELL` 把「估值太贵」和「价格破位」合并成同一票，导致
    `301081`/`688777` 这种「基本面空但无破位」被规则判 STRONG_SELL、由决胜席拉回 HOLD。
    """
    r = (res or {}).get("result") or {}
    text = " ".join([str(r.get("verdict") or "")] + [str(x) for x in (r.get("points") or [])]
                    + [str(x) for x in (r.get("risks") or [])])
    return {k for k, kws in SHORT_KW.items()
            if any(_hit_positive(text, w) for w in kws)}


def decide_final_level(level: str, seats: dict,
                       sell_policy: str = "technical") -> tuple[str, str]:
    """规则层再收一道：SELL 的依据要多严，由 `sell_policy` 决定。

    - `technical`（保守，默认）：SELL 必须至少有一条「技术型」空头依据
      （破位/跌破/新低/放量下跌…）——只有估值/资金偏空时，正确结论是「不买」而非「卖出」。
    - `valuation`（激进）：只要空头里有估值或资金型依据即可 SELL，不要求价格已破位
      （适合"基本面烂就该离场"的口径）。
    """
    if level not in ("SELL", "STRONG_SELL"):
        return level, ""
    bears = {k: v for k, v in seats.items()
             if (v or {}).get("ok") and _stance(v) == "bear"}
    types = set()
    for k, v in bears.items():
        types |= short_types(v)
    if sell_policy == "valuation":
        if types & {"valuation", "flow", "technical"}:
            return level, ""
        return "HOLD", "空头依据未识别出类型（%s）→ 降为 HOLD" % "、".join(sorted(bears))
    if "technical" in types:
        return level, ""
    detail = "、".join("%s=%s" % (k, "/".join(sorted(short_types(v))) or "未识别")
                       for k, v in bears.items())
    return "HOLD", "空头依据缺技术面（%s）→ 仅构成'不买'，不足以'卖出'" % detail


def should_finalize(bull: int, bear: int) -> bool:
    """何时启用决胜席：四席里同时存在看多与看空（真对立），否则规则已能定。

    背景：T2 恒 bear 使 `bear>=2 → SELL` 实际由 F1 一票决定，`BUY` 永不成立；
    对齐菜鸟的 final_decision 节点，在多空对立时由决胜席拍板，而不是靠票数门槛。
    """
    return bull >= 1 and bear >= 1


def _seat_brief_for_final(seats: dict) -> dict:
    """给决胜席看：每席立场 + 论据 + 缺失。不塞原始长文，只给可判断的要点。"""
    out = {}
    for k in SEATS:
        r = (seats.get(k) or {}).get("result") or {}
        out[k] = {"stance": r.get("stance"), "confidence": r.get("confidence"),
                  "points": (r.get("points") or [])[:4],
                  "risks": (r.get("risks") or [])[:3],
                  "evidence_missing": (r.get("evidence_missing") or [])[:3],
                  "verdict": str(r.get("verdict") or "")[:160]}
    return out


def run_final_decision(client, item: dict, seats: dict, debate: dict | None,
                       xsec: dict | None, fin: dict | None, sent: dict | None,
                       model: str, max_tokens: int) -> dict:
    """决胜席：在多空对立时给出最终五档，必须指出决定性证据与被否定的论据。"""
    system = (
        "你是数字军团**最终决策席（FD）**。四位研究员已给出结论，现在由你拍板。\n"
        "硬规则：\n"
        "1) 必须选出一个档位（STRONG_BUY/BUY/HOLD/SELL/STRONG_SELL），**不允许 unknown**；\n"
        "2) 必须指出「决定性证据」——是哪一方哪条材料真正左右了结论；\n"
        "3) 必须指出「被否定的论据」——你为什么不采纳对方的核心论点；\n"
        "4) 只用给定材料，不许编造；只输出 JSON。"
    )
    material = {
        "code": item.get("code"), "name": item.get("name"),
        "seats": _seat_brief_for_final(seats),
        "debate": (debate or {}).get("rounds") or [],
        "xsec_profile": xsec or {},
        "finance_profile": fin or {},
        "sentiment_profile": sent or {},
    }
    user = ("四席结论与辩论纪要：\n%s\n\n请按此 JSON 输出最终决策：%s\n"
            "篇幅硬约束：decisive_evidence ≤ 3 条、rejected_arguments ≤ 3 条，每条 ≤ 80 字。"
            % (json.dumps(material, ensure_ascii=False), FINAL_SCHEMA))
    out = _call(client, system, user, model, max_tokens)
    out["seat"] = FINAL_SEAT
    out["phase"] = "final"
    return out


def _stance(res: dict) -> str:
    r = (res or {}).get("result") or {}
    return str(r.get("stance") or "unknown")


judge_temp = 0.0            # 判断类任务：同一材料两次跑结论应一致（原 0.2 实测会抖动）
SIMILARITY_THRESHOLD = 0.8   # 与菜鸟 DebateSimilarityDetector 同阈值：>0.8 视为复述，提前终止


def _tokens(text: str) -> list[str]:
    """切词：英文/数字取 ≥4 字符的词 + 中文取 2-gram（与菜鸟检测器同口径）。"""
    s = str(text or "")
    en = re.findall(r"[A-Za-z0-9]{4,}", s)
    zh_chars = [c for c in s if "\u4e00" <= c <= "\u9fff"]
    zh = [zh_chars[i] + zh_chars[i + 1] for i in range(len(zh_chars) - 1)]
    return en + zh


def similarity(a: str, b: str) -> float:
    """词频余弦相似度。0=完全不同，1=完全一致。"""
    ta, tb = Counter(_tokens(a)), Counter(_tokens(b))
    if not ta or not tb:
        return 0.0
    common = set(ta) & set(tb)
    num = sum(ta[k] * tb[k] for k in common)
    den = (sum(v * v for v in ta.values()) ** 0.5) * (sum(v * v for v in tb.values()) ** 0.5)
    return round(num / den, 4) if den else 0.0


def _round_text(res: dict) -> str:
    """把一轮的立场与论据拼成可比文本。"""
    r = (res or {}).get("result") or {}
    parts = [str(r.get("stance") or ""), str(r.get("verdict") or "")]
    parts += [str(x) for x in (r.get("points") or [])]
    parts += [str(x) for x in (r.get("risks") or [])]
    return " ".join(parts)


def run_debate(client, item: dict, cards: dict, seats: dict, xsec: dict | None,
               model: str, max_tokens: int, rounds: int = 2) -> dict:
    """T1↔T2 互辩。返回 {rounds:[{round, a, b}], final:{T1,T2}, changed, terminated}。

    **相似度终止**（对齐菜鸟 `DebateSimilarityDetector`）：若某一轮任一方与上一轮
    相似度 > 0.8，说明只是复述，本轮丢弃并终止——否则固定跑满轮数等于白烧一半调用。
    2026-11-17 实测 001228 的轮 2 几乎复述轮 1（双方都只加了"我接受…但"）。
    """
    a, b = DEBATE_PAIR
    log_rounds = []
    changed = False
    terminated = {"early": False, "at_round": None, "reason": "", "max_similarity": 0.0}
    cur = {a: seats[a], b: seats[b]}
    prev_text = {a: _round_text(seats[a]), b: _round_text(seats[b])}   # 首轮的"上一轮"=开场陈述
    for r in range(1, rounds + 1):
        new = {}
        for me, opp in ((a, b), (b, a)):
            mine = (cur[me].get("result") or {})
            theirs = (cur[opp].get("result") or {})
            system, user = build_debate_prompt(me, item, cards.get(me) or {}, mine, theirs,
                                               opp, r, rounds, xsec)
            got = _call(client, system, user, model, max_tokens)
            got["seat"] = me
            got["phase"] = "debate_r%d" % r
            new[me] = got
            log("    %s %s 轮%d stance=%s ok=%s" % (item.get("code"), me, r,
                                                    _stance(got), got["ok"]))

        # 相似度检测：任一方本轮 vs 上一轮 > 阈值 → 复述，丢弃本轮并终止
        sims = {}
        for seat in (a, b):
            if new[seat]["ok"]:
                sims[seat] = similarity(_round_text(new[seat]), prev_text[seat])
        if sims:
            worst = max(sims, key=lambda k: sims[k])
            terminated["max_similarity"] = sims[worst]
            if sims[worst] >= SIMILARITY_THRESHOLD:
                terminated.update({"early": True, "at_round": r,
                                   "reason": "%s 与上一轮相似度 %.2f ≥ %.1f，判为复述"
                                             % (worst, sims[worst], SIMILARITY_THRESHOLD)})
                log("    %s 轮%d 提前终止：%s（本轮不计入）"
                    % (item.get("code"), r, terminated["reason"]))
                break

        if _stance(new[a]) != _stance(cur[a]) or _stance(new[b]) != _stance(cur[b]):
            changed = True
        log_rounds.append({"round": r,
                           a: {"stance": _stance(new[a]), "verdict": ((new[a].get("result") or {}).get("verdict") or "")[:200],
                               "ok": new[a]["ok"], "mode": new[a]["mode"],
                               "similarity": sims.get(a)},
                           b: {"stance": _stance(new[b]), "verdict": ((new[b].get("result") or {}).get("verdict") or "")[:200],
                               "ok": new[b]["ok"], "mode": new[b]["mode"],
                               "similarity": sims.get(b)}})
        for seat in (a, b):
            if new[seat]["ok"]:
                prev_text[seat] = _round_text(new[seat])
        cur = {a: new[a] if new[a]["ok"] else cur[a],
               b: new[b] if new[b]["ok"] else cur[b]}
    return {"rounds": log_rounds, "final": cur, "changed": changed, "terminated": terminated}


def _risk_level(bull: int, bear: int, unk: int, degraded: int) -> str:
    """风险等级：空头占优或席位大面积降级 → HIGH；分歧/部分未知 → MEDIUM；其余 LOW。"""
    if bear >= 2 or degraded >= 2:
        return "HIGH"
    if bear >= 1 or unk >= 2 or degraded == 1:
        return "MEDIUM"
    return "LOW"


BUY_RULES = ("strict", "evidence")   # BUY 判定口径（2026-11-17 可选化，默认 strict=现状）


def _buy_signal(bull: int, bear: int, stances: dict, buy_rule: str) -> tuple[bool, str]:
    """BUY 是否成立。两档口径，默认 strict 与历史行为逐字一致。

    - `strict`（默认，等于 2026-11-16 以来的现状）：`bull >= 2 and bear == 0`。
    - `evidence`（2026-11-17 新增，待老田评估）：`bull >= 2 and bear <= 1 and F1 明确在场`。
      允许一席反对，但要求**基本面席不站在空头**——F1 的空头证据（财报/估值/现金流）通常最硬。
      **F1 必须明确表态**（stance ∈ {bull, neutral}）：`unknown`／降级一律不放行。
      理由是回到 t7 的教训：`bear == 0` 那次假 BUY 就是「T2 降级 → bear=0 → 误判无空头反对」，
      本质是**因缺席而买入**；F1 降级若按 `unknown != "bear"` 放行，是同一个病。

    为什么加这一档：四席产出里 T2 的岗位设定就是专职找反对证据，`bear == 0` 被结构性破坏，
    24 份真实产出该条件命中 0/24，BUY 实际上不可能出现（详见 docs/ops/2026-11-16_投研派活器_v1.md
    第四十一节）。改默认要老田拍板，所以先做成开关。
    """
    if buy_rule not in BUY_RULES:
        raise ValueError("buy_rule 只能是 %s，收到 %r" % ("/".join(BUY_RULES), buy_rule))
    if bull < 2:
        return False, ""
    if buy_rule == "strict":
        return (bear == 0), ""
    f1 = stances.get("F1") or "unknown"
    return (bear <= 1 and f1 in ("bull", "neutral")), f1


def should_skip_final(bull: int, bear: int, buy_rule: str, evidence_skip_final: bool) -> bool:
    """是否跳过决胜席（方案 A 的开关，2026-11-17，默认 off）。

    仅当**同时**满足：`--buy-rule evidence` + `--evidence-skip-final` + `bull >= 2 且 bear <= 1`。
    含义：多空比已经明确偏多、只允许一席反对时，不必再让决胜席接管改判——把定档交回规则层。
    默认关闭，因此不影响现有语义；它只是给产品侧一个可测量的选项，不是新的默认行为。
    """
    if not evidence_skip_final or buy_rule != "evidence":
        return False
    return bull >= 2 and bear <= 1


def summarize(code: str, seats: dict, debate: dict | None = None,
              final: dict | None = None, sell_policy: str = "technical",
              buy_rule: str = "strict") -> dict:
    """汇总为菜鸟式契约：五档 + 0-100 + risk_level + time_horizon。

    target_price 无可靠来源 → 一律 null 并注明（不编造）。
    `buy_rule` 决定 BUY 档的触发口径（strict=现状 / evidence=允许一席反对且 F1≠bear），
    实际生效值会写回 `summary.buy_rule`，便于追溯每份产出用的是哪档。
    """
    got = {k: v for k, v in seats.items() if v.get("ok") and isinstance(v.get("result"), dict)}
    degraded = [k for k, v in seats.items() if v.get("mode") == MODE_DEGRADED]
    stances = {k: _stance(v) for k, v in got.items()}
    confs = []
    for v in got.values():
        try:
            c = float((v.get("result") or {}).get("confidence") or 0)
        except (TypeError, ValueError):
            c = 0.0
        confs.append(c if c > 1 else c * 100)      # 席位给 0-1，统一到 0-100
    bull = sum(1 for s in stances.values() if s == "bull")
    bear = sum(1 for s in stances.values() if s == "bear")
    neu = sum(1 for s in stances.values() if s == "neutral")
    unk = sum(1 for s in stances.values() if s == "unknown")
    avg = round(sum(confs) / len(confs), 1) if confs else 0.0

    if not got:
        level, conf, why = "UNKNOWN", 0.0, "四席位均未产出可用结论"
    elif bear >= 2:
        level = "STRONG_SELL" if (bear >= 3 or avg >= 60) else "SELL"
        conf, why = round(avg * 0.8, 1), "空头证据占多数（%d 席看空）" % bear
    elif _buy_signal(bull, bear, stances, buy_rule)[0]:
        f1_stance = stances.get("F1") or "unknown"
        level = "STRONG_BUY" if (bull >= 3 and avg >= 60) else "BUY"
        conf = avg
        if buy_rule == "strict":
            why = "多头证据成立且无空头反对（%d 席看多）" % bull
        else:
            why = ("按 evidence 规则：bull %d、bear %d、F1=%s；多头证据成立（允许一席反对，"
                   "基本面席未站空头）" % (bull, bear, f1_stance))
    else:
        level, conf = "HOLD", round(avg * 0.9, 1)
        f1_stance = stances.get("F1") or "unknown"
        if buy_rule == "evidence" and bull >= 2 and bear <= 1 and f1_stance not in ("bull", "neutral"):
            why = ("按 evidence 规则：bull %d、bear %d、F1=%s —— F1 未表态，不满足 evidence 前提"
                   "（缺席不等于不反对）" % (bull, bear, f1_stance))
        elif bull and bear:
            why = "多空对立（多%d/空%d）" % (bull, bear)
        elif bull or bear:
            why = "单边有立场但反方无证据（多%d/空%d/中%d/未%d）" % (bull, bear, neu, unk)
        elif neu:
            why = "四席均中性，无方向（中%d/未%d）" % (neu, unk)
        else:
            why = "四席均无立场（证据不足；降级 %d 席）" % len(degraded)

    horizon = "SHORT" if level in ("BUY", "STRONG_BUY", "SELL", "STRONG_SELL") else "MEDIUM"
    # 粒度收口：SELL 必须有技术型空头依据（只有估值/资金偏空 → 应为「不买」而非「卖出」）
    rule_level_before = None
    level_before_granularity = level
    level, short_note = decide_final_level(level, seats, sell_policy)
    if short_note:
        rule_level_before = level_before_granularity
        why = short_note
    # 关键席位降级保护（2026-11-16 实测踩到）：T2 降级时 `bear=0` 会被误读成"无空头反对"，
    # 从而抖动出假 BUY（603596.SH 就是这么出的）。关键席位缺席时不许出方向性结论。
    downgraded = [k for k in DEBATE_PAIR
                  if (seats.get(k) or {}).get("mode") == MODE_DEGRADED]
    if downgraded and level in ("BUY", "STRONG_BUY", "SELL", "STRONG_SELL"):
        rule_level_before = level
        level = "HOLD"
        why = "关键席位降级（%s）不足以定方向 → 由 %s 降为 HOLD" % ("/".join(downgraded), rule_level_before)

    out = {
        "recommendation_level": level,
        "confidence_score": conf,                      # 0-100
        "risk_level": _risk_level(bull, bear, unk, len(degraded)),
        "time_horizon": horizon,
        "target_price_min": None,                      # 无可靠来源，留空不编造
        "target_price_max": None,
        "target_price_note": "缺行情/估值模型输出，按规则留空",
        "rationale": why,
        "stances": stances,
        "stance_counts": {"bull": bull, "bear": bear, "neutral": neu, "unknown": unk},
        "seats_ok": len(got), "seats_degraded": len(degraded), "seats_total": len(SEATS),
        "debated": bool(debate and debate.get("rounds")),
        "debate_changed": bool(debate and debate.get("changed")),
        "decided_by": "rule",
    }
    if rule_level_before:
        out["rule_level_downgraded"] = rule_level_before
        out["downgrade_reason"] = why
    # 决胜席有效时覆盖规则结论（保留 rule_* 以便随时对比）
    fr = (final or {}).get("result") or {}
    if (final or {}).get("ok") and fr.get("decision_level"):
        lvl = str(fr["decision_level"])
        if lvl in ("STRONG_BUY", "BUY", "HOLD", "SELL", "STRONG_SELL"):
            # 口径必须全程一致：决胜席给的 SELL 也要过同一道粒度检查，
            # 否则 `--sell-policy technical` 会被裁决者绕过（用户以为切了口径却影响不到最终档）。
            if lvl in ("SELL", "STRONG_SELL"):
                lvl_checked, note = decide_final_level(lvl, seats, sell_policy)
                if lvl_checked != lvl:
                    out_final_policy = {"final_level_before_policy": lvl,
                                        "final_policy_note": note}
                else:
                    out_final_policy = {}
                lvl = lvl_checked
            else:
                out_final_policy = {}
            out["rule_level"] = level
            out["rule_confidence"] = conf
            out["recommendation_level"] = lvl
            try:
                f_conf = float(fr.get("confidence") or 0)
                out["confidence_score"] = round(f_conf if f_conf > 1 else f_conf * 100, 1)
            except (TypeError, ValueError):
                pass
            out["rationale"] = "决胜席：%s" % str(fr.get("rationale") or "")[:200]
            out["decided_by"] = "final_seat"
            out["decisive_evidence"] = (fr.get("decisive_evidence") or [])[:3]
            out["rejected_arguments"] = (fr.get("rejected_arguments") or [])[:3]
            if out_final_policy:
                out.update(out_final_policy)
                out["rationale"] += "｜口径收口：%s" % out_final_policy["final_policy_note"]
            if lvl in ("SELL", "STRONG_SELL") and out["risk_level"] == "LOW":
                out["risk_level"] = "MEDIUM"
    elif final:
        out["final_seat_status"] = (final or {}).get("mode") or "degraded"
    out["sell_policy"] = sell_policy
    out["buy_rule"] = buy_rule
    return out


def upsert_index(row: dict) -> None:
    key = (row["code"], row.get("run_date") or row["pool_date"])
    rows = {}
    if INDEX.is_file():
        for line in INDEX.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            rows[(r.get("code"), r.get("run_date") or r.get("pool_date"))] = r
    rows[key] = row
    INDEX.parent.mkdir(parents=True, exist_ok=True)
    with INDEX.open("w", encoding="utf-8") as fh:
        for k in sorted(rows):
            fh.write(json.dumps(rows[k], ensure_ascii=False) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="投研派活：池内标的 → 四席位 → 辩论 → 结构化结果")
    ap.add_argument("--pool-date", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--model", default="deepseek-flash")
    ap.add_argument("--max-tokens", type=int, default=6000)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--no-xsec", action="store_true")
    ap.add_argument("--no-fin", action="store_true", help="不附带财务画像")
    ap.add_argument("--no-sent", action="store_true", help="不附带舆情画像")
    ap.add_argument("--no-final", action="store_true", help="不启用决胜席（只用票数规则）")
    ap.add_argument("--no-events", action="store_true", help="不附带公告事件")
    ap.add_argument("--no-vol", action="store_true", help="不附带量能画像")
    ap.add_argument("--risk", action="store_true",
                    help="对方向性结论(BUY/SELL)追加风控三席，产出交易计划")
    ap.add_argument("--sell-policy", choices=("technical", "valuation"), default="technical",
                    help="SELL 依据口径：technical=需技术面破位（默认，保守）；valuation=估值/资金偏空即可")
    ap.add_argument("--buy-rule", choices=BUY_RULES, default="strict",
                    help="BUY 判定口径：strict=需零空头（默认，等于现状）；"
                         "evidence=允许一席反对且 F1 明确非空头（待评估，改了默认前先用它试跑）")
    ap.add_argument("--evidence-skip-final", action="store_true",
                    help="方案 A（默认 off）：evidence 档下若 bull>=2 且 bear<=1 则跳过决胜席，"
                         "由规则层直接定档。仅用于对比评估，不改默认语义")
    ap.add_argument("--debate-rounds", type=int, default=2, help="T1↔T2 互辩轮数（0=不辩）")
    args = ap.parse_args(argv)

    pool = fetch_pool()
    day = args.pool_date or str(pool.get("pool_date") or "")
    items = [x for x in (pool.get("items") or [])
             if str(x.get("market") or "").upper() == "CN"]
    if args.only:
        want = {c.strip() for c in args.only.split(",") if c.strip()}
        items = [x for x in items if str(x.get("code")) in want]
    if args.limit:
        items = items[: args.limit]
    log("POOL day=%s CN=%d source_mode=%s debate_rounds=%d"
        % (day, len(items), pool.get("source_mode"), args.debate_rounds))
    if day != dt.date.today().isoformat():
        log("NOTE 池日期 %s ≠ 今天 %s：产出将写入 research/%s 并覆盖该池日期的旧分析"
            % (day, dt.date.today().isoformat(), day.replace("-", "")))
    if not items:
        # 池为空 ≠ 成功。返回 2 让计划任务的 Last Result 与 dispatch_status 都能看出异常：
        # 「无事可做」和「做完了」在运维上是两回事（2026-11-17 修静默空跑）。
        log("NO_ITEMS 池内无可处理标的（池日期 %s，CN 0 只）——这不是成功，退出码 2" % day)
        return 2

    cards = (load_cards().get("agents") or {})
    if args.dry_run:
        system, user = build_prompt("T1", items[0], cards.get("T1") or {})
        log("DRY_RUN 首个工单（%s）\n--- system ---\n%s\n--- user ---\n%s" % (items[0]["code"], system, user))
        return 0

    client = _client()
    run_day = dt.date.today().isoformat()
    out_dir = OUT_ROOT / run_day.replace("-", "")   # 按运行日归档，避免池日期不变时反复覆盖同一目录
    out_dir.mkdir(parents=True, exist_ok=True)
    ok_n = 0
    for item in items:
        code = str(item.get("code"))
        xs = {} if args.no_xsec else slim_xsec(xsec_profile(code))
        fin = {} if args.no_fin else slim_fin(finance_profile(code))
        sent = {} if args.no_sent else slim_sent(sentiment_profile(code))
        ev = {} if args.no_events else slim_events(events_profile(code))
        vl = {} if args.no_vol else slim_vol(volume_profile(code))
        if vl:
            log("  %s volume 量比=%s 结构=%s" % (code,
                (vl.get("daily") or {}).get("vol_ratio_20"),
                (vl.get("daily") or {}).get("volume_price")))
        if ev:
            log("  %s events 近%d天%d条 last=%s" % (code, ev.get("window_days"),
                ev.get("window_count") or 0, ev.get("last_date")))
        if sent:
            log("  %s sentiment qa=%s holders=%s" % (code,
                (sent.get("qa") or {}).get("window_qa"),
                (sent.get("holders") or {}).get("holder_num")))
        if fin:
            log("  %s finance roe=%s margin=%s" % (code,
                (fin.get("profitability") or {}).get("roe"),
                (fin.get("profitability") or {}).get("net_margin")))
        if xs:
            log("  %s xsec primary=%s ops_hit=%s" % (code, xs.get("primary"),
                {k: v for k, v in (xs.get("ops_hit") or {}).items() if v}))
        seats = {}
        for seat in SEATS:
            r = ask_seat(client, seat, item, cards.get(seat) or {}, args.model, args.max_tokens, xs, fin, sent, ev, vl)
            seats[seat] = r
            log("  %s %s ok=%s mode=%s %sms %s" % (code, seat, r["ok"], r["mode"], r["elapsed_ms"],
                                                   (r["result"] or {}).get("verdict", "")[:50]))

        debate = None
        sa, sb = _stance(seats.get("T1")), _stance(seats.get("T2"))
        if should_debate(sa, sb, args.debate_rounds):
            log("  %s 立场对立(T1=%s/T2=%s) → 辩论 %d 轮" % (code, sa, sb, args.debate_rounds))
            debate = run_debate(client, item, cards, seats, xs, args.model,
                                args.max_tokens, args.debate_rounds)
            for k, v in debate["final"].items():
                seats[k] = v
            log("  %s 辩论后 T1=%s T2=%s 改变=%s"
                % (code, _stance(debate["final"].get("T1")), _stance(debate["final"].get("T2")),
                   debate["changed"]))

        final = None
        cnt = {"bull": sum(1 for v in seats.values() if _stance(v) == "bull"),
               "bear": sum(1 for v in seats.values() if _stance(v) == "bear")}
        skip_final = should_skip_final(cnt["bull"], cnt["bear"], args.buy_rule,
                                       args.evidence_skip_final)
        if skip_final:
            log("  %s 多空比偏多(多%d/空%d) 且 --evidence-skip-final → 跳过决胜席，交由规则层定档"
                % (code, cnt["bull"], cnt["bear"]))
        elif not args.no_final and should_finalize(cnt["bull"], cnt["bear"]):
            log("  %s 多空对立(多%d/空%d) → 决胜席拍板" % (code, cnt["bull"], cnt["bear"]))
            final = run_final_decision(client, item, seats, debate, xs, fin, sent,
                                       args.model, args.max_tokens)
            fr = (final.get("result") or {})
            log("  %s 决胜席 -> %s conf=%s ok=%s | %s" % (code, fr.get("decision_level"),
                fr.get("confidence"), final.get("ok"), str(fr.get("rationale"))[:70]))

        summary = summarize(code, seats, debate, final, args.sell_policy, args.buy_rule)
        # 风控三席：只对方向性结论跑（HOLD/UNKNOWN 无仓位可给，跑也是 0）
        if args.risk and summary["recommendation_level"] in ("BUY", "STRONG_BUY", "SELL", "STRONG_SELL"):
            try:
                import risk_panel as _rp
                rpres = _rp.panel(client, item, summary["recommendation_level"], seats,
                                  final.get("result") if final else None, xs, fin, vl,
                                  args.model, args.max_tokens)
                summary["risk_plan"] = rpres["plan"]
                summary["risk_seats"] = {k: {"ok": v.get("ok"), "mode": v.get("mode"),
                                              "result": v.get("result")}
                                          for k, v in rpres["seats"].items()}
                pl = rpres["plan"]
                log("  %s 风控 -> 仓位 %s%% 风险预算 %s%% 止损 %s%s"
                    % (code, pl.get("position_pct"), pl.get("risk_per_trade_pct"),
                       pl.get("stop_loss"), (" | " + pl["note"]) if pl.get("note") else ""))
            except Exception as exc:  # noqa: BLE001
                log("  %s 风控失败：%s: %s" % (code, type(exc).__name__, str(exc)[:80]))
                summary["risk_plan"] = {"available": False, "reason": type(exc).__name__}
        modes = {"normal": 0, "degraded": 0, "debate": 0}
        for v in seats.values():
            modes[v.get("mode") or "normal"] = modes.get(v.get("mode"), 0) + 1
        doc = {"schema": "research_dispatch/v2", "code": code, "name": item.get("name"),
               "pool_date": day, "data_date": item.get("data_date"),
               # 顶层 volume 键：日报第六节用它算全市场量比中位数与 gap_up 命中
               # （此前只把 slim_vol 喂给席位，没落进产出，导致日报「未附带量能数据」）
               "volume": ({"presented": True,
                           # close/low20/high20 是 Trader 层排分批价位与止损跟踪的锚，必须落盘
                           "close": (vl.get("daily") or {}).get("close"),
                           "low20": (vl.get("daily") or {}).get("low20"),
                           "high20": (vl.get("daily") or {}).get("high20"),
                           "vol_ratio_20": (vl.get("daily") or {}).get("vol_ratio_20"),
                           "volume_price": (vl.get("daily") or {}).get("volume_price"),
                           "gap_up": (vl.get("daily") or {}).get("gap_up"),
                           "gap_up_pct": (vl.get("daily") or {}).get("gap_up_pct"),
                           "open30_share": (vl.get("intraday") or {}).get("open30_share"),
                           "close30_share": (vl.get("intraday") or {}).get("close30_share")}
                          if vl else {"presented": False}),
               "seats": seats, "debate_log": (debate or {}).get("rounds"),
               "debate_terminated": (debate or {}).get("terminated"),
               "final_decision": (final or {}).get("result"),
               # 方案 A 的留痕：跳过决胜席时写清原因与当时的多空票数，便于事后复算
               "final_skipped": ({"reason": "--evidence-skip-final：bull>=2 且 bear<=1，交规则层定档",
                                  "bull": cnt["bull"], "bear": cnt["bear"]}
                                 if skip_final else None),
               "summary": summary, "modes": modes,
               "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
               "run_date": dt.date.today().isoformat(),
               "pool_date_note": (None if day == dt.date.today().isoformat()
                                   else "池日期 %s 与运行日不同：本次覆盖该池日期的分析" % day),
               "model": args.model, "paper_only": True, "not_a_trade": True,
               "source_note": "ACAD1 池条目 + xsec 漏斗 + 四席位（含辩论）；不写 PG、不构成交易指令"}
        path = out_dir / ("%s.json" % code)
        path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        upsert_index({"code": code, "pool_date": day,
                      "run_date": dt.date.today().isoformat(),
                      "recommendation": summary["recommendation_level"],
                      "confidence": summary["confidence_score"],
                      "risk_level": summary["risk_level"],
                      "seats_ok": summary["seats_ok"],
                      "seats_degraded": summary["seats_degraded"],
                      "file": str(path.relative_to(REPO))})
        log("  -> %s %s conf=%.1f risk=%s ok=%d/4 degraded=%d%s"
            % (code, summary["recommendation_level"], summary["confidence_score"],
               summary["risk_level"], summary["seats_ok"], summary["seats_degraded"],
               " 辩论过" if summary["debated"] else ""))
        ok_n += 1 if summary["seats_ok"] else 0

    log("SUMMARY processed=%d seats_productive=%d out=%s" % (len(items), ok_n, out_dir))
    # 池是动态的：同一 pool_date 下成分会变。目录里可能残留已出池标的的旧分析。
    # 只报告不删除（删除属破坏性操作，需人工确认）。
    try:
        want = {str(x.get("code")) for x in items}
        stale = sorted(p.stem for p in out_dir.glob("*.json") if p.stem not in want)
        if stale:
            log("STALE 目录内有 %d 个标的已不在当前池中（未删除，需人工确认）：%s"
                % (len(stale), ",".join(stale[:8]) + ("…" if len(stale) > 8 else "")))
    except OSError:
        pass
    return 0 if ok_n == len(items) else 1


if __name__ == "__main__":
    raise SystemExit(main())
