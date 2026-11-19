# -*- coding: utf-8 -*-
"""tools/jev_attribute.py —— 马谡雷科式归因一键入口（六步骨架 v0.1）。

用法：
  python tools/jev_attribute.py 002415            # 对一只票跑归因流水
  python tools/jev_attribute.py 雷科防务 --days 30

六步对应（v0.1 自动化前五步，第六步结论留人工/模型）：
  1. 涨跌事实    → 本地宽表/xtcloud（本轮：留接口，缺行情时标 unavailable）
  2. 板块联动    → jev_graph 数据面（接口留位）
  3. 股东动向    → xtcloud 结构化（接口留位）
  4. 披露候选    → jev_ammo 查 notice/report 类新闻（已通）
  5. 舆情候选    → jev_ammo 全量判读事件（已通，conf 排序）
  6. 归因结论    → 输出「证据包」，由马谡模型席执笔（红线：单源不立论）

产物：deliverables/attributions/<code>_<date>.json（证据包，含判据链与 as_of）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "tools"))
from tools.jev_ammo import query as ammo_query  # noqa: E402

OUT_DIR = _ROOT / "deliverables" / "attributions"


def price_facts(code6: str, days: int) -> dict:
    """步骤1 涨跌事实：xtcloud ts_daily 日线（代码六位数字时启用）。"""
    if not (len(code6) == 6 and code6.isdigit()):
        return {"available": False, "reason": "非六位代码，需人工指定 ts_code"}
    try:
        from xtcloud_client import XtCloud  # noqa: WPS433
        r = XtCloud().table("ts_daily", code=code6, limit=days + 10)
        cols = r.get("columns") or []
        rows = r.get("rows") or []
        if not rows or "close" not in cols:
            return {"available": False, "reason": "无日线数据"}
        i_ts = cols.index("trade_date")
        i_c = cols.index("close")
        i_pc = cols.index("pre_close")
        i_chg = cols.index("change") if "change" in cols else None
        i_pct = cols.index("pct_chg") if "pct_chg" in cols else None
        rows = sorted(rows, key=lambda x: x[i_ts])[-days:]
        out = []
        for row in rows:
            d = {"date": row[i_ts], "close": row[i_c], "pre_close": row[i_pc]}
            if i_chg is not None:
                d["chg"] = row[i_chg]
            if i_pct is not None:
                d["pct"] = row[i_pct]
            out.append(d)
        closes = [x["close"] for x in out]
        win_pct = round((closes[-1] / closes[0] - 1) * 100, 2) if len(closes) >= 2 and closes[0] else None
        best = max(out, key=lambda x: x.get("pct") or 0) if out else None
        worst = min(out, key=lambda x: x.get("pct") or 0) if out else None
        return {"available": True, "n_days": len(out), "window_pct": win_pct,
                "last": out[-1] if out else None,
                "best_day": best, "worst_day": worst, "series": out[-10:]}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}


def shareholder_moves(code6: str, days: int) -> dict:
    """步骤3 股东动向：xtcloud ts_top10_holders 最新两期十大股东环比。

    输出增减持变动（hold_ratio 差分）+ 解禁（ts_share_float 若有）。
    """
    if not (len(code6) == 6 and code6.isdigit()):
        return {"available": False, "reason": "非六位代码"}
    try:
        from xtcloud_client import XtCloud  # noqa: WPS433
        r = XtCloud().table("ts_top10_holders", code=code6, limit=60)
        cols = r.get("columns") or []
        rows = r.get("rows") or []
        if not rows:
            return {"available": False, "reason": "无股东数据"}
        i = {c: cols.index(c) for c in ("ann_date", "end_date", "holder_name",
                                        "hold_amount", "hold_ratio") if c in cols}
        if "end_date" not in i or "holder_name" not in i:
            return {"available": False, "reason": "字段缺"}
        # 按报告期分桶，取最新两期
        periods = {}
        for row in rows:
            periods.setdefault(row[i["end_date"]], []).append(row)
        ends = sorted(periods)[-2:]
        if len(ends) < 2:
            return {"available": False, "reason": "仅一期无法环比", "periods": ends}
        prev = {r[i["holder_name"]]: r for r in periods[ends[0]]}
        cur = periods[ends[1]]
        moves = []
        for r in cur:
            name = r[i["holder_name"]]
            hr_cur = r[i["hold_ratio"]] if "hold_ratio" in i else None
            p = prev.get(name)
            if p is None:
                moves.append({"holder": name, "change": "新进",
                              "ratio_cur": hr_cur})
                continue
            hr_prev = p[i["hold_ratio"]] if "hold_ratio" in i else None
            if hr_cur is not None and hr_prev is not None:
                d = round(float(hr_cur) - float(hr_prev), 4)
                if abs(d) >= 0.01:
                    moves.append({"holder": name,
                                  "change": "增持" if d > 0 else "减持",
                                  "delta_ratio": d, "ratio_cur": hr_cur})
        return {"available": True,
                "periods": [ends[0], ends[1]],
                "moves": moves[:12],
                "n_moves": len(moves)}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}


def sector_link(code6: str, days: int) -> dict:
    """步骤2 板块联动：行业归属 + 同行业窗内表现 + 舆情同行业事件强度。

    真源：datamart stock_basic.industry（判例 #25 口径）+ 弹药库同行业事件。
    """
    if not (len(code6) == 6 and code6.isdigit()):
        return {"available": False, "reason": "非六位代码"}
    try:
        sys.path.insert(0, str(_ROOT / "portal"))
        sys.path.insert(0, str(_ROOT / "quant_backtest"))
        from api_jev_target import _profile  # noqa: WPS433
        prof = _profile(code6)
        if not prof.get("available"):
            return prof
        industry = prof.get("industry") or ""
        if not industry:
            return {"available": False, "reason": "industry 为空"}
        # 同行业舆情事件强度（弹药库按行业名反查）
        items, total = ammo_query(industry, days=days, limit=30)
        peers_bull = sum(1 for i in items if i["bias"] == "bull")
        peers_bear = sum(1 for i in items if i["bias"] == "bear")
        return {
            "available": True, "industry": industry,
            "name": prof.get("name"), "area": prof.get("area"),
            "industry_news_total": total,
            "industry_bull": peers_bull, "industry_bear": peers_bear,
            "industry_top_events": items[:10],
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}


def attribute(code: str, days: int = 30) -> dict:
    items, total = ammo_query(code, days=days, limit=100)
    bull = [i for i in items if i["bias"] == "bull"]
    bear = [i for i in items if i["bias"] == "bear"]
    by_type = {}
    for i in items:
        t = i.get("event_cn") or i.get("event_type") or "其他"
        by_type.setdefault(t, []).append(i["news_id"])

    pf = price_facts(code if code.isdigit() else "", days)
    sl = sector_link(code if code.isdigit() else "", days)
    shm = shareholder_moves(code if code.isdigit() else "", days)

    pkg = {
        "schema": "jev-attribution/v0.4",
        "code": code,
        "as_of": time.strftime("%Y-%m-%d %H:%M"),
        "window_days": days,
        "step1_price_facts": pf,
        "step2_sector_link": sl,
        "step3_shareholder": shm,
        "evidence": {
            "total_judged_news": total,
            "bull": len(bull), "bear": len(bear),
            "neutral": total - len(bull) - len(bear),
            "top_events": items[:20],
            "event_type_distribution": {k: len(v) for k, v in
                                        sorted(by_type.items(), key=lambda x: -len(x[1]))},
        },
        "conclusion": None,  # 马谡执笔：单源不立论，结论带判据链
        "note": "v0.4 六步全通：1 涨跌/2 板块/3 股东（十大股东两期环比）/4 披露/5 舆情 五步自动；6 结论马谡执笔（单源不立论）",
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / ("%s_%s.json" % (code, time.strftime("%Y%m%d")))
    out.write_text(json.dumps(pkg, ensure_ascii=False, indent=1), encoding="utf-8")
    pkg["_output"] = str(out)
    return pkg


def main(argv=None):
    ap = argparse.ArgumentParser(description="雷科式归因一键入口（马谡工作流 v0.1）")
    ap.add_argument("code", help="股票代码或名称")
    ap.add_argument("--days", type=int, default=30)
    a = ap.parse_args(argv)
    pkg = attribute(a.code, a.days)
    print(json.dumps({k: pkg[k] for k in (
        "schema", "code", "as_of", "_output")}, ensure_ascii=False, indent=1))
    ev = pkg["evidence"]
    print("证据概览: 判读新闻 %d | bull %d / bear %d / neutral %d | 事件类型 %d 种" % (
        ev["total_judged_news"], ev["bull"], ev["bear"], ev["neutral"],
        len(ev["event_type_distribution"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
