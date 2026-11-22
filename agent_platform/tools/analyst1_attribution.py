# -*- coding: utf-8 -*-
"""analyst1_attribution.py —— 马谡（ANALYST1）深度挖掘席：雷科式六步归因首版。

依据：2026-11-19 14:53 工单「雷科式归因工作流首版——深度挖掘席职能落地」
（agent_platform/bridge_inbox/inbox/lg-725fd004727a.json）+ org.json v2 修正款。

纪律（责任书 07 / 工单红线）：
  * 全程只读：news.db 以 mode=ro 打开；不写 verification.status、不批 status；
  * 不出交易指令、不荐股、结论带 as_of 与判据链；
  * 单源不立论：只有单一来源类别支持的候选标 admissible=False，不进结论层；
  * 锚点取不到就如实标 unavailable/deferred，不编造数据、不凑绿。

用法：
  python agent_platform/tools/analyst1_attribution.py --code 605058.SH
  python agent_platform/tools/analyst1_attribution.py --code 605058.SH --no-write
产物：agent_platform/data/attribution_queue/<code>_<stamp>.json 与同名 .md（草稿）。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NEWS_DB = ROOT / "news_collector" / "news.db"
RESEARCH_ROOT = ROOT / "agent_platform" / "data" / "research"
OUT_DIR = ROOT / "agent_platform" / "data" / "attribution_queue"
SCHEMA = "analyst1-attribution-draft/v1"

STEP_NAMES = (
    "涨跌事实", "板块联动", "股东动向", "披露候选", "舆情候选", "归因结论",
)
DISCLOSURE_SOURCES = ("announcement", "xd_notice", "report", "research", "survey")
SOCIAL_SOURCES = ("sina", "eastmoney", "wallstreetcn", "chinanews",
                  "aknews", "xd_news", "world")
REDLINES = (
    "只裁证据支持什么",
    "结论带 as_of 与判据链",
    "单源不立论",
    "出策不执行（不荐股、不产生交易指令）",
    "verification.status 由人工批，本工具只出草稿",
    "不动采集器/渲染链路代码",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _quote_code(code: str) -> str:
    """605058.SH -> sh605058（quotes 表口径）；不认识的格式原样返回。"""
    if "." not in code:
        return code.lower()
    num, market = code.split(".", 1)
    return market.lower() + num


def _news_rows(con, code: str, sources, limit: int):
    marks = ",".join("?" for _ in sources)
    sql = ("SELECT id, source, ts, title, stocks FROM news "
           "WHERE stocks LIKE ? AND source IN (%s) "
           "ORDER BY ts DESC LIMIT ?" % marks)
    return [dict(r) for r in con.execute(
        sql, ["%" + code + "%", *sources, limit])]


def collect_evidence(code: str, root: Path = ROOT, limit: int = 8) -> dict:
    """六步只读取数。每一步都返回真实指针；取不到写清 reason。"""
    ev = {i: [] for i in range(len(STEP_NAMES))}
    anchors = {}
    notes = {}

    # ① 涨跌事实：research 草案 volume 块 + quotes 本地行情表（不同口径分开标）
    research_root = root / "agent_platform" / "data" / "research"
    news_db = root / "news_collector" / "news.db"
    research_dirs = sorted((p for p in research_root.iterdir() if p.is_dir()),
                           key=lambda p: p.name) if research_root.is_dir() else []
    rfile = None
    for d in reversed(research_dirs):
        cand = d / (code + ".json")
        if cand.exists():
            rfile = cand
            break
    if rfile:
        doc = json.loads(rfile.read_text(encoding="utf-8"))
        vol = doc.get("volume") or {}
        ev[0].append({
            "ref": str(rfile.relative_to(root)),
            "kind": "research_volume",
            "data_date": doc.get("data_date") or doc.get("pool_date"),
            "fields": {k: vol.get(k) for k in
                       ("close", "low20", "high20", "vol_ratio_20",
                        "volume_price", "gap_up_pct")},
            "note": "本地 research 草案的量价块，非交易所行情终值",
        })
    else:
        notes[0] = "research/<date>/<code>.json 无本标的草案"
    anchors[0] = ["agent_platform/data/research/<date>/<code>.json",
                  "news_collector/news.db#quotes（xtcloud ts_stk_mins 兜底）"]

    qcode = _quote_code(code)
    if news_db.exists():
        con = sqlite3.connect("file:%s?mode=ro" % news_db.as_posix(), uri=True)
        con.row_factory = sqlite3.Row
        try:
            qrows = [dict(r) for r in con.execute(
                "SELECT code, ts, price, pct, vol, amount FROM quotes "
                "WHERE code = ? ORDER BY ts DESC LIMIT ?", [qcode, limit])]
            if qrows:
                ev[0].append({
                    "ref": "news_collector/news.db#quotes:" + qcode,
                    "kind": "quote_snapshot",
                    "data_date": qrows[0].get("ts"),
                    "rows": len(qrows),
                    "sample": qrows[0],
                    "note": "本地行情快照；日期可能与归因窗口不同，不得当当日事实",
                })
            else:
                notes.setdefault(0, "")
                notes[0] += "；quotes 表无该口径记录（%s）" % qcode

            # ④ 披露候选
            for r in _news_rows(con, code, DISCLOSURE_SOURCES, limit):
                ev[3].append({"ref": "news.db#news:" + str(r["id"]),
                              "kind": "disclosure", "source": r["source"],
                              "ts": r["ts"], "title": r["title"]})
            # ⑤ 舆情候选（含股吧/雪球汇集面与 JEV 判读队列）
            for r in _news_rows(con, code, SOCIAL_SOURCES, limit):
                ev[4].append({"ref": "news.db#news:" + str(r["id"]),
                              "kind": "social", "source": r["source"],
                              "ts": r["ts"], "title": r["title"]})
            for r in con.execute(
                    "SELECT id, title, conf, bias, status FROM jev_review_queue "
                    "WHERE stocks LIKE ? LIMIT ?", ["%" + code + "%", limit]):
                ev[4].append({"ref": "news.db#jev_review_queue:" + str(r["id"]),
                              "kind": "jev_judgement", "title": r["title"],
                              "conf": r["conf"], "bias": r["bias"],
                              "status": r["status"],
                              "note": "判读产物仅作候选，不等于已核验事实"})
        finally:
            con.close()
    else:
        notes[0] = (notes.get(0, "") + "；news.db 不存在").strip("；")

    # ② 板块联动：只有现成图组件，本轮不取数（不编造板块表现）
    graph = root / "portal" / "jev_graph.py"
    anchors[1] = ["portal/jev_graph.py（板块联动网）"]
    notes[1] = ("契约文件存在，但本轮未解析板块同期表现；需 jev_graph 数据接口"
                if graph.exists() else "板块联动锚点文件缺失")

    # ③ 股东动向：远端结构化表需凭据，按红线不碰凭据、不发外网请求
    xt = root / "tools" / "xtcloud_client.py"
    anchors[2] = ["tools/xtcloud_client.py（张松 DATA1 直供判读段）"]
    notes[2] = ("客户端存在；股东增减持/质押/冻结需远端结构化表与凭据，"
                "本轮 deferred（不调用、不编造）" if xt.exists()
                else "xtcloud 客户端缺失")

    for i, name in ((3, "披露候选"), (4, "舆情候选")):
        anchors[i] = ["news_collector/news.db#news（stocks 命中标的）",
                      "news_collector/news.db#jev_review_queue" if i == 4
                      else "xtcloud stock_notice/stock_report（远端，本轮未接）"]
        if not ev[i]:
            notes[i] = "本地库无该标的的%s记录" % name
    anchors[5] = ["本草稿的 candidates + evidence_chain"]
    notes[5] = "由 build_draft() 汇总，单源不立论"
    return {"code": code, "evidence": ev, "anchors": anchors, "notes": notes}


def _anchor_class(item: dict) -> str:
    """把证据归到独立锚点类别；同一类新闻的不同网站不算跨类互证。"""
    kind = item.get("kind")
    return {
        "research_volume": "price_research",
        "quote_snapshot": "price_quote",
        "disclosure": "disclosure",
        "social": "social",
        "jev_judgement": "jev_judgement",
    }.get(kind, str(kind or "unknown"))


def _candidate(claim: str, items: list, category: str) -> dict:
    refs = [x["ref"] for x in items]
    classes = sorted({_anchor_class(x) for x in items})
    return {
        "claim": claim,
        "category": category,
        "evidence_refs": refs,
        "anchor_classes": classes,
        "evidence_count": len(refs),
        # 单源不立论：同一锚点类别内堆再多记录也不算互证
        "independent_classes": len(classes),
        "admissible": len(classes) >= 2 and len(refs) >= 2,
        "single_source": len(classes) < 2,
    }


def build_draft(collected: dict, as_of: str | None = None) -> dict:
    """纯逻辑：把六步证据汇总成草稿；不写业务表、不批 status。"""
    as_of = as_of or _now_iso()
    ev = collected["evidence"]
    code = collected["code"]
    steps = []
    for i, name in enumerate(STEP_NAMES):
        items = ev.get(i, [])
        steps.append({
            "step": i + 1,
            "name": name,
            "anchors": collected["anchors"].get(i, []),
            "available": bool(items) if i in (0, 3, 4, 5) else False,
            "deferred": i in (1, 2),
            "evidence_count": len(items),
            "evidence_refs": [x["ref"] for x in items][:8],
            "note": collected["notes"].get(i, ""),
        })

    candidates = []
    if ev.get(3):
        candidates.append(_candidate(
            "本地披露类记录命中该标的（标题与时间见 evidence_refs）",
            ev[3], "disclosure"))
    if ev.get(4):
        candidates.append(_candidate(
            "本地舆情/判读类记录命中该标的（含 JEV 队列候选）",
            ev[4], "social_jev"))
    if ev.get(0):
        candidates.append(_candidate(
            "本标的存在行情/量价快照（数据日期见 evidence_refs）",
            ev[0], "price"))

    admissible = [c for c in candidates if c["admissible"]]
    # 结论层再加一道跨步门槛：至少两个不同六步锚点有证据才准进结论层
    steps_with_evidence = sum(1 for i in (0, 3, 4) if ev.get(i))
    cross_step = steps_with_evidence >= 2
    if admissible and cross_step:
        text = ("按已采集锚点，仅列出可交叉验证的事实候选，未形成方向性归因。"
                "板块联动与股东动向两步本轮 deferred，需补数后再判。")
        chain = [r for c in admissible for r in c["evidence_refs"]]
    else:
        text = ("证据不足，不出归因结论：候选未达到跨源互证门槛，或锚点缺失。"
                "按单源不立论，本轮只登记候选，不进结论层。")
        chain = []

    draft = {
        "schema": SCHEMA,
        "code": code,
        "as_of": as_of,
        "status": "draft",
        "work_order": "lg-725fd004727a（雷科式归因工作流首版）",
        "steps": steps,
        "candidates": candidates,
        "conclusion": {
            "text": text,
            "evidence_chain": chain,
            "cross_step_anchors": steps_with_evidence,
            "as_of": as_of,
            "caveats": [
                "第②板块联动、第③股东动向本轮 deferred，未纳入结论",
                "news.db 的判读产物是候选，不是已核验事实",
                "行情快照数据日期可能与归因窗口不一致，见各 evidence 的 data_date",
                "本草稿不写 verification.status；verified/debunked 由人工批",
            ],
        },
        "redlines": list(REDLINES),
        "verification_status_written": False,
        "trading_permitted": False,
        "read_only": True,
    }
    assert_draft_invariants(draft)
    return draft


def assert_draft_invariants(draft: dict) -> None:
    assert draft.get("schema") == SCHEMA
    assert draft.get("status") == "draft"
    assert draft.get("as_of") and draft["conclusion"].get("as_of")
    assert draft.get("verification_status_written") is False
    assert draft.get("trading_permitted") is False
    assert draft.get("read_only") is True
    assert len(draft["steps"]) == len(STEP_NAMES)
    for c in draft["candidates"]:
        if c["admissible"]:
            assert not c["single_source"], "单源候选不得进结论层"
            assert len(c["evidence_refs"]) >= 2
    if draft["conclusion"]["evidence_chain"]:
        known = {r for c in draft["candidates"] for r in c["evidence_refs"]}
        assert set(draft["conclusion"]["evidence_chain"]) <= known, \
            "判据链必须指向真实 evidence_ref"
        assert draft["conclusion"]["cross_step_anchors"] >= 2, \
            "结论层必须有跨步互证，单步证据不得出结论"


def _markdown(draft: dict) -> str:
    lines = ["# 归因草稿（只读）— %s" % draft["code"],
             "", "> status: **draft** ｜ as_of: %s ｜ 不批 verification.status" % draft["as_of"],
             "> 工单：%s" % draft["work_order"], "", "## 六步锚点", "",
             "| # | 步 | 可用 | 证据数 | 说明 |", "|---|---|---|---|---|"]
    for s in draft["steps"]:
        lines.append("| %s | %s | %s | %s | %s |" % (
            s["step"], s["name"], "是" if s["available"] else
            ("deferred" if s["deferred"] else "否"),
            s["evidence_count"], s["note"]))
    lines += ["", "## 候选与单源不立论", ""]
    for c in draft["candidates"]:
        lines.append("- [%s] %s（证据 %s 条 / 独立源类 %s）" % (
            "可采纳" if c["admissible"] else "单源·不入结论",
            c["claim"], c["evidence_count"], c["independent_classes"]))
    lines += ["", "## 结论", "", draft["conclusion"]["text"], "",
              "判据链（前若干条）："]
    lines += ["- " + r for r in draft["conclusion"]["evidence_chain"][:10]]
    lines += ["", "## 红线", ""] + ["- " + x for x in draft["redlines"]]
    return "\n".join(lines) + "\n"


def write_outputs(draft: dict, out_dir: Path = OUT_DIR) -> list:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    base = out_dir / ("%s_%s" % (draft["code"].replace(".", "_"), stamp))
    j, m = base.with_suffix(".json"), base.with_suffix(".md")
    j.write_text(json.dumps(draft, ensure_ascii=False, indent=1), encoding="utf-8")
    m.write_text(_markdown(draft), encoding="utf-8")
    return [j, m]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="马谡六步归因只读草稿")
    ap.add_argument("--code", required=True)
    ap.add_argument("--limit", type=int, default=8)
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--out", default=str(OUT_DIR))
    a = ap.parse_args(argv)
    collected = collect_evidence(a.code, limit=a.limit)
    draft = build_draft(collected)
    out = {"ok": True, "code": a.code, "as_of": draft["as_of"],
           "step_evidence": {str(s["step"]): s["evidence_count"]
                             for s in draft["steps"]},
           "candidates": len(draft["candidates"]),
           "admissible": sum(1 for c in draft["candidates"] if c["admissible"]),
           "conclusion": draft["conclusion"]["text"]}
    if not a.no_write:
        out["written"] = [str(p) for p in write_outputs(draft, Path(a.out))]
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
