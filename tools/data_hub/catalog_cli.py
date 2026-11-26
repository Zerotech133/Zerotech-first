# -*- coding: utf-8 -*-
"""catalog 的读取侧 —— 让 A 组的人能发现仓里有什么数据。

为什么需要它：`catalog.json` 是 358 KB 的单个 JSON，264 张表。
不会有人为了「看看有没有我要的数据」去手工翻它。

用法：
    python -m data_hub catalog                      # 全部表（按 rows 降序，前 30）
    python -m data_hub catalog --curated            # 只看外部治理产物
    python -m data_hub catalog --team osint1        # 某个团队的投递
    python -m data_hub catalog --search 原子         # 按关键词搜（表名/描述/团队/上游）
    python -m data_hub catalog --show osint1__kg_atoms   # 看详情（含血缘 + schema + 样例）
    python -m data_hub catalog --stale              # 只看有问题的
    python -m data_hub catalog --json               # 机器可读

命名约定：
    外部治理产物一律 `<team>__<dataset>`（双下划线），与采集表名不会撞。
    所以 `--curated` 等价于「key 里含 __」。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
CATALOG = REPO / "quant_backtest" / "data" / "catalog.json"

# 健康的状态集合（其余都值得看一眼）
OK_STATUS = {"verified", "verified_external", "static_no_date", "verified_stalled"}


def load() -> dict:
    if not CATALOG.exists():
        raise FileNotFoundError("catalog 不存在: %s" % CATALOG)
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def is_curated(key: str, e: dict) -> bool:
    return bool(e.get("curated")) or "__" in key


def fmt_rows(n) -> str:
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        return "-"
    if n >= 10_000_000:
        return "%.1fM" % (n / 1e6)
    if n >= 10_000:
        return "%.1fK" % (n / 1e3)
    return str(n)


def row_of(key: str, e: dict) -> dict:
    return {
        "key": key,
        "rows": e.get("rows"),
        "freq": e.get("freq") or "-",
        "freshness": e.get("freshness") or "-",
        "status": e.get("verification_status") or "-",
        "team": e.get("team") or ("curated" if is_curated(key, e) else e.get("source") or "-"),
        "desc": (e.get("desc") or e.get("description") or "")[:58],
    }


def print_table(rows: list[dict], *, show_team=True) -> None:
    if not rows:
        print("（没有匹配的数据集）")
        return
    if show_team:
        hdr = "%-30s %9s %5s %-11s %-18s %-11s %s" % (
            "key", "rows", "freq", "freshness", "status", "team", "desc")
    else:
        hdr = "%-30s %9s %5s %-11s %-18s %s" % (
            "key", "rows", "freq", "freshness", "status", "desc")
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        if show_team:
            print("%-30s %9s %5s %-11s %-18s %-11s %s" % (
                r["key"], fmt_rows(r["rows"]), r["freq"], r["freshness"],
                r["status"], r["team"], r["desc"]))
        else:
            print("%-30s %9s %5s %-11s %-18s %s" % (
                r["key"], fmt_rows(r["rows"]), r["freq"], r["freshness"],
                r["status"], r["desc"]))
    print()
    print("共 %d 条" % len(rows))


def show_detail(key: str, tables: dict) -> int:
    e = tables.get(key)
    if not e:
        # 模糊找
        cands = [k for k in tables if key.lower() in k.lower()]
        if not cands:
            print("找不到 %r。用 --search 找找看。" % key, file=sys.stderr)
            return 2
        if len(cands) > 1:
            print("有 %d 个候选，请写全名：" % len(cands), file=sys.stderr)
            for c in cands[:20]:
                print("  %s" % c, file=sys.stderr)
            return 2
        key = cands[0]
        e = tables[key]

    print("=" * 78)
    print("%s" % key)
    print("=" * 78)
    curated = is_curated(key, e)

    basic = [
        ("类型", "外部治理产物（curated）" if curated else "采集表（%s）" % (e.get("source") or "?")),
        ("行数", fmt_rows(e.get("rows"))),
        ("分片", e.get("files")),
        ("频率", e.get("freq")),
        ("日期列", e.get("date_col")),
        ("新鲜度", e.get("freshness")),
        ("状态", e.get("verification_status")),
    ]
    if curated:
        basic += [("团队", e.get("team")), ("治理方", e.get("producer"))]
    else:
        basic += [("优先级", e.get("priority")), ("主键", e.get("primary_key"))]

    for k, v in basic:
        print("  %-8s %s" % (k, v if v not in (None, "") else "-"))

    print()
    print("  %-8s %s" % ("说明", e.get("desc") or e.get("description") or "-"))
    if e.get("upstream"):
        print("  %-8s %s" % ("上游", e.get("upstream")))

    # 血缘（curated 才有）
    store = e.get("store") or e.get("path")
    if store:
        prov = Path(store) / "_provenance.json"
        if prov.exists():
            try:
                p = json.loads(prov.read_text(encoding="utf-8"))
                print()
                print("  --- 血缘（_provenance.json）---")
                print("  %-8s %s" % ("准入时间", p.get("accepted_at")))
                print("  %-8s %s" % ("原始文件", p.get("source_file")))
                print("  %-8s %s" % ("sha256", (p.get("sha256") or "")[:32] + "..."))
                mf = p.get("manifest") or {}
                print("  %-8s %s" % ("治理方", mf.get("producer")))
                print("  %-8s %s" % ("上游", mf.get("upstream")))
            except (OSError, ValueError):
                pass

    # schema
    schema = e.get("schema")
    if schema:
        cols = schema if isinstance(schema, list) else list(schema.keys())
        print()
        print("  --- 列（%d）---" % len(cols))
        for i in range(0, len(cols), 3):
            print("    " + "  ".join("%-22s" % c for c in cols[i:i + 3]))

    # 样例
    if store:
        parts = sorted(Path(store).glob("part_*.parquet"))
        if parts:
            try:
                import pandas as pd
                df = pd.read_parquet(parts[0])
                print()
                # 只取前 5 列：curated 表常有 concepts/confidence 这类整段 JSON 的列，
                # 全展开会把终端撑爆、也看不出重点。
                cols5 = list(df.columns)[:5]
                sub = df[cols5].head(3).copy()
                for c in cols5:
                    sub[c] = sub[c].map(lambda v: (str(v)[:40] + "…") if len(str(v)) > 40 else str(v))
                print("  --- 样例（%s 前 3 行，仅前 %d 列）---" % (parts[0].name, len(cols5)))
                for i, row in sub.iterrows():
                    print("  行%d:" % (i + 1))
                    for c in cols5:
                        print("    %-22s %s" % (c, row[c]))
                if len(df.columns) > len(cols5):
                    print("    （共 %d 列，其余 %d 列略）" % (len(df.columns), len(df.columns) - len(cols5)))
                print()
                print("  读法：")
                print("    import pandas as pd, json, pathlib")
                print("    cat = json.loads(pathlib.Path(r'%s').read_text(encoding='utf-8'))['tables']" % CATALOG)
                print("    e = cat['%s']" % key)
                print("    df = pd.read_parquet(pathlib.Path(e['store']) / '%s')" % parts[0].name)
            except Exception as exc:  # noqa: BLE001
                print("  （读样例失败: %s）" % str(exc)[:80])

    return 0


def cmd(args) -> int:
    data = load()
    tables = data.get("tables") or {}

    if args.show:
        return show_detail(args.show, tables)

    items = list(tables.items())

    if args.curated:
        items = [(k, e) for k, e in items if is_curated(k, e)]
    if args.team:
        t = args.team.lower()
        items = [(k, e) for k, e in items
                 if str(e.get("team") or "").lower() == t
                 or k.split("__")[0].lower() == t]
    if args.stale:
        items = [(k, e) for k, e in items
                 if (e.get("verification_status") or "") not in OK_STATUS]
    if args.search:
        q = args.search.lower()
        def hit(k, e):
            blob = " ".join(str(e.get(f) or "") for f in
                            ("desc", "description", "team", "producer", "upstream",
                             "source", "date_col"))
            return q in k.lower() or q in blob.lower()
        items = [(k, e) for k, e in items if hit(k, e)]

    rows = [row_of(k, e) for k, e in items]
    rows.sort(key=lambda r: (-(int(r["rows"] or 0))))

    if args.limit and args.limit > 0:
        rows = rows[:args.limit]

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0

    if not rows:
        print("（没有匹配的数据集）")
        print()
        print("可用的范围：")
        print("  --curated        只看外部治理产物（当前 %d 个）" %
              sum(1 for k, e in tables.items() if is_curated(k, e)))
        print("  总表数            %d" % len(tables))
        return 1

    print_table(rows, show_team=True)
    if not (args.curated or args.team or args.stale or args.search):
        print()
        print("提示: --curated 只看外部治理产物 / --search <词> 搜索 / --show <key> 看详情")
    return 0


def build_parser(sub) -> None:
    p = sub.add_parser("catalog", help="查数据目录（发现仓里有什么）")
    p.add_argument("--curated", action="store_true", help="只看外部治理产物（<team>__<dataset>）")
    p.add_argument("--team", help="按团队过滤（如 osint1 / vid1）")
    p.add_argument("--search", help="关键词搜索（表名/描述/团队/上游/日期列）")
    p.add_argument("--stale", action="store_true", help="只看非健康状态")
    p.add_argument("--show", help="看某个数据集的详情（含血缘/schema/样例）")
    p.add_argument("--limit", type=int, default=30, help="最多显示几条（0=全部，默认 30）")
    p.add_argument("--json", action="store_true", help="机器可读")
    p.set_defaults(func=cmd)
