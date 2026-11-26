# -*- coding: utf-8 -*-
"""data_hub 命令行。

    python -m tools.data_hub sources [--domain quote] [--status verified]
    python -m tools.data_hub probe            # 静态体检，不出网
    python -m tools.data_hub probe --live     # 真探活，出报告
    python -m tools.data_hub govern [--report]
    python -m tools.data_hub check            # 登记表校验，非零退出即不合格
    python -m tools.data_hub collect --adapter guba --dataset 600519
    python -m tools.data_hub sentiment        # 社区情绪日表（按 watchlist.yaml）
    python -m tools.data_hub sentiment --codes 600519,301216 --dry-run

退出码：0 正常；1 校验/治理发现阻断级问题；2 参数或加载错误。
"""

from __future__ import annotations

import argparse
import json
import sys

from . import (catalog_cli, collect, govern, ingest as ingest_mod, ingest_auto,
                   probe, registry, sentiment)


def cmd_sources(args) -> int:
    data = registry.load()
    rows = data.get("sources", [])
    if args.domain:
        rows = [r for r in rows if r.get("domain") == args.domain]
    if args.status:
        rows = [r for r in rows if r.get("status") == args.status]
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    head = f"{'id':20s} {'域':12s} {'状态':18s} {'出口':7s} {'频率':6s} 名称"
    print(head)
    print("-" * len(head))
    for r in rows:
        print(
            f"{r.get('id',''):20s} {r.get('domain',''):12s} {r.get('status',''):18s} "
            f"{r.get('proxy_policy',''):7s} {r.get('freq',''):6s} {r.get('name','')}"
        )
    s = registry.summary({"sources": rows})
    print(f"\n合计 {s['total']}  ·  按域 {s['by_domain']}  ·  按状态 {s['by_status']}")
    return 0


def cmd_check(args) -> int:
    data = registry.load()
    problems = registry.validate(data)
    if problems:
        for p in problems:
            print("FAIL", p)
        return 1
    print(f"OK 源登记表合格：{len(data.get('sources', []))} 条")
    return 0


def cmd_probe(args) -> int:
    data = registry.load()
    only_list = [x for x in (args.only or "").split(",") if x.strip()]
    static = probe.static_checks(data, only=only_list or None)
    bad = [s for s in static if not s["ok"]]
    print(f"静态体检：{len(static)} 条记录，问题 {len(bad)} 条")
    for item in bad[:20]:
        print("  -", item.get("source") or item.get("kind"), item["detail"])
    if not args.live:
        print("（未加 --live，未出网）")
        return 1 if bad else 0
    rows = probe.run_live(data, only=only_list or None, workers=args.workers, slow_ms=args.slow_ms)
    jsonl, md = probe.write_report(rows, static)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    print("探活完成：", counts)
    print("明细：", jsonl)
    print("报告：", md)
    return 0


def cmd_requests(args) -> int:
    """欠账 -> 补齐需求单（谁该补 / 无人认领 / 与上轮对照）。"""
    from . import requests as rq

    d = rq.build()
    print(f"欠账 {d['total']} 张　按源 {d['by_source']}　按归属 {d['by_owner']}")
    unmapped = [x for x in d['items'] if x['owner'] == 'unmapped']
    if unmapped:
        print(f"无人认领 {len(unmapped)} 张（这批永远不会被自动补齐）：")
        for it in unmapped[:10]:
            print(f"  - {it['table']:<26} {it['source']:<10} lag={it['lag_days']}d  {it['owner_hint']}")
        if len(unmapped) > 10:
            print(f"  … 另 {len(unmapped) - 10} 张")
    dp = d['diff_vs_prev']
    print(f"对照上轮（{dp['as_of_prev'] or '无历史'}）：已补 {len(dp['fixed'])} / 仍在 {len(dp['still'])} / 新出现 {len(dp['new'])}")
    if args.no_write:
        print('（--no-write，未落盘）')
        return 0
    js, md = rq.write(d)
    print('明细：', js)
    print('单子：', md)
    return 0


def cmd_govern(args) -> int:
    rep = govern.audit()
    s = rep["scale"]
    print(
        f"源 {s['sources']} · 目录表 {s['catalog_tables']} · 物理表 {s['physical_tables']} "
        f"· 无日期表 {s['undated_tables']}"
    )
    print(f"有表无源：{len(rep['orphan_tables'])} 个渠道 / "
          f"{sum(v['count'] for v in rep['orphan_tables'].values())} 张表")
    for ch, info in rep["orphan_tables"].items():
        print(f"  - {ch}: {info['count']} 张，样例 {info['sample'][:4]}")
    print(f"有源无表：{len(rep['matched_none'])} 条")
    for item in rep["matched_none"]:
        print(f"  - {item['source']} {item['prefixes']}")
    print(f"时效欠账：{len(rep['stale'])} 张")
    grades: dict[str, list[dict]] = {}
    for row in rep["stale"]:
        grades.setdefault(row.get("grade", "lagging"), []).append(row)
    for grade, label in (("stopped", "A 停产"), ("broken", "B 断更"), ("lagging", "C 滞后")):
        rows = grades.get(grade) or []
        print(f"  [{label}] {len(rows)} 张")
        for row in rows[:5]:
            print(f"    - {row['table']} 滞后 {row['lag_days']}d（{row['freshness']}）")
    print(f"生命周期已跳过：{len(rep.get('skipped_by_lifecycle') or [])} 张")
    profile = rep.get("batch_profile") or []
    if profile:
        print(f"批次画像（同源同日期 ≥3 张）：{len(profile)} 个未被最近批次覆盖的表群")
        for row in profile[:6]:
            print(f"    - {row['source']} 止于 {row['freshness']}：{row['count']} 张，如 {', '.join(row['sample'][:3])}")
    print(f"未登记物理表：{len(rep['unregistered'])} 张")
    if rep["unregistered"]:
        print("  样例：", ", ".join(rep["unregistered"][:10]))
    print(f"未声明表的源：{len(rep['declared_empty'])} 个：{', '.join(rep['declared_empty'])}")
    if args.report:
        js, md = govern.write_report(rep)
        print("报告：", md)
        print("明细：", js)
    return 0


def cmd_collect(args) -> int:
    extra = {}
    if args.adapter == "eastmoney":
        extra["limit"] = args.limit
    res = collect.collect(
        args.adapter,
        args.dataset,
        since=args.since,
        dry_run=args.dry_run,
        **extra,
    )
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res.get("status") in {"written", "dry_run_ok", "no_new"} else 1


def cmd_sentiment(args) -> int:
    cfg = sentiment.load_watchlist(args.watchlist)
    if args.codes:
        codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    else:
        codes = [c["code"] if isinstance(c, dict) else str(c) for c in cfg["codes"]]
    res = sentiment.run(
        codes,
        fetch=not args.no_fetch,
        dry_run=args.dry_run,
        bull=tuple(cfg.get("bull_words") or sentiment.DEFAULT_BULL),
        bear=tuple(cfg.get("bear_words") or sentiment.DEFAULT_BEAR),
        pages=args.pages,
    )
    if args.json:
        out = {k: v for k, v in res.items() if k != "frames"}
        print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    else:
        print("监控名单：", ", ".join(codes))
        for code, info in res["fetched"].items():
            print("  取数 %-8s %s" % (code, info))
        frames = [f for f in res["frames"].values() if not f.empty]
        if frames:
            import pandas as pd  # noqa: PLC0415

            print(sentiment.summary(pd.concat(frames, ignore_index=True)))
        print("落盘：", res.get("path") or ("dry-run" if args.dry_run else "无数据未落盘"))
    return 0 if res.get("rows") else 1


def cmd_ingest(args) -> int:
    if getattr(args, "auto", False):
        return ingest_auto.main(dry_run=args.dry_run, quiet=getattr(args, "quiet", False))

    if args.scan:
        rows = ingest_mod.scan_inbox()
        if not rows:
            print("收件箱空：%s" % ingest_mod.INBOX)
            return 0
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        bad = [r for r in rows if r.get("status") != "ready"]
        return 0 if not bad else 1

    if not args.src:
        raise ValueError("要么给 --from <收件箱子目录>，要么用 --scan 先看一遍")

    try:
        res = ingest_mod.ingest(args.src, dry_run=args.dry_run, replace=args.replace)
    except ingest_mod.Reject as e:
        print(json.dumps({"status": "rejected", "gate": e.gate, "issues": e.issues},
                         ensure_ascii=False, indent=1))
        return 2
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res.get("status") in {"accepted", "dry_run_ok"} else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="data_hub", description="全网数据源接入与治理")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("sources", help="列出登记源")
    p.add_argument("--domain")
    p.add_argument("--status")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_sources)

    p = sub.add_parser("check", help="校验登记表")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("probe", help="探活")
    p.add_argument("--live", action="store_true", help="真出网")
    p.add_argument("--only", help="逗号分隔的源 id")
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--slow-ms", type=int, default=3000, dest="slow_ms")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("requests", help="补齐需求单（欠账 -> 谁该补）")
    p.add_argument("--no-write", action="store_true", help="只打印不落盘")
    p.set_defaults(func=cmd_requests)
    p = sub.add_parser("govern", help="三方对账")
    p.add_argument("--report", action="store_true", help="落报告文件")
    p.set_defaults(func=cmd_govern)

    p = sub.add_parser("sentiment", help="社区情绪日表（帖子流 → 每票每日一行）")
    p.add_argument("--codes", help="逗号分隔的 6 位代码，默认读 watchlist.yaml")
    p.add_argument("--watchlist", help="名单文件路径，默认 tools/data_hub/watchlist.yaml")
    p.add_argument("--no-fetch", action="store_true", help="只聚合已落盘数据，不出网")
    p.add_argument("--pages", type=int, default=2, help="股吧翻页数，每页约 80 帖（默认 2）")
    p.add_argument("--dry-run", action="store_true", help="只打印不落盘")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_sentiment)

    p = sub.add_parser("collect", help="取一个数据集并落地（不写主仓）")
    p.add_argument("--adapter", required=True, choices=sorted(collect.ADAPTERS))
    p.add_argument("--dataset", required=True, help="stooq: aapl.us / eastmoney: 1.600000 / sina: sh600000")
    p.add_argument("--since", help="起始日期 YYYY-MM-DD，缺省用上次水位")
    p.add_argument("--limit", type=int, default=5000, help="eastmoney 取多少根 K 线")
    p.add_argument("--dry-run", action="store_true", dest="dry_run", help="只取数校验，不落盘")
    p.set_defaults(func=cmd_collect)

    p = sub.add_parser("ingest", help="接收外部治理产物（收件箱 -> data/_curated）")
    p.add_argument("--from", dest="src", help="收件箱子目录，如 data/_inbox/maliang/kg_entities")
    p.add_argument("--scan", action="store_true", help="只扫描收件箱并预判，不落盘")
    p.add_argument("--dry-run", action="store_true", dest="dry_run", help="过闸但不落盘")
    p.add_argument("--replace", action="store_true", help="覆盖已有的同名数据集（默认拒绝）")
    p.add_argument("--auto", action="store_true",
                   help="自动准入：扫描收件箱，把 ready 的全部受理（供计划任务调用）")
    p.add_argument("--quiet", action="store_true", help="--auto 时只落日志不打屏")
    p.set_defaults(func=cmd_ingest)

    catalog_cli.build_parser(sub)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, FileNotFoundError) as exc:
        print("ERROR", exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
