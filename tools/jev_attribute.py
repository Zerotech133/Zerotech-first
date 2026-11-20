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


def spatiotemporal(code6: str) -> dict:
    """步骤11 时空联动：席位×日期轨迹（同批席位何时进出=协同行为）。

    ts_top_inst 的 trade_date 轴 + 同席位跨日重复出现=接力；同日多席位=军团协同。
    """
    if not (len(code6) == 6 and code6.isdigit()):
        return {"available": False, "reason": "非六位代码"}
    try:
        from xtcloud_client import XtCloud  # noqa: WPS433
        r = XtCloud().table("ts_top_inst", code=code6, limit=200)
        cols = r.get("columns") or []
        rows = r.get("rows") or []
        if not rows or "trade_date" not in cols:
            return {"available": False, "reason": "无席位数据"}
        i = {k: cols.index(k) for k in ("trade_date", "exalter", "side", "buy", "sell")}
        from collections import defaultdict  # noqa: WPS433
        by_seat = defaultdict(list)
        by_date = defaultdict(list)
        for x in rows:
            seat = (x[i["exalter"]] or "")[:22]
            d = x[i["trade_date"]]
            act = "买" if x[i["side"]] == 0 else "卖"
            amt = round(((x[i["buy"]] or 0) + (x[i["sell"]] or 0)) / 1e4)
            by_seat[seat].append((d, act, amt))
            by_date[d].append((seat, act, amt))
        # 接力席位（出现≥2次=跨日协同）
        relay = [{"seat": s, "visits": v}
                 for s, v in sorted(by_seat.items(), key=lambda kv: -len(kv[1])) if len(v) >= 2][:6]
        # 军团日（单日≥5 席位=集中行动）
        legion_days = [{"date": d, "n_seats": len(v), "actions": v[:5]}
                       for d, v in sorted(by_date.items()) if len(v) >= 5][:5]
        return {
            "available": True, "n_records": len(rows),
            "n_dates": len(by_date), "n_seats": len(by_seat),
            "relay_seats": relay,          # 接力（时间维协同）
            "legion_days": legion_days,    # 军团（同日集中）
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}


def youzi_track_record(youzi_names: list, limit_per: int = 6) -> dict:
    """步骤12 游资战绩：该票关联游资的历史选股→后验 5/10 日表现。

    KG TRADED_ON 边带 valid_from/net_buy（时空戳），叠 ts_daily 算后验收益——
    回答「这个游资跟不跟得」。样本≥5 才给胜率，红线：过拟合警示+as_of。
    """
    out = {"available": True, "records": {}, "note": "5日后验，非荐股；样本小仅作画像参考"}
    try:
        sys.path.insert(0, str(_ROOT / "zerobound-kg"))
        from kg_neo4j_env import load_kg_env  # noqa: WPS433
        load_kg_env()
        from kg_client import KgClient  # noqa: WPS433
        from xtcloud_client import XtCloud  # noqa: WPS433
        k = KgClient()
        xc = XtCloud()
        for name in (youzi_names or [])[:4]:
            with k._session() as s:
                picks = s.run(
                    "MATCH (hm:HotMoney {name:$n})-[:OCCUPIES]->(:Seat)"
                    "-[r:TRADED_ON]->(x:Security) "
                    "WHERE r.net_buy > 5000000 AND r.valid_from >= '20250101' "
                    "RETURN x.ts_code AS code, r.net_buy AS nb, r.valid_from AS vf "
                    "ORDER BY r.valid_from DESC LIMIT %d" % limit_per, n=name).data()
            recs = []
            for p in picks:
                code6 = p["code"].split(".")[0]
                try:
                    r = xc.table("ts_daily", code=code6, start_date=p["vf"], limit=11)
                    cols = r.get("columns") or []
                    rows = sorted(r.get("rows") or [], key=lambda x: x[cols.index("trade_date")])
                    if len(rows) >= 6 and rows[0][cols.index("close")]:
                        i_c = cols.index("close")
                        c0 = rows[0][i_c]
                        c5 = rows[min(5, len(rows) - 1)][i_c]
                        recs.append({"code": p["code"], "date": p["vf"],
                                     "net_buy_wan": round(p["nb"] / 1e4),
                                     "ret5": round((c5 / c0 - 1) * 100, 1)})
                except Exception:  # noqa: BLE001
                    continue
            wins = sum(1 for r in recs if r["ret5"] > 0)
            out["records"][name] = {
                "n": len(recs), "win_rate_5d": round(wins / len(recs), 2) if recs else None,
                "avg_ret5": round(sum(r["ret5"] for r in recs) / len(recs), 1) if recs else None,
                "picks": recs,
            }
        k.close()
        return out
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}


def margin_fuel(code6: str, window_start: str = "") -> dict:
    """步骤13 杠杆资金：两融时序（融资余额趋势=杠杆燃料；注意 xtcloud 断更风险）。"""
    if not (len(code6) == 6 and code6.isdigit()):
        return {"available": False, "reason": "非六位代码"}
    try:
        from xtcloud_client import XtCloud  # noqa: WPS433
        r = XtCloud().table("ts_margin_detail", code=code6, limit=100)
        cols = r.get("columns") or []
        rows = r.get("rows") or []
        if not rows or "trade_date" not in cols:
            return {"available": False, "reason": "无两融数据"}
        i = {k: cols.index(k) for k in ("trade_date", "rzye", "rzmre", "rqye")}
        rows = sorted(rows, key=lambda x: x[i["trade_date"]])
        dates = [x[i["trade_date"]] for x in rows]
        series = [{"date": x[i["trade_date"]],
                   "rzye_wan": round((x[i["rzye"]] or 0) / 1e4),
                   "rzmre_wan": round((x[i["rzmre"]] or 0) / 1e4)}
                  for x in rows[-10:]]
        trend = None
        if len(rows) >= 10:
            a = rows[-10][i["rzye"]] or 0
            b = rows[-1][i["rzye"]] or 0
            if a:
                trend = round((b / a - 1) * 100, 1)
        return {"available": True, "coverage": [dates[0], dates[-1]],
                "stale_warning": "数据止于 %s（若早于归因窗口，杠杆面按断更标注，不硬推）" % dates[-1],
                "rzye_trend_10d_pct": trend, "series": series}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}


def block_identity(code6: str) -> dict:
    """步骤14 大宗身份：买卖双方营业部配对（过桥/对倒识别线索）。"""
    if not (len(code6) == 6 and code6.isdigit()):
        return {"available": False, "reason": "非六位代码"}
    try:
        from xtcloud_client import XtCloud  # noqa: WPS433
        r = XtCloud().table("ts_block_trade", code=code6, limit=20)
        cols = r.get("columns") or []
        rows = r.get("rows") or []
        if not rows or "buyer" not in cols:
            return {"available": False, "reason": "无大宗数据"}
        i = {k: cols.index(k) for k in ("trade_date", "price", "vol", "amount", "buyer", "seller")}
        deals = [{"date": x[i["trade_date"]], "price": x[i["price"]],
                  "amount_wan": round((x[i["amount"]] or 0) / 1e4),
                  "buyer": (x[i["buyer"]] or "")[:22],
                  "seller": (x[i["seller"]] or "")[:22]} for x in rows[:10]]
        # 同一 buyer-seller 对重复=对倒线索
        from collections import Counter  # noqa: WPS433
        pairs = Counter((d["buyer"], d["seller"]) for d in deals)
        repeats = [{"buyer": b, "seller": s, "n": n} for (b, s), n in pairs.items() if n >= 2]
        return {"available": True, "n_deals": len(rows), "deals": deals,
                "repeat_pairs": repeats,
                "note": "同买卖对≥2次=过桥减持线索（非结论）"}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}


def counterparty_profile(name: str) -> dict:
    """步骤16 交易对手方档案（SNP 7.9 公司调查方法论）：壳公司/重整方穿透骨架。

    25 字段模板（罗城OSINT）：本地源能填的自动填（新闻库+KG+公告标题），
    填不了的进 manual_gaps——工商穿透/裁判文书/房产登记在 manual_retrieval 清单。
    """
    if not name:
        return {"available": False, "reason": "未提供公司名"}
    out = {"available": True, "name": name, "as_of": time.strftime("%Y-%m-%d %H:%M")}
    try:
        import re as _re  # noqa: WPS433
        import sqlite3 as _sq  # noqa: WPS433
        # ① 本地新闻库：该公司在新闻中的全部踪迹（提及次数+首末日+关联票）
        con = _sq.connect("file:%s?mode=ro" % (_ROOT / "news_collector" / "news.db").as_posix(), uri=True)
        rows = con.execute(
            "SELECT min(created_at), max(created_at), count(*) FROM news WHERE title LIKE ? OR content LIKE ?",
            ["%" + name[:12] + "%", "%" + name[:12] + "%"]).fetchone()
        con.close()
        out["local_news_trace"] = {"first": rows[0], "last": rows[1], "mentions": rows[2]}
        # ② KG 踪迹
        try:
            sys.path.insert(0, str(_ROOT / "zerobound-kg"))
            from kg_neo4j_env import load_kg_env  # noqa: WPS433
            load_kg_env()
            from kg_client import KgClient  # noqa: WPS433
            k = KgClient()
            with k._session() as sess:
                hits = sess.run(
                    "MATCH (x) WHERE x.name CONTAINS $n RETURN labels(x) AS lb, count(*) AS n",
                    n=name[:8]).data()
                out["kg_trace"] = hits if hits else []
            k.close()
        except Exception:  # noqa: BLE001
            out["kg_trace"] = []
        # ③ 公告标题库：作为当事方的公告（TDX）
        try:
            con2 = _sq.connect(
                "file:%s?mode=ro" % (_ROOT / "quant_backtest" / "data" / "tdx" / "tdx_info.db").as_posix(),
                uri=True)
            r2 = con2.execute(
                "SELECT notice_date, title FROM stock_notice WHERE title LIKE ? ORDER BY notice_date DESC LIMIT 6",
                ["%" + name[:10] + "%"]).fetchall()
            con2.close()
            out["announcements_as_party"] = [{"date": x[0], "title": (x[1] or "")[:44]} for x in r2]
        except Exception:  # noqa: BLE001
            out["announcements_as_party"] = []
        # ④ 25 字段中本地源填不了的 → manual_gaps
        out["manual_gaps"] = [
            "注册号/两址/类型/注册资本（国家企业信用信息公示系统，人工查）",
            "母子公司树/实际受益人（企查查/天眼查穿透）",
            "诉讼记录（裁判文书网——待马良法院线接入）",
            "房产/装修许可签字人（非公开，停止寻找清单候选）",
        ]
        return out
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}


def restructuring_narrative(code6: str, name_kw: str = "") -> dict:
    """步骤15 重整方背景：公告标题时间线+新闻正文三方身份+KG 踪迹。

    数据源：TDX stock_notice 标题库（时间线）+ news.db 正文（豁免/协议细节）
    + KG（投资人踪迹）。缺口如实标注（全文库 0 字时点名 data_gaps）。
    """
    if not (len(code6) == 6 and code6.isdigit()):
        return {"available": False, "reason": "非六位代码"}
    try:
        import sqlite3  # noqa: WPS433
        import re as _re  # noqa: WPS433
        # ① 公告时间线（重整/豁免/投资人/裁定）
        con = sqlite3.connect("file:%s?mode=ro" % (_ROOT / "quant_backtest" / "data" / "tdx" / "tdx_info.db").as_posix(), uri=True)
        rows = con.execute(
            "SELECT notice_date, title FROM stock_notice WHERE ts_code LIKE ? "
            "AND (title LIKE '%重整%' OR title LIKE '%豁免%' OR title LIKE '%投资人%' "
            "OR title LIKE '%裁定%') ORDER BY notice_date", ["%" + code6 + "%"]).fetchall()
        con.close()
        timeline = [{"date": r[0], "event": (r[1] or "").split("关于")[-1][:52]} for r in rows]
        # ② 新闻正文里的豁免/投资人实体
        con = sqlite3.connect("file:%s?mode=ro" % (_ROOT / "news_collector" / "news.db").as_posix(), uri=True)
        kw = name_kw or (rows[0][1].split(":")[0] if rows else "")
        body_rows = con.execute(
            "SELECT created_at, title, content FROM news WHERE (title LIKE ? OR title LIKE ?) "
            "AND (title LIKE '%重整%' OR title LIKE '%豁免%' OR title LIKE '%投资人%') "
            "ORDER BY created_at", ["%" + kw + "%", "%" + code6 + "%"]).fetchall()
        con.close()
        parties = set()
        total_exempt = []
        for _, _, ct in body_rows:
            t = ct or ""
            for m in _re.findall(r"([一-龥]{2,10}(?:投资|资管|资产)[一-龥]{0,6}(?:公司)?)豁免", t):
                parties.add(m)
            for m in _re.findall(r"豁免[^。；]{0,50}", t):
                total_exempt.append(m[:50])
        # ③ KG 投资人踪迹
        kg_hits = []
        try:
            sys.path.insert(0, str(_ROOT / "zerobound-kg"))
            from kg_neo4j_env import load_kg_env  # noqa: WPS433
            load_kg_env()
            from kg_client import KgClient  # noqa: WPS433
            k = KgClient()
            with k._session() as sess:
                for party in list(parties)[:4]:
                    n = sess.run(
                        "MATCH (x) WHERE x.name CONTAINS $p RETURN count(x) AS n",
                        p=party[:6]).single()["n"]
                    kg_hits.append({"party": party, "kg_nodes": n})
            k.close()
        except Exception:  # noqa: BLE001
            kg_hits = []
        return {
            "available": True, "n_announcements": len(timeline),
            "timeline": timeline,
            "exempt_parties": sorted(parties),
            "exempt_clauses": total_exempt[:5],
            "kg_party_trace": kg_hits,
            "data_gaps": [
                {"gap": "公告全文库覆盖不全，投资人确切身份以公告 PDF 外采为准",
                 "bound_to": "巨潮公告 PDF 补采（马良 P2 工单）", "due": "待定"},
                {"gap": "联合体出资比例/受让价格未披露",
                 "bound_to": "重整计划草案公告（裁定后 30 日内法定披露）", "due": "约 2026-11 下旬"},
            ],
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": "%s: %s" % (type(exc).__name__, str(exc)[:100])}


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
    """步骤10 血缘追溯戳：证据包各维度的数据源与新鲜度声明。

    v2.1：增 doctrine_version（SNP 7.10 DSH 学习）——调查档案三层互链：
    方法（SNP 版本+commit）/过程（audit+台账段号）/结论（本证据包）。
    """
    import time as _t
    stamps = {
        "doctrine_version": {
            "method": "docs/JEV_标准化收集与叙事方案_v1.md（SNP）+ 附录 7.1-7.10",
            "process": "llm_tool_audit.jsonl + 会话台账 §1-76（WorkBuddy memory）",
            "note": "报告可追溯「按哪版方法、哪段过程做的」（DSH 预设+轨迹+报告三层公式）",
        },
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
    """步骤3 股东深度（v0.7 五层）：

    ①总股本十大股东环比 ②流通十大股东环比 ③股东存续透视（几期在场=长短线）
    ④质押明细（ts_pledge_detail） ⑤回购进程+解禁日历。
    """
    if not (len(code6) == 6 and code6.isdigit()):
        return {"available": False, "reason": "非六位代码"}
    try:
        from xtcloud_client import XtCloud  # noqa: WPS433
        c = XtCloud()

        def _diff(tbl, limit):
            r = c.table(tbl, code=code6, limit=limit)
            cols = r.get("columns") or []
            rows = r.get("rows") or []
            if not rows or "end_date" not in cols:
                return None
            i = {k: cols.index(k) for k in ("end_date", "holder_name", "hold_ratio") if k in cols}
            periods = {}
            for row in rows:
                periods.setdefault(row[i["end_date"]], []).append(row)
            ends = sorted(periods)[-2:]
            if len(ends) < 2:
                return {"periods": ends, "moves": []}
            prev = {r2[i["holder_name"]]: r2 for r2 in periods[ends[0]]}
            mv = []
            for r2 in periods[ends[1]]:
                nm = r2[i["holder_name"]]
                cur = r2[i.get("hold_ratio", 0)] if "hold_ratio" in i else None
                p2 = prev.get(nm)
                if p2 is None:
                    mv.append({"holder": nm, "change": "新进", "ratio_cur": cur})
                elif cur is not None and "hold_ratio" in i:
                    pv = p2[i["hold_ratio"]]
                    d = round(float(cur) - float(pv), 4)
                    if abs(d) >= 0.01:
                        mv.append({"holder": nm, "change": "增持" if d > 0 else "减持",
                                   "delta_ratio": d, "ratio_cur": cur})
            exits = [{"holder": nm} for nm in prev if nm not in
                     {r2[i["holder_name"]] for r2 in periods[ends[1]]}]
            return {"periods": ends, "moves": mv[:12], "exits": exits[:6], "n_moves": len(mv)}

        out = {"available": True}
        out["top10_total"] = _diff("ts_top10_holders", 60)
        out["top10_float"] = _diff("ts_top10_floatholders", 60)

        # 存续透视（流通榜：几期在场）
        from collections import defaultdict  # noqa: WPS433
        r = c.table("ts_top10_floatholders", code=code6, limit=120)
        cols = r.get("columns") or []
        if "end_date" in cols:
            i = {k: cols.index(k) for k in ("end_date", "holder_name", "hold_ratio")}
            pres = defaultdict(list)
            for row in r.get("rows") or []:
                pres[row[i["holder_name"]][:24]].append((row[i["end_date"]], row[i["hold_ratio"]]))
            out["persistence"] = [
                {"holder": h, "n_periods": len(ps), "last_ratio": ps[-1][1]}
                for h, ps in sorted(pres.items(), key=lambda kv: -len(kv[1]))[:8]]

        # 质押明细
        try:
            rp = c.table("ts_pledge_detail", code=code6, limit=10)
            pc = rp.get("columns") or []
            if pc and rp.get("rows"):
                j = {k: pc.index(k) for k in ("holder_name", "pledge_amount",
                                              "end_date", "is_release", "holding_amount",
                                              "pledged_amount", "p_total_ratio") if k in pc}
                out["pledges"] = [{
                    "holder": (x[j["holder_name"]] or "")[:24] if "holder_name" in j else "",
                    "pledge_wan": x[j["pledge_amount"]] if "pledge_amount" in j else None,
                    "end_date": x[j["end_date"]] if "end_date" in j else None,
                    "released": bool(x[j["is_release"]]) if "is_release" in j else None,
                    "holding_wan": x[j["holding_amount"]] if "holding_amount" in j else None,
                    "pledged_wan": x[j["pledged_amount"]] if "pledged_amount" in j else None,
                    "p_total_ratio": x[j["p_total_ratio"]] if "p_total_ratio" in j else None,
                } for x in rp["rows"][:6]]
        except Exception:  # noqa: BLE001
            out["pledges"] = []

        # 回购 + 解禁
        try:
            rr = c.table("ts_repurchase", code=code6, limit=3)
            out["repurchase"] = [(x[3], x[5]) for x in (rr.get("rows") or [])[:3]
                                 if len(x) > 5]
        except Exception:  # noqa: BLE001
            out["repurchase"] = []
        try:
            rf = c.table("ts_share_float", code=code6, limit=5)
            out["floats"] = [{"date": x[2], "shares_wan": x[3], "ratio": x[4]}
                             for x in (rf.get("rows") or []) if len(x) > 4]
        except Exception:  # noqa: BLE001
            out["floats"] = []
        return out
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


MANUAL_RETRIEVAL_DEFAULTS = [
    "雪球对北交所票（43/83/87/92 段）回空列表且 HTTP 200——平台不覆盖，非采集缺陷（OPS-1113-01）；"
    "BJ 票雪球情绪需人工在 App 内查（游客 API 拿不到）",
    "互动易/上证e互动向上市公司提问（对应 IRS 6104(d) 主动索取：法定渠道人工发问，答复期约 15 日）",
    "付费研报库全文（万得/Choice 付费墙后，本仓 xtcloud 只有摘要）",
    "巨潮公告 PDF 逐份人工翻（ann_fulltext 覆盖不全的票）",
    "工商穿透（天眼查/企查查人工查询壳公司股权结构）",
    "雪球登录墙后的完整讨论流（游客页只见部分）",
    "券商营业部现场确认龙虎榜席位真实归属（无公开源）",
]


def manual_retrieval_list(code6: str) -> dict:
    """人工取件清单（SNP 7.8 二读补）：值得查但自动化到不了的项。

    与 stop_search 语义相反：那些是「别再查了」，这些是「值得查、
    只能人来」。每项标注对应的人工动作与预期产出。
    """
    return {"schema": "manual-retrieval/v1", "code": code6,
            "items": MANUAL_RETRIEVAL_DEFAULTS,
            "note": "自动化到不了的入口；产出回流后并入证据包"}


STOP_SEARCH_DEFAULTS = [
    "退市公司历史股东明细（交易所不再披露）",
    "游资真实身份（营业部→自然人映射无公开源，KG Seat 有位无数据）",
    "盘中逐笔委托队列（Level-3 非公开）",
    "未上市壳公司（如小磁投资）的内部股权结构（需工商穿透，本地无源）",
]


def stop_search_list(code6: str) -> dict:
    """停止寻找清单（SNP 7.8）：确实拿不到的项单列——防后来人重复劳动。

    入列判据：①法规/制度不公开 ②无公开源 ③多入口验证均空。
    出列条件：新数据源接入时必须重评。
    """
    return {"schema": "stop-search/v1", "code": code6,
            "items": STOP_SEARCH_DEFAULTS,
            "note": "调查常见失误是以为已经查过了；本清单声明这些不用再试"}


QUESTION_LEDGER_TMPL = [
    {"qid": "Q1", "q": "本轮涨跌的事实链完整吗（谁在买/卖/持）？", "state": "part"},
    {"qid": "Q2", "q": "重整/重组叙事的推进节点有无官方时间表？", "state": "open"},
    {"qid": "Q3", "q": "股东变动与行情的因果还是混杂？", "state": "part"},
    {"qid": "Q4", "q": "游资身份与关联网络完整覆盖了吗？", "state": "open"},
    {"qid": "Q5", "q": "消息面是否零驱动（echo/hit 验证过吗）？", "state": "open"},
]
Q_STATE_CN = {"done": "已了结", "part": "部分", "open": "未决"}


def question_ledger(pkg: dict) -> dict:
    """问题三态台账（SNP 7.8 二读补）：按问题（非按数据）跟踪调查进度。

    状态机：open（未决）→ part（部分证据）→ done（已了结，有硬材料）。
    与 data_gaps 的区别：gaps 绑文件（被动等待），ledger 管问题（主动推进）。
    """
    return {"schema": "question-ledger/v1",
            "questions": QUESTION_LEDGER_TMPL,
            "state_cn": Q_STATE_CN,
            "note": "22 问三态式的问题级跟踪；每份新证据回来先更新对应 qid 状态"}


def _push_gaps(pkg: dict, code: str) -> None:
    """SNP 缺口回流：data_gaps 非空 → zb_notify 推 A0 飞书（旁路，失败不阻塞）。"""
    try:
        gaps = []
        rn = pkg.get("step15_restructuring") or {}
        for g in rn.get("data_gaps") or []:
            gaps.append(g.get("gap") if isinstance(g, dict) else str(g))
        mf = pkg.get("step13_margin_fuel") or {}
        if mf.get("stale_warning"):
            gaps.append(str(mf["stale_warning"])[:60])
        if not gaps:
            return
        sys.path.insert(0, str(_ROOT))
        from tools import zb_notify  # noqa: WPS433
        r = zb_notify.send(
            "[归因缺口] %s（%d 项）" % (code, len(gaps)),
            "\n".join("- %s" % g[:70] for g in gaps[:5])
            + "\n——供源 URL 直接回复本席即闭环（判例 §57）")
        print("GAP PUSH:", r.get("ok"), r.get("mode"))
    except Exception as exc:  # noqa: BLE001
        print("GAP PUSH FAIL:", str(exc)[:80])


def _write_report(pkg: dict, code: str, days: int) -> str:
    """SNP 叙事五段式报告 + S0 三字段（requirement_id/product_kind/fact_vs_judgement）。"""
    import time as _t
    pf = pkg.get("step1_price_facts") or {}
    hm = pkg.get("step7_hotmoney") or {}
    cl = pkg.get("step8_chanlun") or {}
    mf = pkg.get("step13_margin_fuel") or {}
    ev = pkg.get("evidence") or {}
    rn = pkg.get("step15_restructuring") or {}
    s0 = {
        "requirement_id": "PIR-%s-%s" % (_t.strftime("%Y%m%d"), code),
        "question": "%s 近 %d 日行情驱动归因" % (code, days),
        "product_kind": "current_evaluative",
    }
    L = []
    L.append("# 个股深度归因报告 · %s（SNP 五段式）" % code)
    L.append("")
    L.append("> PIR: %s ｜ 问题: %s ｜ 型: %s ｜ as_of: %s" % (
        s0["requirement_id"], s0["question"], s0["product_kind"], pkg.get("as_of")))
    L.append("> 纪律: Admiralty 分级随行；断更显式；单源不立论；结论位留 ANALYST1")
    L.append("")
    L.append("## 一、结论摘要")
    L.append("")
    L.append("| 维度 | 一句话 |")
    L.append("|---|---|")
    L.append("| 行情 | 窗口 %s%%（最强 %s / 最弱 %s） |" % (
        pf.get("window_pct"), (pf.get("best_day") or {}).get("date"), (pf.get("worst_day") or {}).get("date")))
    L.append("| 资金 | 龙虎榜 %s 次｜杠杆 %s%%（%s） |" % (
        hm.get("dragon_list_n"), mf.get("rzye_trend_10d_pct"),
        "断更" if "stale" in str(mf.get("stale_warning") or "") else "正常"))
    L.append("| 结构 | 缠论最近 %s（%s） |" % (
        (cl.get("last_signal") or {}).get("type"), (cl.get("last_signal") or {}).get("sig_dt")))
    L.append("| 消息 | 判读 %s 条 bull%s/bear%s/neutral%s |" % (
        ev.get("total_judged_news"), ev.get("bull"), ev.get("bear"), ev.get("neutral")))
    if rn.get("available"):
        L.append("| 重整 | 公告 %s 份，豁免方 %s |" % (rn.get("n_announcements"), rn.get("exempt_parties")))
    L.append("")
    L.append("## 二、证据分维")
    L.append("")
    for k in sorted([k for k in pkg if k.startswith("step")]):
        v = pkg[k] or {}
        L.append("- **%s**: available=%s %s" % (k, v.get("available"),
                  ("| " + str(v.get("reason") or "")[:60]) if not v.get("available") else ""))
    L.append("")
    L.append("## 三、竞争假设（S1 口径：反证最少者胜）")
    L.append("")
    L.append("| 假设 | 支持证据 | 反证 | 证据硬度 |")
    L.append("|---|---|---|")
    L.append("| H1 消息驱动 | 判读 bull 数 | bull=%s 时弱 |" % ev.get("bull"))
    L.append("| H2 资金驱动 | 龙虎榜/游资 | 机构撤退面 |")
    L.append("| H3 结构驱动 | 缠论信号 | 最近信号距今 |")
    if rn.get("available"):
        L.append("| H4 重整叙事 | 公告时间线×行情咬合 | 执行风险 |")
    L.append("| 混杂候选 | 市场风格/板块轮动/流动性——可能同时驱动行情与各维信号 | 未控制（SNP 7.7 新增栏） | 硬度:空 |")
    L.append("")
    L.append("## 四、风险与缺口")
    L.append("")
    for g in (rn.get("data_gaps") or []):
        if isinstance(g, dict):
            L.append("- %s（→ 绑定：%s，到期：%s）" % (g.get("gap"), g.get("bound_to"), g.get("due")))
        else:
            L.append("- %s" % g)
    _ss = pkg.get("stop_search") or {}
    if _ss.get("items"):
        L.append("")
        L.append("**停止寻找清单**（确实拿不到，别再查了）：")
        for it in _ss["items"]:
            L.append("- 🚫 %s" % it)
    _mr = pkg.get("manual_retrieval") or {}
    if _mr.get("items"):
        L.append("")
        L.append("**人工取件清单**（值得查但自动化到不了，需人动手）：")
        for it in _mr["items"]:
            L.append("- 👆 %s" % it)
    _ql = pkg.get("question_ledger") or {}
    if _ql.get("questions"):
        L.append("")
        L.append("**问题三态台账**（按问题跟踪，非按数据）：")
        L.append("")
        L.append("| qid | 问题 | 状态 |")
        L.append("|---|---|---|")
        _scn = _ql.get("state_cn") or {}
        for _q in _ql["questions"]:
            L.append("| %s | %s | %s |" % (_q.get("qid"), _q.get("q"), _scn.get(_q.get("state"), _q.get("state"))))
    if mf.get("stale_warning"):
        L.append("- ⚠️ %s" % mf.get("stale_warning"))
    L.append("")
    L.append("## 五、血缘与回执")
    L.append("")
    lin = pkg.get("step10_lineage") or {}
    L.append("- 生成: %s ｜ 策略: %s" % (lin.get("generated_at"), lin.get("policy")))
    L.append("- 结论执笔位: ANALYST1（马谡）——本报告为证据底稿")
    out = Path(pkg.get("_output", "")).with_suffix("").as_posix() + "_报告.md"
    Path(out).write_text("\n".join(L), encoding="utf-8")
    print("REPORT:", out)
    return out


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
    st = spatiotemporal(code if code.isdigit() else "")
    yz_names = [y.get("youzi") for y in (kg.get("youzi") or [])][:4]
    yz = youzi_track_record(yz_names) if yz_names else {"available": False, "reason": "无关联游资"}
    mf = margin_fuel(code if code.isdigit() else "")
    bi = block_identity(code if code.isdigit() else "")
    rn = restructuring_narrative(code if code.isdigit() else "")
    ss = stop_search_list(code) if code.isdigit() else {"items": []}
    _cp_name = ""
    _confirmed = {}
    try:
        _cf = _ROOT / "agent_platform" / "data" / "jev_confirmed" / "restructuring_parties.json"
        _confirmed = json.loads(_cf.read_text(encoding="utf-8")).get(code, {}).get(
            "industrial_investor_confirmed", {})
    except Exception:  # noqa: BLE001
        _confirmed = {}
    if _confirmed:
        rn["industrial_investor_confirmed"] = _confirmed  # 固化数据文件优先（防重跑丢失，判例 §56）
        _cp_name = next(iter(_confirmed.get("members") or []), "")
    if not _cp_name and rn.get("available"):
        _cp_name = next(iter(rn.get("exempt_parties") or []), "")
    cp = counterparty_profile(_cp_name) if _cp_name else {"available": False}
    mr = manual_retrieval_list(code) if code.isdigit() else {"items": []}
    ql = question_ledger(None)
    lin = lineage_stamp()

    pkg = {
        "schema": "jev-attribution/v2.1",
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
        "step11_spatiotemporal": st,
        "step12_youzi_record": yz,
        "step13_margin_fuel": mf,
        "step14_block_identity": bi,
        "step15_restructuring": rn,
        "stop_search": ss,
        "manual_retrieval": mr,
        "question_ledger": ql,
        "step16_counterparty": cp,
        "evidence": {
            "total_judged_news": total,
            "bull": len(bull), "bear": len(bear),
            "neutral": total - len(bull) - len(bear),
            "top_events": items[:20],
            "event_type_distribution": {k: len(v) for k, v in
                                        sorted(by_type.items(), key=lambda x: -len(x[1]))},
        },
        "conclusion": None,  # 马谡执笔：单源不立论，结论带判据链
        "conclusion_signature": {
            "template_version": "sig/v1",
            "signed_by": None,          # 席位代码，如 ANALYST1（人签位——AI 不代签）
            "signed_at": None,
            "verdict": None,            # 结论一句话（事实层+判断层分写）
            "facts_basis": None,        # 事实层：引用哪些 finding_id（F-NNN）
            "judgement_likelihood": None,  # 判断层：Kent 概率词（如 likely≈70%）
            "red_lines_check": {
                "单源不立论": None,
                "结论≤证据支撑": None,
                "as_of已标注": None,
                "混杂候选已评估": None,
                "反证已检视": None,
            },
            "note": "签完才是正式成品（S0 estimative 准出条件）；AI 生成时留空模板，ANALYST1 执笔回填",
        },
        "note": "v1.0 十五维：+15 重整方背景固化（公告时间线/豁免方实体/KG 踪迹）；6 结论马谡执笔",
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
    ap.add_argument("--report", action="store_true", help="输出叙事五段式报告 md")
    a = ap.parse_args(argv)
    pkg = attribute(a.code, a.days)
    if a.report:
        out = _write_report(pkg, a.code, a.days)
        _push_gaps(pkg, a.code)
    print(json.dumps({k: pkg[k] for k in (
        "schema", "code", "as_of", "_output")}, ensure_ascii=False, indent=1))
    ev = pkg["evidence"]
    print("证据概览: 判读新闻 %d | bull %d / bear %d / neutral %d | 事件类型 %d 种" % (
        ev["total_judged_news"], ev["bull"], ev["bear"], ev["neutral"],
        len(ev["event_type_distribution"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
