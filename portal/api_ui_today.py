# -*- coding: utf-8 -*-
"""I2 今日页聚合器 —— GET /api/ui/today.json（只读，目标 < 2s）。

契约见 `docs/2026-11-14_缠论前端产品规划_v1.md` §7，字段一个不多一个不少：

    asof / generated_at / stale / gate / counts / top[] / todo[] / jobs[]

## 三条铁律（规划 §3 的关键设计原则 + §7 的数据契约原则）

1. **只聚合不重算**。每个数字都来自某个产物里已有的值，逐字复制。
   本模块不做任何口径判断，判定一律复用 `api_chanlun_pages.chanlun_pool_conclusion`。
2. **每个数字带 asof**。数据日取数据自身声明的日期字段（`detect_date` / `asof`），
   **绝不拿文件 mtime 顶替** —— 实测过 `reports/opt.html` 的 mtime 比内容数据日新 7 天，
   用 mtime 等于用一个新假绿替换旧的「无提示」。
3. **取不到就说未知，不编造**。`jobs` 当前读不到缠论 8 个任务的运行态
   （`Get-ScheduledTask` 太慢，会破 <2s 的目标），所以一律 `state="unknown"` 并写明原因。
   `gate` 缺文件时 `state="unknown"`，不默认成 ok。

## 性能

`chanlun_pool.jsonl` 5.6 MB / 12936 行 —— 一次全扫约 0.3 s（实测）。
不在请求路径上做二次扫；`write_today()` 把结果落到
`portal/static/ui/today.json`（生成物，进 .gitignore 由部署侧决定），
页面与服务读同一份，避免每次请求重算。
"""

from __future__ import annotations

import json
import os
import time

from api_common import QBT_DIR

PORTAL_DIR = os.path.dirname(os.path.abspath(__file__))

REGIME_PATH = os.path.join(PORTAL_DIR, "chanlun_regime.json")
POOL_PATH = os.path.join(QBT_DIR, "data", "chanlun_pool.jsonl")
PAPER_PATH = os.path.join(QBT_DIR, "data", "chanlun_paper.json")
OUT_PATH = os.path.join(PORTAL_DIR, "static", "ui", "today.json")

# grade -> 契约 state（规划 §7: "ok|shrink|block"）
# 取值域来自 tools/research/chanlun_regime.py：GREEN / AMBER / RED
_GATE_MAP = {"GREEN": "ok", "AMBER": "shrink", "RED": "block"}

# 信号排序权重（与 api_chanlun_domain._page_today 的「今日异动」同口径）
_SIG_ORDER = {"1卖": 0, "2卖": 1, "3卖": 2, "1买": 3, "2买": 4, "3买": 5}

# top 取几条（规划 §5.1 是 Top5；这里给 8 留余量，页面自己截）
_TOP_N = 8

# 信号龄超过这个天数算「将过期」（供 todo[aging]）
_AGING_DAYS = 5

# 待办每类只给前 N 条 —— 规划 §5.1 的首屏是「待办 3 条」。
# 全量放进去会到 600+ 条（实测 662），页面首屏直接爆炸。
# 总数另外放在 counts.todo_total，不丢信息。
_TODO_PER_KIND = 3


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+08:00")


def _d8(v) -> str:
    """归一成 YYYYMMDD；取不到返回空串。"""
    s = str(v or "").strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10].replace("-", "")
    if len(s) == 8 and s.isdigit():
        return s
    return ""


def _d10(v) -> str:
    s = _d8(v)
    return "%s-%s-%s" % (s[:4], s[4:6], s[6:8]) if s else ""


def _days_between(a8: str, b8: str) -> int | None:
    """两个 YYYYMMDD 的日历日差；任一不合法返回 None。"""
    try:
        import datetime as _dt
        da = _dt.date(int(a8[:4]), int(a8[4:6]), int(a8[6:8]))
        db = _dt.date(int(b8[:4]), int(b8[4:6]), int(b8[6:8]))
        return (db - da).days
    except Exception:  # noqa: BLE001
        return None


# ── 各数据源读取（全部只读；异常一律降级为「未知」，不抛给调用方）──────────
def _load_gate() -> dict:
    """市场闸门。缺文件/解析失败 -> state=unknown（不默认 ok）。"""
    try:
        d = json.load(open(REGIME_PATH, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"state": "unknown", "asof": "", "grade": "",
                "primary": "", "note": "chanlun_regime.json 不可读"}
    grade = str(d.get("grade") or "").upper()
    primary = str(d.get("primary") or "")
    detail = d.get("detail") or {}
    pd = detail.get(primary) or {}
    why = pd.get("why") or []
    note = "；".join(str(w) for w in why[:3])
    if not note:
        note = "；".join(str(w) for w in (d.get("notes") or [])[:3])
    return {
        "state": _GATE_MAP.get(grade, "unknown"),
        "asof": _d8(d.get("asof")),
        "grade": grade,
        "primary": primary,
        "primary_name": str(pd.get("name") or ""),
        "note": note or ("" if grade else "grade 缺失"),
    }


def _load_pool_rows() -> list:
    """chanlun_pool.jsonl 全量；坏行跳过不拖垮整表。"""
    rows = []
    try:
        with open(POOL_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:  # noqa: BLE001
                    continue
    except OSError:
        return []
    return rows


def _load_paper() -> dict:
    try:
        return json.load(open(PAPER_PATH, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


# ── 聚合 ────────────────────────────────────────────────────────────
def build_today() -> dict:
    """聚合 today.json。**纯读**（不写盘），返回契约 dict。"""
    gate = _load_gate()
    rows = _load_pool_rows()
    paper = _load_paper()

    # 数据日：取池里最大的 detect_date（数据自身声明，不用 mtime）
    last8 = ""
    for r in rows:
        d = _d8(r.get("detect_date"))
        if d > last8:
            last8 = d
    day = [r for r in rows if _d8(r.get("detect_date")) == last8] if last8 else []

    # 强预警口径与 /chanlun/ 页面一致（1卖 + tbe），供计数
    strong = [r for r in day if r.get("type") == "1卖" and r.get("tbe") is True]

    # Top：当日全部信号，按 1卖>2卖>3卖>1买>2买>3买 排序
    moved = sorted(day, key=lambda r: (_SIG_ORDER.get(str(r.get("type")), 9),
                                       str(r.get("code") or "")))[:_TOP_N]

    opens = list(paper.get("open") or [])
    closed = list(paper.get("closed") or [])

    top = []
    for r in moved:
        code = str(r.get("code") or "").strip()
        if not code:
            continue
        top.append({
            "code": code,
            "name": str(r.get("name") or ""),
            "sig": str(r.get("type") or ""),
            "sig_day": _d8(r.get("detect_date")),
            "entry": r.get("entry_px"),
            "reason": str(r.get("bei") or r.get("mbei") or ""),
            # triage 是「该不该做」的分诊。本页**不做判定**（三闸在选股管线），
            # 只把已确定的两档写上：tradable=false 已知不能做 -> drop；其余 -> wait。
            # 真正的 do 需要管线给，本页不冒充。
            "triage": "drop" if r.get("tradable") is False else "wait",
            "actions": ["watch", "shadow", "ignore"],
        })

    # 待办：从 paper 与信号龄推，全部可回溯到 code。
    # 先全量收集（用于 counts.todo_total），最后按类截断成首屏可读的 N 条。
    todo_all = []
    for o in opens:
        code = str(o.get("code") or "").strip()
        if not code:
            continue
        # 未成交：entry_date 空 = 挂单没成交
        if not o.get("entry_date"):
            todo_all.append({"kind": "unfilled", "code": code,
                         "text": "%s 挂单未成交（信号日 %s）"
                                 % (code, _d10(o.get("detect_date")) or "未知")})
            continue
        pnl = o.get("pnl")
        if isinstance(pnl, (int, float)) and pnl <= -0.08:
            todo_all.append({"kind": "stoploss", "code": code,
                         "text": "%s 浮亏 %.1f%%，接近/触及止损线" % (code, pnl * 100)})

    for t in top:
        age = _days_between(t["sig_day"], last8) if t["sig_day"] and last8 else None
        if age is not None and age >= _AGING_DAYS:
            todo_all.append({"kind": "aging", "code": t["code"],
                         "text": "%s 信号龄 %d 天（%s），将过期"
                                 % (t["code"], age, _d10(t["sig_day"]))})

    # 按类截断（保持类内原顺序），同时留总数
    _by_kind = {}
    for item in todo_all:
        _by_kind.setdefault(item["kind"], []).append(item)
    todo = []
    for _k in ("unfilled", "stoploss", "aging"):
        todo.extend(_by_kind.get(_k, [])[:_TODO_PER_KIND])
    todo_total = len(todo_all)

    # jobs：读不到缠论 8 任务的运行态（Get-ScheduledTask 会破 <2s），如实标 unknown
    jobs = [{"name": "ChanlunScan", "at": "07:20", "state": "unknown",
             "last": "", "note": "本聚合器不读 Windows 计划任务（会破 <2s 目标）"},
            {"name": "PoolDailyPipeline", "at": "18:30", "state": "unknown",
             "last": "", "note": "同上"}]

    # stale：数据日落后今天的天数（自然日，不是交易日 —— 只作提示，不冒充新鲜度判定）
    today8 = time.strftime("%Y%m%d")
    lag = _days_between(last8, today8) if last8 else None

    return {
        "asof": last8,
        "asof_dash": _d10(last8),
        "generated_at": _now_iso(),
        "stale": bool(lag is not None and lag > 3),
        "stale_days": lag,
        "gate": gate,
        "counts": {
            "candidates": len(day),
            "strong": len(strong),
            "positions": len(opens),
            "closed": len(closed),
            "pending": sum(1 for o in opens if not o.get("entry_date")),
            "todo_total": todo_total,
        },
        "top": top,
        "todo": todo,
        "jobs": jobs,
    }


def write_today(path: str | None = None) -> dict:
    """聚合并落盘。返回同一份 dict（便于调用方直接返回）。"""
    doc = build_today()
    out = path or OUT_PATH
    d = os.path.dirname(out)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, out)   # 原子替换：读方永远看到完整文件
    return doc


def _current_pool_day() -> str:
    """池里当前最大 detect_date（8 位）。取不到返回空串。

    只读文件尾部若干行即可判定「数据日有没有往前走」——
    不必全量扫 5.6 MB（那会把端点拖到 200ms+）。
    """
    try:
        size = os.path.getsize(POOL_PATH)
    except OSError:
        return ""
    try:
        with open(POOL_PATH, "rb") as f:
            # 尾部 256 KB 足够覆盖最近若干批写入（实测每天约 600 条、每条约 400B）
            f.seek(max(0, size - 256 * 1024))
            tail = f.read().decode("utf-8", "replace")
        best = ""
        for line in tail.split("\n"):
            line = line.strip()
            if not line:
                continue
            try:
                d = _d8(json.loads(line).get("detect_date"))
            except Exception:  # noqa: BLE001 尾部可能截断半行
                continue
            if d > best:
                best = d
        # 尾部没有合法行时（极端情况）退回全量
        if not best:
            for line in open(POOL_PATH, encoding="utf-8"):
                line = line.strip()
                if not line:
                    continue
                try:
                    d = _d8(json.loads(line).get("detect_date"))
                except Exception:  # noqa: BLE001
                    continue
                if d > best:
                    best = d
        return best
    except OSError:
        return ""


def read_today(path: str | None = None) -> dict:
    """读已落盘的 today.json；**文件过期则现算**，不存在也现算。

    ## 为什么必须查过期（2026-11-25 实测）

    原来这里只 `json.load(文件)` —— 只要文件在就直接返回。
    但 `write_today()` 只挂在 `pool_daily.py`（18:30 的 PoolDailyPipeline）上，
    而持仓池 `ChanlunScan` 是 07:20 更新的。于是 **07:20 ~ 18:30 之间，
    `/api/ui/today.json` 一直返回前一天的数据**：
    实测 11-25 09:00 时文件还停在 `asof=20261123 / candidates=34`，
    而池里已有 `2026-11-24` 的 657 条信号。

    修法：读文件后比对「文件里的 asof」与「池里的当前最大 detect_date」，
    不一致就现算一份（**不落盘**，避免读请求写文件）。

    性能：判定只读池文件尾部 256 KB；现算走 build_today()（实测 0.2s）。
    """
    p = path or OUT_PATH
    try:
        doc = json.load(open(p, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return build_today()

    cached_asof = _d8(doc.get("asof"))
    live = _current_pool_day()
    if live and cached_asof and live > cached_asof:
        # 缓存落后 → 现算（不落盘：读路径不写文件）
        fresh = build_today()
        fresh["_cache_stale"] = {"cached_asof": cached_asof, "live_asof": live,
                                 "note": "缓存落后，已现算；下次 write_today() 会刷新落盘"}
        return fresh
    return doc


__all__ = ["build_today", "write_today", "read_today", "OUT_PATH"]
