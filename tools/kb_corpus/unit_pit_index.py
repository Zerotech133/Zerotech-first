# -*- coding: utf-8 -*-
r"""补齐 _unit_id_map：从源 md 反解每个存量单元的时点（video_key → pit）。

为什么要有这个脚本
------------------
`unit_classify` 的 pit 解析靠 `--id-map`，而存量 `_unit_id_map.jsonl` 只覆盖
视频号学习_北斗股术1688 的 108 条。其余项目的 evidence.file 只有文件名、
不含 `YYYYMMDD_HHMM`，于是 T 类 `expire_at` 全空（`视频号学习_8博主` 实测 0/800）。

上一轮交付里我把缺口写成"补到 20261108 项目 34,466 条"——**这个数字是错的**。
34,466 是 2026-11-08 那版段档（`units_draft.jsonl.bak-20261108-1748`）的行数，
已被现行 11,335 条取代（重新切分 + 合并），而且它那版 `video_key` 是 Excel
日期占位（3,356 个 key 撑 34,466 条，同一 key 最多 191 条）。拿它当 pit 会造出
大批同一天的假时点。本脚本改用**源 md 里的发布时间**：那是原始语料自带的事实。

三种标题形态（按项目实测，不是猜的）
------------------------------------
  A `## 20260823_2151 8月23日晚：…`            → video_key 直接取 20260823_2151
    视频号学习_北斗股术1688 / 8博主 / 第二期
  B `## 2006-06-07 18:08 第1课 …`              → 归一化成 20060607_1808
    微信公众号_缠论108课_20261110
  C `## 裸K技术，K线形态…` + 下一行 `- 发布 2023-10-08 ｜ 时长 …`
                                                 → 20231008_0000（源只给到日，
                                                   时分记 0000，是"粒度就是日"，
                                                   不是伪造时间）
    laomu_notes 无任何日期标题 → 不解析，计入 unresolved，不编时点。

输出与 `_unit_id_map.jsonl` 同 schema（legacy_unit_id / unit_id / project_id /
video_key / seq / …），所以 `unit_classify.py --id-map <本表>` 直接可用；
旧表里已有的行**原样保留**（北斗 108 条带合并关系，不能被重算覆盖），只补缺的。

用法：
  python tools/kb_corpus/unit_pit_index.py            # dry-run，打印覆盖统计
  python tools/kb_corpus/unit_pit_index.py --write    # 写 _unit_id_map_20261120.jsonl
"""
from __future__ import annotations

import argparse
import bisect
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

KB = Path(r"C:/项目/知识库")
UNIT_DIR = KB / "30_知识单元"
SRC_ROOT = KB / "05_学习源件"
OLD_MAP = KB / "35_知识提炼" / "_unit_id_map.jsonl"
OUT_MAP = KB / "35_知识提炼" / "_unit_id_map_20261120.jsonl"
TZ_CN = timezone(timedelta(hours=8))

H_VK = re.compile(r"^##\s+(\d{8})_(\d{4})\b")
H_DT = re.compile(r"^##\s+(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})")
H_ANY = re.compile(r"^##\s+\S")
PUB = re.compile(r"^[-*>]?\s*发布\s+(\d{4})-(\d{2})-(\d{2})")
PUB_LOOKAHEAD = 4          # C 形态：标题行后 4 行内找"发布"


def load_jsonl(p: Path) -> list:
    with p.open("r", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def parse_spans(lines: list) -> list:
    """返回 [(起始行, 结束行, video_key)]，左闭右闭，行号从 1 开始。"""
    heads = []                                   # (line_no, video_key)
    for i, text in enumerate(lines, 1):
        m = H_VK.match(text)
        if m:
            heads.append((i, "%s_%s" % (m.group(1), m.group(2))))
            continue
        m = H_DT.match(text)
        if m:
            y, mo, d, hh, mi = m.groups()
            heads.append((i, "%s%s%s_%s%s" % (y, mo, d, hh, mi)))
            continue
        if H_ANY.match(text):
            for j in range(i, min(i + PUB_LOOKAHEAD, len(lines) + 1)):
                mp = PUB.match(lines[j - 1])
                if mp:
                    y, mo, d = mp.groups()
                    heads.append((i, "%s%s%s_0000" % (y, mo, d)))
                    break
    spans = []
    for k, (start, key) in enumerate(heads):
        end = heads[k + 1][0] - 1 if k + 1 < len(heads) else len(lines)
        spans.append((start, end, key))
    return spans


def build_file_index(src_dir: Path) -> dict:
    """basename -> (lines, spans, mtime)，只索引 md。"""
    idx = {}
    if not src_dir.is_dir():
        return idx
    for p in sorted(src_dir.rglob("*.md")):
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        idx.setdefault(p.name, (lines, parse_spans(lines), p))
    return idx


def locate(spans: list, line_no: int, line_count: int):
    if not isinstance(line_no, int) or isinstance(line_no, bool) or line_no < 1:
        return None, "line 非法"
    if line_no > line_count:
        return None, "line 超出源 md 行数 %d" % line_count
    starts = [s[0] for s in spans]
    if not starts:
        return None, "源 md 无日期标题"
    pos = bisect.bisect_right(starts, line_no) - 1
    if pos < 0:
        return None, "落在首个标题之前（文件头/序言）"
    start, end, key = spans[pos]
    if not (start <= line_no <= end):
        return None, "不在任何标题区间内"
    # 源 md 里有纪元占位日期（缠论第2课标题写成 `## 1970-01-01 00:00`）。
    # 这类时点等于没有，落进表里只会让下游算出一个 1970 年的 expire_at，直接拒收。
    if int(key[:4]) < 2000:
        return None, "源 md 日期是 1970 占位（纪元值）"
    return key, None


def pit_of(video_key: str) -> str:
    m = re.match(r"^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})$", video_key)
    y, mo, d, hh, mi = (int(x) for x in m.groups())
    return datetime(y, mo, d, hh, mi, tzinfo=TZ_CN).replace(microsecond=0).isoformat()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="写合并后的映射表")
    ap.add_argument("--force", action="store_true",
                    help="允许重建本脚本自己的产物（默认拒绝覆盖，防手滑覆盖别处的表）")
    ap.add_argument("--out", default=str(OUT_MAP))
    args = ap.parse_args(argv)

    existing = []
    keep = set()
    if OLD_MAP.is_file():
        existing = load_jsonl(OLD_MAP)
        keep = {r.get("legacy_unit_id") for r in existing if r.get("legacy_unit_id")}
        print("已有映射表 %d 行（%d 个 legacy 键），这些行原样保留" % (len(existing), len(keep)))

    rows = list(existing)
    per_project = {}
    for path in sorted(UNIT_DIR.glob("*_units_effective.jsonl")):
        pid = path.name[: -len("_units_effective.jsonl")]
        units = load_jsonl(path)
        fmap = build_file_index(SRC_ROOT / pid / "source")
        if not fmap:
            fmap = build_file_index(SRC_ROOT / pid)
        stat = Counter()
        reasons = Counter()
        for u in units:
            legacy = u.get("unit_id")
            if not legacy or legacy in keep:
                stat["kept_existing"] += 1
                continue
            ev = u.get("evidence") or {}
            fname = os.path.basename(str(ev.get("file") or "")) if isinstance(ev, dict) else ""
            entry = fmap.get(fname)
            if entry is None:
                stat["missing_source"] += 1
                reasons["源 md 找不到: " + (fname or "(空)")] += 1
                continue
            lines, spans, src_path = entry
            key, why = locate(spans, ev.get("line"), len(lines))
            if key is None:
                stat["unresolved"] += 1
                reasons[why] += 1
                continue
            # 合并单元的成员：能落点的都记进 evidence_video_keys，合并关系不丢
            ev_keys = [key]
            for item in (u.get("evidence_list") or []):
                it = item if isinstance(item, dict) else {}
                f2 = os.path.basename(str(it.get("file") or fname))
                e2 = fmap.get(f2 or fname) or entry
                k2, _ = locate(e2[1], it.get("line"), len(e2[0]))
                if k2 and k2 not in ev_keys:
                    ev_keys.append(k2)
            claim = u.get("claim") or ""
            rows.append({
                "legacy_unit_id": legacy,
                "unit_id": None,                       # 新 ID 由 migrate_unit_id 生成，本表不臆造
                "project_id": pid,
                "video_key": key,
                "seq": 1,
                "seq_scope": "primary_video",
                "granularity": "legacy_whole_video",
                "is_merged": len(ev_keys) > 1,
                "evidence_video_keys": ev_keys,
                "evidence_video_count": len(ev_keys),
                "claim_chars": len(claim),
                "evidence_line": ev.get("line"),
                "evidence_file": fname,
                "source_md": str(src_path),
                "pit": pit_of(key),
                "pit_granularity": "day" if key.endswith("_0000") else "minute",
                "migrated_at": None,
            })
            stat["added"] += 1
            keep.add(legacy)
        per_project[pid] = (len(units), stat, reasons)

    print("\n%-34s %7s %7s %7s %8s %7s" % ("项目", "单元", "新补", "沿用", "缺源md", "落不到"))
    tot = Counter()
    for pid, (n, stat, reasons) in per_project.items():
        print("%-34s %7d %7d %7d %8d %7d" % (
            pid, n, stat["added"], stat["kept_existing"],
            stat["missing_source"], stat["unresolved"]))
        tot.update(stat)
        if reasons:
            for why, c in reasons.most_common(3):
                print("    %-40s %d" % (why[:40], c))
    print("-" * 80)
    print("合计：单元 %d / 新补 %d / 沿用旧表 %d / 缺源 md %d / 落不到区间 %d" % (
        sum(v[0] for v in per_project.values()), tot["added"], tot["kept_existing"],
        tot["missing_source"], tot["unresolved"]))
    print("输出行数（旧表 + 新补）：%d" % len(rows))

    if not args.write:
        print("\n（干跑：加 --write 落盘）")
        return 0
    out = Path(args.out)
    if out.exists() and not args.force:
        print("[错误] 输出已存在，拒绝覆盖：%s\n       确认是本脚本的产物再用 --force" % out,
              file=sys.stderr)
        return 2
    stamp = datetime.now(TZ_CN).replace(microsecond=0).isoformat()
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            r["migrated_at"] = r.get("migrated_at") or stamp
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("\n→ %s（%d 行）" % (out, len(rows)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
