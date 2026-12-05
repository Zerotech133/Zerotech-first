# -*- coding: utf-8 -*-
"""paper MVP 只读数据口（2026-10-30 WO-INV-PAPER-UI）。

为 `/paper` 页面提供 JSON 快照；只读 paper 台账/状态/风控配置，不接实盘。
"""
from __future__ import annotations

import io
import json
import os
from datetime import datetime

PORTAL = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(PORTAL)
PAPER_DIR = os.path.join(REPO, "agent_platform", "data", "paper")
PAPER_LEDGER = os.path.join(PAPER_DIR, "paper_ledger.jsonl")
PAPER_STATE = os.path.join(PAPER_DIR, "state.json")
PAPER_CONFIG = os.path.join(REPO, "agent_platform", "paper", "paper_config.json")
PAPER_KILL = os.path.join(PAPER_DIR, "KILL")
RECENT_LIMIT = 30
# 新管道 houfeng_paper_daily（每交易日 16:40）写 account-level 日均净值账本。
# 读取端切新管道（CMP-366 第二步）：默认优先读这里，缺席时回退旧 K-STOCK 账本。
NEW_PIPELINE_PAPER_DIR = os.path.join(
    REPO, "quant_backtest", "_qpzm_rd_20261106", "paper")
NEW_PIPELINE_LEDGER = os.path.join(NEW_PIPELINE_PAPER_DIR, "paper_ledger.jsonl")


def _read_json(path, default=None):
    try:
        return json.load(io.open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _read_ledger(path=None):
    rows = []
    p = path or PAPER_LEDGER
    if not os.path.exists(p):
        return rows
    with io.open(p, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def _chain_ok(rows):
    prev = ""
    for r in rows:
        if r.get("prev_hash") != prev:
            return False
        prev = r.get("hash") or ""
    return True


def _norm_date(d):
    s = str(d or "")
    if len(s) == 8 and s.isdigit():
        return "%s-%s-%s" % (s[:4], s[4:6], s[6:])
    return s


def _is_daily_nav_ledger(rows):
    """新管道写 account-level 日均净值行（有 nav/date，无 symbol）。"""
    return bool(rows) and all(
        isinstance(r, dict) and "nav" in r and "date" in r and "symbol" not in r
        for r in rows)


def _age_days(last_date):
    try:
        dt = datetime.strptime(_norm_date(last_date), "%Y-%m-%d")
        return (datetime.now() - dt).days
    except (TypeError, ValueError):
        return None


def _daily_nav_snapshot(rows, cfg, kill, source_path):
    """读取端切新管道：只读 houfeng_paper_daily 日均净值账本（无逐票决策）。"""
    last = rows[-1]
    last_date = _norm_date(last.get("date"))
    util = last.get("util")
    # 链式净值曲线（页面绘图用）：仅取带数值 nav 的行，保持账本原顺序。
    nav_curve = [
        {"date": _norm_date(r.get("date")), "nav": r.get("nav")}
        for r in rows
        if isinstance(r.get("nav"), (int, float))
        and not isinstance(r.get("nav"), bool)
    ]
    return {
        "ok": True,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "paper",
        "trading_permitted": False,
        "pipeline": "houfeng_paper_daily",
        "degraded": False,
        "source_path": source_path,
        "ledger_latest_date": last_date,
        "as_of": last_date,
        "nav_curve": nav_curve,
        "age_days": _age_days(last.get("date")),
        "nav": last.get("nav"),
        "cash_weight": (round(1.0 - float(util), 6)
                        if isinstance(util, (int, float)) else None),
        "util": util,
        "positions": [],
        "positions_count": last.get("n_pos", 0),
        "ledger_rows": len(rows),
        "recent": [],
        "decisions_by_date": {},
        "last_date": last_date,
        "blocked": 0,
        "reduced": 0,
        "hash_chain_ok": None,
        "hash_chain_applicable": False,
        "killed": os.path.exists(kill or PAPER_KILL),
        "limits": cfg.get("limits") or {},
        "industries": cfg.get("industries") or {},
        "window_return": last.get("window_return"),
        "max_dd": last.get("max_dd"),
        "sharpe": last.get("sharpe"),
        "nav_basis": last.get("nav_basis"),
        "note": ("houfeng_paper_daily 日均净值账本（account-level，无逐票决策）；"
                 "旧 K-STOCK 账本仅历史对照"),
    }


def paper_snapshot(ledger=None, state=None, config=None, kill=None):
    # CMP-515：本函数继续服务 /api/quant/paper、量化部页面与 war_room，保持旧
    # agent_platform 账本口径（勿静默改口径、勿误伤旧页面）。新管道由
    # paper_pipeline_snapshot() 单独提供，供 /paper 页读取。
    ledger = ledger or PAPER_LEDGER
    rows = _read_ledger(ledger)
    st = _read_json(state or PAPER_STATE, {}) or {}
    cfg = _read_json(config or PAPER_CONFIG, {}) or {}
    positions = []
    for sym, p in (st.get("positions") or {}).items():
        if not isinstance(p, dict):
            continue
        positions.append({
            "symbol": sym,
            "industry": p.get("industry") or "",
            "weight": round(float(p.get("weight") or 0.0), 6),
            "entry_price": p.get("entry_price"),
            "last_price": p.get("last_price"),
            "updated_at": p.get("updated_at"),
        })
    positions.sort(key=lambda x: -x["weight"])
    by_date = {}
    blocked = reduced = 0
    for r in rows:
        d = str(r.get("date") or "")
        by_date[d] = by_date.get(d, 0) + 1
        if r.get("verdict") == "block":
            blocked += 1
        elif r.get("verdict") == "reduce":
            reduced += 1
    recent = []
    for r in rows[-RECENT_LIMIT:]:
        recent.append({
            "date": r.get("date"), "symbol": r.get("symbol"), "name": r.get("name"),
            "recommendation": r.get("recommendation"), "confidence": r.get("confidence"),
            "verdict": r.get("verdict"), "action": r.get("action"),
            "weight_before": r.get("weight_before"), "weight_after": r.get("weight_after"),
            "price": r.get("price"), "industry": r.get("industry"),
            "risk_level": r.get("risk_level"),
            "reasons": [x.get("code") for x in (r.get("reasons") or []) if isinstance(x, dict)],
            "nav": r.get("nav"), "hash": (r.get("hash") or "")[:12],
        })
    recent.reverse()
    return {
        "ok": True,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "paper",
        "trading_permitted": False,
        "pipeline": "legacy_agent_platform",
        "degraded": True,
        "source_path": ledger,
        "ledger_latest_date": (max(by_date) if by_date else ""),
        "age_days": _age_days(max(by_date)) if by_date else None,
        "nav": st.get("nav"),
        "cash_weight": st.get("cash_weight"),
        "positions": positions,
        "positions_count": len(positions),
        "ledger_rows": len(rows),
        "recent": recent,
        "decisions_by_date": by_date,
        "last_date": max(by_date) if by_date else "",
        "blocked": blocked,
        "reduced": reduced,
        "hash_chain_ok": _chain_ok(rows),
        "killed": os.path.exists(kill or PAPER_KILL),
        "limits": cfg.get("limits") or {},
        "industries": cfg.get("industries") or {},
    }


def paper_pipeline_snapshot(ledger=None, config=None, kill=None):
    """CMP-366/515：/paper 页只读新管道 houfeng_paper_daily 日均净值账本。

    与 paper_snapshot() 完全隔离：只读 quant_backtest/_qpzm_rd_20261106/paper/
    paper_ledger.jsonl（account-level 链式净值，无逐票决策）。账本缺失/非净值
    格式时显式 ok=False，不静默回退旧库。
    """
    ledger = ledger or NEW_PIPELINE_LEDGER
    cfg = _read_json(config or PAPER_CONFIG, {}) or {}
    rows = _read_ledger(ledger)
    if not rows:
        return {"ok": False, "pipeline": "houfeng_paper_daily",
                "source_path": ledger,
                "error": "新管道账本缺失或为空：%s" % ledger}
    if not _is_daily_nav_ledger(rows):
        return {"ok": False, "pipeline": "unknown",
                "source_path": ledger,
                "error": "账本不是 houfeng 日均净值格式：%s" % ledger}
    return _daily_nav_snapshot(rows, cfg, kill, ledger)
