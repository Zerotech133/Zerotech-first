# -*- coding: utf-8 -*-
"""tools/jev_ammo.py —— JEV-2 马谡归因弹药库：按票反查全部已判读事件。

供马谡雷科式归因第 5 步（舆情候选清单）：
  python tools/jev_ammo.py 002415            # 按代码
  python tools/jev_ammo.py 华夏幸福           # 按名称（stocks 列）
  python tools/jev_ammo.py 002415 --days 30 --limit 50 --event-type 利好

口径（2026-11-19 实测修正）：
  - 标的真源双源：jev.companies（代码，覆盖稀疏）∨ news.stocks（中文名，616/1288）
    ∨ jev JSON 文本 LIKE（兜底）∨ 标题含代码（兜底）；
  - 按 conf 降序、时间倒序；只读零写。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / "news_collector" / "news.db"


def query(code: str, days: int = 30, event_type: str = "", limit: int = 50):
    con = sqlite3.connect("file:%s?mode=ro" % DB.as_posix(), uri=True)
    con.row_factory = sqlite3.Row
    sql = (
        "SELECT id, title, source, created_at, stocks, jev FROM news "
        "WHERE jev IS NOT NULL AND jev != '' "
        "AND created_at >= datetime('now', ?) "
        "AND (jev LIKE ? OR stocks LIKE ? OR title LIKE ?)"
    )
    like = "%" + code + "%"
    rows = con.execute(sql, ["-%d days" % days, like, like, like]).fetchall()
    out = []
    for r in rows:
        try:
            j = json.loads(r["jev"])
        except Exception:  # noqa: BLE001
            continue
        comps = [str(c) for c in (j.get("companies") or [])]
        stocks = r["stocks"] or ""
        hit = (code in comps or code in stocks
               or code in (r["title"] or "") or code in r["jev"])
        if not hit:
            continue
        if event_type and event_type not in (
                str(j.get("event_type") or "") + str(j.get("event_cn") or "")):
            continue
        out.append({
            "finding_id": "F-%03d" % (len(out) + 1),
            "news_id": r["id"],
            "title": (r["title"] or "")[:60],
            "source": r["source"],
            "ts": r["created_at"],
            "event_type": j.get("event_type"),
            "event_cn": j.get("event_cn"),
            "impact": j.get("impact"),
            "impact_cn": j.get("impact_cn"),
            "bias": j.get("bias"),
            "bias_cn": j.get("bias_cn"),
            "horizon": j.get("horizon"),
            "conf": j.get("conf"),
            "reason": (j.get("reason") or "")[:80],
        })
    out.sort(key=lambda x: (-(x["conf"] or 0), x["ts"] or ""))
    return out[:limit], len(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="JEV 归因弹药库（按票反查判读事件）")
    ap.add_argument("code", help="股票代码或名称，如 002415 / 华夏幸福")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--event-type", default="")
    a = ap.parse_args(argv)
    items, total = query(a.code, a.days, a.event_type, a.limit)
    print(json.dumps({
        "code": a.code, "days": a.days, "total_hits": total, "returned": len(items),
        "items": items,
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
