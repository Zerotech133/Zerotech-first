# -*- coding: utf-8 -*-
"""tools/daily_report.py — 投研日报 v1：采集 + 渲染 + CLI（A 席 report-core）。

契约：docs/ops/2026-11-17_投研日报v1_接口契约.md（2026-11-17）

    python -X utf8 tools/daily_report.py --date 2026-11-17 --out reports/20261117.md
    python -X utf8 tools/daily_report.py --date 2026-11-17 --json
    python -X utf8 tools/daily_report.py --date 2026-11-17          # 默认 reports/20261117.md

设计要点（对齐契约）：

1. **单一事实源**：所有档位/置信度/理由/止损全部从
   `agent_platform/data/research/<YYYYMMDD>/*.json` 原样取，不重算、不估算。
2. **只读**：本模块不写 `agent_platform/data/research/**`，输出只落 `reports/`。
3. **缺数据要明说**：键不存在、值为 null、字段为空，一律渲染成「未附带」并
   同时记入 `field_gaps`，绝不静默跳过（空产出另有专门日报 + 退出码 2）。
4. **上一运行日从索引推断**：`research_index.jsonl` 里 `run_date < 今日` 的最大值。
   索引老记录缺 `run_date`（2026-11-16 那批就是），退回用 `file` 路径里的
   8 位日期段；索引完全推断不出时才扫 `research/*` 目录。都没有 → 「无对比基线」。
   推断来源写在 `prev_source` 与日报脚注里，便于复核。
5. **健康/缺口不自己实现**：调用 `tools/report_health.py` 的
   `collect_health` / `collect_gaps`（B 席）。模块未就绪时第五节写明「待接入」，
   不伪造数据。
6. **执行层不自己实现**（2026-11-17 t11）：对有 `summary.risk_plan` 且 `available=True`
   的标的，调用 `tools/trader_plan.py` 的 `build_plan()` 生成分批执行方案，第四节在
   「风控」行后追加「执行方案」块（mode / 分批 / 止损跟踪 / 放弃条件 / 样本量）。
   行情特征只从产出 JSON 的 `volume` 块搬运（没有就传 None → Trader 走「需人工」分支），
   **本模块不算 ATR、不编价格**。没有 `risk_plan` 的（HOLD 等非方向性结论）不硬调，
   写「无执行方案（非方向性结论）」；Trader 抛异常只降级成一行提示，六节照常出。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from statistics import median

REPO = Path(__file__).resolve().parent.parent
RESEARCH = REPO / "agent_platform" / "data" / "research"
INDEX = REPO / "agent_platform" / "data" / "research_index.jsonl"
REPORTS = REPO / "reports"

MISSING = "未附带"
SEAT_ORDER = ("T1", "T2", "N1", "F1")
LEVEL_ORDER = ("STRONG_BUY", "BUY", "HOLD", "SELL", "STRONG_SELL")
DIRECTIONAL = ("BUY", "STRONG_BUY", "SELL", "STRONG_SELL", "STRONG_SELL")
_YMD_RE = re.compile(r"(\d{8})")


# --------------------------------------------------------------------------- #
# 基础设施
# --------------------------------------------------------------------------- #
def _now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _rel(p: Path) -> str:
    """相对仓库路径（正斜杠，便于贴进 markdown）；不在仓库内时回退绝对路径。"""
    try:
        return Path(p).relative_to(REPO).as_posix()
    except ValueError:
        return str(p)


def _strip_end(s: str) -> str:
    """去掉句末的 。；，—— 拼接列表时避免「。；」连写。"""
    return str(s).strip().rstrip("。；;，,、 ") or str(s).strip()


def _ymd(run_date: str) -> str:
    return str(run_date).replace("-", "")


def _cell(text) -> str:
    """表格单元格转义：竖线会打断 markdown 表，换行会打断行。"""
    s = MISSING if text is None or text == "" else str(text)
    return s.replace("|", "｜").replace("\r", " ").replace("\n", " ").strip()


def _fmt_num(v, nd: int = 1) -> str:
    if v is None or v == "":
        return MISSING
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == int(f) and nd <= 0:
        return str(int(f))
    return ("%." + str(nd) + "f") % f


def _clip(text, n: int = 96) -> str:
    if text is None or text == "":
        return MISSING
    s = str(text).replace("\n", " ").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _get(doc: dict, *path, gaps: list | None = None):
    """按路径取值；任一层缺失/为 None 时返回 None 并（可选）登记缺口。"""
    cur = doc
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            if gaps is not None:
                gaps.append(".".join(path))
            return None
        cur = cur[key]
        if cur is None:
            if gaps is not None:
                gaps.append(".".join(path))
            return None
    return cur


# --------------------------------------------------------------------------- #
# 索引与基线日
# --------------------------------------------------------------------------- #
def _read_index() -> list[dict]:
    if not INDEX.is_file():
        return []
    rows: list[dict] = []
    for line in INDEX.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _index_row_date(row: dict) -> str | None:
    """索引行的运行日：优先 run_date；老记录缺它时从 file 路径的 8 位日期段取。"""
    rd = row.get("run_date")
    if rd:
        return str(rd)
    m = _YMD_RE.search(str(row.get("file") or ""))
    if m:
        raw = m.group(1)
        return "%s-%s-%s" % (raw[:4], raw[4:6], raw[6:])
    return None


def prev_run_date(run_date: str) -> tuple[str | None, str]:
    """推断上一运行日。返回 (日期 或 None, 来源说明)。"""
    cands: set[str] = set()
    for row in _read_index():
        d = _index_row_date(row)
        if d and d < run_date:
            cands.add(d)
    if cands:
        return max(cands), "research_index.jsonl（run_date 优先，缺则取 file 路径日期）"
    # 索引里没有更早的运行日 → 扫产出目录兜底（只读）
    dirs = []
    if RESEARCH.is_dir():
        for child in RESEARCH.iterdir():
            if child.is_dir() and re.fullmatch(r"\d{8}", child.name):
                d = "%s-%s-%s" % (child.name[:4], child.name[4:6], child.name[6:])
                if d < run_date:
                    dirs.append(d)
    if dirs:
        return max(dirs), "产出目录扫描（索引无更早 run_date）"
    return None, "索引与产出目录里都没有早于 %s 的运行日" % run_date


# --------------------------------------------------------------------------- #
# 采集
# --------------------------------------------------------------------------- #
def _load_docs(day: str) -> tuple[list[tuple[Path, dict]], list[str]]:
    """读某日全部单只 JSON。返回 (成功列表, 问题列表)。"""
    d = RESEARCH / _ymd(day)
    docs: list[tuple[Path, dict]] = []
    problems: list[str] = []
    if not d.is_dir():
        return docs, problems
    for f in sorted(d.glob("*.json")):
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            problems.append("无法解析 %s：%s" % (_rel(f), exc))
            continue
        if not isinstance(doc, dict):
            problems.append("%s 不是 JSON 对象，已跳过" % _rel(f))
            continue
        docs.append((f, doc))
    return docs, problems


def _seat_block(doc: dict) -> dict:
    """四席摘要：立场 + 置信度 + ok/mode；缺的一律写 MISSING。"""
    seats = doc.get("seats") if isinstance(doc.get("seats"), dict) else {}
    out = {}
    names = list(SEAT_ORDER) + [k for k in seats if k not in SEAT_ORDER]
    for name in names:
        s = seats.get(name)
        if not isinstance(s, dict):
            out[name] = {"ok": None, "mode": None, "stance": None,
                         "confidence": None, "verdict": None}
            continue
        res = s.get("result") if isinstance(s.get("result"), dict) else {}
        out[name] = {
            "ok": s.get("ok"),
            "mode": s.get("mode"),
            "stance": res.get("stance"),
            "confidence": res.get("confidence"),
            "verdict": res.get("verdict"),
            "evidence_missing": res.get("evidence_missing") or [],
        }
    return out


def _risk_block(summary: dict, gaps: list) -> dict:
    rp = summary.get("risk_plan")
    if not isinstance(rp, dict):
        if "risk_plan" not in summary:
            gaps.append("summary.risk_plan（HOLD 等非方向性结论不产出该键）")
        return {"available": False, "note": None, "position_pct": None,
                "position_range": None, "stop_loss": None,
                "risk_per_trade_pct": None, "max_drawdown_pct": None,
                "actionable": None, "vetoed_by": [], "plan_note": None,
                "position_cap": None, "seats_ok": None, "seats_missing": []}
    return {
        "available": bool(rp.get("available")),
        "note": rp.get("note"),
        "position_pct": rp.get("position_pct"),
        "position_range": rp.get("position_range"),
        "stop_loss": rp.get("stop_loss"),
        "risk_per_trade_pct": rp.get("risk_per_trade_pct"),
        "max_drawdown_pct": rp.get("max_drawdown_pct"),
        "actionable": rp.get("actionable"),
        "vetoed_by": rp.get("vetoed_by") or [],
        "plan_note": rp.get("note"),
        # 2026-11-17 t11：Trader 层要用的护栏字段，原样透传（不改上游语义）
        #   position_cap = 风控上限（F6）；seats_ok/seats_missing = 三席参与情况（F7）
        "position_cap": rp.get("position_cap"),
        "seats_ok": rp.get("seats_ok"),
        "seats_usable": rp.get("seats_usable"),
        "seats_missing": rp.get("seats_missing") or [],
    }


def _item_from_doc(path: Path, doc: dict) -> dict:
    gaps: list[str] = []
    summary = doc.get("summary") if isinstance(doc.get("summary"), dict) else {}
    final = doc.get("final_decision") if isinstance(doc.get("final_decision"), dict) else None
    if summary == {}:
        gaps.append("summary")
    if final is None:
        gaps.append("final_decision（决胜席未产出，本轮该键为 null）")
    debate_log = doc.get("debate_log") if isinstance(doc.get("debate_log"), list) else []
    if "debate_log" not in doc:
        gaps.append("debate_log")
    terminated = doc.get("debate_terminated") if isinstance(doc.get("debate_terminated"), dict) else None
    if "debate_terminated" not in doc:
        gaps.append("debate_terminated")

    seats = _seat_block(doc)
    evidence_missing = {k: (v.get("evidence_missing") or []) for k, v in seats.items()}

    level = summary.get("recommendation_level")
    if level is None:
        gaps.append("summary.recommendation_level")
    conf = summary.get("confidence_score")
    if conf is None:
        gaps.append("summary.confidence_score")
    risk_level = summary.get("risk_level")
    if risk_level is None:
        gaps.append("summary.risk_level")

    rationale = (final or {}).get("rationale") or summary.get("rationale")
    if not rationale:
        gaps.append("final_decision.rationale / summary.rationale")

    risk = _risk_block(summary, gaps)

    stance_counts = summary.get("stance_counts") or {}
    if not stance_counts:
        computed = {}
        for v in seats.values():
            st = v.get("stance") or "unknown"
            computed[st] = computed.get(st, 0) + 1
        stance_counts = computed
        gaps.append("summary.stance_counts（已按四席立场计数兜底，非原文字段）")

    debate = {
        "rounds": len(debate_log) if debate_log else (0 if "debate_log" in doc else None),
        "debate_log_null": doc.get("debate_log") is None,
        "terminated": terminated,
        "log": debate_log,
    }

    return {
        "code": doc.get("code") or path.stem,
        "name": doc.get("name"),
        "level": level,
        "confidence": conf,
        "risk_level": risk_level,
        "rationale": rationale,
        "final_rationale": (final or {}).get("rationale"),
        "decisive_evidence": (final or {}).get("decisive_evidence") or summary.get("decisive_evidence") or [],
        "rejected_arguments": (final or {}).get("rejected_arguments") or summary.get("rejected_arguments") or [],
        "decided_by": summary.get("decided_by"),
        "rule_level": summary.get("rule_level"),
        "rule_confidence": summary.get("rule_confidence"),
        "debated": summary.get("debated"),
        "debate_changed": summary.get("debate_changed"),
        "time_horizon": summary.get("time_horizon"),
        "target_price_min": summary.get("target_price_min"),
        "target_price_max": summary.get("target_price_max"),
        "target_price_note": summary.get("target_price_note"),
        "seats_ok": summary.get("seats_ok"),
        "seats_degraded": summary.get("seats_degraded"),
        "seats_total": summary.get("seats_total"),
        "seats": seats,
        "stances": summary.get("stances") or {k: v.get("stance") for k, v in seats.items()},
        "stance_counts": stance_counts,
        "risk_plan": risk,
        "position_text": (
            "%.1f%%" % float(risk["position_pct"]) if risk["position_pct"] is not None else MISSING
        ),
        "stop_text": _fmt_num(risk["stop_loss"], 2),
        "debate": debate,
        "evidence_missing": evidence_missing,
        "evidence_missing_all": [m for ms in evidence_missing.values() for m in ms],
        "pool_date": doc.get("pool_date"),
        "data_date": doc.get("data_date"),
        "run_date": doc.get("run_date"),
        # 第六节用；research JSON 目前不产出该键 → 保持 None，日报如实写「未附带」
        "volume": doc.get("volume") if isinstance(doc.get("volume"), dict) else None,
        "generated_at": doc.get("generated_at"),
        "model": doc.get("model"),
        "paper_only": doc.get("paper_only"),
        "not_a_trade": doc.get("not_a_trade"),
        "source_note": doc.get("source_note"),
        "pool_date_note": doc.get("pool_date_note"),
        "file": _rel(path),
        "field_gaps": gaps,
    }


def _distribution(items: list[dict]) -> dict:
    dist: dict[str, int] = {}
    for it in items:
        lv = it.get("level") or "未附带"
        dist[lv] = dist.get(lv, 0) + 1
    ordered = {}
    for lv in LEVEL_ORDER:
        if lv in dist:
            ordered[lv] = dist[lv]
    for lv in sorted(k for k in dist if k not in LEVEL_ORDER):
        ordered[lv] = dist[lv]
    return ordered


def _prev_snapshot(prev_date: str | None) -> tuple[dict | None, str]:
    """基线日快照：code -> {name, level, confidence}。目录缺失时退索引行。"""
    if not prev_date:
        return None, "索引与产出目录里都没有更早的运行日"
    docs, _ = _load_docs(prev_date)
    snap: dict[str, dict] = {}
    if docs:
        for path, doc in docs:
            summary = doc.get("summary") if isinstance(doc.get("summary"), dict) else {}
            code = doc.get("code") or path.stem
            snap[code] = {"code": code, "name": doc.get("name"),
                          "level": summary.get("recommendation_level"),
                          "confidence": summary.get("confidence_score")}
        return snap, "产出目录 %s" % _rel(RESEARCH / _ymd(prev_date))
    for row in _read_index():
        if _index_row_date(row) != prev_date:
            continue
        code = row.get("code")
        if not code:
            continue
        snap[code] = {"code": code, "name": row.get("name"),
                      "level": row.get("recommendation"),
                      "confidence": row.get("confidence")}
    if snap:
        return snap, "索引行（%s 无产出目录）" % prev_date
    return None, "基线日 %s 既无产出目录也无索引行" % prev_date


def _volume_stats(items: list[dict]) -> dict:
    """第六节用：量比中位数 / gap_up / 量价状态。当日 JSON 未附带 volume 时如实返回 None。

    `volume` 键的口径（产出方 2026-11-17 起补）：
        {"presented": bool, "vol_ratio_20": float|null, "volume_price": str|null,
         "gap_up": bool, "gap_up_pct": float|null, "open30_share": float|null, ...}

    - `presented=false` 表示该只本无量能画像，**整只跳过**，不得混进中位数（否则就是编数）；
    - 任一数值为 null 一律跳过，不进样本，不用 0 或均值替代；
    - `gap_up_pct` 原样披露（产出方定义），本模块不做二次换算。
    """
    ratios: list[float] = []
    presented_codes: list[str] = []
    skipped_codes: list[str] = []          # 显式 presented=false
    null_ratio_codes: list[str] = []       # presented=true 但量比为空
    gap_up_codes: list[str] = []
    gap_up_pct: dict[str, float] = {}
    price_states: dict[str, int] = {}

    for it in items:
        vol = it.get("volume")
        code = it.get("code") or "?"
        if not isinstance(vol, dict):
            continue
        if vol.get("presented") is False:
            skipped_codes.append(code)
            continue
        presented_codes.append(code)

        got_ratio = False
        for key in ("vol_ratio_20", "vol_ratio", "ratio"):
            v = vol.get(key)
            if isinstance(v, (int, float)):
                ratios.append(float(v))
                got_ratio = True
                break
        if not got_ratio:
            null_ratio_codes.append(code)

        if vol.get("gap_up") is True:
            gap_up_codes.append(code)
        pct = vol.get("gap_up_pct")
        if isinstance(pct, (int, float)):
            gap_up_pct[code] = round(float(pct), 2)

        state = vol.get("volume_price")
        if isinstance(state, str) and state.strip():
            price_states[state.strip()] = price_states.get(state.strip(), 0) + 1

    return {
        "presented": bool(presented_codes),
        "median_vol_ratio": round(median(ratios), 2) if ratios else None,
        "sample": len(ratios),
        "presented_codes": presented_codes,
        "skipped_codes": skipped_codes,
        "null_ratio_codes": null_ratio_codes,
        "gap_up_codes": gap_up_codes,
        "gap_up_pct": gap_up_pct,
        "price_states": price_states,
    }


def _load_health_module():
    """B 席模块（tools/report_health.py）。未就绪返回 (None, 原因)。"""
    tools_dir = str(REPO / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    try:
        import importlib
        mod = importlib.import_module("report_health")
    except Exception as exc:  # noqa: BLE001 — 任何导入失败都要降级成可见说明
        return None, "tools/report_health.py 未就绪（%s: %s）" % (type(exc).__name__, exc)
    missing = [fn for fn in ("collect_health", "collect_gaps") if not hasattr(mod, fn)]
    if missing:
        return None, "tools/report_health.py 缺函数：%s" % "、".join(missing)
    return mod, ""


# --------------------------------------------------------------------------- #
# Trader 层（B 席 tools/trader_plan.py）：风控计划 → 分批执行方案
# --------------------------------------------------------------------------- #
def _load_trader_module():
    """Trader 层模块。未就绪返回 (None, 原因)；本模块只消费它，不实现它。"""
    tools_dir = str(REPO / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    try:
        import importlib
        mod = importlib.import_module("trader_plan")
    except Exception as exc:  # noqa: BLE001 — 导入失败只降级，不影响六节
        return None, "tools/trader_plan.py 未就绪（%s: %s）" % (type(exc).__name__, exc)
    if not hasattr(mod, "build_plan"):
        return None, "tools/trader_plan.py 缺函数：build_plan"
    return mod, ""


def _quote_from_volume(vol) -> dict | None:
    """从产出 JSON 的 `volume` 块取行情特征给 Trader 层。

    **只搬运已有键，不推算**：没有 close 就留 None，没有 ATR 就是 None——
    绝不在这里从 K 线/涨跌幅自己算一个 ATR 出来（那等于凭空发明数字）。
    今天（2026-11-17）的产出里 `volume` 只偶尔存在，且没有 close/ATR，
    所以 Trader 会如实走「价位需人工设定」分支。
    """
    if not isinstance(vol, dict):
        return None
    return {
        "close": vol.get("close"),
        "atr_pct_14": vol.get("atr_pct_14", vol.get("atr_pct")),
        "low20": vol.get("low20"),
        "high20": vol.get("high20"),
        "vol_ratio_20": vol.get("vol_ratio_20", vol.get("vol_ratio")),
    }


def _attach_trader_plans(items: list[dict]) -> tuple[int, str]:
    """对有 risk_plan 且 available=True 的标的调用 Trader 层，结果写进 item["trader_plan"]。

    没有 risk_plan 的（HOLD/UNKNOWN 等非方向性结论）**不硬调**，保持 None。
    异常一律降级成 {"error": ...}，日报照常出（一节坏不拖垮整份报告）。
    """
    mod, reason = _load_trader_module()
    made = 0
    for it in items:
        rp = it.get("risk_plan") or {}
        if not rp.get("available"):
            it["trader_plan"] = None
            continue
        if mod is None:
            it["trader_plan"] = {"error": reason}
            continue
        try:
            it["trader_plan"] = mod.build_plan(
                it.get("level"), rp, _quote_from_volume(it.get("volume")),
                code=it.get("code"))
            made += 1
        except Exception as exc:  # noqa: BLE001 — Trader 层任何异常都不许炸掉日报
            it["trader_plan"] = {"error": "%s: %s" % (type(exc).__name__, exc)}
    return made, reason


def _trader_seats_note(it: dict, tp: dict) -> str:
    """执行方案的样本量说明。

    Trader 的方向闸门（mode=none）会提前返回，basis_legend 里没有 seats_note；
    此时退回风控计划自己的 `seats_ok`（risk_panel F7 字段）——**这一层不猜**，
    拿不到就写「未附带」。
    """
    note = (tp.get("basis_legend") or {}).get("seats_note")
    if note:
        return note
    seats = (it.get("risk_plan") or {}).get("seats_ok")
    if seats is None:
        return MISSING
    return "风控 %s/3 席参与" % seats


def _trader_block(it: dict) -> list[str]:
    """第四节「执行方案」块的渲染。缺数据明说，失败降级成一行。"""
    tp = it.get("trader_plan")
    if tp is None:
        return ["- **执行方案**：无执行方案（非方向性结论，风控未给 `summary.risk_plan`）"]
    if isinstance(tp, dict) and "error" in tp:
        return ["- **执行方案**：生成失败——%s（本节跳过，不影响其余内容）"
                % _clip(tp.get("error"), 120)]
    seats_note = _trader_seats_note(it, tp)
    mode = tp.get("mode") or MISSING
    reason = _strip_end(_clip(tp.get("reason"), 140)) if tp.get("reason") else ""
    tranches = tp.get("tranches") or []
    if mode == "none" or not tranches:
        return ["- **执行方案**：无（mode=%s｜%s｜%s）" % (mode, reason or MISSING, seats_note)]

    head = "- **执行方案**：mode=%s｜总仓位 %s%%（来源 `%s`）｜%s" % (
        mode, _fmt_num(tp.get("sizing_pct"), 1), tp.get("sizing_source") or MISSING, seats_note)
    lines = [head]
    marks = {1: "①", 2: "②", 3: "③", 4: "④"}
    parts = []
    for t in tranches:
        price = ("%.2f" % t["price"]) if isinstance(t.get("price"), (int, float)) else "需人工"
        parts.append("%s %s%%（组合 %s%%）@%s — %s" % (
            marks.get(t.get("seq"), "第%s批" % t.get("seq")),
            _fmt_num(t.get("pct_of_plan"), 1), _fmt_num(t.get("pct_of_portfolio"), 2),
            price, _strip_end(_clip(t.get("trigger"), 64))))
    lines.append("  - 分批：%s" % "；".join(parts))

    sm = ["%s（%s → %s）" % (
        s.get("rule"), _strip_end(_clip(s.get("trigger"), 34)), _strip_end(_clip(s.get("action"), 56)))
        for s in (tp.get("stop_management") or [])]
    if sm:
        lines.append("  - 止损跟踪：%s" % "；".join(sm))
    ab = ["%s：%s" % (a.get("rule"), _strip_end(_clip(a.get("condition"), 40)))
          for a in (tp.get("abort_conditions") or [])]
    if ab:
        lines.append("  - 放弃条件：%s" % "；".join(ab))
    manual = [m.get("item") for m in (tp.get("manual_inputs") or [])]
    if manual:
        lines.append("  - 需人工：%s" % "、".join(str(x) for x in manual))
    if reason:
        lines.append("  - 说明：%s" % reason)
    return lines


def collect_day(run_date: str) -> dict:
    """采集当日全部事实。返回 items/distribution/prev_distribution/changes/health/gaps。"""
    run_date = str(run_date)
    docs, problems = _load_docs(run_date)
    items = [_item_from_doc(p, d) for p, d in docs]

    distribution = _distribution(items)
    prev_date, prev_source = prev_run_date(run_date)
    prev_snap, prev_note = _prev_snapshot(prev_date)
    prev_distribution = None
    changes: dict = {
        "baseline_date": prev_date,
        "baseline_note": prev_note,
        "entered": [], "exited": [], "level_changed": [], "confidence_changed": [],
        "has_baseline": prev_snap is not None,
        "any_change": False,
    }
    if prev_snap:
        prev_distribution = _distribution(
            [{"level": v.get("level")} for v in prev_snap.values()]
        )
        cur_codes = {it["code"] for it in items}
        for code, prev in prev_snap.items():
            if code not in cur_codes:
                changes["exited"].append({"code": code, "name": prev.get("name"),
                                          "level": prev.get("level"),
                                          "confidence": prev.get("confidence")})
        for it in items:
            prev = prev_snap.get(it["code"])
            if prev is None:
                changes["entered"].append({"code": it["code"], "name": it.get("name"),
                                           "level": it.get("level"),
                                           "confidence": it.get("confidence")})
                continue
            if (prev.get("level") or None) != (it.get("level") or None):
                changes["level_changed"].append({
                    "code": it["code"], "name": it.get("name"),
                    "from_level": prev.get("level"), "to_level": it.get("level"),
                    "from_confidence": prev.get("confidence"),
                    "to_confidence": it.get("confidence"),
                })
            else:
                a, b = prev.get("confidence"), it.get("confidence")
                if isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(b - a) >= 0.05:
                    changes["confidence_changed"].append({
                        "code": it["code"], "name": it.get("name"),
                        "level": it.get("level"), "from_confidence": a, "to_confidence": b,
                        "delta": round(b - a, 1),
                    })
        changes["any_change"] = bool(
            changes["entered"] or changes["exited"] or changes["level_changed"]
        )

    degraded_total = 0
    for it in items:
        try:
            degraded_total += int(it.get("seats_degraded") or 0)
        except (TypeError, ValueError):
            pass

    mod, health_reason = _load_health_module()
    health = None
    gaps = None
    # B 席 collect_gaps 的契约是「每只标的的 seats[*].result.evidence_missing」，
    # 因此传原始 research JSON（不是本模块压平后的 item）。
    raw_docs = [d for _p, d in docs]
    if mod is not None:
        try:
            health = mod.collect_health(run_date)
            health_reason = ""
        except Exception as exc:  # noqa: BLE001
            health_reason = "collect_health 调用失败（%s: %s）" % (type(exc).__name__, exc)
        try:
            gaps = mod.collect_gaps(raw_docs)
        except Exception as exc:  # noqa: BLE001
            gaps = None
            health_reason = (health_reason + "；" if health_reason else "") + \
                "collect_gaps 调用失败（%s: %s）" % (type(exc).__name__, exc)

    with_gaps = sum(1 for it in items if it["field_gaps"])
    # Trader 层（t11）：有 risk_plan 的标的额外算一份分批执行方案；失败只降级不抛
    trader_made, trader_reason = _attach_trader_plans(items)
    return {
        "run_date": run_date,
        "collected_at": _now_iso(),
        "source_dir": _rel(RESEARCH / _ymd(run_date)),
        "index_path": _rel(INDEX),
        "count": len(items),
        "degraded_total": degraded_total,
        "items": items,
        "distribution": distribution,
        "prev_run_date": prev_date,
        "prev_source": prev_source,
        "prev_distribution": prev_distribution,
        "changes": changes,
        "volume": _volume_stats(items),
        "health": health,
        "health_status": "ok" if health is not None else "pending",
        "health_reason": health_reason,
        "gaps": gaps,
        "trader_plans": trader_made,
        "trader_reason": trader_reason,
        "problems": problems,
        "field_gap_items": with_gaps,
        "has_data": bool(items),
    }


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def _render_overview(data: dict) -> list[str]:
    items, dist = data["items"], data["distribution"]
    total = len(items)
    out = ["## 一、今日概览", ""]
    if not items:
        out += ["> **今日无产出**：`%s` 下没有解析成功的 JSON。" % data["source_dir"], ""]
        return out

    out.append("| 档位 | 只数 | 占比 |")
    out.append("|---|---:|---:|")
    for lv, n in dist.items():
        out.append("| %s | %d | %.0f%% |" % (lv, n, 100.0 * n / total))
    out.append("| **合计** | **%d** | 100%% |" % total)
    out.append("")

    ok = sum(1 for it in items if it.get("seats_ok"))
    degr = sum(1 for it in items if (it.get("seats_degraded") or 0))
    out.append("- 覆盖 **%d** 只；四席齐全 %d 只，发生过席位降级 %d 只（降级累计 %d 次）"
               % (total, ok, degr, data["degraded_total"]))
    pool_dates = sorted({str(it.get("pool_date")) for it in items if it.get("pool_date")})
    if pool_dates:
        out.append("- 池日期：%s（运行日 %s）" % ("、".join(pool_dates), data["run_date"]))
    models = sorted({str(it.get("model")) for it in items if it.get("model")})
    if models:
        out.append("- 模型：%s" % "、".join(models))

    ch = data["changes"]
    out.append("")
    out.append("### 与上一运行日对比")
    out.append("")
    if not ch.get("has_baseline"):
        out.append("- **无对比基线**：%s（推断来源：%s）。新增/退出/变档均无法判定。"
                   % (ch.get("baseline_note") or "索引里没有更早的运行日", data.get("prev_source")))
    else:
        out.append("- 基线日：**%s**（%s）" % (ch["baseline_date"], data.get("prev_source")))
        prev_dist = data.get("prev_distribution") or {}
        if prev_dist:
            out.append("- 档位分布：%s → **今日** %s" % (
                "、".join("%s %d" % (k, v) for k, v in prev_dist.items()),
                "、".join("%s %d" % (k, v) for k, v in dist.items())))
        out.append("- 档位变化：新增 **%d** 只、退出 **%d** 只、变档 **%d** 只"
                   % (len(ch["entered"]), len(ch["exited"]), len(ch["level_changed"])))
        if ch["entered"]:
            out.append("- 新增：%s" % "、".join(
                "%s(%s)" % (e["code"], e.get("level") or MISSING) for e in ch["entered"]))
        if ch["exited"]:
            out.append("- 退出：%s" % "、".join(
                "%s(%s)" % (e["code"], e.get("level") or MISSING) for e in ch["exited"]))
        if not ch["any_change"]:
            out.append("- 档位无实质变化：本轮与基线一致")
    out.append("")
    return out


def _render_conclusion_table(data: dict) -> list[str]:
    items = data["items"]
    out = ["## 二、结论表", ""]
    if not items:
        out += ["> 今日无产出，结论表为空。", ""]
        return out
    ranked = sorted(items, key=lambda it: (
        -(float(it["confidence"]) if isinstance(it.get("confidence"), (int, float)) else -1.0),
        it.get("code") or ""))
    out.append("按置信度降序。仓位/止损取自 `summary.risk_plan`；非方向性结论（HOLD）"
               "通常不产出该键，按「%s」如实标注。" % MISSING)
    out.append("")
    out.append("| # | 代码 | 名称 | 档位 | 置信度 | 风险 | 一句话理由 | 仓位 | 止损 |")
    out.append("|---:|---|---|---|---:|---|---|---|---:|")
    for i, it in enumerate(ranked, 1):
        out.append("| %d | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            i,
            _cell(it.get("code")),
            _cell(it.get("name")),
            _cell(it.get("level")),
            _fmt_num(it.get("confidence"), 1),
            _cell(it.get("risk_level")),
            _cell(_clip(it.get("rationale"), 70)),
            _cell(it.get("position_text")),
            _cell(it.get("stop_text")),
        ))
    out.append("")
    return out


def _render_changes(data: dict) -> list[str]:
    items_by_code = {it["code"]: it for it in data["items"]}
    ch = data["changes"]
    out = ["## 三、变档追踪", ""]
    if not ch.get("has_baseline"):
        out += ["> **无对比基线**：%s，无法判定变档。" % (ch.get("baseline_note") or "缺少上一运行日"), ""]
        return out
    if not (ch["entered"] or ch["exited"] or ch["level_changed"]):
        out += ["> 基线日 %s → 今日 %s：档位零变动。" % (ch["baseline_date"], data["run_date"]), ""]
        if ch.get("confidence_changed"):
            out.append("置信度仍有小幅漂移（未达变档），供参考：")
            out.append("")
            out.append("| 代码 | 名称 | 档位 | 基线置信度 | 今日置信度 | 变化 |")
            out.append("|---|---|---|---:|---:|---:|")
            for c in ch["confidence_changed"]:
                out.append("| %s | %s | %s | %s | %s | %+.1f |" % (
                    _cell(c["code"]), _cell(c.get("name")), _cell(c.get("level")),
                    _fmt_num(c["from_confidence"], 1), _fmt_num(c["to_confidence"], 1),
                    c["delta"]))
            out.append("")
        return out

    if ch["level_changed"]:
        out.append("### 档位变动（%d）" % len(ch["level_changed"]))
        out.append("")
        out.append("| 代码 | 名称 | 基线档位 | 今日档位 | 置信度变化 | 今日理由 |")
        out.append("|---|---|---|---|---|---|")
        for c in ch["level_changed"]:
            it = items_by_code.get(c["code"]) or {}
            out.append("| %s | %s | %s | %s | %s → %s | %s |" % (
                _cell(c["code"]), _cell(c.get("name")),
                _cell(c.get("from_level")), _cell(c.get("to_level")),
                _fmt_num(c.get("from_confidence"), 1), _fmt_num(c.get("to_confidence"), 1),
                _cell(_clip(it.get("rationale"), 60))))
        out.append("")
    if ch["entered"]:
        out.append("### 新进池（%d）" % len(ch["entered"]))
        out.append("")
        out.append("| 代码 | 名称 | 今日档位 | 置信度 |")
        out.append("|---|---|---|---:|")
        for c in ch["entered"]:
            out.append("| %s | %s | %s | %s |" % (
                _cell(c["code"]), _cell(c.get("name")),
                _cell(c.get("level")), _fmt_num(c.get("confidence"), 1)))
        out.append("")
    if ch["exited"]:
        out.append("### 退出追踪（%d）" % len(ch["exited"]))
        out.append("")
        out.append("| 代码 | 名称 | 基线档位 | 基线置信度 |")
        out.append("|---|---|---|---:|")
        for c in ch["exited"]:
            out.append("| %s | %s | %s | %s |" % (
                _cell(c["code"]), _cell(c.get("name")),
                _cell(c.get("level")), _fmt_num(c.get("confidence"), 1)))
        out.append("")
    return out


def _stance_line(it: dict) -> str:
    parts = []
    for name, s in (it.get("seats") or {}).items():
        stance = s.get("stance") or MISSING
        conf = s.get("confidence")
        ok = s.get("ok")
        flag = "" if ok else "（%s）" % ("失败" if ok is False else MISSING)
        parts.append("%s %s%s（%s）" % (name, stance, flag, _fmt_num(conf, 2)))
    return "｜".join(parts) if parts else MISSING


def _debate_line(it: dict) -> str:
    dbg = it.get("debate") or {}
    term = dbg.get("terminated")
    rounds = dbg.get("rounds")
    if rounds is None:
        return "%s（原 JSON 无 debate_log 键）" % MISSING
    if not rounds:
        return "%s（debate_log 为 null，本只未进入辩论；summary.debated=%s）" % (
            MISSING, it.get("debated"))
    if term:
        early = "提前终止于第 %s 轮（%s）" % (term.get("at_round"), term.get("reason") or "无说明") \
            if term.get("early") else "未提前终止"
        sim = term.get("max_similarity")
        sim_txt = "最大相似度 %s" % _fmt_num(sim, 2) if sim is not None else "最大相似度%s" % MISSING
        changed = {True: "是", False: "否"}.get(it.get("debate_changed"), MISSING)
        return "%d 轮，%s，%s；辩论改变结论：%s" % (rounds, early, sim_txt, changed)
    return "%d 轮；终止原因/相似度%s（debate_terminated 为 null）" % (rounds, MISSING)


def _render_details(data: dict) -> list[str]:
    out = ["## 四、逐只详述", ""]
    if not data["items"]:
        out += ["> 今日无产出。", ""]
        return out
    ranked = sorted(data["items"], key=lambda it: (
        -(float(it["confidence"]) if isinstance(it.get("confidence"), (int, float)) else -1.0),
        it.get("code") or ""))
    for it in ranked:
        out.append("### %s %s — %s｜置信度 %s｜风险 %s" % (
            it.get("code"), it.get("name") or MISSING,
            it.get("level") or MISSING,
            _fmt_num(it.get("confidence"), 1),
            it.get("risk_level") or MISSING))
        out.append("")
        out.append("- **四席立场**：%s；%s 席正常 / %s 席降级（总 %s 席）" % (
            _stance_line(it),
            it.get("seats_ok") if it.get("seats_ok") is not None else MISSING,
            it.get("seats_degraded") if it.get("seats_degraded") is not None else MISSING,
            it.get("seats_total") if it.get("seats_total") is not None else MISSING))
        out.append("- **辩论**：%s" % _debate_line(it))
        dec = it.get("decisive_evidence") or []
        out.append("- **决胜证据**：%s" % (
            "；".join("%d) %s" % (i, _strip_end(_clip(e, 120))) for i, e in enumerate(dec, 1))
            if dec else MISSING + "（final_decision 未产出，summary 亦无该字段）"))
        rj = it.get("rejected_arguments") or []
        out.append("- **被驳回论点**：%s" % (
            "；".join("%d) %s" % (i, _strip_end(_clip(e, 100))) for i, e in enumerate(rj, 1))
            if rj else MISSING + "（final_decision 未产出，summary 亦无该字段）"))
        rp = it.get("risk_plan") or {}
        if rp.get("available"):
            line = ("- **风控**：仓位 %s（区间 %s）｜单笔风险 %s%%｜止损 %s｜最大回撤 %s%%｜可执行：%s%s" % (
                _fmt_num(rp.get("position_pct"), 1),
                rp.get("position_range") if rp.get("position_range") is not None else MISSING,
                _fmt_num(rp.get("risk_per_trade_pct"), 2),
                _fmt_num(rp.get("stop_loss"), 2),
                _fmt_num(rp.get("max_drawdown_pct"), 1),
                {True: "是", False: "否"}.get(rp.get("actionable"), MISSING),
                ("；否决席：" + "、".join(rp["vetoed_by"])) if rp.get("vetoed_by") else ""))
            if rp.get("plan_note"):
                line += "｜说明：%s" % _strip_end(_clip(rp["plan_note"], 90))
            out.append(line)
        else:
            out.append("- **风控**：%s（`summary.risk_plan` 键缺失——非方向性结论不产出该键）" % MISSING)
        out += _trader_block(it)          # t11：风控之后接执行层（分批/止损跟踪/放弃条件）
        gaps = it.get("evidence_missing_all") or []
        gap_line = "- **数据缺口**：%s" % (
            "%d 条（四席合计，去重前）—— %s%s" % (
                len(gaps),
                "；".join(_strip_end(_clip(g, 80)) for g in gaps[:4]),
                "；…（全量见 JSON）" if len(gaps) > 4 else "")
            if gaps else MISSING)
        if it.get("field_gaps"):
            gap_line += "｜缺字段：%s" % "、".join(it["field_gaps"])
        out.append(gap_line)
        out.append("- **结论原文·出处**：%s（源文件 `%s`，生成于 %s；paper_only=%s，not_a_trade=%s）" % (
            _strip_end(_clip(it.get("rationale"), 150)),
            it.get("file"),
            it.get("generated_at") or MISSING,
            it.get("paper_only"), it.get("not_a_trade")))
        out.append("")
    return out


def _render_health(data: dict) -> list[str]:
    out = ["## 五、数据健康", ""]
    health = data.get("health")
    if not health:
        out.append("> **待接入**：%s。本节由 health-module（B 席，`tools/report_health.py`）"
                   "提供 `collect_health(run_date)`，接入后自动填充。" % (
                       data.get("health_reason") or "health-module 未就绪"))
        out.append("")
        return out
    log = health.get("log") or {}
    pool = health.get("pool") or {}
    out.append("| 项 | 值 |")
    out.append("|---|---|")
    out.append("| 当日运行次数 | %s |" % (log.get("runs") if log.get("runs") is not None else MISSING))
    by_script = log.get("by_script") or {}
    out.append("| 分脚本次数 | %s |" % (
        "、".join("%s×%s" % (k, v) for k, v in by_script.items()) if by_script else MISSING))
    out.append("| 派活退出码 | %s |" % (log.get("dispatch_exit") if log.get("dispatch_exit") is not None else MISSING))
    out.append("| 派活耗时 | %s |" % (
        "%.1fs" % log["dispatch_elapsed_s"] if isinstance(log.get("dispatch_elapsed_s"), (int, float)) else MISSING))
    out.append("| 池内只数 / 池日期 | %s / %s |" % (
        pool.get("count") if pool.get("count") is not None else MISSING,
        pool.get("pool_date") or MISSING))
    out.append("| 池日期=运行日 | %s |" % (
        {True: "是", False: "否"}.get(pool.get("same_as_run_date"), MISSING)))
    out.append("| 席位降级合计 | %s |" % (
        health.get("degraded_total") if health.get("degraded_total") is not None else MISSING))
    out.append("| 索引登记行数 | %s |" % (
        health.get("index_rows") if health.get("index_rows") is not None else MISSING))
    if health.get("index_rows_total") is not None:
        out.append("| 索引总行数 / 缺 run_date 行 | %s / %s |" % (
            health.get("index_rows_total"),
            health.get("index_rows_missing_run_date")
            if health.get("index_rows_missing_run_date") is not None else MISSING))
    if health.get("items_count") is not None:
        out.append("| 当日产出只数（health 侧复核） | %s |" % health.get("items_count"))
    if health.get("codes_degraded"):
        out.append("| 降级标的 | %s |" % "、".join(health["codes_degraded"]))
    out.append("")
    problems = health.get("problems") or []
    if problems:
        out.append("**问题**：")
        out.append("")
        for p in problems:
            out.append("- %s" % p)
    else:
        out.append("**问题**：无（健康）")
    out.append("")
    return out


def _render_risk_notice(data: dict) -> list[str]:
    out = ["## 六、风险提示", ""]
    vol = data.get("volume") or {}
    items = data.get("items") or []
    no_vol = [it.get("code") or "?" for it in items if not it.get("volume")]
    if vol.get("presented"):
        sample = vol.get("sample")
        out.append("- 全市场量比中位数：**%s**（按当日产出样本 %s 只计算%s）" % (
            _fmt_num(vol.get("median_vol_ratio"), 2),
            sample if sample is not None else MISSING,
            "；样本 < 3，不具代表性，仅供留痕" if isinstance(sample, int) and sample < 3 else ""))
        out.append("- 是否出现 `gap_up`：%s" % (
            "、".join(vol["gap_up_codes"]) if vol.get("gap_up_codes") else "今日未出现"))
        pct = vol.get("gap_up_pct") or {}
        if pct:
            out.append("- `gap_up_pct`（产出方原值，未换算）：%s"
                       % "、".join("%s %s" % (k, _fmt_num(v, 2)) for k, v in pct.items()))
        states = vol.get("price_states") or {}
        if states:
            out.append("- 量价状态分布：%s"
                       % "、".join("%s %d" % (k, v) for k, v in sorted(states.items(),
                                                                       key=lambda kv: -kv[1])))
        if no_vol:
            out.append("- 未附带量能数据的标的：%d/%d 只（%s）"
                       % (len(no_vol), len(items), "、".join(no_vol)))
        if vol.get("skipped_codes"):
            out.append("- 产出方标记 `presented=false`（不参与中位数）：%s"
                       % "、".join(vol["skipped_codes"]))
        if vol.get("null_ratio_codes"):
            out.append("- `vol_ratio_20` 为空（不参与中位数）：%s"
                       % "、".join(vol["null_ratio_codes"]))
    else:
        out.append("- 全市场量比中位数：**未附带量能数据**"
                   "（当日产出的单只 JSON 无 `volume` 字段，不估算、不用其他字段替代）")
        out.append("- 是否出现 `gap_up`：**未附带量能数据**"
                   "（同上，当日产出无法判断，不推断）")
        if items:
            out.append("- 未附带量能数据的标的：%d/%d 只（%s）"
                       % (len(no_vol), len(items), "、".join(no_vol) if no_vol else "无"))
        out.append("- 口径说明：单只 JSON 顶层键当前不含 `volume`；一旦产出方补上 "
                   "`volume.vol_ratio` / `volume.vol_ratio_20` 与 `volume.gap_up`，"
                   "本节会自动计算中位数并列出 gap_up 标的（已用临时样本验证该分支）。")
    out.append("")

    gaps = data.get("gaps")
    if gaps:
        top = gaps.get("top") or []
        if top:
            out.append("### 数据缺口 Top（来自 collect_gaps）")
            out.append("")
            out.append("| 缺口 | 出现只数 |")
            out.append("|---|---:|")
            for g in top:
                out.append("| %s | %s |" % (_cell(_clip(g.get("text"), 110)), g.get("count")))
            out.append("")
        cov = gaps.get("coverage") or {}
        if cov:
            parts = []
            for k, v in cov.items():
                if isinstance(v, (list, tuple)):
                    parts.append("%s=%d" % (k, len(v)))
                else:
                    parts.append("%s=%s" % (k, v))
            out.append("- 覆盖缺口：%s" % "、".join(parts))
            if cov.get("note"):
                out.append("  - %s" % cov["note"])
            out.append("")
        if gaps.get("total_entries") is not None:
            out.append("- 缺口条目合计（去重后按标的）：%s 条；无缺口标的：%s" % (
                gaps.get("total_entries"),
                "、".join(gaps.get("codes_without_gaps") or []) or "无"))
            out.append("")
    else:
        out.append("> **待接入**：数据缺口汇总由 health-module 的 `collect_gaps(items)` 提供，"
                   "接入后本节自动列出缺口 Top。当前每只标的的缺口见第四节「数据缺口」行。")
        out.append("")

    if data.get("problems"):
        out.append("### 采集问题")
        out.append("")
        for p in data["problems"]:
            out.append("- %s" % p)
        out.append("")
    total_missing = sum(len(it.get("evidence_missing_all") or []) for it in data["items"])
    items_with_gaps = sum(1 for it in data["items"] if it.get("evidence_missing_all"))
    out.append("> 声明：报告仅为研究记录（paper_only / not_a_trade），不构成交易指令。"
               "四席缺口条目合计 %d 条，涉及 %d/%d 只标的；%d 只存在缺字段（见第四节「缺字段」行）。"
               % (total_missing, items_with_gaps, data.get("count") or 0,
                  data.get("field_gap_items") or 0))
    out.append("")
    return out


def render_markdown(data: dict) -> str:
    """按契约六节渲染。第五、六节由 health-module 提供数据，未就绪时明确标注待接入。"""
    run_date = data.get("run_date") or MISSING
    lines = ["# 投研日报 %s" % run_date, ""]
    lines.append("> 生成时间 %s ｜ 采集自 `%s` ｜ 覆盖 %s 只 ｜ 基线日 %s" % (
        data.get("collected_at") or MISSING,
        data.get("source_dir") or MISSING,
        data.get("count") if data.get("count") is not None else MISSING,
        data.get("prev_run_date") or "无对比基线"))
    lines.append("")
    lines += _render_overview(data)
    lines += _render_conclusion_table(data)
    lines += _render_changes(data)
    lines += _render_details(data)
    lines += _render_health(data)
    lines += _render_risk_notice(data)
    lines.append("---")
    lines.append("")
    lines.append("_数据来源：`%s`、`%s`；上一运行日推断来源：%s。_"
                 % (data.get("source_dir") or MISSING,
                    data.get("index_path") or MISSING,
                    data.get("prev_source") or "无对比基线"))
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _resolve_out(out: str | None, run_date: str) -> Path:
    if out:
        p = Path(out)
        return p if p.is_absolute() else (REPO / p)
    return REPORTS / ("%s.md" % _ymd(run_date))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="投研日报 v1：读 research/<日期>/*.json 渲染人可读日报")
    ap.add_argument("--date", default=dt.date.today().isoformat(),
                    help="运行日 YYYY-MM-DD，默认今天")
    ap.add_argument("--out", default=None,
                    help="markdown 输出路径（相对仓库根或绝对），默认 reports/<YYYYMMDD>.md")
    ap.add_argument("--json", action="store_true", help="打印采集结构 JSON 到 stdout（不写 md）")
    args = ap.parse_args(argv)

    try:
        dt.date.fromisoformat(args.date)
    except ValueError:
        print("[daily_report] --date 需为 YYYY-MM-DD：%s" % args.date, file=sys.stderr)
        return 1

    data = collect_day(args.date)

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=1))
        return 0 if data["has_data"] else 2

    md = render_markdown(data)
    out_path = _resolve_out(args.out, args.date)
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(md, encoding="utf-8")
    except OSError as exc:
        print("[daily_report] 写失败 %s：%s" % (out_path, exc), file=sys.stderr)
        return 1

    print("[daily_report] %s → %s" % (args.date, _rel(out_path)))
    print("[daily_report] 覆盖 %d 只｜档位 %s｜基线日 %s"
          % (data["count"],
             "、".join("%s %d" % (k, v) for k, v in data["distribution"].items()) or MISSING,
             data["prev_run_date"] or "无对比基线"))
    if data["field_gap_items"]:
        print("[daily_report] 有 %d 只存在缺字段，已在第四节「缺字段」行标注"
              % data["field_gap_items"])
    if data["health"] is None:
        print("[daily_report] 第五节：%s" % (data["health_reason"] or "health-module 未就绪"),
              file=sys.stderr)
    if not data["has_data"]:
        print("[daily_report] 今日无产出（退出码 2）", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
