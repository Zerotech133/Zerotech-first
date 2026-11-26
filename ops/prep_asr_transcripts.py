# -*- coding: utf-8 -*-
"""把远端 transcripts/*.asr.txt（一视频一 txt）合成一份 jsonl。

背景：
    远端 02 的 `_pipeline/data/transcripts/` 有 1,013 个 `*.asr.txt`（14 MB），
    是 YouTube 视频的语音转写稿。一个视频一个文件，文件名 = YouTube 11 位 VID。

    与本机已有的 `vid1__video_transcripts`（599 行，视频号 shipinhao:*）**不重复**：
    那份是视频号，这份是 YouTube，两个源。

    因为是 1,013 个小文件，逐个 scp 的 SSH 开销占大头（实测小文件 82 KB/s，
    打包后 2.5 MB/s，快 30 倍），所以流程是：
        远端 tar 打包 → scp 一个 tar → 本机解包 → 本脚本合成 jsonl

日期来源：
    tar 保留了原文件 mtime（bsdtar 默认行为），所以 `trade_date` 取 mtime。
    文件名只有 VID、没有日期。

用法：
    python ops/prep_asr_transcripts.py <解包目录> <输出.jsonl>
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

_SUFFIX = ".asr.txt"


def main(argv=None) -> int:
    argv = argv or sys.argv[1:]
    if len(argv) != 2:
        print(__doc__)
        return 1
    src = Path(argv[0])
    dst = Path(argv[1])
    if not src.is_dir():
        print("目录不存在: %s" % src, file=sys.stderr)
        return 1

    files = sorted(src.glob("*" + _SUFFIX))
    print("源目录: %s" % src)
    print("找到 %d 个 *%s" % (len(files), _SUFFIX))
    if not files:
        return 2

    rows = []
    skipped_empty = 0
    skipped_short = 0
    total_chars = 0
    for p in files:
        vid = p.name[: -len(_SUFFIX)]
        if not vid:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        text = text.strip()
        n = len(text)
        if n == 0:
            skipped_empty += 1
            continue
        # 太短的（< 100 字符）多半是转写失败的空壳
        if n < 100:
            skipped_short += 1
            continue
        mt = datetime.fromtimestamp(p.stat().st_mtime)
        rows.append({
            "vid": vid,
            "text": text,
            "chars": n,
            "trade_date": mt.strftime("%Y%m%d"),
            "src_file": p.name,
            "fetched_at": mt.isoformat(timespec="seconds"),
        })
        total_chars += n

    if not rows:
        print("合成后 0 行", file=sys.stderr)
        return 2

    rows.sort(key=lambda o: (o["trade_date"], o["vid"]))
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        for o in rows:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")
    tmp.replace(dst)

    print("跳过空文件: %d" % skipped_empty)
    print("跳过过短(<100字符): %d" % skipped_short)
    print("输出: %s" % dst)
    print("行数: %d" % len(rows))
    print("总字数: %d（平均 %d）" % (total_chars, total_chars // len(rows)))
    print("大小: %.1f MB" % (dst.stat().st_size / 1024 / 1024))

    # 按日统计
    from collections import Counter
    c = Counter(o["trade_date"] for o in rows)
    print("按日: %s" % dict(sorted(c.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
