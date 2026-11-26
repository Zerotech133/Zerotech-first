# -*- coding: utf-8 -*-
"""把 jsonl 的嵌套字段展平成 `父_子` 单层列 —— 给「日期埋在嵌套里」的投递方用。

与 ingest 内置的 `_flatten_one` 的区别：
    ingest  : list/dict → JSON 字符串（保留原值，但 date_col 若在嵌套里就用不了）
    本脚本  : dict → 递归展开成 `父_子`；list → JSON 字符串（列表长度不定，展开会炸列）

什么时候用：
    manifest 需要的 date_col / key_cols 在嵌套字段里时。典型：
      · `label.labeled_at`    标注日期
      · `meta.publish_date`   发布时间
      · `source.file` + `source.line`  溯源（展开后可直接当 key）

用法：
    python tools/data_hub/prep_flatten.py <src.jsonl> <dst.jsonl> \
        [--prefix-sep _] [--max-depth 3] [--drop "label.notes,source.file"]

设计取舍：
    · **只展平 dict，不展平 list** —— 列表长度不可控，展开会产生成百上千列，
      而且丢顺序信息。列表整体转 JSON 字符串，需要时 json.loads 还原。
    · 键名冲突会加序号（`a_b`, `a_b__2`），不静默覆盖。
    · 用 `--drop` 显式丢弃不需要的长文本字段（如 notes），避免列爆。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def flatten(obj, *, sep="_", max_depth=3, drop=(), prefix="", depth=0, used=None):
    """递归把 dict 展平成 {路径: 标量}。list 保留为 JSON 字符串。"""
    if used is None:
        used = set()
    out = {}

    def put(key, value):
        k = key
        n = 2
        while k in used:
            k = "%s__%d" % (key, n)
            n += 1
        used.add(k)
        out[k] = value

    for k, v in obj.items():
        path = ("%s%s%s" % (prefix, sep, k)) if prefix else k
        if path in drop:
            continue
        if isinstance(v, dict):
            if depth + 1 > max_depth:
                put(path, json.dumps(v, ensure_ascii=False))
            else:
                out.update(flatten(v, sep=sep, max_depth=max_depth, drop=drop,
                                   prefix=path, depth=depth + 1, used=used))
        elif isinstance(v, list):
            put(path, json.dumps(v, ensure_ascii=False))
        else:
            put(path, v)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="展平 jsonl 的嵌套字段")
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--prefix-sep", default="_", help="层级连接符，默认 _")
    ap.add_argument("--max-depth", type=int, default=3, help="超过此深度转 JSON 字符串")
    ap.add_argument("--drop", default="", help="逗号分隔的字段路径，展平后丢弃（如 label.notes）")
    args = ap.parse_args(argv)

    # --drop 允许写 label.notes 或 label_notes 两种；统一换成实际用的分隔符
    drop = tuple(x.strip().replace(".", args.prefix_sep)
                 for x in args.drop.split(",") if x.strip())
    src, dst = Path(args.src), Path(args.dst)
    if not src.exists():
        print("源文件不存在: %s" % src, file=sys.stderr)
        return 1

    rows = []
    bad = 0
    with src.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                bad += 1
                continue
            if not isinstance(o, dict):
                bad += 1
                continue
            rows.append(flatten(o, sep=args.prefix_sep, max_depth=args.max_depth, drop=drop))

    if not rows:
        print("没有可用行", file=sys.stderr)
        return 2

    # 列并集（不同行的键可能不全同）
    cols = []
    seen = set()
    for r in rows:
        for k in r:
            if k not in seen:
                seen.add(k)
                cols.append(k)

    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps({k: r.get(k) for k in cols}, ensure_ascii=False) + "\n")

    print("源:     %s" % src)
    print("输出:   %s" % dst)
    print("行数:   %d（坏行 %d）" % (len(rows), bad))
    print("列数:   %d" % len(cols))
    print()
    print("展平后的列:")
    for c in cols:
        print("  %s" % c)
    if drop:
        print()
        print("按 --drop 丢弃: %s" % list(drop))
    return 0


if __name__ == "__main__":
    sys.exit(main())
