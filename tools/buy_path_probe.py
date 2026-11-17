# -*- coding: utf-8 -*-
"""tools/buy_path_probe.py — BUY 路径探针（2026-11-17 WO-BUY-PATH-PROBE）

## 为什么要有它

投研链至今 24 次判断（12 只 × 2 天）**一次 BUY 都没出过**。这意味着「买入路径」
是**从未被执行过的代码分支**：决胜席给 BUY 时怎么汇总、风控三席在有仓位时怎么算、
日报结论表的仓位/止损列怎么写，全都只有纸面逻辑。

本探针用**合成输入**驱动真实函数，把这条分支跑一遍并逐环断言。被测函数一个都不 mock：

    research_dispatch.summarize()   —— 档位汇总
    risk_panel.panel()              —— 三席风控（内部真跑 _call / build_prompt / reconcile）
    risk_panel.reconcile()          —— 折中口径
    daily_report.collect_day()      —— 采集
    daily_report.render_markdown()  —— 六节渲染

唯一被替换的是 **LLM 传输层**（`client` 是可注入依赖）：默认用确定性桩返回
符合 schema 的三席 JSON，保证离线可复现；`--live` 才走 `research_dispatch._client()`
真实联网跑三席。

## 硬约束（遵守）

- 只读生产数据；合成样本、日报全部写 `--workdir`（默认 `tmp/buy_path_probe/`，已被 .gitignore 忽略）
- **不写入 `agent_platform/data/research/**`**
- 不改 research_dispatch.py / risk_panel.py / daily_report.py；发现问题只记录，由 captain 决定

    python -X utf8 tools/buy_path_probe.py              # 合成 BUY 路径逐环断言
    python -X utf8 tools/buy_path_probe.py --dry-run    # 扫真实产出，确认 BUY 未触发
    python -X utf8 tools/buy_path_probe.py --json       # 机器可读结果
    python -X utf8 tools/buy_path_probe.py --live       # 三席改用真实 LLM（联网、耗 token）
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

import research_dispatch as rd      # noqa: E402
import risk_panel as rp             # noqa: E402
import daily_report as dr           # noqa: E402

PROBE_CODE = "900001.SZ"            # 合成代码：真实池里不存在，避免与生产数据混淆
PROBE_NAME = "合成-买入路径"
PROBE_DAY = "2026-11-17"
CLOSE = 10.0                        # 合成收盘价，用于验算仓位公式

CHECKS: list[dict] = []
FINDINGS: list[dict] = []
INTERCEPTED: list[dict] = []       # 探针提出、已由护栏修复的断点


# --------------------------------------------------------------------------- #
# 记录器
# --------------------------------------------------------------------------- #
def check(ring: str, cid: str, ok: bool, detail: str, evidence: str = "") -> bool:
    CHECKS.append({"ring": ring, "id": cid, "ok": bool(ok),
                   "detail": detail, "evidence": evidence})
    return bool(ok)


def finding(fid: str, ring: str, severity: str, what: str, evidence: str = "") -> None:
    FINDINGS.append({"id": fid, "ring": ring, "severity": severity,
                     "what": what, "evidence": evidence})


def intercepted(fid: str, ring: str, what: str, evidence: str) -> None:
    """记录「曾经是断点、现已由护栏拦住」的项（探针首次发现时是 F2/F3/F5/F6）。"""
    INTERCEPTED.append({"id": fid, "ring": ring, "what": what, "evidence": evidence})


# --------------------------------------------------------------------------- #
# 合成输入
# --------------------------------------------------------------------------- #
def seat_result(seat: str, stance: str, conf: float, verdict: str,
                points: list[str] | None = None,
                missing: list[str] | None = None,
                mode: str = "normal", ok: bool = True) -> dict:
    """复刻 ask_seat() 的返回形状（真实函数消费的就是这个结构）。"""
    return {
        "ok": ok, "mode": mode, "elapsed_ms": 1, "attempts": 1, "error": "",
        "seat": seat, "phase": "open", "raw_head": "",
        "result": {
            "stance": stance, "confidence": conf, "verdict": verdict,
            "points": points or [], "risks": [],
            "evidence_missing": missing or [],
        } if ok else None,
    }


def bull_seats(conf_t1: float = 0.62, conf_t2: float = 0.58,
               conf_n1: float = 0.40, conf_f1: float = 0.45) -> dict:
    """四席：T1/T2 = bull，N1/F1 = neutral（bull=2, bear=0 → 规则应给 BUY）。"""
    return {
        "T1": seat_result("T1", "bull", conf_t1,
                          "结构买点成立且量价共振：量比 1.8、跳空高开、突破 20 日高",
                          ["量比 1.8 放量突破", "gap_up=true 跳空高开"], ["缺分型/笔段明细"]),
        "T2": seat_result("T2", "bull", conf_t2,
                          "未找到有效反证：无破位、无顶背离，估值虽高但无资金出逃",
                          ["未发现破位", "主力资金未净流出"]),
        "N1": seat_result("N1", "neutral", conf_n1,
                          "情绪面无一致性驱动，中性", [], ["缺股吧/雪球热度"]),
        "F1": seat_result("F1", "neutral", conf_f1,
                          "盈利改善但估值偏高，中性", [], ["缺 2026Q3 财报"]),
    }


def slim_vol_probe() -> dict:
    """复刻 slim_vol() 的形状（risk_panel.build_prompt 的材料就是这个）。"""
    return {
        "daily": {"last_date": "2026-11-17", "close": CLOSE, "pct_chg": 2.35,
                  "vol_ratio_20": 1.8, "vol_ma20": 1234.5, "high20": 9.95, "low20": 9.02,
                  "breakout_with_volume": True, "shrink_pullback": False,
                  "gap_up": True, "gap_up_pct": 1.42, "volume_price": "价涨量增"},
        "intraday": {"date": "2026-11-17", "bars": 240, "open30_share": 0.18,
                     "close30_share": 0.23},
    }


def flat_volume_probe() -> dict:
    """复刻 research_dispatch 顶层 volume 键（日报第六节消费）。"""
    d = slim_vol_probe()["daily"]
    iv = slim_vol_probe()["intraday"]
    return {"presented": True, "vol_ratio_20": d["vol_ratio_20"],
            "volume_price": d["volume_price"], "gap_up": d["gap_up"],
            "gap_up_pct": d["gap_up_pct"],
            "open30_share": iv["open30_share"], "close30_share": iv["close30_share"]}


# 三席风控输出：仓位与风险预算按行业公式自洽
#     position_pct ≈ risk_per_trade_pct ÷ (止损距离% ÷ 100)
RISK_PAYLOADS = {
    "aggressive": {"stance": "aggressive", "position_pct": 12.5, "risk_per_trade_pct": 1.5,
                   "stop_loss": 8.80, "stop_loss_basis": "突破前高回踩位 -12%",
                   "max_drawdown_pct": 12.0, "holding_period": 15,
                   "exit_condition": "跌破 8.80 或量能萎缩至 0.8 以下",
                   "veto": False, "rationale": "量价共振可承担大口径"},
    "neutral": {"stance": "neutral", "position_pct": 10.0, "risk_per_trade_pct": 1.0,
                "stop_loss": 9.00, "stop_loss_basis": "结构位 -10%",
                "max_drawdown_pct": 8.0, "holding_period": 10,
                "exit_condition": "跌破 9.00", "veto": False,
                "rationale": "风险预算与回撤居中"},
    "conservative": {"stance": "conservative", "position_pct": 5.0, "risk_per_trade_pct": 0.5,
                     "stop_loss": 9.20, "stop_loss_basis": "紧止损 -8%（受仓位上限约束）",
                     "max_drawdown_pct": 5.0, "holding_period": 8,
                     "exit_condition": "跌破 9.20 立即离场", "veto": False,
                     "rationale": "上行确认不足，只给最小仓位"},
}


class FakeRiskLLM:
    """LLM 传输层替身：按 system prompt 里的席位名返回对应 payload。

    它**不替代** risk_panel.panel / build_prompt / research_dispatch._call / reconcile，
    只替代「网络 + 模型的输出」这一层，使断言可离线复现。
    """

    def __init__(self, payloads: dict | None = None):
        self.payloads = payloads or RISK_PAYLOADS
        self.calls: list[str] = []
        self.seen_prompts: list[str] = []

    def chat_full(self, msgs, model=None, temperature=None, max_tokens=None):
        system = msgs[0]["content"]
        self.seen_prompts.append(msgs[1]["content"])
        seat = next((s for s in rp.SEATS if ("风控席（%s）" % s) in system), None)
        self.calls.append(seat or "?")
        if seat is None:
            raise RuntimeError("system prompt 里识别不到风控席位名")
        return {"content": json.dumps(self.payloads[seat], ensure_ascii=False)}


def build_doc(level: str, seats: dict, plan: dict | None,
              code: str = PROBE_CODE) -> dict:
    """按 research_dispatch.main() 的 doc 结构组装合成产出。"""
    summary = rd.summarize(code, seats, None, None, "technical")
    summary["recommendation_level"] = level     # 探针指定档位，保持其它字段来自真实 summarize
    if plan is not None:
        summary["risk_plan"] = plan
    return {
        "schema": "research_dispatch/v2", "code": code, "name": PROBE_NAME,
        "pool_date": "2026-11-16", "data_date": "2026-11-16", "run_date": PROBE_DAY,
        "volume": flat_volume_probe(), "seats": seats,
        "debate_log": None, "debate_terminated": None, "final_decision": None,
        "summary": summary,
        "modes": {"normal": 4, "degraded": 0, "debate": 0},
        "generated_at": "2026-11-17T15:30:00+08:00", "model": "probe-synthetic",
        "pool_date_note": "合成样本（探针生成，非生产数据）",
        "paper_only": True, "not_a_trade": True,
        "source_note": "buy_path_probe 合成输入；不写 research/**，不构成交易指令",
    }


def table_row(md: str, code: str) -> list[str] | None:
    """从结论表里取某代码那一行的单元格。"""
    for line in md.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) >= 9 and code in cells[1]:
            return cells
    return None


# --------------------------------------------------------------------------- #
# 逐环探测
# --------------------------------------------------------------------------- #
def ring1_input() -> dict:
    ring = "R1 合成输入"
    seats = bull_seats()
    counts = {"bull": sum(1 for v in seats.values() if rd._stance(v) == "bull"),
              "bear": sum(1 for v in seats.values() if rd._stance(v) == "bear"),
              "neutral": sum(1 for v in seats.values() if rd._stance(v) == "neutral")}
    check(ring, "R1.1", counts == {"bull": 2, "bear": 0, "neutral": 2},
          "四席立场 = T1/T2 bull、N1/F1 neutral（bull≥2 且 bear=0）",
          "stance_counts=%s" % json.dumps(counts, ensure_ascii=False))
    vol = flat_volume_probe()
    check(ring, "R1.2", vol.get("presented") is True and vol.get("vol_ratio_20") == 1.8
          and vol.get("gap_up") is True,
          "顶层 volume：presented=true / vol_ratio_20=1.8 / gap_up=true",
          json.dumps(vol, ensure_ascii=False))
    check(ring, "R1.3", (slim_vol_probe().get("daily") or {}).get("close") == CLOSE,
          "量能横截面携带 close=%.2f（席位算止损距离用）" % CLOSE,
          "daily.keys=%s" % ",".join(slim_vol_probe()["daily"].keys()))
    check(ring, "R1.4", "atr" not in json.dumps(slim_vol_probe()).lower(),
          "量能横截面**不含** ATR（只含 close/low20/high20）—— 后面 R4 会验证这带来什么",
          "slim_vol 键 = %s" % ",".join(slim_vol_probe()["daily"].keys()))
    return {"seats": seats}


def ring2_summarize(seats: dict) -> dict:
    ring = "R2 summarize 档位汇总"
    s = rd.summarize(PROBE_CODE, seats, None, None, "technical")
    lvl = s["recommendation_level"]
    check(ring, "R2.1", lvl in ("BUY", "STRONG_BUY"),
          "summarize → %s（BUY 分支成立）" % lvl,
          "level=%s conf=%s risk=%s rationale=%s"
          % (lvl, s["confidence_score"], s["risk_level"], s["rationale"]))
    check(ring, "R2.2", s["decided_by"] == "rule",
          "结论由规则层给出（decided_by=rule），没有决胜席介入",
          "decided_by=%s" % s["decided_by"])
    check(ring, "R2.3", abs(s["confidence_score"] - 51.25) <= 0.1,
          "置信度 = 四席均值（各席 0-1 先换算到 0-100 再取均值）",
          "conf=%s，四席均值=51.25（summarize 逐席 ×100 后 fmean 再 round(...,1)）"
          % s["confidence_score"])
    check(ring, "R2.4", s["time_horizon"] == "SHORT" and s["risk_level"] in ("LOW", "MEDIUM"),
          "方向性结论 → time_horizon=SHORT；risk_level 由 bull/bear 计数决定",
          "horizon=%s risk=%s" % (s["time_horizon"], s["risk_level"]))
    check(ring, "R2.5", "risk_plan" not in s,
          "summarize 本身不产出 risk_plan（由调用方接风控后写入）",
          "summary keys=%s" % ",".join(sorted(s.keys())))
    check(ring, "R2.6", s["target_price_min"] is None and s["target_price_max"] is None,
          "target_price 按规则留空（不编造）", s.get("target_price_note", ""))
    return {"summary": s, "level": lvl}


def ring3_final_seat(seats: dict) -> dict:
    ring = "R3 决胜席触发逻辑"
    check(ring, "R3.1", rd.should_finalize(2, 0) is False,
          "多2/空0 → 不触发决胜席（无对立，规则层即可定）", "should_finalize(2,0)=False")
    check(ring, "R3.2", rd.should_finalize(1, 1) is True and rd.should_finalize(2, 1) is True,
          "多空对立 → 触发决胜席", "should_finalize(1,1)=True / (2,1)=True")
    check(ring, "R3.3", rd.should_finalize(0, 2) is False and rd.should_finalize(2, 2) is True,
          "纯空头不触发（规则已定 SELL）；多空各 2 触发", "should_finalize(0,2)=False / (2,2)=True")

    # 决胜席给 BUY 的路径：多空对立时规则给 HOLD，决胜席翻成 BUY
    split = {
        "T1": seat_result("T1", "bull", 0.66, "满仓买点"),
        "T2": seat_result("T2", "bear", 0.60, "反对买入"),
        "N1": seat_result("N1", "neutral", 0.40, "中性"),
        "F1": seat_result("F1", "neutral", 0.42, "中性"),
    }
    rule_only = rd.summarize(PROBE_CODE, split, None, None, "technical")
    check(ring, "R3.4", rule_only["recommendation_level"] == "HOLD",
          "多空对立（多1/空1）时规则层只能给 HOLD",
          "rule level=%s why=%s" % (rule_only["recommendation_level"], rule_only["rationale"]))

    final = {"ok": True, "mode": "normal", "error": "", "attempts": 1,
             "result": {"decision_level": "BUY", "confidence": 68,
                        "decisive_evidence": ["量比 1.8 放量突破 20 日高",
                                              "主力资金 5 日净流入转正",
                                              "空头未给出破位证据"],
                        "rejected_arguments": ["T2『高位回撤空间大』缺资金出逃证据"],
                        "rationale": "多头证据可执行，空头仅有估值担忧"}}
    s_final = rd.summarize(PROBE_CODE, split, None, final, "technical")
    check(ring, "R3.5", s_final["recommendation_level"] == "BUY"
          and s_final["decided_by"] == "final_seat",
          "决胜席给 BUY → 最终档位 BUY，decided_by=final_seat",
          "level=%s decided_by=%s conf=%s"
          % (s_final["recommendation_level"], s_final["decided_by"],
             s_final["confidence_score"]))
    check(ring, "R3.6", s_final.get("rule_level") == "HOLD"
          and s_final.get("rule_confidence") is not None,
          "覆盖时保留 rule_level/rule_confidence（可回溯规则原判）",
          "rule_level=%s rule_confidence=%s"
          % (s_final.get("rule_level"), s_final.get("rule_confidence")))
    check(ring, "R3.7", len(s_final.get("decisive_evidence") or []) == 3
          and len(s_final.get("rejected_arguments") or []) == 1,
          "决胜席证据/驳回论点被带进 summary（日报第四节要用）",
          "evidence=%d rejected=%d"
          % (len(s_final.get("decisive_evidence") or []),
             len(s_final.get("rejected_arguments") or [])))
    return {"split": split, "final": final, "summary_from_final": s_final}


def ring4_risk_panel(seats: dict, level: str) -> dict:
    ring = "R4 risk_panel.panel 三席（真实函数）"
    client = FakeRiskLLM()
    item = {"code": PROBE_CODE, "name": PROBE_NAME}
    try:
        res = rp.panel(client, item, level, seats, None, {}, {}, slim_vol_probe(),
                       "probe-model", 1200)
    except Exception as exc:  # noqa: BLE001
        check(ring, "R4.0", False, "panel() 抛异常：%s" % exc, traceback.format_exc()[-600:])
        return {"error": str(exc)}

    plan = res.get("plan") or {}
    rseats = res.get("seats") or {}
    check(ring, "R4.1", sorted(rseats.keys()) == sorted(rp.SEATS)
          and all(v.get("ok") for v in rseats.values()),
          "三席（aggressive/neutral/conservative）均正常返回",
          "seats_ok=%s modes=%s" % (len(rseats),
                                    {k: v.get("mode") for k, v in rseats.items()}))
    check(ring, "R4.2", client.calls == list(rp.SEATS),
          "panel 按 SEATS 顺序真跑了三次 _call（未跳过任何席位）",
          "client.calls=%s" % client.calls)
    check(ring, "R4.3", plan.get("available") is True,
          "reconcile 产出 available=True", json.dumps(plan, ensure_ascii=False)[:400])
    check(ring, "R4.4", plan.get("position_pct") == 10.0 and plan["position_pct"] > 0,
          "BUY → position_pct=%s > 0（三席中位数）" % plan.get("position_pct"),
          "position_range=%s" % plan.get("position_range"))
    check(ring, "R4.5", plan.get("stop_loss") == 9.2,
          "止损 = 三席中最保守（最高）→ 9.20（离现价最近）",
          "各席 stop: aggressive=8.80 / neutral=9.00 / conservative=9.20 → max=9.20")
    check(ring, "R4.6", plan.get("actionable") is True,
          "BUY + 无 veto + 中位仓位>0 → actionable=True", json.dumps(plan, ensure_ascii=False)[:300])
    check(ring, "R4.7", plan.get("risk_per_trade_pct") == 1.0
          and plan.get("max_drawdown_pct") == 8.0,
          "风险预算/最大回撤取三席中位数（1.0% / 8.0%）",
          "rpt=%s mdd=%s" % (plan.get("risk_per_trade_pct"), plan.get("max_drawdown_pct")))
    check(ring, "R4.8", plan.get("vetoed_by") == [] and plan.get("note") is None,
          "无 veto 时 note 为空、vetoed_by 为空", "vetoed_by=%s note=%s"
          % (plan.get("vetoed_by"), plan.get("note")))

    # 仓位公式自洽性（三席必须算对 position_pct ≈ rpt ÷ 止损距离）
    for seat, payload in RISK_PAYLOADS.items():
        dist_pct = (CLOSE - payload["stop_loss"]) / CLOSE * 100
        formula = payload["risk_per_trade_pct"] / dist_pct * 100
        cap = rp.PROFILES[seat]["pos_cap"]
        expect = min(formula, cap)
        got = payload["position_pct"]
        check(ring, "R4.9.%s" % seat, abs(got - expect) < 0.05,
              "%s 席仓位自洽：rpt %.2f%% ÷ 止损距离 %.0f%% = %.2f%%%s → 取 %.1f%%"
              % (seat, payload["risk_per_trade_pct"], dist_pct, formula,
                 ("，受上限 %.0f%% 约束" % cap) if formula > cap else "", got),
              "stop=%.2f dist=%.0f%% formula=%.2f cap=%.0f got=%.1f"
              % (payload["stop_loss"], dist_pct, formula, cap, got))

    # 断点检查①：ATR 止损基准有没有进到 prompt？
    prompt_blob = "\n".join(client.seen_prompts)
    has_atr = "atr" in prompt_blob.lower()
    check(ring, "R4.10", has_atr is False,
          "实证：panel() 给三席的材料里**没有 ATR 及其派生止损位**（stop_reference 未被调用）",
          "prompt 内 atr 命中=%s；材料 daily 键=%s"
          % (has_atr, ",".join(slim_vol_probe()["daily"].keys())))
    if not has_atr:
        ref = rp.stop_reference(PROBE_CODE, CLOSE, slim_vol_probe())
        ref_keys = [k for k in ref if "stop" in k or "atr" in k]
        check(ring, "R4.12",
              all(k not in prompt_blob for k in ref_keys),
              "stop_reference() 算出的 %d 个止损键（%s）在席位材料中一个都没出现"
              % (len(ref_keys), "、".join(ref_keys)),
              "stop_reference 输出：%s"
              % json.dumps({k: ref.get(k) for k in ("close", "low20", "structure_stop",
                                                    "atr_pct_14", "atr_2x_stop", "stop_basis")},
                           ensure_ascii=False))
        finding("F1", ring, "medium",
                "risk_panel.panel() 不调用 stop_reference()：三席拿不到 ATR 基准与派生止损位"
                "（atr_1.5x/2x/2.5x_stop），只能自行编一个止损价，跨标的不可比。"
                "结构位 low20 虽随 volume.daily 传下去了，但算好的止损价没传",
                "stop_reference() 本可返回 %s；panel→build_prompt 的 material 只有 slim_vol，"
                "实测 prompt 内这些键一个都没有" % "、".join(ref_keys))
    check(ring, "R4.11", "close" in (slim_vol_probe()["daily"]),
          "席位至少能拿到 close 与 low20（可自算距离），不至于完全无基准",
          "material.volume.daily.close=%s low20=%s"
          % (slim_vol_probe()["daily"].get("close"), slim_vol_probe()["daily"].get("low20")))
    # 断点检查②：静态确认 panel 链路里根本不出现 stop_reference（与行情是否可得无关）
    names_panel = set(rp.panel.__code__.co_names)
    names_prompt = set(rp.build_prompt.__code__.co_names)
    check(ring, "R4.13", "stop_reference" not in names_panel
          and "stop_reference" not in names_prompt and "atr_pct" not in names_panel,
          "静态确认：panel()/build_prompt() 的符号表里没有 stop_reference / atr_pct"
          "（该缺口不依赖行情是否可得）",
          "panel.co_names 含 stop_reference=%s；build_prompt.co_names 含 stop_reference=%s"
          % ("stop_reference" in names_panel, "stop_reference" in names_prompt))
    return {"plan": plan, "seats": rseats, "prompts": client.seen_prompts}


def ring5_reconcile(seats: dict, level: str = "BUY") -> dict:
    """护栏回归：F2/F3/F5/F6 曾在此处暴露，现应全部被拦下。"""
    ring = "R5 reconcile 折中护栏"
    close = CLOSE

    def _run(payloads):
        res = rp.panel(FakeRiskLLM(payloads), {"code": PROBE_CODE, "name": PROBE_NAME},
                       level, seats, None, {}, {}, slim_vol_probe(), "probe-model", 1200)
        return res["plan"]

    # a) 正常 BUY：应放行且不留噪音
    p_ok = _run(RISK_PAYLOADS)
    check(ring, "R5.1", p_ok["actionable"] is True and p_ok["position_pct"] == 10.0
          and p_ok["note"] is None,
          "正常 BUY（止损均低于现价、无 veto、仓位在上限内）→ 放行，note 为空",
          json.dumps({k: p_ok[k] for k in ("position_pct", "stop_loss", "actionable", "note")},
                     ensure_ascii=False))

    # b) F2：veto 必须清零
    veto_payloads = json.loads(json.dumps(RISK_PAYLOADS))
    veto_payloads["conservative"]["veto"] = True
    veto_payloads["conservative"]["veto_reason"] = "跳空高开缺回落承接，禁止建仓"
    vplan = _run(veto_payloads)
    check(ring, "R5.2", vplan["actionable"] is False and vplan["position_pct"] == 0.0
          and vplan["vetoed_by"] == ["conservative"] and "仓位已置 0" in (vplan["note"] or ""),
          "F2 已拦截：veto → actionable=False 且 position_pct=0.0",
          json.dumps({k: vplan[k] for k in ("position_pct", "actionable", "vetoed_by", "note")},
                     ensure_ascii=False))
    if vplan["position_pct"] == 0.0 and not vplan["actionable"]:
        intercepted("F2", ring, "veto 时仓位未归零（原 10.0%）",
                    "现在 position_pct=%s、actionable=%s、note=%s"
                    % (vplan["position_pct"], vplan["actionable"], vplan["note"]))

    # c) F3：无止损不放行
    nostop = json.loads(json.dumps(RISK_PAYLOADS))
    for s in nostop:
        nostop[s].pop("stop_loss", None)
    p2 = _run(nostop)
    check(ring, "R5.3", p2["stop_loss"] is None and p2["actionable"] is False
          and "无可执行止损位" in (p2["note"] or ""),
          "F3 已拦截：BUY 无 stop_loss → actionable=False + 说明",
          json.dumps({k: p2[k] for k in ("stop_loss", "actionable", "note")}, ensure_ascii=False))
    if p2["stop_loss"] is None and not p2["actionable"]:
        intercepted("F3", ring, "可执行却没有止损位（stop_loss=None 仍 actionable=True）",
                    "现在 stop_loss=None、actionable=False、note=%s" % p2["note"])

    # d) 三席仓位全 0
    zero = json.loads(json.dumps(RISK_PAYLOADS))
    for s in zero:
        zero[s]["position_pct"] = 0.0
    p3 = _run(zero)
    check(ring, "R5.4", p3["actionable"] is False and p3["position_pct"] == 0.0,
          "三席仓位全 0 → actionable=False（口径正确）",
          "position_pct=%s actionable=%s" % (p3["position_pct"], p3["actionable"]))

    # e) 非方向性档位对照
    base = {k: {"ok": True, "result": dict(v)} for k, v in RISK_PAYLOADS.items()}
    hold = rp.reconcile(base, "HOLD", close=close)
    check(ring, "R5.5", hold["position_pct"] == 0.0 and hold["actionable"] is False
          and "仓位按 0 处理" in (hold.get("note") or ""),
          "HOLD → position_pct 强制 0、actionable=False（BUY 分支与它明显不同）",
          "position_pct=%s note=%s" % (hold["position_pct"], hold.get("note")))
    sell = rp.reconcile(base, "SELL", close=close)
    check(ring, "R5.6", sell["position_pct"] == 0.0 and sell["stop_loss"] == 9.2,
          "SELL → 仓位 0 但保留 stop_loss 供已持仓者参考",
          "position_pct=%s stop_loss=%s" % (sell["position_pct"], sell["stop_loss"]))

    # f) F5：止损高于现价
    bad_stop = json.loads(json.dumps(RISK_PAYLOADS))
    for s in bad_stop:
        bad_stop[s]["stop_loss"] = 10.5          # > close 10.00
    pb = _run(bad_stop)
    check(ring, "R5.7", pb["actionable"] is False and pb["stop_loss"] == 10.5
          and "高于/等于现价" in (pb["note"] or ""),
          "F5 已拦截：止损 10.50 高于现价 10.00 → actionable=False（止损仍如实回报）",
          json.dumps({k: pb[k] for k in ("stop_loss", "close", "actionable", "note")},
                     ensure_ascii=False))
    if not pb["actionable"] and pb["stop_loss"] and pb["stop_loss"] > close:
        intercepted("F5", ring, "止损高于现价仍 actionable=True（建仓即触发）",
                    "现在 stop_loss=%.2f > close=%.2f、actionable=False、note=%s"
                    % (pb["stop_loss"], close, pb["note"]))

    # g) F6：仓位夹上限
    over = json.loads(json.dumps(RISK_PAYLOADS))
    for s in over:
        over[s]["position_pct"] = 30.0
    po = _run(over)
    cap = rp.pos_cap_median()
    check(ring, "R5.8", po["position_pct"] == cap and "夹到" in (po["note"] or "")
          and po.get("position_cap") == cap,
          "F6 已拦截：三席都给 30%% → 夹到上限中位数 %.1f%% 并留痕" % cap,
          json.dumps({k: po[k] for k in ("position_pct", "position_cap", "note")},
                     ensure_ascii=False))
    if po["position_pct"] == cap:
        intercepted("F6", ring, "仓位不夹 pos_cap（30% 原样透传）",
                    "现在 position_pct=%.1f（cap=%.1f）、note=%s"
                    % (po["position_pct"], cap, po["note"]))

    # h) 无现价时必须标注「未校验」而不是假装校验过
    pnc = rp.reconcile(base, "BUY")              # 不传 close
    check(ring, "R5.9", pnc["close"] is None and pnc["actionable"] is True
          and "未校验止损方向：无现价" in (pnc["note"] or ""),
          "无现价 → 不做方向校验，但 note 明写「未校验止损方向：无现价」（不猜价格）",
          json.dumps({k: pnc[k] for k in ("close", "actionable", "note")}, ensure_ascii=False))

    # i) panel 是否真把 volume.daily.close 传给了 reconcile
    check(ring, "R5.10", p_ok.get("close") == close,
          "panel() 从 vol.daily.close 取现价并传入 reconcile（F5 在生产链路上才会生效）",
          "plan.close=%s，volume.daily.close=%s" % (p_ok.get("close"),
                                                    slim_vol_probe()["daily"]["close"]))

    # j) F7：席位缺位不得被当成"默认同意"
    one = {"neutral": {"ok": True, "result": dict(RISK_PAYLOADS["neutral"])}}
    p1s = rp.reconcile(one, "BUY", close=close)
    check(ring, "R5.11", p1s["actionable"] is False and p1s["seats_usable"] == 1
          and "不足两席，拒绝放行" in (p1s["note"] or ""),
          "F7 已拦截：仅 1/3 席可用 → actionable=False + note 写明缺谁",
          json.dumps({k: p1s[k] for k in ("seats_usable", "seats_missing", "actionable", "note")},
                     ensure_ascii=False))

    two_no_cons = {k: {"ok": True, "result": dict(RISK_PAYLOADS[k])}
                   for k in ("neutral", "aggressive")}
    p2c = rp.reconcile(two_no_cons, "BUY", close=close)
    check(ring, "R5.12", p2c["actionable"] is True and p2c["seats_usable"] == 2
          and "conservative 缺席，仓位可能偏激进" in (p2c["note"] or ""),
          "F7 已拦截：缺的正是 conservative → 放行但警告「仓位可能偏激进」",
          json.dumps({k: p2c[k] for k in ("seats_usable", "seats_missing", "position_pct",
                                          "actionable", "note")}, ensure_ascii=False))

    two_ok = {k: {"ok": True, "result": dict(RISK_PAYLOADS[k])}
              for k in ("conservative", "neutral")}
    p2s = rp.reconcile(two_ok, "BUY", close=close)
    check(ring, "R5.13", p2s["actionable"] is True and p2s["seats_missing"] == ["aggressive"]
          and "仅 2/3 席参与" in (p2s["note"] or "") and "偏激进" not in (p2s["note"] or ""),
          "F7 已拦截：缺 aggressive → 声明参与席数但不加「偏激进」提示",
          json.dumps({k: p2s[k] for k in ("seats_usable", "seats_missing", "note")},
                     ensure_ascii=False))
    if not p1s["actionable"] and p2c["actionable"]:
        intercepted("F7", ring, "席位缺位不提示（2/3 席仍 actionable 且 note 为空）",
                    "现在：1/3 席 → actionable=False；缺 conservative → note 含「仅 2/3 席参与，"
                    "conservative 缺席，仓位可能偏激进」；三席齐 → note 为空")
    return {"ok_plan": p_ok, "veto_plan": vplan, "nostop_plan": p2, "zero_plan": p3,
            "hold": hold, "sell": sell, "bad_stop_plan": pb, "over_plan": po,
            "no_close_plan": pnc, "one_seat_plan": p1s, "two_no_cons_plan": p2c,
            "two_seat_plan": p2s}


def ring6_daily_report(seats: dict, summary: dict, plan: dict, workdir: Path) -> dict:
    ring = "R6 daily_report 渲染（BUY 场景）"
    day_dir = workdir / "research" / PROBE_DAY.replace("-", "")
    day_dir.mkdir(parents=True, exist_ok=True)
    doc = build_doc(summary["recommendation_level"], seats, plan)
    doc["summary"] = summary
    doc["summary"]["risk_plan"] = plan
    doc_path = day_dir / ("%s.json" % PROBE_CODE)
    doc_path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    old = (dr.RESEARCH, dr.INDEX, dr.REPORTS)
    dr.RESEARCH = workdir / "research"
    dr.INDEX = workdir / "research_index.jsonl"     # 不存在 → 无对比基线，符合探针预期
    dr.REPORTS = workdir / "reports"
    try:
        data = dr.collect_day(PROBE_DAY)
        md = dr.render_markdown(data)
    finally:
        dr.RESEARCH, dr.INDEX, dr.REPORTS = old

    md_path = workdir / "reports" / ("%s.md" % PROBE_DAY.replace("-", ""))
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(md, encoding="utf-8")

    check(ring, "R6.1", data["count"] == 1 and data["has_data"],
          "collect_day 读到 1 只合成标的", "count=%s source_dir=%s"
          % (data["count"], data["source_dir"]))
    row = table_row(md, PROBE_CODE)
    check(ring, "R6.2", row is not None, "结论表出现该标的", (row and "|".join(row)) or "未找到")
    if row:
        position_cell, stop_cell = row[7], row[8]
        check(ring, "R6.3", position_cell != "未附带" and position_cell == "10.0%",
              "结论表**仓位列** = %s（不是「未附带」）" % position_cell,
              "risk_plan.position_pct=%s → 渲染=%s" % (plan["position_pct"], position_cell))
        check(ring, "R6.4", stop_cell != "未附带" and stop_cell == "9.20",
              "结论表**止损列** = %s（不是「未附带」）" % stop_cell,
              "risk_plan.stop_loss=%s → 渲染=%s" % (plan["stop_loss"], stop_cell))
        check(ring, "R6.5", row[3] in ("BUY", "STRONG_BUY"),
              "结论表档位列 = %s" % row[3], "level cell=%s" % row[3])
    gaps = (data["items"][0].get("field_gaps") or []) if data["items"] else []
    check(ring, "R6.6", not any("risk_plan" in g for g in gaps),
          "BUY 场景下 field_gaps 不再登记 risk_plan（与 HOLD 场景相反）",
          "field_gaps=%s" % (gaps or "[]"))
    sec_ok = all(s in md for s in ("## 一、今日概览", "## 二、结论表", "## 三、变档追踪",
                                   "## 四、逐只详述", "## 五、数据健康", "## 六、风险提示"))
    check(ring, "R6.7", sec_ok, "六节齐全", "md 字节=%d" % len(md.encode("utf-8")))
    detail = md.split("### %s" % PROBE_CODE)[-1] if ("### %s" % PROBE_CODE) in md else ""
    check(ring, "R6.8", "仓位 10.0" in detail and "止损 9.20" in detail,
          "第四节逐只详述同时给出仓位与止损",
          ("详述行：%s" % [l for l in detail.splitlines() if l.startswith("- **风控**")])[:220])
    vol_line = md.split("## 六、风险提示")[-1].split("###")[0]
    check(ring, "R6.9", "1.8" in vol_line,
          "第六节量能中位数取到合成 volume（1.8）", vol_line.strip()[:160])
    return {"data": data, "md": md, "md_path": str(md_path), "doc_path": str(doc_path)}


def ring7_edges(seats: dict, workdir: Path) -> dict:
    ring = "R7 边界与口径"
    # 关键席位降级保护
    deg = json.loads(json.dumps({k: {kk: vv for kk, vv in v.items()} for k, v in seats.items()}))
    deg["T2"] = {"ok": False, "mode": "degraded", "elapsed_ms": 0, "attempts": 1,
                 "error": "empty_reply", "seat": "T2", "phase": "open",
                 "raw_head": "", "result": None}
    s_deg = rd.summarize(PROBE_CODE, deg, None, None, "technical")
    check(ring, "R7.1", s_deg["recommendation_level"] == "HOLD",
          "T2 降级后不得出方向性结论 → HOLD（防空头缺席被读成「无反对」）",
          "level=%s why=%s downgraded=%s"
          % (s_deg["recommendation_level"], s_deg["rationale"],
             s_deg.get("rule_level_downgraded")))

    # STRONG_BUY 门槛
    three_bull = bull_seats(conf_t1=0.72, conf_t2=0.70, conf_n1=0.66, conf_f1=0.40)
    three_bull["N1"] = seat_result("N1", "bull", 0.66, "情绪面一致偏多")
    s3 = rd.summarize(PROBE_CODE, three_bull, None, None, "technical")
    check(ring, "R7.2", s3["recommendation_level"] == "STRONG_BUY",
          "多3席且均值≥60 → STRONG_BUY（N1/F1 也得看多才会到强买）",
          "level=%s bull=%s avg_conf=%s" % (s3["recommendation_level"],
                                            s3["stance_counts"]["bull"], s3["confidence_score"]))

    # sell_policy 不影响 BUY
    s_v = rd.summarize(PROBE_CODE, seats, None, None, "valuation")
    s_t = rd.summarize(PROBE_CODE, seats, None, None, "technical")
    check(ring, "R7.3", s_v["recommendation_level"] == s_t["recommendation_level"],
          "sell_policy（technical/valuation）只作用于 SELL，对 BUY 无影响",
          "valuation=%s technical=%s" % (s_v["recommendation_level"], s_t["recommendation_level"]))

    # BUY 没有对称的「技术型多头依据」校验
    no_tech = bull_seats()
    no_tech["T1"]["result"]["points"] = ["估值便宜"]
    no_tech["T1"]["result"]["verdict"] = "只看估值"
    s_nt = rd.summarize(PROBE_CODE, no_tech, None, None, "technical")
    check(ring, "R7.4", s_nt["recommendation_level"] in ("BUY", "STRONG_BUY"),
          "实证：多头证据全是估值型（无技术面）时 BUY 照出，不与 SELL 的技术型校验对称",
          "T1 points=估值便宜 → level=%s（decide_final_level 只拦 SELL/STRONG_SELL）"
          % s_nt["recommendation_level"])
    finding("F4", ring, "low",
            "档位校验不对称：SELL 必须过 decide_final_level 的「技术型空头依据」检查，"
            "BUY 没有任何对应的「技术型多头依据」检查，估值型多头也能直接给出 BUY",
            "T1 仅『估值便宜』无技术依据 → summarize 仍给 %s" % s_nt["recommendation_level"])

    # 无 volume 时日报的量能节
    doc_no_vol = build_doc("BUY", seats, None)
    doc_no_vol["volume"] = {"presented": False}
    d2 = workdir / "research_novol" / PROBE_DAY.replace("-", "")
    d2.mkdir(parents=True, exist_ok=True)
    (d2 / ("%s.json" % PROBE_CODE)).write_text(
        json.dumps(doc_no_vol, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    old = (dr.RESEARCH, dr.INDEX, dr.REPORTS)
    dr.RESEARCH = workdir / "research_novol"; dr.INDEX = workdir / "research_index.jsonl"
    dr.REPORTS = workdir / "reports_novol"
    try:
        md2 = dr.render_markdown(dr.collect_day(PROBE_DAY))
    finally:
        dr.RESEARCH, dr.INDEX, dr.REPORTS = old
    sec6 = md2.split("## 六、风险提示")[-1].split("###")[0]
    check(ring, "R7.5", "未附带量能数据" in sec6,
          "presented=false 时第六节写「未附带量能数据」（不编数）", sec6.strip()[:150])
    return {"degraded": s_deg, "strong_buy": s3, "no_tech": s_nt}


def ring8_dry_run() -> dict:
    ring = "R8 真实数据对照（只读）"
    root = rd.OUT_ROOT
    days = sorted(p for p in root.iterdir() if p.is_dir() and p.name.isdigit()) if root.is_dir() else []
    levels: dict[str, int] = {}
    rows = []
    for day in days:
        for f in sorted(day.glob("*.json")):
            try:
                doc = json.loads(f.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            s = doc.get("summary") or {}
            lv = s.get("recommendation_level") or "?"
            levels[lv] = levels.get(lv, 0) + 1
            rows.append({"date": day.name, "code": doc.get("code"), "level": lv,
                         "conf": s.get("confidence_score"),
                         "stances": s.get("stance_counts"),
                         "decided_by": s.get("decided_by"),
                         "has_risk_plan": isinstance(s.get("risk_plan"), dict)})
    buy_hit = [r for r in rows if r["level"] in ("BUY", "STRONG_BUY")]
    check(ring, "R8.1", len(rows) > 0,
          "扫到真实产出 %d 份（%s）" % (len(rows), "、".join(d.name for d in days)), "")
    check(ring, "R8.2", not buy_hit,
          "真实数据下 BUY 分支未被触发（0 次 BUY / 0 次 STRONG_BUY）",
          "levels=%s" % json.dumps(levels, ensure_ascii=False))
    check(ring, "R8.3", levels.get("BUY", 0) == 0 and levels.get("STRONG_BUY", 0) == 0,
          "档位分布不含任何买入档", json.dumps(levels, ensure_ascii=False))
    bull_zero = [r for r in rows if (r["stances"] or {}).get("bull", 0) >= 2
                 and (r["stances"] or {}).get("bear", 0) == 0]
    check(ring, "R8.4", not bull_zero,
          "真实数据中不存在「bull≥2 且 bear=0」的样本（这是 BUY 未被触发的直接原因）",
          "命中 %d 份%s" % (len(bull_zero),
                            ("：" + "、".join("%s/%s" % (r["date"], r["code"]) for r in bull_zero[:5]))
                            if bull_zero else ""))
    if rows:
        print("\n  真实数据逐只档位（%d 份）：" % len(rows))
        for r in rows:
            print("    %s %-11s %-12s conf=%-5s 多/空/中/未=%s"
                  % (r["date"], r["code"], r["level"], r["conf"],
                     "/".join(str((r["stances"] or {}).get(k, 0))
                              for k in ("bull", "bear", "neutral", "unknown"))))
    return {"days": [d.name for d in days], "levels": levels, "rows": rows}


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def ring4_live(seats: dict, level: str) -> dict | None:
    """--live：三席改用 research_dispatch._client() 的真实 LLM（联网、耗 token）。

    真跑结果只作观察记录（不参与判定），因为内容不可复现；结构性断言仍由 ring4 用确定性桩完成。
    """
    ring = "R4L 三席真实 LLM（--live，观察项）"
    try:
        client = rd._client()
    except Exception as exc:  # noqa: BLE001
        check(ring, "R4L.0", False, "真实客户端不可用：%s: %s" % (type(exc).__name__, exc), "")
        return None
    try:
        res = rp.panel(client, {"code": PROBE_CODE, "name": PROBE_NAME}, level, seats, None,
                       {}, {}, slim_vol_probe(), "deepseek-flash", 1200)
    except Exception as exc:  # noqa: BLE001
        check(ring, "R4L.1", False, "panel() 真跑抛异常：%s: %s" % (type(exc).__name__, exc),
              traceback.format_exc()[-500:])
        return None
    plan = res.get("plan") or {}
    ok_seats = [k for k, v in (res.get("seats") or {}).items() if v.get("ok")]
    check(ring, "R4L.1", True,
          "真实三席返回 %d/3 可用（观察项，不作判定）" % len(ok_seats),
          "plan=%s" % json.dumps(plan, ensure_ascii=False)[:400])
    for k, v in (res.get("seats") or {}).items():
        check(ring, "R4L.%s" % k, True,
              "%s → ok=%s position=%s stop=%s"
              % (k, v.get("ok"), ((v.get("result") or {}).get("position_pct")),
                 ((v.get("result") or {}).get("stop_loss"))),
              json.dumps(v.get("result") or {}, ensure_ascii=False)[:240])
    if plan and not plan.get("available"):
        finding("F7", ring, "medium",
                "--live 真跑三席全部不可用（可能限流/网络/JSON 不闭合），"
                "说明 BUY 路径在真实 LLM 下尚未被验证过，只能靠确定性桩证明逻辑连通",
                "plan=%s" % json.dumps(plan, ensure_ascii=False)[:300])
    return {"plan": plan, "seats": res.get("seats")}


def _latest_doc(code: str) -> dict | None:
    """取该代码最新一份真实产出（只读）。"""
    root = rd.OUT_ROOT
    if not root.is_dir():
        return None
    days = sorted((p for p in root.iterdir() if p.is_dir() and p.name.isdigit()), reverse=True)
    for day in days:
        f = day / ("%s.json" % code)
        if f.is_file():
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                return None
    return None


def ring4_live_codes(codes: list[str]) -> dict:
    """--live-codes：拿真实标的的真实四席/档位，跑真实风控三席，观察 F6/F7 发生频率。

    只有 LLM 传输层是真实网络调用；四席与档位取自生产产出，量能走 rd.volume_profile
    （与 research_dispatch 同一条链路，只读）。不发任何写请求、不重跑四席。
    """
    ring = "R4LC 真实标的风控三席（--live-codes）"
    try:
        client = rd._client()
    except Exception as exc:  # noqa: BLE001
        check(ring, "R4LC.0", False, "真实客户端不可用：%s: %s" % (type(exc).__name__, exc), "")
        return {}

    report = {}
    for code in codes:
        doc = _latest_doc(code)
        if not doc:
            check(ring, "R4LC.%s" % code, False, "%s 找不到真实产出，跳过" % code, "")
            continue
        summary = doc.get("summary") or {}
        doc_level = summary.get("recommendation_level")
        # 真实池里没有任何 BUY 样本，所以这里做**反事实**：四席与量能用真实的，
        # 档位强制成 BUY，看"若这只被判 BUY，三席会给什么仓位/止损"。
        level = "BUY"
        seats = doc.get("seats") or {}
        try:
            vol = rd.slim_vol(rd.volume_profile(code)) if hasattr(rd, "volume_profile") else {}
        except Exception:  # noqa: BLE001
            vol = {}
        close = (vol.get("daily") or {}).get("close")
        try:
            res = rp.panel(client, {"code": code, "name": doc.get("name")}, level, seats,
                           None, None, None, vol, "deepseek-flash", 1200)
        except Exception as exc:  # noqa: BLE001
            check(ring, "R4LC.%s" % code, False, "%s panel 抛异常：%s" % (code, exc), "")
            continue
        plan = res.get("plan") or {}
        seats_res = {k: v for k, v in (res.get("seats") or {}).items()}
        pos_each = {k: ((v.get("result") or {}).get("position_pct")) for k, v in seats_res.items()}
        err_each = {k: (v.get("error") or "")[:60] for k, v in seats_res.items() if not v.get("ok")}
        raw_each = {k: ((v.get("raw_head") or "")[:120]) for k, v in seats_res.items()
                    if not v.get("ok")}
        row = {"code": code, "name": doc.get("name"), "level": level,
               "doc_level": doc_level, "close": close,
               "usable": plan.get("seats_usable"), "missing": plan.get("seats_missing"),
               "position_pct": plan.get("position_pct"),
               "position_cap": plan.get("position_cap"),
               "clamped": bool(plan.get("position_cap") is not None
                               and plan.get("position_pct") == plan.get("position_cap")
                               and plan.get("note") and "夹到" in (plan.get("note") or "")),
               "stop_loss": plan.get("stop_loss"),
               "actionable": plan.get("actionable"), "note": plan.get("note"),
               "seat_positions": pos_each}
        report[code] = row
        check(ring, "R4LC.%s" % code, True,
              "%s(%s) 真实档位=%s（探针强制 BUY）可用 %s/3 仓位=%s 止损=%s 可执行=%s%s"
              % (code, row["name"], doc_level, row["usable"], row["position_pct"],
                 row["stop_loss"], row["actionable"],
                 "｜夹上限" if row["clamped"] else ""),
              "各席仓位=%s；note=%s%s" % (json.dumps(pos_each, ensure_ascii=False),
                                          row["note"],
                                          ("；失败席 error=%s raw=%s"
                                           % (json.dumps(err_each, ensure_ascii=False),
                                              json.dumps(raw_each, ensure_ascii=False)))
                                          if err_each else ""))
        print("    %-11s 真实档位=%-12s close=%-7s 可用 %s/3 席位仓位=%s → plan %s%% (cap %s)"
              " 止损=%s 可执行=%s"
              % (code, doc_level, close, row["usable"],
                 json.dumps(pos_each, ensure_ascii=False),
                 row["position_pct"], row["position_cap"], row["stop_loss"], row["actionable"]))
        if row["clamped"]:
            print("         ▲ F6 夹上限触发：%s" % row["note"])
        if row["usable"] and row["usable"] < 3:
            print("         ▲ F7 席位缺位：%s" % (row["note"] or ""))
        if err_each:
            print("         ▲ 失败席：%s" % json.dumps(err_each, ensure_ascii=False))
            for k, raw in raw_each.items():
                print("            %s raw_head=%s" % (k, raw))

    if report:
        clamped = [c for c, r in report.items() if r["clamped"]]
        under = [c for c, r in report.items() if r["usable"] and r["usable"] < 3]
        miss_cons = [c for c, r in report.items() if "conservative" in (r["missing"] or [])]
        check(ring, "R4LC.sum", True,
              "样本 %d 只：F6 夹上限 %d 次，F7 席数不足 %d 次（其中缺 conservative %d 次）"
              % (len(report), len(clamped), len(under), len(miss_cons)),
              "夹上限=%s；席数不足=%s；缺 conservative=%s"
              % (clamped or "无", under or "无", miss_cons or "无"))
    return report



def run(dry_run: bool = False, live: bool = False, workdir: Path | None = None,
        live_codes: list[str] | None = None) -> int:
    workdir = workdir or (REPO / "tmp" / "buy_path_probe")
    workdir.mkdir(parents=True, exist_ok=True)

    print("=" * 78)
    print("BUY 路径探针 — 合成输入驱动真实函数，逐环断言")
    print("工作目录 %s（tmp/ 已被 gitignore；全程不写 agent_platform/data/research/**）" % workdir)
    print("=" * 78)

    s1 = ring1_input()
    seats = s1["seats"]
    s2 = ring2_summarize(seats)
    ring3_final_seat(seats)
    if live:
        print("\n!! --live：三席将走 research_dispatch._client() 真实 LLM（联网、耗 token）")
        ring4_live(seats, s2["level"])
    if live_codes:
        print("\n!! --live-codes：真实标的跑真实风控三席（联网，样本 %s）"
              % "、".join(live_codes))
        ring4_live_codes(list(live_codes))
    s4 = ring4_risk_panel(seats, s2["level"])
    plan = s4.get("plan") or {}
    ring5_reconcile(seats, s2["level"])
    if plan:
        ring6_daily_report(seats, s2["summary"], plan, workdir)
    ring7_edges(seats, workdir)

    dry = None
    if dry_run:
        dry = ring8_dry_run()

    # ---- 输出 ----
    print("\n逐环断言")
    print("-" * 78)
    last_ring = None
    for c in CHECKS:
        if c["ring"] != last_ring:
            print("\n[%s]" % c["ring"])
            last_ring = c["ring"]
        print("  %s %-10s %s" % ("PASS" if c["ok"] else "FAIL", c["id"], c["detail"]))
        if c["evidence"]:
            print("           证据：%s" % c["evidence"].replace("\n", " ")[:300])

    passed = sum(1 for c in CHECKS if c["ok"])
    failed = [c for c in CHECKS if not c["ok"]]

    print("\n" + "=" * 78)
    print("已拦截（曾暴露、现由 risk_panel.reconcile 护栏修复）")
    print("=" * 78)
    if INTERCEPTED:
        for it in INTERCEPTED:
            print("  [FIXED] %s（%s）\n      原断点：%s\n      现状：%s"
                  % (it["id"], it["ring"], it["what"], it["evidence"].replace("\n", " ")[:260]))
    else:
        print("  无（护栏未生效或探针未覆盖）")

    print("\n" + "=" * 78)
    print("仍未修复的断点（记录，不改代码）")
    print("=" * 78)
    if FINDINGS:
        for f in FINDINGS:
            print("  [%s] %s（%s）\n      %s\n      证据：%s"
                  % (f["severity"].upper(), f["id"], f["ring"], f["what"],
                     f["evidence"].replace("\n", " ")[:280]))
    else:
        print("  无")

    print("\n=== BUY 路径已验证通过的环节 ===")
    for ring_name in dict.fromkeys(c["ring"] for c in CHECKS):
        ok = sum(1 for c in CHECKS if c["ring"] == ring_name and c["ok"])
        tot = sum(1 for c in CHECKS if c["ring"] == ring_name)
        print("  %-28s %d/%d %s" % (ring_name, ok, tot, "✔" if ok == tot else "✘"))

    print("\n汇总：%d 项断言，%d 通过，%d 失败；已拦截 %d 条；未修复断点 %d 条"
          % (len(CHECKS), passed, len(failed), len(INTERCEPTED), len(FINDINGS)))
    if dry:
        print("真实数据对照：%s 份产出，档位分布 %s，BUY 命中 %d 次 → %s"
              % (len(dry["rows"]), json.dumps(dry["levels"], ensure_ascii=False),
                 sum(1 for r in dry["rows"] if r["level"] in ("BUY", "STRONG_BUY")),
                 "确认 BUY 分支未被真实数据触发" if not any(
                     r["level"] in ("BUY", "STRONG_BUY") for r in dry["rows"]) else "★ 有 BUY 命中"))
    print("\n产物：%s" % (workdir / "reports" / ("%s.md" % PROBE_DAY.replace("-", ""))))
    return 0 if not failed else 1


def _codes(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    return [c.strip().upper() for c in raw.split(",") if c.strip()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="BUY 路径探针：合成输入跑通买入分支并逐环断言")
    ap.add_argument("--dry-run", action="store_true", help="额外扫真实产出，确认 BUY 未触发")
    ap.add_argument("--json", action="store_true", help="只输出机器可读结果")
    ap.add_argument("--live", action="store_true", help="三席改用真实 LLM 客户端（联网）")
    ap.add_argument("--live-codes", default=None,
                    help="逗号分隔的真实代码，如 001228.SZ,301081.SZ；用真实四席/档位跑真实风控三席")
    ap.add_argument("--workdir", default=None, help="合成样本与日报输出目录（默认 tmp/buy_path_probe）")
    args = ap.parse_args(argv)

    wd = Path(args.workdir) if args.workdir else None
    if wd is not None and not wd.is_absolute():
        wd = REPO / wd

    if args.json:
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run(args.dry_run, args.live, wd, _codes(args.live_codes))
        print(json.dumps({
            "returncode": rc,
            "checks": CHECKS,
            "findings": FINDINGS,
            "intercepted": INTERCEPTED,
            "summary": {"total": len(CHECKS),
                        "passed": sum(1 for c in CHECKS if c["ok"]),
                        "failed": sum(1 for c in CHECKS if not c["ok"]),
                        "findings": len(FINDINGS),
                        "intercepted": len(INTERCEPTED)},
        }, ensure_ascii=False, indent=1))
        return rc

    return run(args.dry_run, args.live, wd, _codes(args.live_codes))


if __name__ == "__main__":
    raise SystemExit(main())
