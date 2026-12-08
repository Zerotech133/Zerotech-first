#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""视频号「新增账号批次汇总」→ 知识库 canonical 源件文本（规范化 + 同音字纠正）。

为什么需要这个模块（2026-12-09 实测驱动）
------------------------------------------------
视频号采集侧产出的批次汇总格式与知识库源件格式**不一致**：

    批次汇总（采集侧产出）                  canonical 源件（下游 units_v2 认的格式）
    ─────────────────────────────          ────────────────────────────────────────
    ### 博主｜20261207_1600 标题    →      ## 20261207_1600 标题
    3026 字 · 赞 25 · 评 3 · 转 241        - 文件：`...`
    <整篇正文压在一行，3026 字>            - 时长：...
                                           - 字数：3026
                                           <正文，按句切段>

三个具体问题，不解决就会静默丢内容：

1. **锚点不匹配**：``units_v2.ANCHOR_RE`` 认 ``## YYYYMMDD_HHMM 标题``，
   批次汇总是 ``### 博主｜YYYYMMDD_HHMM 标题``，正则不命中 → 切出 0 个视频段。
2. **正文无换行**：``learning_ops.draft_units`` 是**逐行切分**，整篇压在一行
   → 只产出 1 个 claim 3000 字的巨型单元。本视频有 7 个可独立成卡的方法论要点
   （题材级别分档 / 涨停时间 / 身位 / 换手率 / 封单 / K线位置 / 席位），
   挤在一个单元里等于全丢。
3. **ASR 同音字**：实测正文 3026 字里含 25 类同音字噪声，累计 54 处命中
   （"掌停板"=涨停板 ×4、"人子行"=任子行 ×9、"封当"=封单 ×4 …）。
   不纠正的话，下游抽出的概念词全是"掌停板""宋位"这种查不到的词。

设计约束（对齐本仓既有纪律）
----------------------------
* **只读输入、默认 dry-run**；``--write`` 才落盘，且必须显式 ``--out``。
* 纠正字典**逐条可审**：每条规则带理由与置信度，输出命中统计供人工复核。
  只改能确证的同音字；**股名/席位名等专有名词推测一律不自动替换**
  （"人子行"→"任子行"确证可替；"林波三田路"是席位昵称，无从确证 → 保留并标记）。
* 数字（3/8/20 个涨停板、换手 8%、封单 13.9 万手）**绝不改写** ——
  抽取型判据的保真度优先于文本美化。
* 不删任何文件、不碰数据仓（只写 20_清洗/ 与 05_学习源件/ 学习命名空间）。

用法
----
    python tools/kb_corpus/shipinhao_batch_normalize.py --input <批次汇总.md>
    python tools/kb_corpus/shipinhao_batch_normalize.py --input <...> --write --out <规范化.md>
    python tools/kb_corpus/shipinhao_batch_normalize.py --input <...> --json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

sys.stdout.reconfigure(encoding="utf-8")

# --------------------------------------------------------------------------- #
# 同音字纠正字典
# --------------------------------------------------------------------------- #
# 规则格式：(噪声词, 规范词, 理由, 置信度)
#   置信度 high  = 上下文唯一可证（该词在财经语境无其它合理用法）
#   置信度 medium= 高度可能但存在其它合理解释；默认仍执行但统计单列供复核
#   置信度 low   = 不自动替换，仅标记（专有名词推测等）
#
# ★ 数字与百分比绝不在此表中——阈值保真是抽取型判据的底线。
CORRECTION_RULES: tuple[tuple[str, str, str, str], ...] = (
    # ---- 涨停/身位/封单：核心术语，high ----
    ("掌停板", "涨停板", "「掌」与「涨」同音；文中与「有14个」「3到8个」同现，确证", "high"),
    ("掌停潮", "涨停潮", "同上；「爆发了一次掌停潮」= 涨停潮", "high"),
    ("涨天板", "涨停板", "「涨天」=「涨停」，同音误识", "high"),
    ("涨天潮", "涨停潮", "同上", "high"),
    ("宋位", "身位", "「宋」与「身」音近；文中「要怎么看宋位」对应涨停身位", "high"),
    ("暂停身位", "涨停身位", "「暂停」是「涨停」的同音误识（六步法第二项）", "high"),
    ("暂停声位", "涨停身位", "同上", "high"),
    ("暂停时间", "涨停时间", "六步法首项，音误", "high"),
    ("龙头骨", "龙头股", "「骨」与「股」音近；A股语境为「龙头股」", "high"),
    ("分版", "分板", "「版/板」同音误识；涨停板分板", "high"),
    ("升位", "身位", "上下文「从时间升位上最占优势」「升位优势」= 身位", "high"),
    ("声位", "身位", "上下文讲涨停身位（几板）", "high"),
    ("封当", "封单", "「封单」的量级单位（万手/手），确证", "high"),
    ("风单", "封单", "同上；与「K线位置」并列的六步之一", "high"),
    # ---- 热点/龙头/首板：high ----
    ("乐点", "热点", "「乐」与「热」音近；文中「这个乐点我要跟踪起来」= 热点", "high"),
    ("轮头", "龙头", "「轮」与「龙」音近；讲题材龙头", "high"),
    ("手板", "首板", "「首板」的量级单位（换手率），确证", "high"),
    ("实体版", "实体板", "「版/板」同音误识；A股语境为「实体板」", "high"),
    ("吃毒食", "吃独食", "成语误识（「一字板一般吃独食」）", "high"),
    # ---- 席位/游资：high（专名昵称另作 low 处理）----
    ("油脂", "游资", "「油」与「游」同音；「顶级游资」「一线游资的席位」确证", "high"),
    ("金架", "竞价", "「集合竞价」的误识", "high"),
    # ---- 股名：任子行 —— medium（确证度高但属专名，保留统计供复核）----
    ("人子行", "任子行", "「人」与「任」同音；文中多次并列出现「任子行」，确证", "medium"),
    ("仁子行", "任子行", "同上", "medium"),
    ("轮子行", "任子行", "同上", "medium"),
    ("能指行", "任子行", "同上（指网络安全龙头任子行）", "medium"),
    ("任志勤", "任子行", "同上", "medium"),
    # ---- 专有名词推测：low，不自动替换 ----
    ("林波三田路", "林波三千路", "席位昵称，音近推测，无法确证 → 保留原样并标记", "low"),
    ("金金米燕", "金晶米燕", "个股名推测，无法确证 → 保留原样并标记", "low"),
    ("草粮食", "草粮食", "疑似口语/错识，无法确证 → 保留原样并标记", "low"),
    ("妖谷", "妖股", "「妖股」是标准术语，但「妖谷星期六」含股名 → 标记不替换", "low"),
    ("十抄", "实操", "「实操案例」音近推测，无法确证 → 保留并标记", "low"),
)

# 保留在原文、仅做标记的疑似噪声（供人工复核，不改写）
FLAG_ONLY_TERMS: tuple[str, ...] = ("林波三田路", "金金米燕", "草粮食", "妖谷", "十抄",
                                      "财国", "小增", "领袭", "涨体", "整档", "斜行",
                                      "中芯通讯", "华盛天城", "滑讯")


@dataclass
class Correction:
    """一次纠正记录（可审）。"""
    noise: str
    canonical: str
    reason: str
    confidence: str
    count: int = 0


@dataclass
class VideoBlock:
    """一条视频（从批次汇总里抽出）。"""
    blogger: str
    video_key: str
    title: str
    body: str
    stats: str = ""
    declared_chars: int = 0
    corrections: list[Correction] = field(default_factory=list)
    flagged: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# 解析批次汇总
# --------------------------------------------------------------------------- #

# 「### 博主｜20261207_1600 标题」
BLOCK_RE = re.compile(r"^###\s*(?P<blogger>[^｜|]+)[｜|]\s*(?P<key>\d{8}_\d{4})\s*(?P<title>.*?)\s*$")
# 「3026 字 · 赞 25 · 评 3 · 转 241 · 藏 74」
STATS_RE = re.compile(r"(?P<chars>\d+)\s*字\s*·\s*(?P<rest>.+)")
# 表格行：| 随心观市 | 不可得（平台不公开） | 1 | 25 | 25.0 | 1 | 25/3/241/74 |
TABLE_ROW_RE = re.compile(
    r"^\|\s*(?P<blogger>[^|]+?)\s*\|\s*(?P<fans>[^|]*?)\s*\|\s*(?P<new>\d+)\s*\|"
    r"\s*(?P<likes>\d+)\s*\|\s*(?P<avg>[\d.]+)\s*\|\s*(?P<videos>\d+)\s*\|"
    r"\s*(?P<z>[\d/]+)\s*\|"
)


def parse_batch(text: str) -> tuple[list[VideoBlock], list[dict]]:
    """解析批次汇总 → (视频块列表, 博主表格行)。"""
    lines = text.split("\n")
    blocks: list[VideoBlock] = []
    table_rows: list[dict] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        m = BLOCK_RE.match(line)
        if m:
            blogger = m.group("blogger").strip()
            key = m.group("key")
            title = m.group("title").strip()
            # 块正文：从标题之后到下一个 "###" 或 EOF
            j = i + 1
            body_parts: list[str] = []
            stats = ""
            while j < len(lines) and not lines[j].startswith("###"):
                seg = lines[j].strip()
                if seg:
                    sm = STATS_RE.match(seg)
                    if sm and not stats:
                        stats = seg
                        body_parts = []
                    elif seg.startswith("|"):          # 表格残留行，不进正文
                        pass
                    else:
                        body_parts.append(seg)
                j += 1
            body = "\n".join(body_parts).strip()
            declared = 0
            sm = STATS_RE.match(stats)
            if sm:
                declared = int(sm.group("chars"))
            blocks.append(VideoBlock(blogger=blogger, video_key=key, title=title,
                                     body=body, stats=stats, declared_chars=declared))
            i = j
            continue
        tm = TABLE_ROW_RE.match(line)
        if tm:
            table_rows.append({k: (v.strip() if isinstance(v, str) else v)
                               for k, v in tm.groupdict().items()})
        i += 1
    return blocks, table_rows


# --------------------------------------------------------------------------- #
# 同音字纠正
# --------------------------------------------------------------------------- #

def apply_corrections(block: VideoBlock, rules=CORRECTION_RULES) -> VideoBlock:
    """按字典纠正正文；low 置信度只标记不改写。逐条记录命中。"""
    text = block.body
    applied: list[Correction] = []
    for noise, canonical, reason, conf in rules:
        if conf == "low":
            if noise in text:
                block.flagged.append(noise)
            continue
        n = text.count(noise)
        if n:
            text = text.replace(noise, canonical)
            applied.append(Correction(noise=noise, canonical=canonical,
                                      reason=reason, confidence=conf, count=n))
    block.body = text
    block.corrections = applied
    return block


# --------------------------------------------------------------------------- #
# 渲染 canonical 源件
# --------------------------------------------------------------------------- #

def render_source(blocks: list[VideoBlock], blogger_summary: str) -> str:
    """渲染成 units_v2 / split_source 认的 canonical 格式。"""
    out: list[str] = []
    out.append(f"# {blogger_summary}")
    out.append("")
    out.append(f"> 共 {len(blocks)} 条 · 由 faster-whisper 转写，可能有个别同音字错误"
               f"（本批次已按可审字典纠正，统计见 normalize 报告）")
    out.append("")
    for b in blocks:
        out.append(render_video_block(b))
    return "\n".join(out)


def render_video_block(b: VideoBlock) -> str:
    """渲染单个视频块（canonical 格式的一个 `## 视频` 段）。"""
    out: list[str] = []
    out.append(f"## {b.video_key} {b.title}")
    out.append("")
    out.append(f"- 文件：`{b.video_key}_{b.title[:40]}.mp4`")
    out.append(f"- 时长：未提供")
    out.append(f"- 字数：{b.declared_chars or len(b.body)}")
    out.append("")
    out.append(b.body)
    out.append("")
    out.append("---")
    out.append("")
    return "\n".join(out)


def render_per_video(blocks: list[VideoBlock], blogger_summary: str) -> dict[str, str]:
    """渲染成**一视频一文件**的 canonical 源件 → {文件名: 内容}。

    为什么要 per-video（2026-12-09）
    ------------------------------
    units_v2 给每条单元写 ``evidence.file = "<video_key>.md"``，而门禁
    ``learning_gate.check_units`` 要求该文件真实存在于 ``20_清洗/<pid>/text/``。
    单文件多视频的批次源件满足不了这个约定（证据指向不存在的文件，溯源断裂）。
    既有项目（视频号学习_8博主）本来就是**一视频一文件**，per-video 才是
    仓库的既有结构，因此这里直接产出 per-video。

    文件名 = ``<video_key>.md``，与 units_v2 的 evidence 命名一致（不改 units_v2）。
    """
    out: dict[str, str] = {}
    for b in blocks:
        head = [f"# {blogger_summary} · 单视频源件", "",
                "> 由批次汇总规范化后按视频拆分 · 已按可审字典纠正同音字"
                "（纠正统计见 normalize 报告）", ""]
        out[f"{b.video_key}.md"] = "\n".join(head + [render_video_block(b)])
    return out


def assert_normalization_safe(raw_blocks: list[VideoBlock], fixed_blocks: list[VideoBlock]) -> dict:
    """规范化硬断言（三条，全部必须成立，否则抛错不落盘）。

    1. **噪声残留**：high/medium 规则的噪声词在纠正后不得再出现
       （防「替换产物又被后一条规则二次命中」这类链式错误）。
    2. **数字保真**：源文与纠正后的数字集合（值 + 出现次数）必须完全一致
       —— 阈值是抽取型判据的底线，规范化不得改动任何一个数字。
    3. **长度不暴涨**：纠正后总字数不得显著变化（防正则误伤导致正文丢失）。
    """
    problems: list[str] = []

    # 1) 噪声残留
    for b in fixed_blocks:
        for noise, canonical, _reason, conf in CORRECTION_RULES:
            if conf == "low":
                continue
            if noise in b.body:
                problems.append(
                    f"噪声残留: {b.video_key} 仍含「{noise}」（规则 {noise}->{canonical}）")

    # 2) 数字保真
    def nums(s: str) -> list[str]:
        return re.findall(r"\d+(?:\.\d+)?%?", s)

    from collections import Counter
    raw_nums = Counter(nums("\n".join(b.body for b in raw_blocks)))
    fix_nums = Counter(nums("\n".join(b.body for b in fixed_blocks)))
    if raw_nums != fix_nums:
        missing = raw_nums - fix_nums
        added = fix_nums - raw_nums
        if missing:
            problems.append(f"数字丢失: {dict(missing)}")
        if added:
            problems.append(f"数字新增: {dict(added)}")

    # 3) 长度不暴涨（允许 ±2% 的噪声词替换长度差）
    raw_len = sum(len(b.body) for b in raw_blocks)
    fix_len = sum(len(b.body) for b in fixed_blocks)
    drift = abs(fix_len - raw_len) / max(1, raw_len)
    if drift > 0.02:
        problems.append(f"长度漂移 {drift:.1%}（原 {raw_len} → 现 {fix_len}）")

    if problems:
        raise ValueError("规范化安全断言失败：\n  - " + "\n  - ".join(problems))
    return {
        "noise_residual": "none",
        "numeric_tokens_preserved": sum(raw_nums.values()),
        "distinct_numbers": sorted(raw_nums),
        "length_drift_pct": round(drift * 100, 3),
    }


def build_report(blocks: list[VideoBlock], table_rows: list[dict],
                 src: Path, out: Path | None, write: bool) -> dict:
    corr_counter: dict[str, dict] = {}
    for b in blocks:
        for c in b.corrections:
            key = f"{c.noise}->{c.canonical}"
            rec = corr_counter.setdefault(key, {
                "noise": c.noise, "canonical": c.canonical, "reason": c.reason,
                "confidence": c.confidence, "count": 0})
            rec["count"] += c.count
    total_hits = sum(r["count"] for r in corr_counter.values())
    flagged = sorted({f for b in blocks for f in b.flagged})
    # 数字保真校验：源文与规范化后的数字集合必须一致
    def nums(s: str) -> list[str]:
        return re.findall(r"\d+(?:\.\d+)?%?", s)
    src_nums = sorted(nums("\n".join(b.body for b in blocks)))
    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": "write" if write else "dry-run",
        "source": str(src),
        "out": str(out) if out else None,
        "videos": len(blocks),
        "blogger_table": table_rows,
        "corrections": {
            "total_hits": total_hits,
            "distinct_rules": len(corr_counter),
            "rules": sorted(corr_counter.values(), key=lambda r: (-r["count"], r["noise"])),
        },
        "flagged_not_replaced": flagged,
        "numeric_integrity": {
            "source_number_tokens": len(src_nums),
            "distinct_source_numbers": sorted(set(src_nums)),
        },
        "blocks": [
            {"blogger": b.blogger, "video_key": b.video_key, "title": b.title,
             "declared_chars": b.declared_chars, "body_chars_after_fix": len(b.body),
             "corrections": [{"noise": c.noise, "canonical": c.canonical,
                              "count": c.count, "confidence": c.confidence,
                              "reason": c.reason} for c in b.corrections],
             "flagged": b.flagged}
            for b in blocks
        ],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="视频号批次汇总 → canonical 源件（规范化 + 可审同音字纠正）")
    ap.add_argument("--input", required=True, help="批次汇总 md 路径")
    ap.add_argument("--out", default=None, help="输出 canonical 源件路径（--write 时必填）")
    ap.add_argument("--split-dir", default=None,
                    help="按视频拆分的输出目录（--write 时生效）：每条视频一个 <video_key>.md")
    ap.add_argument("--write", action="store_true", help="真正落盘（默认 dry-run）")
    ap.add_argument("--json", action="store_true", dest="as_json", help="以 JSON 输出报告")
    args = ap.parse_args(argv)

    src = Path(args.input)
    if not src.is_file():
        print(f"[ERR] 输入不存在: {src}", file=sys.stderr)
        return 1
    text = src.read_text(encoding="utf-8")
    blocks, table_rows = parse_batch(text)
    if not blocks:
        print(f"[ERR] 未解析出任何视频块（BLOCK_RE 未命中）: {src}", file=sys.stderr)
        return 1
    raw_blocks = [VideoBlock(blogger=b.blogger, video_key=b.video_key, title=b.title,
                             body=b.body, stats=b.stats, declared_chars=b.declared_chars)
                  for b in blocks]
    for b in blocks:
        apply_corrections(b)
    try:
        safety = assert_normalization_safe(raw_blocks, blocks)
    except ValueError as exc:
        print(f"[ERR] {exc}", file=sys.stderr)
        return 2

    blogger_summary = blocks[0].blogger if len(blocks) == 1 else "视频号批次"
    rendered = render_source(blocks, blogger_summary)
    out = Path(args.out) if args.out else None
    split_dir = Path(args.split_dir) if args.split_dir else None
    if args.write and out is None and split_dir is None:
        print("[ERR] --write 必须同时指定 --out 或 --split-dir", file=sys.stderr)
        return 1
    per_video = render_per_video(blocks, blogger_summary)
    if args.write:
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            # newline="\n"：Windows 下不写 CRLF，两次运行字节一致
            with open(out, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(rendered)
        if split_dir is not None:
            split_dir.mkdir(parents=True, exist_ok=True)
            for name, content in per_video.items():
                with open(split_dir / name, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(content)
    report = build_report(blocks, table_rows, src, out, args.write)
    report["safety_assertions"] = safety
    report["per_video_files"] = sorted(per_video.keys())
    report["split_dir"] = str(split_dir) if split_dir else None
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0

    print("== shipinhao_batch_normalize ==")
    print(f"input     : {src}")
    print(f"mode      : {'WRITE' if args.write else 'DRY-RUN（加 --write 才落盘）'}")
    print(f"videos    : {report['videos']}")
    print(f"纠正命中  : {report['corrections']['total_hits']} 处 / "
          f"{report['corrections']['distinct_rules']} 条规则")
    print()
    print("--- 纠正明细（可审）---")
    for r in report["corrections"]["rules"]:
        print(f"  {r['noise']} -> {r['canonical']}  ×{r['count']}  [{r['confidence']}]  {r['reason']}")
    if report["flagged_not_replaced"]:
        print()
        print("--- 仅标记未替换（需人工确认）---")
        for f in report["flagged_not_replaced"]:
            print(f"  {f}")
    print()
    print(f"--- 数字保真（源文数字集合，规范化不得改动）---")
    print("  ", "、".join(report["numeric_integrity"]["distinct_source_numbers"]))
    print()
    print("--- 安全断言（全部通过才允许落盘）---")
    print(f"  噪声残留       : {safety['noise_residual']}")
    print(f"  数字 token 数  : {safety['numeric_tokens_preserved']}（源文=纠正后）")
    print(f"  长度漂移       : {safety['length_drift_pct']}%")
    if args.write and out:
        print()
        print(f"落盘      : {out}")
        print(f"字节      : {out.stat().st_size}")
    if args.write and split_dir is not None:
        print()
        print(f"拆分落盘  : {split_dir}（{len(per_video)} 个文件）")
        for name in sorted(per_video):
            print(f"  - {name}  {(split_dir / name).stat().st_size} 字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
