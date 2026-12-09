# -*- coding: utf-8 -*-
"""西贝贾1908 情绪周期单视频 · 本批专属可审同音字字典 wrapper。

纪律：不改全局 CORRECTION_RULES（上批定制，主工作区有 444 个并行改动），
只在本次进程内追加本批命中项；每条带理由与置信度；数字绝不进字典；
复用 shipinhao_batch_normalize 的三条硬断言（噪声残留/数字保真/长度漂移）。

high = 上下文唯一可证；low = 只标记不替换（专名/口语推测）。
"""
from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

TOOLS = Path(r"C:/项目/老田的AI助手/tools/kb_corpus")
sys.path.insert(0, str(TOOLS))
import shipinhao_batch_normalize as N  # noqa: E402

ROOT = Path(r"C:/项目/老田的AI助手")
SRC = ROOT / "research/reports/_inbox/2026-12-09_单视频_西贝贾1908_情绪周期.raw.md"
OUT_DIR = Path(r"C:/项目/知识库/05_学习源件/_inbox")  # learning_intake.scan() 只扫这里
REPORT = ROOT / "research/reports/normalize_xibeijia_20261209_report.json"

# 本批可审规则：(噪声, 规范, 理由, 置信度)
BATCH_RULES: tuple[tuple[str, str, str, str], ...] = (
    ("妖骨", "妖股", "A股语境「诞生一批又一批的龙头和妖股」，「妖骨」无义，音误确证", "high"),
    ("首版", "首板", "「低位首板变多」「都是首板出现」，与打板术语一致，版/板音误", "high"),
    ("联板", "连板", "「连板的高度从两三个突破四五个」「连板高度断层」，同段另有正确「连板」可证", "high"),
    ("谱掌", "普涨", "同段先写「迎来普涨启动期」，后「谱掌启动期」为音误", "high"),
    ("游泽", "游资", "「游资赵老哥」为公开称谓，泽/资音误", "high"),
    ("买在分期时", "买在分歧时", "交易谚语「买在分歧，卖在一致」，全文多处「分歧」可证；整句匹配防误伤「分化期」", "high"),
    ("快速回风", "快速回封", "打板术语「回封」，风/封音误，后接「可以打板进」", "high"),
    ("弥办", "弥漫", "「亏钱效应弥漫整个市场」，成语音误", "high"),
    # ---- low：只标记不替换 ----
    ("反筹", "反抽", "「老龙头反筹」疑为反抽/反包，无法确证 → 保留原样标记", "low"),
    ("打二把", "打二板", "「打二板」术语，但口语亦可能他义 → 保留标记", "low"),
    ("头马", "筹码", "「头马开始松动」疑为筹码松动，但头马亦可指龙头 → 保留标记", "low"),
    ("分歧转移", "分歧转一致", "上下文「再次进入一致加速期」可推，但非唯一解 → 保留标记", "low"),
)


def main() -> int:
    N.CORRECTION_RULES = tuple(N.CORRECTION_RULES) + BATCH_RULES
    text = SRC.read_text(encoding="utf-8")
    blocks, table_rows = N.parse_batch(text)
    assert len(blocks) == 1, f"期望 1 条视频，实得 {len(blocks)}"
    raw = [N.VideoBlock(blogger=b.blogger, video_key=b.video_key, title=b.title,
                        body=b.body, stats=b.stats, declared_chars=b.declared_chars)
           for b in blocks]
    for b in blocks:
        # 必须显式传 rules：apply_corrections 的默认参数在函数定义时已绑定旧 tuple，
        # 改模块变量 N.CORRECTION_RULES 不会改动默认值（Python 默认参数陷阱）。
        N.apply_corrections(b, rules=N.CORRECTION_RULES)
    safety = N.assert_normalization_safe(raw, blocks)
    per_video = N.render_per_video(blocks, blocks[0].blogger)

    for name, content in per_video.items():
        p = OUT_DIR / name
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)

    report = {
        "source": str(SRC),
        "declared_chars": blocks[0].declared_chars,
        "safety_assertions": safety,
        "batch_rules": [{"noise": a, "canonical": b, "reason": c, "confidence": d}
                        for a, b, c, d in BATCH_RULES],
        "applied": [{"noise": x.noise, "canonical": x.canonical,
                     "count": x.count, "confidence": x.confidence, "reason": x.reason}
                    for x in blocks[0].corrections],
        "flagged_not_replaced": sorted(blocks[0].flagged),
        "per_video_files": sorted(per_video),
        "note": "全局字典未改；本批规则仅在此 wrapper 进程内生效，逐条可审",
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("[ok] applied_rules=", len(blocks[0].corrections))
    print("[ok] flagged=", sorted(blocks[0].flagged))
    print("[ok] safety=", json.dumps(safety, ensure_ascii=False))
    print("[ok] files=", sorted(per_video))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
