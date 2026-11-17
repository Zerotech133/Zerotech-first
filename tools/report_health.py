# -*- coding: utf-8 -*-
"""投研日报的数据健康与数据缺口两个函数（契约：docs/ops/2026-11-17_投研日报v1_接口契约.md 第三节）。

归属：B（health-module）。主入口 tools/daily_report.py 只调用这两个函数，不自己实现健康/缺口逻辑；
本模块**不 import daily_report**（避免循环依赖），只用标准库。

对外签名（A/B 接缝，勿改）：

    collect_health(run_date: str) -> dict
        {"log": {"runs", "by_script", "dispatch_exit", "dispatch_elapsed_s", ...},
         "pool": {"count", "pool_date", "same_as_run_date", ...},
         "degraded_total": int, "index_rows": int, "problems": [str]}

    collect_gaps(items: list[dict]) -> dict
        {"per_code": {code: [缺口语录]},
         "top": [{"text", "count", "code_count", "entries"}]（按次数降序，最多 8 条）,
         "coverage": {"sentiment_sh_only": int, ...}}

口径说明（这些是刻意选择，日报渲染时按此读）：
1. 日志一天里混着多种脚本（acad1_pool_bridge 派池、research_dispatch 派活），必须按 SCRIPT 行分组；
   老日志块没有 SCRIPT 行，则从 CMD 行里的 `tools\\<name>.py` 兜底识别。分组统计错会把
   "桥跑了、活没跑" 当成正常。
2. dispatch_exit / dispatch_elapsed_s 取**最后一次** research_dispatch 运行（即当日主跑），
   分批小跑（--only/--risk 单票）不算主跑。
3. pool.count 取**池内 CN 标的数**（日报只做 A 股）。池接口顶层 count=29 是全市场聚合
   （CN 12 / HK 10 / US 6 / CRYPTO 1），全量留在 pool.count_all 里。
4. pool_date 与 run_date 不同是**正常语义**：派活按"最近交易日池"跑，日志自己会打
   `NOTE 池日期 X ≠ 今天 Y`。只有未来日期或滞后 > 7 天才进 problems。
5. 缺口原文高度口语化，同一件事四个席位写法各不相同（239 条里 238 条唯一），
   按原文计数会全变 1。因此 top 按**语义主题**归并后计数：
   count = 涉及标的数（几只股票缺这类数据），entries = 命中条目数，原文仍完整保留在 per_code。
   同一只标的里重复出现的同一句只在 per_code 保留一次（去重不丢信息，只是不重复计）。
6. 池接口/日志/产出的任何失败都写进 problems，**不抛异常**——日报今天必须能出。

命令行自检（不属于 A 的 CLI）：

    python -X utf8 tools/report_health.py --date 2026-11-17
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LOGDIR = REPO / "logs" / "dispatch"
RESEARCH = REPO / "agent_platform" / "data" / "research"
INDEX = REPO / "agent_platform" / "data" / "research_index.jsonl"
DEFAULT_POOL_URL = "http://127.0.0.1:8091/api/acad1/pool"
POOL_TIMEOUT = 8.0

DISPATCH = "research_dispatch.py"
BRIDGE = "acad1_pool_bridge.py"

# 运行块分隔线：一行 70+ 个 '='
_RULE = re.compile(r"={70,}")
_START = re.compile(r"START (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)")
_SCRIPT = re.compile(r"^SCRIPT\s+(\S+)\s*$", re.M)
_CMD = re.compile(r"^CMD\s+(.+)$", re.M)
_CMD_PY = re.compile(r"([\w.\-]+\.py)\b")
_END = re.compile(r"END\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s+exit=(-?\d+)\s+elapsed=([\d.]+)s")
_SUMMARY = re.compile(r"SUMMARY\s+(.+)$", re.M)

# 缺口主题归并表：顺序即优先级（一个原文只归一个主题，先命中先算）。
GAP_THEMES: list[tuple[str, tuple[str, ...]]] = [
    ("三季报/最新财报未入库", ("Q3", "三季报", "财报", "季报", "报告期", "finance", "单季",
                              "前三季度", "业绩", "营收", "利润", "毛利率", "现金流",
                              "扣非", "减值", "费用率", "汇兑", "非经常性损益", "分产品",
                              "海外收入", "20260930", "20260630")),
    ("分时/分钟级数据缺失", ("ts_stk_mins", "分时", "逐笔", "分钟级", "盘口")),
    ("龙虎榜/资金面明细缺失", ("龙虎榜", "主力资金", "北向", "融资融券", "两融", "大单",
                              "资金流", "资金流向", "游资", "席位", "换手率", "主力净流入")),
    ("质押/减持/解禁明细缺失", ("质押", "减持", "解禁", "协议转让")),
    ("缠论·K线结构数据缺失", ("CHAN_V7", "缠论", "禅论", "分型", "笔段", "分笔", "中枢",
                              "K线", "K 线", "均线", "MA/", "250日", "250 日", "筹码分布",
                              "pos250", "买点")),
    ("行业景气/可比估值缺失", ("行业", "景气", "可比", "同业", "板块", "相对强弱", "订单")),
    ("股东结构/户数缺失", ("股东户数", "户数", "股东结构", "机构持仓", "十大股东", "限售")),
    ("舆情/研报/调研缺失", ("股吧", "雪球", "舆情", "社区", "研报", "调研", "路演", "评级",
                            "媒体", "搜索指数", "热度", "市场情绪")),
    ("事件耦合/公告原文未核验", ("事件耦合", "公告", "问询函", "异常波动", "抢跑", "runup",
                                "异动", "内幕", "互动易", "互动问答", "重组", "并购", "定增",
                                "购买资产")),
    ("分红/回购/除权口径缺失", ("分红", "回购", "除权", "派息", "转债", "转股")),
]
_MAX_TOP = 8
# 归不进任何主题时，用原文前 N 字做兜底主题（保证 top 不会空、且不改写原文）
_GENERIC_LABEL_CHARS = 24


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(REPO))
    except ValueError:
        return str(p)


def _read_text(path: Path) -> str:
    """日志可能被 PowerShell 重定向成 UTF-8 或 GBK，两种都试，永不抛。"""
    raw = path.read_bytes()
    for enc in ("utf-8", "utf-8-sig", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _ymd(run_date: str) -> str:
    return (run_date or "").replace("-", "").replace("/", "")


def _as_run_date(run_date: str) -> str:
    """接受 2026-11-17 / 20261117 / date 对象，统一成 YYYY-MM-DD；无法解析时原样返回。"""
    if isinstance(run_date, dt.date):
        return run_date.isoformat()
    s = str(run_date or "").strip()
    m = re.fullmatch(r"(\d{4})-?(\d{2})-?(\d{2})", s)
    return "%s-%s-%s" % m.groups() if m else s


def _parse_runs(text: str) -> list[dict]:
    """按 70+ 个 '=' 切运行块，逐块取 script / start / end / exit / elapsed / summary。"""
    runs: list[dict] = []
    for block in _RULE.split(text):
        m_start = _START.search(block)
        if not m_start:
            continue
        script = None
        m_script = _SCRIPT.search(block)
        if m_script:
            script = m_script.group(1)
        else:
            # 老日志块没有 SCRIPT 行：从 CMD 里的 tools\<name>.py 兜底
            m_cmd = _CMD.search(block)
            if m_cmd:
                pys = [x for x in _CMD_PY.findall(m_cmd.group(1))
                       if x not in ("python.exe", "pythonw.exe")]
                script = pys[-1] if pys else None
        m_end = _END.search(block)
        m_sum = _SUMMARY.search(block)
        runs.append({
            "script": script,
            "start": m_start.group(1),
            "end": m_end.group(1) if m_end else None,
            "exit": int(m_end.group(2)) if m_end else None,
            "elapsed_s": float(m_end.group(3)) if m_end else None,
            "summary": (m_sum.group(1).strip() if m_sum else None),
        })
    return runs


def _load_items(run_date: str) -> tuple[list[dict], list[str], list[str]]:
    """当日产出目录里 run_date 匹配的标的 JSON。返回 (items, 读不出来的文件, 池日期不符的文件)。"""
    d = RESEARCH / _ymd(run_date)
    items: list[dict] = []
    bad: list[str] = []
    stale: list[str] = []
    if not d.is_dir():
        return items, bad, stale
    for f in sorted(d.glob("*.json")):
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            bad.append(f.name)
            continue
        if not isinstance(doc, dict):
            bad.append(f.name)
            continue
        rd = doc.get("run_date")
        if rd and rd != run_date:
            stale.append("%s(%s)" % (doc.get("code") or f.stem, rd))
            continue
        items.append(doc)
    return items, bad, stale


def _read_index(run_date: str) -> tuple[list[dict], int, int]:
    """索引里 run_date == run_date 的行；同时回报老记录缺失 run_date 的行数。"""
    rows: list[dict] = []
    total = 0
    missing_run_date = 0
    if not INDEX.is_file():
        return rows, total, missing_run_date
    for line in _read_text(INDEX).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        total += 1
        if not r.get("run_date"):
            missing_run_date += 1
            continue
        if r.get("run_date") == run_date:
            rows.append(r)
    return rows, total, missing_run_date


def _pool_url() -> str:
    return os.environ.get("REPORT_HEALTH_POOL_URL") or DEFAULT_POOL_URL


def _fetch_pool() -> tuple[dict | None, str | None]:
    """读池接口。返回 (payload, error)；任何失败都只回报不抛。"""
    url = _pool_url()
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=POOL_TIMEOUT) as resp:
            body = resp.read()
        payload = json.loads(body.decode("utf-8", errors="replace"))
        if not isinstance(payload, dict):
            return None, "池接口返回非对象 JSON"
        return payload, None
    except urllib.error.HTTPError as e:
        return None, "HTTP %s" % e.code
    except urllib.error.URLError as e:
        return None, "连接失败(%s)" % (getattr(e, "reason", e),)
    except (ValueError, OSError) as e:
        return None, "%s: %s" % (type(e).__name__, e)


def _lag_days(pool_date: str, run_date: str) -> int | None:
    try:
        a = dt.date.fromisoformat(pool_date)
        b = dt.date.fromisoformat(run_date)
    except (TypeError, ValueError):
        return None
    return (b - a).days


# --------------------------------------------------------------------------- #
# 1) 数据/运行健康
# --------------------------------------------------------------------------- #
def collect_health(run_date: str) -> dict:
    """数据/运行健康。run_date 形如 '2026-11-17'（也接受 '20261117'）。"""
    day = _as_run_date(run_date)
    problems: list[str] = []

    # ---- 日志：按 SCRIPT 分组 ----
    log_path = LOGDIR / ("%s.log" % _ymd(day))
    log: dict = {"exists": False, "path": _rel(log_path), "runs": 0, "by_script": {},
                 "dispatch_exit": None, "dispatch_elapsed_s": None,
                 "dispatch_runs": 0, "bridge_runs": 0, "runs_detail": []}
    if not log_path.is_file():
        problems.append("没有日志文件 %s：任务可能没触发" % _rel(log_path))
    else:
        runs = _parse_runs(_read_text(log_path))
        by_script: dict[str, int] = {}
        for r in runs:
            key = r["script"] or "unknown"
            by_script[key] = by_script.get(key, 0) + 1
        disp = [r for r in runs if r["script"] == DISPATCH]
        bridge = [r for r in runs if r["script"] == BRIDGE]
        last = disp[-1] if disp else None
        log.update({
            "exists": True,
            "size_kb": round(log_path.stat().st_size / 1024, 1),
            "runs": len(runs),
            "by_script": by_script,
            "dispatch_runs": len(disp),
            "bridge_runs": len(bridge),
            "dispatch_exit": last["exit"] if last else None,
            "dispatch_elapsed_s": last["elapsed_s"] if last else None,
            "dispatch_start": last["start"] if last else None,
            "dispatch_end": last["end"] if last else None,
            "dispatch_summary": last["summary"] if last else None,
            "bridge_exit": bridge[-1]["exit"] if bridge else None,
            "runs_detail": runs,
        })
        if not disp:
            problems.append("日志里没有 %s 的运行记录：派活没跑" % DISPATCH)
        for r in disp:
            if r["end"] is None:
                problems.append("%s 有 START 无 END（中断或仍在跑，%s）" % (DISPATCH, r["start"]))
            elif r["exit"] not in (0,):
                problems.append("%s 退出码 %s ≠ 0（%s 起跑）" % (DISPATCH, r["exit"], r["start"]))
        for r in bridge:
            if r["end"] is None:
                problems.append("%s 有 START 无 END（中断或仍在跑，%s）" % (BRIDGE, r["start"]))
            elif r["exit"] not in (0,):
                problems.append("%s 退出码 %s ≠ 0（%s 起跑）" % (BRIDGE, r["exit"], r["start"]))

    # ---- 池接口 ----
    pool: dict = {"ok": False, "count": None, "count_all": None, "pool_date": None,
                  "same_as_run_date": False, "lag_days": None, "by_market": {}}
    payload, err = _fetch_pool()
    if err:
        problems.append("池接口读取失败（%s）：%s" % (_pool_url(), err))
        pool["error"] = err
    else:
        items_raw = payload.get("items") or []
        by_market: dict[str, int] = {}
        if isinstance(payload.get("summary"), dict):
            bm = payload["summary"].get("by_market") or {}
            if isinstance(bm, dict):
                by_market = {str(k): int(v or 0) for k, v in bm.items()}
        if not by_market and isinstance(items_raw, list):
            for x in items_raw:
                if isinstance(x, dict):
                    mk = str(x.get("market") or "?")
                    by_market[mk] = by_market.get(mk, 0) + 1
        count_cn = by_market.get("CN")
        if count_cn is None and isinstance(items_raw, list):
            count_cn = sum(1 for x in items_raw if isinstance(x, dict) and x.get("market") == "CN")
        raw_count = payload.get("count")
        if count_cn is None:
            count_cn = raw_count
        pool_date = payload.get("pool_date") or payload.get("date")
        lag = _lag_days(str(pool_date), day) if pool_date else None
        pool.update({
            "ok": True,
            "count": count_cn,
            "count_all": raw_count,
            "by_market": by_market,
            "pool_date": pool_date,
            "same_as_run_date": bool(pool_date) and str(pool_date) == day,
            "lag_days": lag,
            "stale": payload.get("stale"),
        })
        if not pool_date:
            problems.append("池接口没有 pool_date/date 字段")
        elif lag is None:
            problems.append("池接口 pool_date 无法解析：%r" % (pool_date,))
        elif lag < 0:
            problems.append("池日期 %s 晚于运行日 %s（%d 天）" % (pool_date, day, -lag))
        elif lag > 7:
            problems.append("池日期 %s 滞后运行日 %s 达 %d 天" % (pool_date, day, lag))
        if not count_cn:
            problems.append("池内没有 CN 标的（count=%r）" % (count_cn,))

    # ---- 当日产出 ----
    items, bad_files, stale_files = _load_items(day)
    degraded_total = 0
    codes_degraded: list[str] = []
    for doc in items:
        s = doc.get("summary") or {}
        n = int(s.get("seats_degraded") or 0)
        code = doc.get("code") or "?"
        degraded_total += n
        if n:
            codes_degraded.append(code)
    if not items:
        problems.append("当日没有产出 JSON（research/%s/）" % _ymd(day))
    if bad_files:
        problems.append("无法解析的产出文件 %d 个：%s" % (len(bad_files), "、".join(bad_files[:5])))
    if stale_files:
        problems.append("产出目录里混入非本运行日文件 %d 个：%s"
                        % (len(stale_files), "、".join(stale_files[:5])))
    if degraded_total:
        problems.append("席位降级累计 %d 次：%s" % (degraded_total, "、".join(codes_degraded)))

    # ---- 索引 ----
    idx_rows, idx_total, idx_missing_rd = _read_index(day)
    index_rows = len(idx_rows)
    if not INDEX.is_file():
        problems.append("索引文件不存在：%s" % _rel(INDEX))
    elif items and index_rows == 0:
        problems.append("索引没有登记当日产出（0 条，产出 %d 只）" % len(items))
    elif idx_rows and len(idx_rows) != len(items):
        problems.append("索引登记 %d 条，产出 %d 只（不一致）" % (index_rows, len(items)))

    # ---- 池内标的 vs 当日产出 ----
    if pool.get("ok") and pool.get("count") and items:
        pool_codes = set()
        if isinstance(payload.get("items"), list):
            pool_codes = {x.get("code") for x in payload["items"]
                          if isinstance(x, dict) and x.get("market") == "CN"}
        done = {d.get("code") for d in items}
        missing = sorted(c for c in pool_codes if c and c not in done)
        if missing:
            problems.append("池内 %d 只 CN 标的里 %d 只当日无产出：%s"
                            % (len(pool_codes), len(missing), "、".join(missing)))
        elif len(items) < int(pool.get("count") or 0):
            problems.append("池内 CN %s 只，当日产出 %d 只" % (pool.get("count"), len(items)))

    return {
        "run_date": day,
        "log": log,
        "pool": pool,
        "degraded_total": degraded_total,
        "index_rows": index_rows,
        "index_rows_total": idx_total,
        "index_rows_missing_run_date": idx_missing_rd,
        "items_count": len(items),
        "codes_degraded": codes_degraded,
        "codes": sorted(d.get("code") for d in items if d.get("code")),
        "problems": problems,
    }


# --------------------------------------------------------------------------- #
# 2) 数据缺口
# --------------------------------------------------------------------------- #
def _theme_of(text: str) -> str:
    for label, keys in GAP_THEMES:
        for k in keys:
            if k in text:
                return label
    return "其他：" + text[:_GENERIC_LABEL_CHARS]


def collect_gaps(items: list[dict]) -> dict:
    """从每只标的的 seats[*].result.evidence_missing 汇总数据缺口。"""
    if isinstance(items, dict):            # 容错：{code: doc} 也能用
        items = list(items.values())
    per_code: dict[str, list[str]] = {}
    coverage_sh: list[str] = []
    total_entries = 0
    themes: dict[str, dict] = {}
    order: list[str] = []

    for doc in items or []:
        if not isinstance(doc, dict):
            continue
        code = doc.get("code") or "?"
        seats = doc.get("seats") or {}
        seen: list[str] = []
        if isinstance(seats, dict):
            for seat_name in seats:
                seat = seats[seat_name] or {}
                if not isinstance(seat, dict):
                    continue
                result = seat.get("result") or {}
                if not isinstance(result, dict):
                    continue
                for raw in result.get("evidence_missing") or []:
                    text = str(raw).strip()
                    if text and text not in seen:
                        seen.append(text)
        per_code[code] = seen
        if code.upper().endswith(".SH"):
            coverage_sh.append(code)
        for text in seen:
            total_entries += 1
            label = _theme_of(text)
            slot = themes.get(label)
            if slot is None:
                slot = themes[label] = {"text": label, "codes": set(), "entries": 0}
                order.append(label)
            slot["codes"].add(code)
            slot["entries"] += 1

    ranked = []
    for label in order:
        slot = themes[label]
        ranked.append({"text": slot["text"],
                       "count": len(slot["codes"]),
                       "code_count": len(slot["codes"]),
                       "entries": slot["entries"],
                       "codes": sorted(slot["codes"])})
    ranked.sort(key=lambda x: (-x["count"], -x["entries"], order.index(x["text"])))

    return {
        "per_code": per_code,
        "top": ranked[:_MAX_TOP],
        "themes": ranked,
        # 契约里 coverage 只有 sentiment_sh_only（A 会把整个 dict 逐键渲染，别塞列表进去）
        "coverage": {"sentiment_sh_only": len(coverage_sh)},
        "sh_codes": coverage_sh,
        "coverage_note": "irm_qa_sz 只覆盖深市，%d 只沪市标的的意见面数据取不到" % len(coverage_sh),
        "codes_without_gaps": sorted(c for c, v in per_code.items() if not v),
        "total_entries": total_entries,
    }


# --------------------------------------------------------------------------- #
# 自检入口
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="投研日报：数据健康与数据缺口自检")
    ap.add_argument("--date", default=dt.date.today().isoformat())
    ap.add_argument("--json", action="store_true", help="输出完整 JSON（默认摘要）")
    args = ap.parse_args(argv)
    day = _as_run_date(args.date)
    health = collect_health(day)
    items, _, _ = _load_items(day)
    gaps = collect_gaps(items)
    if args.json:
        print(json.dumps({"health": health, "gaps": gaps}, ensure_ascii=False, indent=1))
        return 0 if not health["problems"] else 1

    lg, pl = health["log"], health["pool"]
    print("日期        %s" % day)
    print("日志        %s 次运行 %s" % (lg.get("runs"),
          "｜".join("%s×%d" % (k, v) for k, v in (lg.get("by_script") or {}).items())))
    print("主跑        exit=%s elapsed=%s (%s → %s)"
          % (lg.get("dispatch_exit") if lg.get("dispatch_exit") is not None else "-",
             ("%ss" % lg["dispatch_elapsed_s"]) if lg.get("dispatch_elapsed_s") is not None else "-",
             lg.get("dispatch_start") or "-", lg.get("dispatch_end") or "-"))
    print("池          CN %s 只（全市场 %s）pool_date=%s same_as_run_date=%s"
          % (pl.get("count"), pl.get("count_all"), pl.get("pool_date"), pl.get("same_as_run_date")))
    print("产出        %d 只 ｜ 降级合计 %d ｜ 索引 %d 条"
          % (health["items_count"], health["degraded_total"], health["index_rows"]))
    print("缺口        %d 只标的 %d 条原文 ｜ 沪市 %d 只"
          % (len(gaps["per_code"]), gaps["total_entries"], gaps["coverage"]["sentiment_sh_only"]))
    for t in gaps["top"]:
        print("  %-24s %d 只 / %d 条" % (t["text"], t["count"], t["entries"]))
    if health["problems"]:
        print("问题        有 %d 项：" % len(health["problems"]))
        for p in health["problems"]:
            print("  · %s" % p)
        return 1
    print("问题        无（健康）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
