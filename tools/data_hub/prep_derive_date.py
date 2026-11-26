# -*- coding: utf-8 -*-
"""从某一列里推导日期列 —— 给「没有现成日期列」的投递方用。

背景：`ingest` 的闸③ 要求 `date_col` 存在且无空值。有些治理产物没有单独的
日期列，但日期藏在某个复合键里（如 `douyin:douyin:账号:20260318_0815:概念`）。
本脚本把日期抽出来成一列，再交给 ingest。

用法：
    python tools/data_hub/prep_derive_date.py <src.jsonl> <dst.jsonl> \
        --from id --sep : --index 3 --pattern "^\\d{8}" --min 19900101 \
        --out-col trade_date

设计取舍：
  · 无效日期（如 19700101 占位）默认**丢行**并报告丢了几行 ——
    留着会让闸③ 判「日期列有空」，整批被拒；强行填会让下游当真数据算。
  · 不静默：所有丢掉的行的 id 打到 stderr，可复查。
  · 本脚本只做「加一列」，不改其它任何字段；原始 jsonl 不动。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="从复合键推导日期列")
    ap.add_argument("src", help="源 jsonl")
    ap.add_argument("dst", help="输出 jsonl")
    ap.add_argument("--from", dest="from_col",
                    help="从哪一列取（--filter-col 模式可省）")
    ap.add_argument("--sep", default=":", help="分隔符（默认 :）")
    ap.add_argument("--index", type=int,
                    help="取第几段（0-based）(--filter-col 模式可省)")
    ap.add_argument("--pattern", default=r"^(\d{8})", help="从该段提取 8 位日期")
    ap.add_argument("--min", dest="min_date", default="19900101",
                    help="小于此值视为无效（过滤 19700101 这类占位）")
    ap.add_argument("--max", dest="max_date", default="20991231")
    ap.add_argument("--out-col", default="trade_date", help="新增列名")
    ap.add_argument("--keep-invalid", action="store_true",
                    help="无效日期保留该行（日期列为空），默认丢弃")
    ap.add_argument("--filter-col",
                    help="只过滤模式：不派生新列，只按某一列已有日期值剔除无效行"
                         "（用于「日期列已经存在，但混了 1970-01-01 这类占位」）")
    args = ap.parse_args(argv)

    pat = re.compile(args.pattern)
    src, dst = Path(args.src), Path(args.dst)

    if not args.filter_col and (args.from_col is None or args.index is None):
        print("派生模式需要 --from 与 --index（或者用 --filter-col 走只过滤模式）",
              file=sys.stderr)
        return 1

    # ── 只过滤模式 ──
    if args.filter_col:
        if not src.exists():
            print("源文件不存在: %s" % src, file=sys.stderr)
            return 1
        def norm(v):
            return str(v or "").strip().replace("-", "").replace("/", "")[:8]
        kept_f, dropped_f, bad_f = [], [], 0
        with src.open(encoding="utf-8") as f:
            for lineno, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except json.JSONDecodeError:
                    bad_f += 1
                    continue
                if not isinstance(o, dict):
                    bad_f += 1
                    continue
                d = norm(o.get(args.filter_col))
                if not d or not (args.min_date <= d <= args.max_date):
                    dropped_f.append((lineno, o.get(args.filter_col),
                                      str(o.get("vid") or o.get("id") or "")[:50]))
                    if args.keep_invalid:
                        kept_f.append(o)
                    continue
                kept_f.append(o)
        dst.parent.mkdir(parents=True, exist_ok=True)
        with dst.open("w", encoding="utf-8", newline="\n") as f:
            for o in kept_f:
                f.write(json.dumps(o, ensure_ascii=False) + "\n")
        print("源:     %s" % src)
        print("输出:   %s" % dst)
        print("过滤列: %s（有效区间 [%s, %s]）" % (args.filter_col, args.min_date, args.max_date))
        print("保留:   %d 行" % len(kept_f))
        print("丢弃:   %d 行" % len(dropped_f))
        print("坏格式: %d 行" % bad_f)
        if dropped_f:
            print()
            print("被丢弃的行（前 20，供复查）:")
            for ln, v, ident in dropped_f[:20]:
                print("  L%-6d %-14s %s" % (ln, v, ident))
        return 0 if kept_f else 2
    if not src.exists():
        print("源文件不存在: %s" % src, file=sys.stderr)
        return 1

    kept, dropped, no_key, bad_fmt = [], [], [], []
    with src.open(encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                bad_fmt.append((lineno, "<非法 JSON>"))
                continue
            if not isinstance(o, dict):
                bad_fmt.append((lineno, "<非对象>"))
                continue
            raw = o.get(args.from_col)
            if raw is None:
                no_key.append((lineno, "<缺 %s>" % args.from_col))
                if args.keep_invalid:
                    o[args.out_col] = None
                    kept.append(o)
                continue
            segs = str(raw).split(args.sep)
            if args.index >= len(segs):
                no_key.append((lineno, str(raw)))
                if args.keep_invalid:
                    o[args.out_col] = None
                    kept.append(o)
                continue
            m = pat.search(segs[args.index])
            if not m:
                dropped.append((lineno, str(raw), "该段无 8 位日期"))
                if args.keep_invalid:
                    o[args.out_col] = None
                    kept.append(o)
                continue
            d = m.group(1)
            if not (args.min_date <= d <= args.max_date):
                dropped.append((lineno, str(raw), "日期 %s 超出 [%s, %s]"
                                % (d, args.min_date, args.max_date)))
                if args.keep_invalid:
                    o[args.out_col] = None
                    kept.append(o)
                continue
            o[args.out_col] = d
            kept.append(o)

    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("w", encoding="utf-8", newline="\n") as f:
        for o in kept:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")

    print("源:     %s" % src)
    print("输出:   %s" % dst)
    print("保留:   %d 行" % len(kept))
    print("丢弃:   %d 行（无效日期）" % len(dropped))
    print("缺键:   %d 行（%s 缺失/段数不足）" % (len(no_key), args.from_col))
    print("坏格式: %d 行" % len(bad_fmt))

    if dropped:
        print()
        print("被丢弃的行（前 20，供复查）:")
        for lineno, raw, why in dropped[:20]:
            print("  L%-5d %-56s %s" % (lineno, raw[:56], why))
        if len(dropped) > 20:
            print("  ... 还有 %d 行" % (len(dropped) - 20))
    if no_key:
        print()
        print("缺键的行（前 10）:")
        for lineno, raw in no_key[:10]:
            print("  L%-5d %s" % (lineno, raw[:70]))
    if bad_fmt:
        print()
        print("坏格式的行（前 10）:")
        for lineno, why in bad_fmt[:10]:
            print("  L%-5d %s" % (lineno, why))

    return 0 if kept else 2


if __name__ == "__main__":
    sys.exit(main())
