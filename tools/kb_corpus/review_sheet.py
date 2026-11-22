# -*- coding: utf-8 -*-
"""知识单元人工复核表生成器：随机抽样 N 条，附原页文本摘录，供人工对照。

★ 2026-11-20 接线：从源头按 kb_domain 过滤研报层。
  过去 _ingest_reports（463 条宏观/产业研报）会和书籍单元一起进复核批，
  靠人看 macro_research_manifest 清单手工排除——这就是"每批都要手工挑噪声"的来源。
  现在生成器自身调用 unit_classify.kb_domain(source, claim)，研报整层不进 pool；
  只在显式传 --include-macro 时才保留（用于专门复核研报层本身）。
  v2.1 词表只影响锚点判定，研报按来源定域，不受词表扩词影响。

用法：python tools/kb_corpus/review_sheet.py [--n 20] [--seed 20261101]
      python tools/kb_corpus/review_sheet.py --include-macro --suffix macro_only
产出：
  C:/项目/知识库/80_复核/review_YYYYMMDD.md（表格：卡号/出处/claim/原文摘录/结论勾选）
  C:/项目/知识库/80_复核/review_YYYYMMDD.json（结构化，verdict 字段留空待填）
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(r"C:\项目\老田的AI助手")
# source 标签必须与 unit_classify.SOURCE_DOMAIN_OVERRIDE 的键一致，否则研报层过滤会静默失效。
ROOTS = [("书籍", Path(r"C:/项目/PDF/_ingest")),
         ("研报", Path(r"C:/项目/PDF/_ingest_reports"))]
OUT_DIR = Path(r"C:/项目/知识库/80_复核")

sys.path.insert(0, str(Path(__file__).resolve().parent))
from unit_classify import kb_domain  # noqa: E402


def _check_roots() -> None:
    """改 ROOTS 标签时，研报层必须仍能命中来源覆盖规则；否则宁可报错，不要静默放进来。"""
    kd, _ = kb_domain("研报", "任意文本")
    if kd != "macro_research":
        raise RuntimeError(f"研报来源覆盖失效：kb_domain('研报') → {kd}，复核表无法隔离研报层")



def page_text(d: Path, start: int, end: int, limit: int = 600) -> str:
    txt = d / "ocr.txt"
    if txt.exists():
        pages = {}
        cur, buf = 0, []
        for line in txt.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^=== 第(\d+)页 ===$", line.strip())
            if m:
                if cur:
                    pages[cur] = "\n".join(buf)
                cur, buf = int(m.group(1)), []
            elif cur:
                buf.append(line)
        if cur:
            pages[cur] = "\n".join(buf)
        s = "\n".join(pages.get(p, "") for p in range(start, min(end, start + 3) + 1))
        return re.sub(r"\s+", " ", s)[:limit]
    lay = d / "layout.jsonl"
    if lay.exists():
        parts = []
        for line in lay.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            if start <= int(rec.get("page") or 0) <= end:
                parts += [str(b.get("text") or "") for b in (rec.get("blocks") or [])]
        return re.sub(r"\s+", " ", " ".join(parts))[:limit]
    return ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=20261101)
    ap.add_argument("--include-macro", action="store_true",
                    help="显式保留研报层（默认按 kb_domain 从源头排除）")
    ap.add_argument("--suffix", default="", help="输出文件名后缀；目标已存在时必须给，拒绝覆盖")
    args = ap.parse_args(argv)
    _check_roots()
    pool = []
    excluded_macro = 0
    for label, root in ROOTS:
        if not root.exists():
            continue
        for d in sorted(p for p in root.glob("*") if p.is_dir()):
            ku = d / "knowledge_units.jsonl"
            if not ku.exists():
                continue
            for line in ku.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    u = json.loads(line)
                except Exception:  # noqa: BLE001
                    continue
                kd, why = kb_domain(label, str(u.get("claim") or ""))
                if kd == "macro_research" and not args.include_macro:
                    excluded_macro += 1
                    continue
                u["_dir"] = str(d)
                u["_source"] = label
                u["_kb_domain"] = kd
                u["_domain_reason"] = why
                pool.append(u)
    if not pool:
        print("no units", flush=True)
        return 1
    random.seed(args.seed)
    sample = random.sample(pool, min(args.n, len(pool)))
    items = []
    for i, u in enumerate(sample, 1):
        d = Path(u["_dir"])
        start = int(u.get("page_start") or 0)
        end = int(u.get("page_end") or start)
        items.append({"no": i, "book": u.get("book") or d.name, "chapter": u.get("chapter", ""),
                      "pages": [start, end], "concept": u.get("concept", ""),
                      "claim": u.get("claim", ""), "evidence": u.get("evidence", ""),
                      "source": u.get("_source", ""), "kb_domain": u.get("_kb_domain", ""),
                      "source_excerpt": page_text(d, start, end),
                      "verdict": "", "note": ""})
    stamp = datetime.now().strftime("%Y%m%d") + (f"_{args.suffix}" if args.suffix else "")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    md_path = OUT_DIR / f"review_{stamp}.md"
    json_path = OUT_DIR / f"review_{stamp}.json"
    if md_path.exists() or json_path.exists():
        print(f"[错误] 目标已存在，拒绝覆盖：{md_path} / {json_path}\n"
              "       请换 --suffix（例如 --suffix v2）。", file=sys.stderr)
        return 2
    md = [f"# 知识单元人工复核表 {stamp}（{len(items)} 条）", "",
          f"> 源头过滤：kb_domain 排除研报层 **{excluded_macro}** 条"
          + ("（本次显式 --include-macro，未排除）" if args.include_macro else "")
          + f"；可抽样总体 {len(pool)} 条。", "",
          "> 复核方法：对照「原文摘录」判断 claim 是否有据；判定填 `通过`/`需修正`/`不成立`；发现错误请在「备注」写明。", "",
          "| # | 出处 | 概念 | 断言（claim） | 原文摘录 | 判定 | 备注 |",
          "|---|---|---|---|---|---|---|"]
    for it in items:
        esc = lambda s: str(s).replace("|", "\\|").replace("\n", " ")[:300]
        md.append(f"| {it['no']} | {esc(it['book'])} · {esc(it['chapter'])} p{it['pages'][0]}-{it['pages'][1]} "
                  f"| {esc(it['concept'])} | {esc(it['claim'])} | {esc(it['source_excerpt'])} | ☐通过 ☐需修正 ☐不成立 |  |")
    p = md_path
    p.write_text("\n".join(md), encoding="utf-8")
    json_path.write_text(
        json.dumps({"generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "seed": args.seed, "total_pool": len(pool),
                    "excluded_macro_research": excluded_macro,
                    "include_macro": bool(args.include_macro),
                    "filter_rule": "unit_classify.kb_domain(source, claim) != macro_research",
                    "items": items}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"复核表 {p} | 抽样 {len(items)}/{len(pool)} | 源头排除研报 {excluded_macro} 条", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
