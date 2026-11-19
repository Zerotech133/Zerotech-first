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


def kg_links(code6: str) -> dict:
    """步骤9 KG 关联：Neo4j 直查——游资身份/相似票/持仓与事件关联。

    三问：谁在炒（HotMoney→Seat→票）、谁跟它像（SIMILAR_K）、谁提过它（MENTIONS）。
    sample_subgraph 对部分票返回空，改直接 Cypher（判例：封装失效时回退裸查询）。
    """
    if not (len(code6) == 6 and code6.isdigit()):
        return {"available": False, "reason": "非六位代码"}
    suffix = ".SH" if code6.startswith(("6", "9")) else ".SZ"
    ts_code = code6 + suffix
    try:
        sys.path.insert(0, str(_ROOT / "zerobound-kg"))
        from kg_neo4j_env import load_kg_env  # noqa: WPS433
        load_kg_env()
        from kg_client import KgClient  # noqa: WPS433
        k = KgClient()
        out = {"available": True, "ts_code": ts_code}
        with k._session() as sess:
            # ① 游资身份：HotMoney→OCCUPIES→Seat→TRADED_ON→该票
            out["youzi"] = sess.run(
                "MATCH (hm:HotMoney)-[:OCCUPIES]->(st:Seat)-[:TRADED_ON]->"
                "(x:Security {ts_code:$c}) "
                "RETURN DISTINCT hm.name AS youzi LIMIT 10", c=ts_code).data()
            # ② 席位直连（无游资归因的营业部也列出）
            out["seats_n"] = sess.run(
                "MATCH (st:Seat)-[:TRADED_ON]->(x:Security {ts_code:$c}) "
                "RETURN count(DISTINCT st) AS n", c=ts_code).single()["n"]
            # ③ 相似票（SIMILAR_K 邻居）
            out["similar"] = sess.run(
                "MATCH (x:Security {ts_code:$c})<-[r:SIMILAR_K]-(y:Security) "
                "RETURN y.ts_code AS code LIMIT 8", c=ts_code).data()
            # ④ 入边画像
            out["in_edges"] = sess.run(
                "MATCH (n)-[r]->(x:Security {ts_code:$c}) "
                "RETURN type(r) AS rel, count(*) AS n", c=ts_code).data()
        k.close()
        return out
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}


def lineage_stamp() -> dict:
    """步骤10 血缘追溯戳：证据包各维度的数据源与新鲜度声明。"""
    import time as _t
    stamps = {
        "step1_price_facts": {"source": "xtcloud ts_daily (r:%s)" % xtcloud_root(),
                              "freshness": "T-0/T-1", "ro": True},
        "step2_sector_link": {"source": "datamart stock_basic.industry + news.db jev",
                              "freshness": "industry 静态/舆情 T-0", "ro": True},
        "step3_shareholder": {"source": "xtcloud ts_top10_holders 两期环比",
                              "freshness": "最新报告期（季频）", "ro": True},
        "step4_5_ammo": {"source": "news.db news.jev 判读（16.8 万条池）",
                         "freshness": "T-0", "ro": True},
        "step7_hotmoney": {"source": "xtcloud ts_top_list/ts_top_inst/block_trade",
                           "freshness": "T-1（龙虎榜盘后）", "ro": True},
        "step8_chanlun": {"source": "quant_backtest chanlun_struct_ds.parquet",
                          "freshness": "数据集 asof（见 detect_date）", "ro": True},
        "step9_kg": {"source": "Neo4j neo4j-kg（zerobound-kg 本体）",
                     "freshness": "图快照 asof", "ro": True},
    }
    return {"generated_at": _t.strftime("%Y-%m-%d %H:%M:%S"),
            "policy": "全维只读；任何写入走 KG_WRITE_ACK 守卫（W2）",
            "stamps": stamps}


def xtcloud_root() -> str:
    try:
        from xtcloud_client import XT_ROOT  # noqa: WPS433
        return XT_ROOT
    except Exception:  # noqa: BLE001
        return "rookie.xtcloud-tech.com:48088"


def hotmoney_moves(code6: str, days: int) -> dict:
    """步骤7 游资动向：龙虎榜（ts_top_list）+ 席位明细（ts_top_inst）+ 大宗（block_trade）。"""
    if not (len(code6) == 6 and code6.isdigit()):
        return {"available": False, "reason": "非六位代码"}
    try:
        from xtcloud_client import XtCloud  # noqa: WPS433
        c = XtCloud()
        out = {"available": True}
        # 龙虎榜
        r = c.table("ts_top_list", code=code6, limit=30)
        cols = r.get("columns") or []
        rows = r.get("rows") or []
        if rows and "trade_date" in cols:
            i = {k: cols.index(k) for k in (
                "trade_date", "pct_change", "net_amount", "reason") if k in cols}
            out["dragon_list"] = [{
                "date": x[i["trade_date"]],
                "pct": x[i["pct_change"]] if "pct_change" in i else None,
                "net_buy_wan": round(x[i["net_amount"]] / 1e4, 1) if "net_amount" in i and x[i["net_amount"]] is not None else None,
                "reason": (x[i["reason"]] or "")[:40] if "reason" in i else "",
            } for x in rows[:10]]
            out["dragon_list_n"] = len(rows)
        else:
            out["dragon_list"] = []
            out["dragon_list_n"] = 0
        # 席位明细（游资身份线索）
        r2 = c.table("ts_top_inst", code=code6, limit=40)
        cols2 = r2.get("columns") or []
        rows2 = r2.get("rows") or []
        seats = []
        if rows2 and "exalter" in cols2:
            j = {k: cols2.index(k) for k in (
                "trade_date", "exalter", "side", "buy", "sell") if k in cols2}
            for x in rows2[:20]:
                seats.append({
                    "date": x[j.get("trade_date", 0)],
                    "seat": (x[j["exalter"]] or "")[:24],
                    "side": x[j["side"]] if "side" in j else "",
                    "buy_wan": round(x[j["buy"]] / 1e4, 0) if "buy" in j and x[j["buy"]] else None,
                })
        out["seats_sample"] = seats
        # 大宗交易
        r3 = c.table("ts_block_trade", code=code6, limit=15)
        cols3 = r3.get("columns") or []
        rows3 = r3.get("rows") or []
        blocks = []
        if rows3 and "trade_date" in cols3:
            k3 = {k: cols3.index(k) for k in (
                "trade_date", "price", "vol", "amount", "discount") if k in cols3}
            for x in rows3[:8]:
                blocks.append({
                    "date": x[k3["trade_date"]],
                    "price": x[k3["price"]] if "price" in k3 else None,
                    "amount_wan": round(x[k3["amount"]] / 1e4, 0) if "amount" in k3 and x[k3["amount"]] else None,
                })
        out["block_trades"] = blocks
        return out
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}


def chanlun_pos(code6: str) -> dict:
    """步骤8 缠论结构：chanlun_struct_ds 该票历史买卖点+最近信号。"""
    try:
        import pandas as pd  # noqa: WPS433
        df = pd.read_parquet(_ROOT / "quant_backtest" / "data" / "chanlun_struct_ds.parquet")
        sub = df[df["code"].astype(str).str.contains(code6)]
        if not len(sub):
            return {"available": False, "reason": "无该票结构数据"}
        sub = sub.sort_values("sig_dt")
        last = sub.iloc[-1]
        recent = sub.tail(6)
        return {
            "available": True, "n_signals": len(sub),
            "last_signal": {"type": str(last["type"]), "sig_dt": str(last["sig_dt"]),
                            "y_alpha": _f2(last.get("y_alpha"))},
            "recent": [{"type": str(r["type"]), "sig_dt": str(r["sig_dt"]),
                        "y_alpha": _f2(r.get("y_alpha"))} for _, r in recent.iterrows()],
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}


def _f2(v):
    try:
        f = float(v)
        return None if f != f else round(f, 4)
    except (TypeError, ValueError):
        return None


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
    hm = hotmoney_moves(code if code.isdigit() else "", days)
    cl = chanlun_pos(code if code.isdigit() else "")
    kg = kg_links(code if code.isdigit() else "")
    lin = lineage_stamp()

    pkg = {
        "schema": "jev-attribution/v0.6",
        "code": code,
        "as_of": time.strftime("%Y-%m-%d %H:%M"),
        "window_days": days,
        "step1_price_facts": pf,
        "step2_sector_link": sl,
        "step3_shareholder": shm,
        "step7_hotmoney": hm,
        "step8_chanlun": cl,
        "step9_kg": kg,
        "step10_lineage": lin,
        "evidence": {
            "total_judged_news": total,
            "bull": len(bull), "bear": len(bear),
            "neutral": total - len(bull) - len(bear),
            "top_events": items[:20],
            "event_type_distribution": {k: len(v) for k, v in
                                        sorted(by_type.items(), key=lambda x: -len(x[1]))},
        },
        "conclusion": None,  # 马谡执笔：单源不立论，结论带判据链
        "note": "v0.6 十维全通：1涨跌/2板块/3股东/4披露/5舆情/7游资/8缠论/9KG关联/10血缘戳 全自动；6 结论马谡执笔（单源不立论）",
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
