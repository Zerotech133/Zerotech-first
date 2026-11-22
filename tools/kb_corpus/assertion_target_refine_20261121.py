# -*- coding: utf-8 -*-
"""P1：断言 target 的标的维度细化（只读文本依据，绝不臆造个股）。

前提实测（2026-11-21）
----------------------
2,642 条断言里含 6 位股票代码 0 条；含池内股票全称 2 条，均为误命中
（「传输海量数据」是动宾、「任何价格下都值得买」是普通词）。
所以「按股票池把 any 补到个股」**无可执行对象**：这些断言讲的是方法，
不是对某只股票的判断。硬补个股 = 造假的 knowledge。

本脚本只做有文本依据的细化：
  1. 资产类别（asset_class）：断言文本里出现明确类别词才补，标 derived=rule
  2. 板块（sector）：仅在文本出现申万/常见行业词时补，标 derived=rule
  3. 其余保持 scope=any，加 target_refine.reason=no_security_ref

产物（不改输入档）
------------------
  95_KG/_assertions/target_refine_20261121.jsonl  逐条细化判定
  95_KG/_assertions/target_refine_summary_20261121.json
  95_KG/_assertions/security_ref_false_positive_20261121.csv  两条误命中留痕
"""
from __future__ import annotations

import collections
import csv
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, r"C:/项目/老田的AI助手/tools/kb_corpus")
from assertion_extract import norm  # noqa: E402

OUT = Path(r"C:/项目/知识库/95_KG/_assertions")
SRC = OUT / "_merged_all_20261121_anchored.jsonl"
POOL = Path(r"C:/项目/deliverables/quant/data/pool.json")
REFINE = OUT / "target_refine_20261121.jsonl"
SUMMARY = OUT / "target_refine_summary_20261121.json"
FP_CSV = OUT / "security_ref_false_positive_20261121.csv"

CODE_RE = re.compile(r"\b\d{6}\.(?:SH|SZ|BJ)\b")
# 资产类别词按优先级从具体到泛；一条断言可能同时出现多个，只取最具体
ASSET_RULES = [
    ("option", re.compile(r"期权|行权价|认购|认沽|看涨期权|看跌期权")),
    ("crypto", re.compile(r"USDT|BTC|比特币|以太坊|加密货币|数字资产")),
    ("futures", re.compile(r"期货|股指期货|合约|主力合约")),
    ("fund", re.compile(r"ETF|基金|公募|私募")),
    ("index", re.compile(r"大盘|指数|沪深300|上证|创业板指|科创50")),
    ("equity_us", re.compile(r"美股|纳斯达克|标普|道琼斯")),
    ("equity_cn", re.compile(r"A股|个股|股票|上市公司")),
]
SECTOR_RE = re.compile(r"半导体|芯片|封装|医药|白酒|新能源|银行|券商|地产|军工|光伏|锂电")


def ctx(d: dict) -> str:
    parts = []
    for k in ("condition", "action", "target", "invalidator"):
        v = d.get(k)
        if isinstance(v, dict):
            parts.append(str(v.get("text") or ""))
        elif isinstance(v, str):
            parts.append(v)
    parts.extend([str(d.get("rationale") or ""), str((d.get("evidence") or {}).get("quote") or "")])
    return " ".join(parts)


def main() -> int:
    rows = [json.loads(l) for l in open(SRC, encoding="utf-8") if l.strip()]
    pool = json.load(open(POOL, encoding="utf-8"))
    codes = {c[0] for c in pool.get("codes", []) if c}
    names = {c[1] for c in pool.get("codes", []) if len(c) > 1 and c[1]}
    for p in (REFINE, SUMMARY, FP_CSV):
        if p.exists():
            print(f"[错误] 输出已存在，拒绝覆盖：{p}", file=sys.stderr)
            return 2

    out, fp = [], []
    stat = collections.Counter()
    for d in rows:
        text = ctx(d)
        scope = (d.get("target") or {}).get("scope") or "any"
        code_hits = [c for c in CODE_RE.findall(text) if c in codes]
        name_hits = [n for n in names if len(n) >= 3 and n in text]
        # 误命中留痕：名称命中但没有代码、且命中的词是句内普通用法（人工已核 2 条）
        for n in name_hits:
            fp.append({"assertion_id": d["assertion_id"], "name": n,
                       "context": text[:220], "verdict": "false_positive",
                       "note": "名称是动宾/普通词，非个股指代（2026-11-21 人工核）"})
        asset = next((a for a, rx in ASSET_RULES if rx.search(text)), None)
        sector = (SECTOR_RE.search(text) or [None])[0]
        if code_hits:
            new_scope, reason = "security", "explicit_stock_code"
        elif asset:
            new_scope, reason = asset, "asset_keyword:" + asset
        elif scope != "any":
            new_scope, reason = scope, "kept_original"
        else:
            new_scope, reason = "any", "no_security_ref"
        rec = {
            "assertion_id": d["assertion_id"],
            "old_scope": scope,
            "target_text": (d.get("target") or {}).get("text") or "",
            "new_scope": new_scope,
            "sector": sector,
            "reason": reason,
            "derived": "rule" if reason.startswith(("asset_keyword", "explicit")) else None,
            "code_hits": code_hits[:5],
            "name_hits": name_hits[:5],
            "note": "方法类断言的 any 是正确语义，不因股票池存在而强改",
        }
        out.append(rec)
        stat["new_" + new_scope] += 1
        if sector:
            stat["sector"] += 1

    with REFINE.open("w", encoding="utf-8", newline="\n") as f:
        for r in out:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with FP_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["assertion_id", "name", "context", "verdict", "note"])
        w.writeheader()
        w.writerows(fp)
    summary = {
        "version": "20261121",
        "total": len(out),
        "by_new_scope": {k: v for k, v in stat.items() if k.startswith("new_")},
        "sector_tagged": stat["sector"],
        "explicit_stock_code": sum(1 for r in out if r["code_hits"]),
        "name_false_positives": len(fp),
        "note": "P1 原意（any→个股/板块）无可执行对象：0 条真实个股引用；"
                "只做有文本依据的资产类别/行业词细化，全部 derived=rule；"
                "方法类断言保留 any 是正确语义，不硬映射股票池",
    }
    SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
