#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据源健康盘点（可定期重跑）。

设计（2026-11-24 定）：
  **自动探测 + 人工覆盖分离**
  - 能机器测的每次重算：文件数 / mtime / DB 行数与最新日期 / 端口连通 / 进程在跑
  - 机器测不了的走人工覆盖表（manual_overrides.yaml）：
      event_based    没新事件就不变（账本/订单）
      registry       只在有新登记时变（策略/回测/假设）
      oneoff_batch   一次性批量，完成后本就不该变（静态包）
      calc_based     计算产物的 **重算频率阈值** 需要人定

产出：
  - <out>/datasource_health_<YYYYMMDD>.json        当日快照
  - <out>/datasource_health_latest.json            最新（覆盖）
  - <out>/datasource_health_changes.md             与上一版的差异（只列变化）

退出码：
  0 = 无变化或只有改善
  1 = 有源从 ok 变差（供告警通道用）
  2 = 脚本自身异常

用法：
  python data_source_health.py                 # 正常跑
  python data_source_health.py --no-alert      # 只算不判退出码
  python data_source_health.py --baseline      # 用当前结果当基线（首次）
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

try:
    import yaml
except ImportError:
    print("需要 pyyaml", file=sys.stderr)
    raise

REPO = Path(r"C:\项目\老田的AI助手")
CATALOG = REPO / "agent_platform" / "catalogs" / "data_catalog.yaml"
OVERRIDES = REPO / "tools" / "datawarehouse" / "manual_overrides.yaml"
OUT_DIR = Path(r"C:\项目\deliverables\data_source_health")

NOW = datetime.now()
TODAY = NOW.strftime("%Y%m%d")


# ══════════════════════════════════════════════════════════════
# ① 数据源分类（与 2026-11-23 盘点的规则一致）
# ══════════════════════════════════════════════════════════════
SOURCES = [
    # 顺序即优先级
    ("YouTube 语料",    "DER", [r"C:[/\\]项目[/\\]知识库"]),
    ("学习派生中转",     "DER", [r"C:[/\\]项目[/\\]work[/\\]ingest"]),
    ("量化数据根",       "INT", [r"^quant_backtest[/\\]data/?$"]),
    ("tushare",        "EXT", [r"quant_backtest[/\\]data[/\\]tushare"]),
    ("tdx / xtcloud",  "EXT", [r"quant_backtest[/\\]data[/\\]tdx"]),
    ("雪球 xueqiu",     "EXT", [r"quant_backtest[/\\]data[/\\]xueqiu"]),
    ("股吧 guba",       "EXT", [r"quant_backtest[/\\]data[/\\]guba"]),
    ("CNOpenData",     "EXT", [r"quant_backtest[/\\]data[/\\]cnopendata"]),
    ("加密货币 crypto",  "EXT", [r"quant_backtest[/\\]data[/\\]crypto"]),
    ("美股 us",         "EXT", [r"quant_backtest[/\\]data[/\\]us"]),
    ("港股 hk",         "EXT", [r"quant_backtest[/\\]data[/\\]hk(?!_)|tushare[/\\]hk"]),
    ("期货 fut",        "EXT", [r"quant_backtest[/\\]data[/\\]fut|global_fut"]),
    ("外汇 fx",         "EXT", [r"quant_backtest[/\\]data[/\\]fx"]),
    ("A股自采 ashare",   "EXT", [r"quant_backtest[/\\]data[/\\]ashare"]),
    ("互动易 irm",      "EXT", [r"data[/\\]irm|data[/\\]sse|irm_qa|sse_irm"]),
    ("淘股吧 taoguba",  "EXT", [r"taoguba"]),
    ("公告PDF anns",    "EXT", [r"anns_pdf"]),
    ("新闻 news",       "EXT", [r"news_collector", r"data[/\\]news", r"cctv", r"report_rc", r"research_report"]),
    ("知识图谱 kg",     "EXT", [r"zerobound-kg", r"kg_data|kg_graph"]),
    ("PDF→知识库",      "DER", [r"C:[/\\]项目[/\\]PDF", r"knowledge_docs", r"kb_notes|kb_reports|strategy_classics|research_reports_kb"]),
    ("学习库 learning", "DER", [r"yt_learning\.db|learning\.db", r"sph_", r"_数据仓"]),
    ("纸面交易 paper",   "INT", [r"paper\.db|paper_"]),
    ("量化运行库 quant", "INT", [r"quant\.db|quant_chanlun|quant_nine_dim"]),
    ("研究院 academy",  "INT", [r"academy|strategy_registry|backtest_registry"]),
    ("研究 research",   "INT", [r"research[/\\]"]),
    ("门户 portal",     "INT", [r"portal[/\\]"]),
    ("自动化 runs",     "INT", [r"automation_runs"]),
    ("弱信号扫描",       "INT", [r"weak_scan|weak_state"]),
    ("席位任务库",       "INT", [r"agent_platform[/\\]data[/\\]org|agent_tasks"]),
    ("外部数据库 PG/KG", "EXT", [r"postgresql|neo4j|mysql|:54\d\d|bolt:"]),
    ("cainiao MySQL",   "EXT", [r"cainiao|thunder_model|:3307"]),
    ("因子库 factor",    "EXT", [r"factor_library|tushare_factor_list"]),
]
COMPILED = [(n, c, [re.compile(p, re.I) for p in ps]) for n, c, ps in SOURCES]


def classify(path: str) -> tuple[str, str]:
    p = (path or "").replace("\\", "/")
    for name, cls, pats in COMPILED:
        for pat in pats:
            if pat.search(p):
                return name, cls
    return "未归类", "?"


# ══════════════════════════════════════════════════════════════
# ② 探测（只做机器能做的）
# ══════════════════════════════════════════════════════════════
SKIP_NAME = re.compile(r"(fetch_log|_manifest|\.lock$|readme|\.md$)", re.I)


def resolve(p: str):
    """2026-11-24 修：原实现只拆「（」「(」「;」。

    catalog 里有 multi-path 写法（如 weak_state 的
    `reports/weak_scan_*.csv + reports/weak_scan_last.json`），
    原实现会整个当路径 → 必然"不存在"。现按 ` + ` 拆开取第一段，
    并去掉通配文件名取所在目录。
    """
    if not p:
        return None
    p = p.split("（")[0].split("(")[0].split(";")[0]
    p = p.split(" + ")[0].strip().rstrip("/")
    if not p or "://" in p or re.match(r"^\d+\.\d+\.\d+\.\d+", p):
        return None
    if "*" in p or "?" in p:
        p = os.path.dirname(p) or "."
    return Path(p) if os.path.isabs(p) else REPO / p


def probe_path(p: str):
    """返回 dict(n, latest, age_days, exts, err)"""
    c = resolve(p)
    if c is None:
        return dict(n=None, latest=None, age_days=None, exts={}, err="非文件系统路径")
    if not c.exists():
        return dict(n=0, latest=None, age_days=None, exts={}, err="路径不存在")
    n, latest, exts = 0, None, {}
    try:
        if c.is_file():
            n = 1
            latest = datetime.fromtimestamp(c.stat().st_mtime)
            exts[c.suffix.lower()] = 1
        else:
            for root, _dirs, files in os.walk(c):
                for f in files:
                    if SKIP_NAME.search(f):
                        continue
                    n += 1
                    fp = os.path.join(root, f)
                    try:
                        mt = datetime.fromtimestamp(os.path.getmtime(fp))
                        if latest is None or mt > latest:
                            latest = mt
                    except OSError:
                        pass
                    s = Path(f).suffix.lower()
                    exts[s] = exts.get(s, 0) + 1
    except Exception as e:
        return dict(n=None, latest=None, age_days=None, exts={}, err=str(e)[:60])
    age = (NOW - latest).days if latest else None
    return dict(n=n, latest=latest.strftime("%Y-%m-%d") if latest else None,
                age_days=age, exts=exts, err=None)


def probe_sqlite(p: str, table: str | None = None):
    """返回 dict(n, latest, age_days, err)"""
    c = resolve(p)
    if c is None or not c.exists():
        return dict(n=None, latest=None, age_days=None, err="库文件不存在")
    try:
        con = sqlite3.connect("file:%s?mode=ro" % str(c).replace("\\", "/"), uri=True, timeout=5)
        cur = con.cursor()
        if table:
            tabs = [table]
        else:
            cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
            tabs = [r[0] for r in cur.fetchall() if not r[0].startswith("sqlite_")]
        total, latest = 0, None
        for t in tabs:
            try:
                cur.execute('SELECT COUNT(*) FROM "%s"' % t)
                total += cur.fetchone()[0]
                cur.execute('PRAGMA table_info("%s")' % t)
                cols = [x[1] for x in cur.fetchall()]
                for dc in ("created_at", "ts", "trade_date", "date", "updated_at", "asof",
                           "snapshot_at", "generated_at", "end_date", "trade_time",
                           "dt", "detect_date", "fetched_at", "snapshot_date", "run_at", "calc_at"):
                    if dc in cols:
                        cur.execute('SELECT MAX("%s") FROM "%s"' % (dc, t))
                        v = cur.fetchone()[0]
                        if v:
                            s = str(v)[:10]
                            if latest is None or s > latest:
                                latest = s
                        break
            except Exception:
                pass
        con.close()
        age = None
        if latest:
            try:
                age = (NOW - datetime.strptime(latest[:10], "%Y-%m-%d")).days
            except ValueError:
                age = None
        return dict(n=total, latest=latest, age_days=age, err=None)
    except Exception as e:
        return dict(n=None, latest=None, age_days=None, err=str(e)[:60])


def probe_tcp(host: str, port: int, timeout=5):
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        s.close()
        return True, ""
    except Exception as e:
        return False, str(e)[:50]


def probe_process(name: str):
    try:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq %s" % name, "/NH"],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=20, stdin=subprocess.DEVNULL)
        return name.lower() in (r.stdout or "").lower()
    except Exception:
        return None


# ══════════════════════════════════════════════════════════════
# ③ 主流程
# ══════════════════════════════════════════════════════════════
def load_overrides() -> dict:
    """人工覆盖表。缺文件时返回空（全部走自动判定）。"""
    if not OVERRIDES.exists():
        return {}
    try:
        d = yaml.safe_load(io.open(OVERRIDES, encoding="utf-8").read()) or {}
        return d.get("overrides") or {}
    except Exception as e:
        print("⚠ manual_overrides.yaml 解析失败: %s" % e, file=sys.stderr)
        return {}


CALC_FREQ_DAYS = {"1d": 1, "3d": 3, "7d": 7, "30d": 30, "90d": 90, "never": 10**6}

# 2026-11-24 新增：按 catalog.json 的 freq 字段定 stale 阈值。
# 原实现一刀切 30 天，把 191 张日频表里的正常慢表全判成 stale
# （实测 342 条里 129 条 stale，其中 4-7d 5 条 / 8-30d 55 条 / 31-90d 69 条，
#   大量是月频季频表被误判）。
FREQ_TOL_DAYS = {
    "1min": 3,     # 分钟级：3 天
    "D": 5,        # 日频：5 天（含周末）
    "W": 12,       # 周频：12 天
    "M": 45,       # 月频：45 天
    "Q": 120,      # 季频：120 天
    "Y": 400,      # 年频：400 天
    "A": 400,      # 不定期：同年级
}
_FREQ_MAP: dict = {}


def load_freq_map() -> dict:
    """从 catalog.json 读每张物理表的 freq。"""
    global _FREQ_MAP
    if _FREQ_MAP:
        return _FREQ_MAP
    cj = REPO / "quant_backtest" / "data" / "catalog.json"
    try:
        d = json.loads(cj.read_text(encoding="utf-8"))
        for k, e in (d.get("tables") or {}).items():
            if isinstance(e, dict) and e.get("freq"):
                _FREQ_MAP[k] = e["freq"]
    except Exception as e:
        print("⚠ catalog.json 读取失败: %s" % e, file=sys.stderr)
    return _FREQ_MAP


def tol_for(eid: str, path: str):
    """按 id / 路径末段查 freq，返回 (阈值天数, freq)。查不到退回 30 天。"""
    fm = load_freq_map()
    cands = [eid]
    for pre in ("tdx_", "ts_", "v2_"):
        if eid.startswith(pre):
            cands.append(eid[len(pre):])
        cands.append(pre + eid)
    tail = (path or "").replace("\\", "/").rstrip("/").split("/")[-1]
    if tail:
        cands.append(tail)
    for c in cands:
        f = fm.get(c)
        if f:
            return FREQ_TOL_DAYS.get(f, 30), f
    return 30, None


def judge(entry, probe, ov):
    """综合自动探测 + 人工覆盖，给出 (semantics, status, reason)"""
    eid = entry["id"]
    if ov:
        sem = ov.get("semantics", "time_based")
        # 人工锁定状态（event_based / registry / oneoff_batch 一律有人工状态）
        if ov.get("status"):
            return sem, ov["status"], ov.get("reason") or "人工覆盖"
        if sem in ("event_based", "registry", "oneoff_batch"):
            return sem, "verified", ov.get("reason") or "按语义有数据即正常"
        if sem == "calc_based":
            freq = CALC_FREQ_DAYS.get(ov.get("freq", "7d"), 7)
            age = probe.get("age_days")
            if probe.get("err"):
                return sem, "unreadable", probe["err"]
            if not probe.get("n"):
                return sem, "placeholder", "无数据"
            if age is None:
                return sem, "verified", "无日期列，按有数据判"
            if age <= freq:
                return sem, "verified", "距上次计算 %dd ≤ 阈值 %dd" % (age, freq)
            return sem, "verified_stale", "距上次计算 %dd > 阈值 %dd" % (age, freq)
    # 无覆盖 → 纯自动（按 freq 阈值判）
    if probe.get("err"):
        return "time_based", "unreadable", probe["err"]
    if probe.get("n") == 0:
        return "time_based", "placeholder", "空"
    age = probe.get("age_days")
    if age is None:
        return "time_based", "verified", "有数据但无日期"
    tol, freq = tol_for(eid, entry.get("path") or "")
    tag = "/freq=%s" % freq if freq else ""
    if age <= tol:
        return "time_based", "verified", "%dd 内更新（阈值 %dd%s）" % (age, tol, tag)
    return "time_based", "verified_stale", "%dd 未更新（阈值 %dd%s）" % (age, tol, tag)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-alert", action="store_true", help="不按变化判退出码")
    ap.add_argument("--baseline", action="store_true", help="把本次结果当基线")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    d = yaml.safe_load(io.open(CATALOG, encoding="utf-8").read())
    items = []
    for seg, key in (("resources", "id"), ("datasets", "dataset_id")):
        for x in (d.get(seg) or []):
            p = x.get("path") or x.get("uri") or ""
            name, cls = classify(p)
            items.append(dict(id=x.get(key), seg=seg,
                              kind=x.get("kind") or "", path=p,
                              source=name, source_class=cls,
                              owner=x.get("owner") or ""))

    overrides = load_overrides()
    rows = []
    for it in items:
        eid = it["id"]
        ov = overrides.get(eid) or {}
        probe = {"n": None, "latest": None, "age_days": None, "exts": {}, "err": "未探测"}

        # 探测方式：覆盖表可指定 mode/table，否则按 kind 猜
        mode = ov.get("mode")
        p = it["path"]
        if mode == "sqlite" or (mode is None and re.search(r"\.db$", p, re.I)):
            probe = probe_sqlite(p, ov.get("table"))
        elif mode == "tcp":
            host, port = ov.get("tcp", "127.0.0.1:0").split(":")
            ok, err = probe_tcp(host, int(port))
            probe = dict(n=1 if ok else 0, latest=TODAY if ok else None,
                         age_days=0 if ok else None, exts={}, err=None if ok else err)
        elif mode == "process":
            r = probe_process(ov.get("process", ""))
            probe = dict(n=1 if r else 0, latest=TODAY if r else None,
                         age_days=0 if r else None, exts={},
                         err=None if r else "进程未运行")
        elif mode == "skip":
            pass
        else:
            probe = probe_path(p)

        sem, status, reason = judge(it, probe, ov)
        rows.append(dict(id=eid, seg=it["seg"], kind=it["kind"], path=p,
                         source=it["source"], source_class=it["source_class"],
                         owner=it["owner"], semantics=sem, status=status,
                         records=probe.get("n"), latest=probe.get("latest"),
                         age_days=probe.get("age_days"), reason=reason))

    # ── 快照 ────────────────────────────────────────────────
    snap = dict(schema="data_source_health/v1", generated_at=NOW.isoformat(timespec="seconds"),
                total=len(rows),
                status_counter=dict(Counter(r["status"] for r in rows)),
                by_source={}, rows=rows)
    bysrc = defaultdict(lambda: Counter())
    for r in rows:
        bysrc[r["source"]][r["status"]] += 1
    for s, c in bysrc.items():
        bysrc[s] = dict(c)
    snap["by_source"] = dict(bysrc)

    latest_path = OUT_DIR / "datasource_health_latest.json"
    prev = None
    if latest_path.exists() and not args.baseline:
        try:
            prev = json.loads(latest_path.read_text(encoding="utf-8"))
        except Exception:
            prev = None

    day_path = OUT_DIR / ("datasource_health_%s.json" % TODAY)
    day_path.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    latest_path.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")

    # CSV（人读）
    csv_path = OUT_DIR / ("datasource_health_%s.csv" % TODAY)
    with io.open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    if not args.quiet:
        print("数据源健康: %d 条 / %d 个源" % (len(rows), len(bysrc)))
        print("状态: %s" % snap["status_counter"])
        print("产出: %s" % day_path)

    # ── 变化检测 ────────────────────────────────────────────
    worse = []
    if prev:
        old = {r["id"]: r for r in prev.get("rows") or []}
        ORDER = {"unreadable": 0, "placeholder": 1, "verified_stale": 2, "verified": 3}
        for r in rows:
            o = old.get(r["id"])
            if not o:
                continue
            if ORDER.get(r["status"], 9) < ORDER.get(o["status"], 9):
                worse.append((r["id"], o["status"], r["status"], r["reason"]))

        changed = []
        for r in rows:
            o = old.get(r["id"])
            if o and (o["status"] != r["status"] or o.get("latest") != r.get("latest")):
                changed.append(r)

        chg_path = OUT_DIR / ("datasource_health_changes_%s.md" % TODAY)
        lines = ["# 数据源健康变化 · %s\n" % NOW.strftime("%Y-%m-%d %H:%M")]
        if not changed:
            lines.append("本次与上一版无变化。\n")
        else:
            lines.append("## 有变化的 %d 条\n" % len(changed))
            lines.append("| id | 数据源 | 上一版 | 本次 | 说明 |")
            lines.append("|---|---|---|---|---|")
            for r in changed:
                o = old.get(r["id"]) or {}
                lines.append("| %s | %s | %s | **%s** | %s |" % (
                    r["id"], r["source"], o.get("status", "-"), r["status"], (r["reason"] or "")[:50]))
        if worse:
            lines.append("\n## 变差的 %d 条（需处理）\n" % len(worse))
            for eid, o_st, n_st, reason in worse:
                lines.append("- **%s**：%s → %s（%s）" % (eid, o_st, n_st, reason[:60]))
        chg_path.write_text("\n".join(lines), encoding="utf-8")
        if not args.quiet:
            print("变化: %d 条（其中变差 %d 条）→ %s" % (len(changed), len(worse), chg_path.name))

    if args.no_alert:
        return 0
    return 1 if worse else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        import traceback
        traceback.print_exc()
        sys.exit(2)
