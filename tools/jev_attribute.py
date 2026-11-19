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


def attribute(code: str, days: int = 30) -> dict:
    items, total = ammo_query(code, days=days, limit=100)
    bull = [i for i in items if i["bias"] == "bull"]
    bear = [i for i in items if i["bias"] == "bear"]
    by_type = {}
    for i in items:
        t = i.get("event_cn") or i.get("event_type") or "其他"
        by_type.setdefault(t, []).append(i["news_id"])

    pf = price_facts(code if code.isdigit() else "", days)

    pkg = {
        "schema": "jev-attribution/v0.2",
        "code": code,
        "as_of": time.strftime("%Y-%m-%d %H:%M"),
        "window_days": days,
        "step1_price_facts": pf,
        "evidence": {
            "total_judged_news": total,
            "bull": len(bull), "bear": len(bear),
            "neutral": total - len(bull) - len(bear),
            "top_events": items[:20],
            "event_type_distribution": {k: len(v) for k, v in
                                        sorted(by_type.items(), key=lambda x: -len(x[1]))},
        },
        "pending_steps": {
            "2_sector_link": "接口留位（jev_graph 数据面）",
            "3_shareholder": "接口留位（xtcloud 结构化）",
        },
        "conclusion": None,  # 马谡执笔：单源不立论，结论带判据链
        "note": "v0.2 证据包：步骤1 涨跌事实已自动（xtcloud ts_daily）；4/5 弹药库自动；第六步结论由 ANALYST1 按责任书红线执笔",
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
