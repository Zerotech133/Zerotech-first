# -*- coding: utf-8 -*-
"""tools/test_daily_report.py — 投研日报 v1 测试（B 席 health-module 交付）。

契约：docs/ops/2026-11-17_投研日报v1_接口契约.md
覆盖 A 席 `tools/daily_report.py`（collect_day / render_markdown / main）与 B 席
`tools/report_health.py`（collect_gaps）接缝。

设计原则：
- **不依赖真实产出目录**：所有样本用 tmp_path 现造，路径常量按模块 monkeypatch；
  池接口用 monkeypatch 掉 `_fetch_pool`，测试不访问网络、不读 logs/、不读 research/**。
- 断言「缺数据要明说」：缺 risk_plan / 缺 debate_log / 缺 name 都必须渲染成「未附带」，
  而不是抛 KeyError、也不是静默跳过。
- 一个用例一个断言语义，失败时能直接看出是哪条契约被破坏。

跑法：python -X utf8 -m pytest tools/test_daily_report.py -q
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import daily_report  # noqa: E402  — A 席主入口
import report_health  # noqa: E402  — B 席模块；必须按同一模块名导入，collect_day 才认

DAY = "2026-11-17"
PREV = "2026-11-16"
SECTIONS = ("## 一、今日概览", "## 二、结论表", "## 三、变档追踪",
            "## 四、逐只详述", "## 五、数据健康", "## 六、风险提示")
MISSING = daily_report.MISSING


# --------------------------------------------------------------------------- #
# 样本构造
# --------------------------------------------------------------------------- #
def _seat(stance: str, conf: float = 0.5, ok: bool = True,
          evidence: list[str] | None = None) -> dict:
    return {
        "ok": ok, "mode": "normal",
        "result": {"stance": stance,
                   "verdict": "%s 席结论（测试样本，非真实研判）" % stance,
                   "points": ["要点A", "要点B"], "risks": ["风险A"],
                   "evidence_missing": list(evidence or []),
                   "confidence": conf},
    }


def make_doc(code: str = "001228.SZ", name: str = "永泰运", level: str = "BUY",
             conf: float = 62.0, risk_level: str = "MEDIUM",
             rationale: str = "决胜席：量价与事件耦合支持方向性结论（测试样本）。",
             with_risk_plan: bool = True, with_debate_log: bool = True,
             with_terminated: bool = True, with_final: bool = True,
             run_date: str = DAY, pool_date: str = PREV,
             evidence: list[str] | None = None,
             volume: dict | None = None) -> dict:
    """一只标的的完整 research JSON 样本；用参数剥字段来造「缺数据」用例。"""
    summary = {
        "recommendation_level": level,
        "confidence_score": conf,
        "risk_level": risk_level,
        "time_horizon": "MEDIUM",
        "rationale": rationale,
        "stances": {"T1": "bull", "T2": "bear", "N1": "neutral", "F1": "neutral"},
        "stance_counts": {"bull": 1, "bear": 1, "neutral": 2, "unknown": 0},
        "seats_ok": 4, "seats_degraded": 0, "seats_total": 4,
        "debated": True, "debate_changed": False, "decided_by": "final_seat",
        "rule_level": level, "rule_confidence": conf,
    }
    if with_risk_plan:
        summary["risk_plan"] = {
            "available": True, "position_pct": 2.5, "position_range": "2-3%",
            "risk_per_trade_pct": 0.75, "stop_loss": 13.95, "max_drawdown_pct": 8.0,
            "vetoed_by": [], "actionable": True, "note": "测试样本风控说明",
        }
    doc = {
        "code": code, "name": name, "pool_date": pool_date, "run_date": run_date,
        "seats": {
            "T1": _seat("bull", 0.6, evidence=evidence),
            "T2": _seat("bear", 0.5),
            "N1": _seat("neutral", 0.4),
            "F1": _seat("neutral", 0.3),
        },
        "summary": summary,
        "paper_only": True, "not_a_trade": True,
        "generated_at": "2026-11-17T10:26:00+08:00",
        "model": "test-model",
    }
    if with_debate_log:
        doc["debate_log"] = [{"round": 1,
                             "T1": {"stance": "bull", "verdict": "看多（样本）", "similarity": None},
                             "T2": {"stance": "bear", "verdict": "看空（样本）", "similarity": None}}]
    if with_terminated:
        doc["debate_terminated"] = {"early": False, "at_round": None, "reason": "",
                                    "max_similarity": 0.54}
    if with_final:
        doc["final_decision"] = {
            "decision_level": level, "confidence": int(round(conf)),
            "decisive_evidence": ["证据A（测试样本）"],
            "rejected_arguments": ["反驳B（测试样本）"],
            "rationale": rationale,
        }
    if volume is not None:
        doc["volume"] = volume
    return doc


def _auto_index(docs_by_date: dict[str, list[dict]]) -> list[dict]:
    rows = []
    for date, docs in docs_by_date.items():
        for doc in docs:
            rows.append({
                "code": doc["code"], "pool_date": PREV, "run_date": date,
                "recommendation": doc["summary"]["recommendation_level"],
                "confidence": doc["summary"]["confidence_score"],
                "seats_ok": 4, "seats_degraded": 0,
                "file": "agent_platform\\data\\research\\%s\\%s.json"
                        % (date.replace("-", ""), doc["code"]),
            })
    return rows


def _auto_pool(docs: list[dict]) -> dict:
    """池接口样本：CN 只数 == 当日产出数，避免 health 误报「池内有票无产出」。"""
    codes = [d["code"] for d in docs]
    return {
        "ok": True, "schema": "acad1_pool_api/v2", "pool_date": PREV, "date": PREV,
        "count": len(codes), "stale": False,
        "summary": {"by_market": {"CN": len(codes)}},
        "items": [{"code": c, "market": "CN"} for c in codes],
    }


def _log_text(date: str = DAY, exit_code: int = 0, script: str = "research_dispatch.py",
              processed: int = 2, elapsed: float = 994.3) -> str:
    """与真实 logs/dispatch/*.log 同格式的运行块（70+ 个 '=' 分隔）。"""
    return "\n".join([
        "=" * 78,
        "START %s 10:10:01" % date,
        "SCRIPT %s" % script,
        "CMD   C:\\PythonSilent\\python.exe -X utf8 … tools\\%s --risk" % script,
        "-" * 78,
        "10:10:02 POOL day=%s CN=%d" % (PREV, processed),
        "10:26:35 SUMMARY processed=%d seats_productive=%d" % (processed, processed),
        "-" * 78,
        "END   %s 10:26:35  exit=%d  elapsed=%.1fs" % (date, exit_code, elapsed),
        "",
    ])


def wire(tmp_path, monkeypatch, *, docs_by_date: dict[str, list[dict]],
         index_rows: list[dict] | None = None, log_text: str | None = None,
         pool_payload: dict | None = None) -> dict:
    """把两个模块的路径常量全部指向 tmp_path，并桩掉池接口（无网络、无真实目录）。"""
    research = tmp_path / "research"
    research.mkdir(parents=True, exist_ok=True)
    for date, docs in docs_by_date.items():
        d = research / date.replace("-", "")
        d.mkdir(parents=True, exist_ok=True)
        for doc in docs:
            (d / ("%s.json" % doc["code"])).write_text(
                json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")

    index = tmp_path / "research_index.jsonl"
    rows = _auto_index(docs_by_date) if index_rows is None else index_rows
    index.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                     encoding="utf-8")

    logdir = tmp_path / "logs" / "dispatch"
    logdir.mkdir(parents=True, exist_ok=True)
    text = _log_text(processed=len(docs_by_date.get(DAY, []))) if log_text is None else log_text
    if text:
        (logdir / ("%s.log" % DAY.replace("-", ""))).write_text(text, encoding="utf-8")

    monkeypatch.setattr(daily_report, "RESEARCH", research)
    monkeypatch.setattr(daily_report, "INDEX", index)
    monkeypatch.setattr(daily_report, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(report_health, "RESEARCH", research)
    monkeypatch.setattr(report_health, "INDEX", index)
    monkeypatch.setattr(report_health, "LOGDIR", logdir)

    payload = _auto_pool(docs_by_date.get(DAY, [])) if pool_payload is None else pool_payload
    monkeypatch.setattr(report_health, "_fetch_pool", lambda: (payload, None))
    return {"research": research, "index": index, "logdir": logdir, "pool": payload}


def section(md: str, title: str) -> list[str]:
    """取某一节正文（到下一个 '## ' 为止）。"""
    lines = md.splitlines()
    assert title in lines, "日报缺少小节：%s" % title
    out = []
    for line in lines[lines.index(title) + 1:]:
        if line.startswith("## "):
            break
        out.append(line)
    return out


def conclusion_rows(md: str) -> list[str]:
    return [ln for ln in section(md, "## 二、结论表") if re.match(r"^\| \d+ \|", ln)]


def render(docs_by_date: dict[str, list[dict]], tmp_path, monkeypatch, **kw) -> tuple[dict, str]:
    wire(tmp_path, monkeypatch, docs_by_date=docs_by_date, **kw)
    data = daily_report.collect_day(DAY)
    return data, daily_report.render_markdown(data)


# --------------------------------------------------------------------------- #
# 1) 空目录：今日无产出 + 退出码 2
# --------------------------------------------------------------------------- #
def test_empty_dir_exits_2_and_says_no_output(tmp_path, monkeypatch, capsys):
    wire(tmp_path, monkeypatch, docs_by_date={})
    out = tmp_path / "empty.md"
    rc = daily_report.main(["--date", DAY, "--out", str(out)])

    assert rc == 2, "空目录必须返回退出码 2（契约第五节第 5 条）"
    md = out.read_text(encoding="utf-8")
    assert "今日无产出" in md
    assert "覆盖 0 只" in md
    for title in SECTIONS:                       # 空目录也必须是完整六节，不能半份
        assert title in md, "空目录日报缺小节：%s" % title
    assert conclusion_rows(md) == []             # 无结论行
    assert "> 今日无产出，结论表为空。" in md
    assert "无对比基线" in md


# --------------------------------------------------------------------------- #
# 2) 单只标的：六节齐全、结论表 1 行、health/gaps 真实接线
# --------------------------------------------------------------------------- #
def test_single_item_six_sections_one_row(tmp_path, monkeypatch):
    doc = make_doc()
    data, md = render({DAY: [doc]}, tmp_path, monkeypatch)

    assert data["count"] == 1
    assert data["items"][0]["field_gaps"] == [], "全字段样本不应登记任何缺字段"
    # 六节齐全且顺序固定
    positions = [md.index(t) for t in SECTIONS]
    assert positions == sorted(positions), "六节顺序必须固定为 一二三四五六"
    rows = conclusion_rows(md)
    assert len(rows) == 1, "单只标的结论表只应有 1 行，实际 %r" % rows
    assert "001228.SZ" in rows[0] and "永泰运" in rows[0]
    assert "| 13.95 |" in rows[0], "止损列应取 summary.risk_plan.stop_loss=13.95"
    assert "| 2.5% |" in rows[0], "仓位列应取 summary.risk_plan.position_pct=2.5"
    # 第四节逐只详述带出处，可回溯到源 JSON
    details = section(md, "## 四、逐只详述")
    assert any("### 001228.SZ 永泰运" in ln for ln in details)
    assert any("结论原文·出处" in ln and "001228.SZ.json" in ln for ln in details)
    # 第五节：health 已接（不是「待接入」）
    health_rows = section(md, "## 五、数据健康")
    assert "待接入" not in "\n".join(health_rows)
    assert "| 派活退出码 | 0 |" in health_rows
    assert "| 池内只数 / 池日期 | 1 / %s |" % PREV in health_rows
    assert "**问题**：无（健康）" in health_rows


# --------------------------------------------------------------------------- #
# 3) HOLD 无 risk_plan：不报错，且明说不产出该键
# --------------------------------------------------------------------------- #
def test_hold_without_risk_plan_does_not_crash(tmp_path, monkeypatch):
    doc = make_doc(level="HOLD", conf=51.3, risk_level="MEDIUM", with_risk_plan=False)
    data, md = render({DAY: [doc]}, tmp_path, monkeypatch)

    item = data["items"][0]
    assert item["risk_plan"]["available"] is False
    assert any("summary.risk_plan" in g for g in item["field_gaps"]), \
        "缺 risk_plan 必须登记进 field_gaps，不能静默跳过"
    detail = "\n".join(section(md, "## 四、逐只详述"))
    # 契约第五节第 3 条：缺数据写「未附带」并说明原因（不写「0.0%」这类伪值）
    assert "- **风控**：未附带（`summary.risk_plan` 键缺失" in detail
    row = conclusion_rows(md)[0]
    assert row.count(MISSING) >= 2, "仓位与止损两列都应为「未附带」，实际：%r" % row
    assert "0.0%" not in row


# --------------------------------------------------------------------------- #
# 4) 缺 debate_log：不报错，辩论行说明「原 JSON 无 debate_log 键」
# --------------------------------------------------------------------------- #
def test_missing_debate_log_does_not_crash(tmp_path, monkeypatch):
    doc = make_doc(with_debate_log=False, with_terminated=False)
    data, md = render({DAY: [doc]}, tmp_path, monkeypatch)

    item = data["items"][0]
    assert item["debate"]["rounds"] is None
    assert "debate_log" in item["field_gaps"]
    detail = "\n".join(section(md, "## 四、逐只详述"))
    assert "- **辩论**：%s（原 JSON 无 debate_log 键）" % MISSING in detail
    assert "**结论原文·出处**" in detail


# --------------------------------------------------------------------------- #
# 5) 缺字段（name 缺失）：渲染「未附带」，不抛 KeyError
# --------------------------------------------------------------------------- #
def test_missing_name_renders_missing_not_keyerror(tmp_path, monkeypatch):
    doc = make_doc()
    del doc["name"]
    data, md = render({DAY: [doc]}, tmp_path, monkeypatch)

    assert data["items"][0]["name"] is None
    row = conclusion_rows(md)[0]
    assert re.match(r"^\| 1 \| 001228\.SZ \| %s \|" % MISSING, row), \
        "name 缺失时结论表该列必须写「未附带」，实际：%r" % row
    assert any(("### 001228.SZ %s" % MISSING) in ln
               for ln in section(md, "## 四、逐只详述"))


# --------------------------------------------------------------------------- #
# 6) 变档追踪：只列变化的标的
# --------------------------------------------------------------------------- #
def test_changes_track_only_changed_codes(tmp_path, monkeypatch):
    prev_docs = [
        make_doc(code="000001.SZ", name="甲", level="HOLD", conf=50.0, run_date=PREV),
        make_doc(code="000002.SZ", name="乙", level="SELL", conf=40.0, run_date=PREV),
        make_doc(code="000003.SZ", name="丙", level="BUY", conf=60.0, run_date=PREV),
    ]
    cur_docs = [
        make_doc(code="000001.SZ", name="甲", level="SELL", conf=55.0),   # 变档 HOLD→SELL
        make_doc(code="000002.SZ", name="乙", level="SELL", conf=40.0),   # 档位与置信度都没变
        make_doc(code="000004.SZ", name="丁", level="BUY", conf=61.0),    # 新进池
    ]                                                                     # 000003.SZ 退出
    data, md = render({PREV: prev_docs, DAY: cur_docs}, tmp_path, monkeypatch)

    ch = data["changes"]
    assert ch["baseline_date"] == PREV
    assert [c["code"] for c in ch["level_changed"]] == ["000001.SZ"]
    assert [c["code"] for c in ch["entered"]] == ["000004.SZ"]
    assert [c["code"] for c in ch["exited"]] == ["000003.SZ"]
    assert "000002.SZ" not in json.dumps(ch, ensure_ascii=False), \
        "档位与置信度都没变的标的不应出现在任何变动列表里"

    block = "\n".join(section(md, "## 三、变档追踪"))
    assert "### 档位变动（1）" in block
    assert "### 新进池（1）" in block
    assert "### 退出追踪（1）" in block
    assert "000001.SZ" in block and "000003.SZ" in block and "000004.SZ" in block
    assert "000002.SZ" not in block, "第三节不应出现未变化的标的"
    assert "HOLD" in block and "→" in block


# --------------------------------------------------------------------------- #
# 7) 上一运行日推断：索引老记录缺 run_date 时按 file 路径日期；无索引则扫目录
# --------------------------------------------------------------------------- #
def test_prev_run_date_from_index_file_path_then_dir_scan(tmp_path, monkeypatch):
    wire(tmp_path, monkeypatch, docs_by_date={PREV: [make_doc(run_date=PREV)], DAY: [make_doc()]},
         index_rows=[{"code": "001228.SZ", "pool_date": PREV,           # 老记录无 run_date
                      "recommendation": "BUY", "confidence": 60.0,
                      "file": "agent_platform\\data\\research\\20261116\\001228.SZ.json"}])
    assert daily_report.prev_run_date(DAY) == (
        PREV, "research_index.jsonl（run_date 优先，缺则取 file 路径日期）")

    # 索引完全没有更早运行日时，退回扫产出目录
    index = tmp_path / "research_index.jsonl"
    index.write_text("", encoding="utf-8")
    got, source = daily_report.prev_run_date(DAY)
    assert got == PREV and "产出目录扫描" in source


# --------------------------------------------------------------------------- #
# 8) collect_gaps：top 排序与 coverage 统计
# --------------------------------------------------------------------------- #
def test_collect_gaps_top_order_and_coverage():
    docs = [
        make_doc(code="001228.SZ", evidence=[
            "缺2026Q3财报，finance 最新仅到 20260630。",
            "缺龙虎榜与主力资金明细。",
        ]),
        make_doc(code="603596.SH", evidence=[
            "2026三季报财务数据未入库。",
            "缺分时数据（ts_stk_mins 当日无记录）。",
        ]),
        make_doc(code="688123.SH", evidence=["缺2026Q3财报明细与毛利率拆分。"]),
    ]
    gaps = report_health.collect_gaps(docs)

    assert set(gaps["per_code"]) == {"001228.SZ", "603596.SH", "688123.SH"}
    top = gaps["top"]
    assert 0 < len(top) <= 8, "top 必须有内容且不超过 8 条"
    assert top[0]["text"] == "三季报/最新财报未入库" and top[0]["count"] == 3
    assert [t["count"] for t in top] == sorted((t["count"] for t in top), reverse=True), \
        "top 必须按出现次数（涉及标的数）降序"
    # 沪市标的数（irm_qa_sz 只覆盖深市）
    assert gaps["coverage"] == {"sentiment_sh_only": 2}
    assert gaps["total_entries"] == 5
    assert gaps["codes_without_gaps"] == []


def test_collect_gaps_empty_items_is_safe():
    gaps = report_health.collect_gaps([])
    assert gaps["per_code"] == {}
    assert gaps["top"] == []
    assert gaps["coverage"] == {"sentiment_sh_only": 0}


# --------------------------------------------------------------------------- #
# 9) Trader 层接入第四节（t11）
# --------------------------------------------------------------------------- #
def test_section4_renders_execution_block_when_risk_plan(tmp_path, monkeypatch):
    doc = make_doc(volume={"close": 15.50, "atr_pct_14": 3.2, "low20": 14.20,
                           "high20": 16.80, "vol_ratio_20": 0.8})
    doc["summary"]["risk_plan"]["seats_ok"] = 3          # 模拟 risk_panel 的 F7 字段
    data, md = render({DAY: [doc]}, tmp_path, monkeypatch)

    tp = data["items"][0]["trader_plan"]
    assert data["trader_plans"] == 1, "有 risk_plan 的标的必须真调一次 Trader 层"
    assert tp and "error" not in tp, tp
    assert tp["mode"] == "staged"
    assert len(tp["tranches"]) == 3

    detail = "\n".join(section(md, "## 四、逐只详述"))
    assert "- **执行方案**：mode=staged" in detail
    assert "分批：" in detail and "①" in detail and "③" in detail
    assert "止损跟踪：" in detail and "保本" in detail
    assert "放弃条件：" in detail and "认错线被破" in detail
    assert "风控 3/3 席参与" in detail
    # 「执行方案」必须排在「风控」之后、「数据缺口」之前
    lines = section(md, "## 四、逐只详述")
    idx = {k: next(i for i, ln in enumerate(lines) if ln.startswith(k))
           for k in ("- **风控**", "- **执行方案**", "- **数据缺口**")}
    assert idx["- **风控**"] < idx["- **执行方案**"] < idx["- **数据缺口**"]


def test_section4_says_no_execution_plan_for_hold(tmp_path, monkeypatch):
    doc = make_doc(level="HOLD", conf=51.3, with_risk_plan=False)
    data, md = render({DAY: [doc]}, tmp_path, monkeypatch)

    assert data["items"][0]["trader_plan"] is None, "无 risk_plan 不得硬调 Trader 层"
    assert data["trader_plans"] == 0
    detail = "\n".join(section(md, "## 四、逐只详述"))
    assert "无执行方案（非方向性结论" in detail
    assert "- **执行方案**：mode=" not in detail


def test_trader_exception_degrades_to_one_line(tmp_path, monkeypatch):
    class Boom:
        @staticmethod
        def build_plan(*_a, **_k):
            raise RuntimeError("boom（测试注入）")

    monkeypatch.setattr(daily_report, "_load_trader_module", lambda: (Boom, ""))
    doc = make_doc()
    data, md = render({DAY: [doc]}, tmp_path, monkeypatch)

    assert data["items"][0]["trader_plan"]["error"].startswith("RuntimeError")
    detail = "\n".join(section(md, "## 四、逐只详述"))
    assert "生成失败——RuntimeError: boom（测试注入）" in detail
    for title in SECTIONS:                       # 一节坏不拖垮整份报告
        assert title in md, "Trader 异常时仍然要有六节：%s" % title
    assert conclusion_rows(md)                # 结论表照常


def test_trader_module_missing_is_declared(tmp_path, monkeypatch):
    monkeypatch.setattr(daily_report, "_load_trader_module",
                        lambda: (None, "tools/trader_plan.py 未就绪（模拟）"))
    doc = make_doc()
    data, md = render({DAY: [doc]}, tmp_path, monkeypatch)

    assert "未就绪" in (data["items"][0]["trader_plan"] or {}).get("error", "")
    assert data["trader_plans"] == 0
    assert "生成失败——" in "\n".join(section(md, "## 四、逐只详述"))


def test_quote_comes_from_volume_block_not_computed(tmp_path, monkeypatch):
    # 只有量比、没有 close/ATR：必须传 None 让 Trader 走「需人工」，不许自己算 ATR
    doc = make_doc(volume={"vol_ratio_20": 0.8, "gap_up": False})
    data, md = render({DAY: [doc]}, tmp_path, monkeypatch)

    tp = data["items"][0]["trader_plan"]
    assert tp["price_context"]["close"] is None
    assert tp["price_context"]["atr_pct_14"] is None
    assert all(t["price"] is None for t in tp["tranches"]), "缺价就必须留空"
    assert any("ATR" in m["item"] for m in tp["manual_inputs"])
    # 纯搬运函数自身的边界
    assert daily_report._quote_from_volume(None) is None
    assert daily_report._quote_from_volume("not-a-dict") is None
    got = daily_report._quote_from_volume({"vol_ratio_20": 0.8})
    assert got["close"] is None and got["atr_pct_14"] is None and got["vol_ratio_20"] == 0.8


def test_volume_with_close_but_no_atr_keeps_atr_parts_manual(tmp_path, monkeypatch):
    """captain 2026-11-17 补 volume 时只补了 close/low20/high20，**ATR 仍不进产出**。

    此时：首批价位可以回显（用 close）、回踩批仍须「需人工」（依赖 ATR），
    且批次数退回 2 批（无 ATR 不按波动自适应）——日报不许自己算一个 ATR 出来。
    """
    doc = make_doc(volume={"presented": True, "close": 15.50, "low20": 14.20,
                           "high20": 16.80, "vol_ratio_20": 0.8})
    data, md = render({DAY: [doc]}, tmp_path, monkeypatch)

    tp = data["items"][0]["trader_plan"]
    assert tp["price_context"]["close"] == 15.50
    assert tp["price_context"]["atr_pct_14"] is None, "产出没有 ATR，本层不得自算"
    assert tp["price_context"]["stop_distance_atr"] is None
    assert len(tp["tranches"]) == 2, "无 ATR 时批次数退回 2 批（非波动自适应）"
    assert tp["tranches"][0]["price"] == 15.50, "首批用 close，可回显"
    assert tp["tranches"][1]["price"] is None, "回踩批依赖 ATR → 必须留空"
    assert any("ATR" in m["item"] for m in tp["manual_inputs"])

    detail = "\n".join(section(md, "## 四、逐只详述"))
    assert "@15.50" in detail, "首批价要显示"
    assert "@需人工" in detail, "回踩批价缺 ATR，要显示「需人工」而不是编个数"
    assert "② " in detail and "③ " not in detail, "2 批方案不应出现第 3 批"
