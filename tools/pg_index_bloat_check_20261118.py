#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""智策数据仓 PG 索引健康巡检 · 三级阈值定版（可直接贴日志或飞书）
================================================================================
版本
----
v2 2026-11-18：三级阈值定版（WARN / ALERT / STRUCTURAL_ALERT）。
    v1 只有「索引/总量」一条线，实测在 v2_bar_minute(1.07) / v2_adj_factor(1.07) /
    v2_bar_daily(1.00) 三张表上全绿漏报——因为 idx/total 的天花板是 100%，
    而「索引比堆还大」这件事在 idx/total 上只表现为 50%~52%，永远够不到 60%。
    定版方案：占比线管「偏重」，结构线（索引/堆）管「真病」。

三级判据（对每张用户表，表大小 >= --min-mib 才参与判定）
----------------------------------------------------------
    struct_ratio = idx_bytes / heap_bytes      -- 索引字节 / 堆字节
    idx_ratio    = idx_bytes / total_bytes     -- 索引字节 / 总量

    STRUCTURAL_ALERT  struct_ratio >= 1.00 - 容差   ← 结构性失衡：索引不小于数据本身
    ALERT             idx_ratio    >  0.60          ← 索引膨胀：每写一行要维护的 B 树
                                                       比行数据还占空间
    WARN              idx_ratio    >  0.50          ← 占比偏高：进入关注区，留出提前量
    ALERT(死行)       dead/live    >  0.30 且 dead >= 5000   ← 与索引无关的死行堆积；2026-11-18 由 0.20 上调并加绝对数门槛（防 autovacuum 抖动）

为什么 STRUCTURAL_ALERT 是独立的一条线而不是把 ALERT 调低
----------------------------------------------------------
1. 语义不同。idx_ratio > 0.60 是「配比难看」，可能来自 3 列索引只差排序方向的孪生索引；
   索引/堆 >= 1.00 是「索引体积已经不小于数据体积」，此时任何一次全表扫描的 I/O
   都有一半花在索引上，缓存也被索引挤掉——这是结构病，不是配比偏好问题。
2. 可发现性。idx/total 是单调有界的：堆再大，这个比值也超不过 100%，而实际库里
   所有时序明细表都挤在 50%~52% 的窄带里，把线画到 0.60 等于永远不报。
   idx/heap 无上界，1.07 就是 1.07，信号不会被分母稀释。
3. 可处置性。STRUCTURAL_ALERT 的处置动作是确定的（查重复前缀索引、把时序表索引换 BRIN
   或分区、删无用索引），不需要再判断「是不是刚灌了数据」；ALERT/WARN 则允许先观察。

容差与边界（--struct-ratio 1.00 / --struct-tolerance 0.005 / --struct-strict 关闭容差）
------------------------------------------------------------------------------------
实测 v2_bar_daily：heap=2,905,915,392 B，idx=2,905,292,800 B，idx/heap=0.999786，
索引只比堆小 622,592 B（608 KiB / 2.9 GB = 0.02%）。这点差额来自 8 KB 页对齐，
不改变「索引与堆等量」的结构事实；若用严格的 `> 1.0`，它会被漏报——正是本次要修的漏报。
因此定版判据带 0.5% 容差：struct_ratio >= 1.00 * (1 - 0.005) = 0.995 即判 STRUCTURAL_ALERT。
需要严格字节序比较时加 --struct-strict。

调用
----
  人工巡检（全表 + 告警明细）：
    C:\\项目\\py312\\python.exe "C:\\项目\\老田的AI助手\\tools\\pg_index_bloat_check_20261118.py"

  计划任务（只看结论，退出码判定）：
    C:\\项目\\py312\\python.exe "C:\\项目\\老田的AI助手\\tools\\pg_index_bloat_check_20261118.py" --quiet

  出机器可读结果 + 文本落盘：
    ... --json C:\\Temp\\index_bloat.json --out C:\\Temp\\index_bloat.txt

  全库基线快照（不截断表清单）：
    ... --max-tables 0 --out C:\\Temp\\index_bloat_baseline.txt

  改阈值 / 关容差 / 关小表过滤：
    ... --index-ratio 0.55 --warn-index-ratio 0.50 --struct-ratio 1.00 --struct-strict --min-mib 16

DSN 解析顺序：--dsn > 环境变量 ZG_PG_DSN / DB_MAIN_URL > 默认 .env.local 的 DB_MAIN_URL
（`postgresql+psycopg2://` 自动去掉 `+psycopg2`，psycopg2 不认这个方言后缀）。

只读保证：连接后立即 set_session(readonly=True, autocommit=True)，全程无 DDL、无 VACUUM。

退出码：0 = 无告警（含仅 WARN）；1 = 有 ALERT 或 STRUCTURAL_ALERT；2 = 连接/查询失败。
作者：ops-reliability · 2026-11-18 · 智策数据仓运维
================================================================================
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

DEFAULT_ENV_LOCAL = Path(r"C:\项目\zhice-os-v2-windows-20260920\code\.env.local")
ENV_KEYS = ("ZG_PG_DSN", "DB_MAIN_URL")

# 严重度：数值越大越重。WARN 不进退出码。
SEV_OK, SEV_WARN, SEV_ALERT, SEV_STRUCT = 0, 1, 2, 3
SEV_NAME = {SEV_OK: "OK", SEV_WARN: "WARN", SEV_ALERT: "ALERT", SEV_STRUCT: "STRUCTURAL_ALERT"}

TABLE_SQL = """
SELECT
    n.nspname || '.' || c.relname                       AS tbl,
    pg_relation_size(c.oid)                             AS heap_bytes,
    pg_indexes_size(c.oid)                              AS idx_bytes,
    COALESCE(pg_relation_size(c.reltoastrelid), 0)      AS toast_bytes,
    pg_total_relation_size(c.oid)                       AS total_bytes,
    GREATEST(c.reltuples, 0)::bigint                    AS est_rows,
    COALESCE(s.n_live_tup, 0)                           AS live_tup,
    COALESCE(s.n_dead_tup, 0)                           AS dead_tup,
    COALESCE(s.n_tup_ins, 0)                            AS n_ins,
    COALESCE(s.n_tup_upd, 0)                            AS n_upd,
    COALESCE(s.n_tup_del, 0)                            AS n_del,
    s.last_vacuum                                       AS last_vacuum,
    s.last_autovacuum                                   AS last_autovacuum,
    (SELECT count(*) FROM pg_index i WHERE i.indrelid = c.oid) AS n_idx
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_stat_user_tables s ON s.relid = c.oid
WHERE c.relkind = 'r'
  AND n.nspname NOT IN ('pg_catalog', 'information_schema')
  AND n.nspname !~ '^pg_toast'
ORDER BY pg_total_relation_size(c.oid) DESC
"""

DB_SQL = """
SELECT pg_size_pretty(pg_database_size(current_database())) AS db_size,
       current_database() AS db_name,
       current_setting('server_version') AS server_version
"""


# --------------------------------------------------------------------- DSN
def _normalize(dsn: str) -> str:
    dsn = dsn.strip()
    if dsn.startswith("postgresql+"):
        dsn = re.sub(r"^postgresql\+[A-Za-z0-9_]+://", "postgresql://", dsn)
    return dsn


def resolve_dsn(cli_dsn: str | None, env_local: Path) -> tuple[str, str]:
    if cli_dsn:
        return _normalize(cli_dsn), "--dsn"
    for key in ENV_KEYS:
        val = os.environ.get(key)
        if val:
            return _normalize(val), f"环境变量 {key}"
    if env_local.is_file():
        for line in env_local.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k = k.strip()
            if k in ENV_KEYS and v.strip():
                return _normalize(v.strip().strip('"').strip("'")), f"{env_local} 的 {k}"
    raise SystemExit(f"[FATAL] 找不到 PG DSN：--dsn / {' / '.join(ENV_KEYS)} / {env_local}")


# ----------------------------------------------------------------- helpers
def mib(n: int | float) -> float:
    return round(float(n or 0) / 1024.0 / 1024.0, 2)


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def ago(ts) -> str:
    if not ts:
        return "-"
    try:
        d = datetime.now(ts.tzinfo) - ts
    except Exception:  # noqa: BLE001
        return str(ts)
    days = d.total_seconds() / 86400.0
    if days >= 1:
        return f"{days:.0f}d"
    return f"{d.total_seconds() / 3600.0:.1f}h"


def ago_from_str(s: str | None) -> str:
    if not s:
        return "-"
    try:
        return ago(datetime.fromisoformat(s))
    except (TypeError, ValueError):
        return str(s)


# -------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PG 索引健康巡检（三级阈值：WARN / ALERT / STRUCTURAL_ALERT）")
    ap.add_argument("--dsn", default=None, help="PG DSN，默认读 .env.local 的 DB_MAIN_URL")
    ap.add_argument("--env-local", default=str(DEFAULT_ENV_LOCAL))
    ap.add_argument("--warn-index-ratio", type=float, default=0.50,
                    help="WARN：索引/总量 > 该值即关注（不影响退出码），默认 0.50")
    ap.add_argument("--index-ratio", type=float, default=0.60,
                    help="ALERT：索引/总量 > 该值即告警，默认 0.60")
    ap.add_argument("--struct-ratio", type=float, default=1.00,
                    help="STRUCTURAL_ALERT：索引/堆 >= 该值即结构性失衡，默认 1.00")
    ap.add_argument("--struct-tolerance", type=float, default=0.005,
                    help="结构线容差（吸收 8KB 页对齐误差），默认 0.005 即 >=0.995 即命中；0 关闭")
    ap.add_argument("--struct-strict", action="store_true",
                    help="结构线用严格字节序比较（等价 --struct-tolerance 0）")
    ap.add_argument("--dead-ratio", type=float, default=0.30, help="ALERT：死行/活行 > 该值，默认 0.30")
    ap.add_argument("--min-dead-rows", type=int, default=5000, help="ALERT 死行判据的绝对数门槛：dead >= 该值才触发，默认 5000")
    ap.add_argument("--min-mib", type=float, default=8.0,
                    help="小于该表大小(MiB)不参与判定，避免小表噪声，默认 8")
    ap.add_argument("--max-tables", type=int, default=60,
                    help="文本明细最多列多少张表（按总量降序），0 = 不截断，默认 60")
    ap.add_argument("--quiet", action="store_true", help="只打印表头 + 各级判定行，不打印大表清单")
    ap.add_argument("--json", dest="json_out", default=None, help="机器可读结果写文件")
    ap.add_argument("--out", default=None, help="文本报告写文件（同时打印）")
    args = ap.parse_args(argv)

    try:
        import psycopg2  # noqa: PLC0415
    except ImportError:
        print("[FATAL] 缺少 psycopg2：请用 C:\\项目\\py312\\python.exe 运行（该解释器已装 psycopg2 2.9.12）")
        return 2

    dsn, dsn_src = resolve_dsn(args.dsn, Path(args.env_local))
    safe = re.sub(r"//([^:/@]+):([^@]*)@", r"//\1:***@", dsn)
    lines: list[str] = []
    emit = lines.append

    struct_line = args.struct_ratio
    struct_tol = 0.0 if args.struct_strict else max(args.struct_tolerance, 0.0)
    struct_trigger = struct_line * (1.0 - struct_tol)

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    emit(f"# PG 索引健康巡检（三级阈值定版）  {stamp}")
    emit(f"# DSN({dsn_src}): {safe}")
    emit(f"# 判据: STRUCTURAL_ALERT 索引/堆 >= {struct_line:.2f}"
         f"{'' if not struct_tol else f'（含 {struct_tol * 100:.1f}% 容差，实际阈值 {struct_trigger:.4f}）'}"
         f"  |  ALERT 索引/总量 > {pct(args.index_ratio)} 或 死行/活行 > {pct(args.dead_ratio)} 且 dead >= {args.min_dead_rows:,}"
         f"  |  WARN 索引/总量 > {pct(args.warn_index_ratio)}"
         f"  |  且表大小 >= {args.min_mib} MiB")

    try:
        conn = psycopg2.connect(dsn, connect_timeout=10)
    except Exception as exc:  # noqa: BLE001
        emit(f"[FATAL] 连接 PG 失败: {type(exc).__name__}: {exc}")
        _flush(lines, args)
        return 2

    try:
        conn.set_session(readonly=True, autocommit=True)
        cur = conn.cursor()
        cur.execute(DB_SQL)
        db_size, db_name, server_ver = cur.fetchone()
        emit(f"# 库: {db_name}  size={db_size}  server={server_ver}")
        cur.execute(TABLE_SQL)
        rows = cur.fetchall()
    except Exception as exc:  # noqa: BLE001
        emit(f"[FATAL] 查询失败: {type(exc).__name__}: {exc}")
        conn.close()
        _flush(lines, args)
        return 2
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    findings: list[dict] = []
    records: list[dict] = []
    # 原因级计数（同一张表可能命中多条原因）
    r_struct = r_index = r_dead = r_warn = 0
    # 表级计数（按表内最高严重度归类，互斥，用于 RESULT 行）
    t_struct = t_alert = t_warn = 0

    for (tbl, heap, idx, toast, total, est_rows, live, dead, n_ins, n_upd, n_del,
         last_vac, last_autovac, n_idx) in rows:
        heap = int(heap or 0)
        total = int(total or 0)
        idx = int(idx or 0)
        dead = int(dead or 0)
        live = int(live or 0)
        idx_ratio = (idx / total) if total else 0.0
        struct_ratio = (idx / heap) if heap else (float("inf") if idx else 0.0)
        dead_ratio = (dead / live) if live else (float(dead) if dead else 0.0)
        big_enough = total >= args.min_mib * 1024 * 1024

        rec = {
            "table": tbl, "heap_mib": mib(heap), "idx_mib": mib(idx), "toast_mib": mib(toast),
            "total_mib": mib(total), "heap_bytes": heap, "idx_bytes": idx, "total_bytes": total,
            "idx_ratio": round(idx_ratio, 4),
            "struct_ratio": round(struct_ratio, 4) if struct_ratio != float("inf") else None,
            "idx_minus_heap_mib": mib(idx - heap),
            "n_index": int(n_idx or 0), "est_rows": int(est_rows or 0),
            "live_tup": live, "dead_tup": dead, "dead_ratio": round(dead_ratio, 4),
            "n_tup_ins": int(n_ins or 0), "n_tup_upd": int(n_upd or 0), "n_tup_del": int(n_del or 0),
            "last_vacuum": str(last_vac) if last_vac else None,
            "last_autovacuum": str(last_autovac) if last_autovac else None,
        }

        reasons: list[tuple[int, str]] = []
        if big_enough:
            if struct_ratio >= struct_trigger:
                surplus = idx - heap
                reasons.append((SEV_STRUCT,
                                f"结构性失衡 索引/堆={struct_ratio:.2f} >= {struct_line:.2f}"
                                f"（索引 {rec['idx_mib']} MiB vs 堆 {rec['heap_mib']} MiB，"
                                f"索引{'多出' if surplus >= 0 else '少'} {abs(mib(surplus))} MiB，"
                                f"{rec['n_index']} 个索引，索引/总量 {pct(idx_ratio)}）"))
                r_struct += 1
            if idx_ratio > args.index_ratio:
                reasons.append((SEV_ALERT,
                                f"索引膨胀 索引/总量={pct(idx_ratio)} > {pct(args.index_ratio)}"
                                f"（{rec['idx_mib']} MiB 索引 vs {rec['heap_mib']} MiB 堆，"
                                f"{rec['n_index']} 个索引）"))
                r_index += 1
            elif idx_ratio > args.warn_index_ratio:
                reasons.append((SEV_WARN,
                                f"索引占比偏高 索引/总量={pct(idx_ratio)} > {pct(args.warn_index_ratio)}"
                                f"（{rec['idx_mib']} MiB / {rec['heap_mib']} MiB，{rec['n_index']} 个索引）"))
                r_warn += 1
            # 2026-11-18: 加绝对数门槛。实测 v2_latest_snapshot 死行比例在 12.8%~21.2% 之间
            # 随 autovacuum 周期抖动，只按比例会在 20% 线上反复 FAIL/OK。小表的比例没有意义
            # （6258 行的表死 1325 行随时会被清掉），必须 dead 绝对值也够大才告警。
            if dead_ratio > args.dead_ratio and dead >= args.min_dead_rows:
                reasons.append((SEV_ALERT,
                                f"死行堆积 死/活={pct(dead_ratio)} > {pct(args.dead_ratio)}"
                                f" 且 dead={dead:,} >= {args.min_dead_rows:,}"
                                f"（live={live:,}，最近 autovacuum={ago(last_autovac)}）"))
                r_dead += 1

        sev = max((r[0] for r in reasons), default=SEV_OK)
        if sev == SEV_STRUCT:
            t_struct += 1
        elif sev == SEV_ALERT:
            t_alert += 1
        elif sev == SEV_WARN:
            t_warn += 1
        rec["severity"] = SEV_NAME[sev]
        rec["reasons"] = [{"severity": SEV_NAME[s], "text": t} for s, t in reasons]
        records.append(rec)
        if reasons:
            findings.append(rec)

    findings.sort(key=lambda r: (
        -{SEV_NAME[SEV_STRUCT]: 3, SEV_NAME[SEV_ALERT]: 2, SEV_NAME[SEV_WARN]: 1}.get(r["severity"], 0),
        -(r["struct_ratio"] or 0), -r["total_mib"]))

    if not args.quiet:
        emit("")
        emit(f"{'表':<36}{'总量MiB':>10}{'堆MiB':>9}{'索引MiB':>9}{'索引/堆':>9}{'索引占比':>9}"
             f"{'#索引':>7}{'活行':>13}{'死行':>10}{'死/活':>8}{'判定':>18}")
        emit("-" * 152)
        shown = records if args.max_tables <= 0 else records[:args.max_tables]
        for r in shown:
            sr = f"{r['struct_ratio']:.2f}" if r["struct_ratio"] is not None else "inf"
            emit(f"{r['table']:<36}{r['total_mib']:>10.1f}{r['heap_mib']:>9.1f}{r['idx_mib']:>9.1f}"
                 f"{sr:>9}{pct(r['idx_ratio']):>9}{r['n_index']:>7}{r['live_tup']:>13,}"
                 f"{r['dead_tup']:>10,}{pct(r['dead_ratio']):>8}{r['severity']:>18}")
        if args.max_tables > 0 and len(records) > args.max_tables:
            emit(f"... 另有 {len(records) - args.max_tables} 张表未列出（总量降序，已截断；--max-tables 0 可全列）")

    emit("")
    tot_bytes = sum(r["total_mib"] for r in records)
    tot_idx = sum(r["idx_mib"] for r in records)
    tot_heap = sum(r["heap_mib"] for r in records)
    tot_idx_pct = pct(tot_idx / tot_bytes) if tot_bytes else "0%"
    tot_struct = f"{tot_idx / tot_heap:.2f}" if tot_heap else "inf"
    emit(f"# 合计: {len(records)} 张用户表  {tot_bytes:.1f} MiB 总量，其中索引 {tot_idx:.1f} MiB"
         f"（{tot_idx_pct}），堆 {tot_heap:.1f} MiB（索引/堆 {tot_struct}）")

    has_alert = any(r["severity"] in (SEV_NAME[SEV_ALERT], SEV_NAME[SEV_STRUCT]) for r in findings)

    if findings:
        emit("")
        emit(f"!!! 判定明细  命中 {len(findings)} 张表：STRUCTURAL_ALERT {t_struct} / ALERT {t_alert} / WARN {t_warn}")
        emit(f"#  原因级：结构性失衡 {r_struct} · 索引膨胀 {r_index} · 死行堆积 {r_dead} · 占比偏高 {r_warn}")
        for r in findings:
            for item in r["reasons"]:
                emit(f"{item['severity']} [{r['table']}] {item['text']}")

        # 飞书友好块（纯文本，可直接粘到消息里）
        overall = SEV_NAME[SEV_STRUCT] if t_struct else (SEV_NAME[SEV_ALERT] if t_alert else SEV_NAME[SEV_WARN])
        struct_rows = [r for r in findings if r["severity"] == SEV_NAME[SEV_STRUCT]]
        alert_rows = [r for r in findings if r["severity"] == SEV_NAME[SEV_ALERT]]
        warn_rows = [r for r in findings if r["severity"] == SEV_NAME[SEV_WARN]]
        emit("")
        emit("===== 飞书粘贴块 =====")
        emit(f"【智策数据仓 · 索引健康】{stamp}  判定 {overall}")
        emit(f"库 {db_name} {db_size}；{len(records)} 张用户表，索引 {tot_idx:.1f} MiB "
             f"（{pct(tot_idx / tot_bytes) if tot_bytes else '0%'}）")
        if struct_rows:
            emit(f"— 结构性失衡（索引/堆 >= {struct_line:.2f}）{len(struct_rows)} 张 —")
            for r in struct_rows[:12]:
                emit(f"· {r['table']}  索引/堆 {r['struct_ratio']:.2f} · 索引/总量 {pct(r['idx_ratio'])}"
                     f" · 索引 {r['idx_mib']} / 堆 {r['heap_mib']} MiB · {r['n_index']} 个索引")
            if len(struct_rows) > 12:
                emit(f"· …另有 {len(struct_rows) - 12} 张")
        if alert_rows:
            emit(f"— 告警（索引/总量 > {pct(args.index_ratio)} 或 死行 > {pct(args.dead_ratio)} 且 dead >= {args.min_dead_rows:,}）{len(alert_rows)} 张 —")
            for r in alert_rows[:12]:
                emit(f"· {r['table']}  索引/总量 {pct(r['idx_ratio'])} · 死/活 {pct(r['dead_ratio'])}")
            if len(alert_rows) > 12:
                emit(f"· …另有 {len(alert_rows) - 12} 张")
        if warn_rows:
            emit(f"— 关注（索引/总量 > {pct(args.warn_index_ratio)}）{len(warn_rows)} 张 —")
            for r in warn_rows[:12]:
                emit(f"· {r['table']}  索引/总量 {pct(r['idx_ratio'])} · 索引 {r['idx_mib']} / 堆 {r['heap_mib']} MiB")
            if len(warn_rows) > 12:
                emit(f"· …另有 {len(warn_rows) - 12} 张")
        emit("处置建议：STRUCTURAL_ALERT 先查重复前缀索引与只差排序方向的孪生索引，时序明细表评估 BRIN/分区；"
             "死行先 VACUUM (ANALYZE)——本脚本只读，处置另行审批。")
        emit("===== END =====")
    else:
        emit("")
        emit("无任何表命中 WARN / ALERT / STRUCTURAL_ALERT")

    emit("")
    if has_alert:
        emit(f"RESULT: FAIL  STRUCTURAL_ALERT {t_struct} 张 / ALERT {t_alert} 张 / WARN {t_warn} 张（退出码 1）")
    elif t_warn:
        emit(f"RESULT: OK(带关注)  STRUCTURAL_ALERT 0 张 / ALERT 0 张 / WARN {t_warn} 张（退出码 0）")
    else:
        emit("RESULT: OK  STRUCTURAL_ALERT 0 张 / ALERT 0 张 / WARN 0 张（退出码 0）")

    _flush(lines, args)

    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(json.dumps({
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "script": "pg_index_bloat_check_20261118.py",
            "version": "v2-20261118",
            "database": db_name, "db_size": db_size, "server_version": server_ver,
            "thresholds": {
                "warn_index_ratio": args.warn_index_ratio,
                "alert_index_ratio": args.index_ratio,
                "struct_ratio": struct_line,
                "struct_tolerance": struct_tol,
                "struct_trigger": round(struct_trigger, 6),
                "dead_ratio": args.dead_ratio,
                "min_mib": args.min_mib,
            },
            "counts": {
                "tables_by_severity": {"structural_alert": t_struct, "alert": t_alert, "warn": t_warn},
                "reasons": {"structural": r_struct, "index_expansion": r_index,
                            "dead_rows": r_dead, "index_ratio_high": r_warn},
            },
            "totals": {"tables": len(records), "total_mib": round(tot_bytes, 1),
                       "index_mib": round(tot_idx, 1), "heap_mib": round(tot_heap, 1)},
            "exit_code": 1 if has_alert else 0,
            "findings": findings,
            "tables": records,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"# 机器可读结果: {args.json_out}")

    return 1 if has_alert else 0


def _flush(lines: list[str], args) -> None:
    text = "\n".join(lines)
    print(text)
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
