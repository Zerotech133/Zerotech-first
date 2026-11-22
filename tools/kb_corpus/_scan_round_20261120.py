# -*- coding: utf-8 -*-
r"""全库抽样扫描：按 10% 目标分批推进，每轮产一张待复核 CSV（2026-11-20）。

口径（必须写清，否则轮次之间对不上）
------------------------------------
  db    模式（旧台账）：00_数据仓/learning.db 的 fact_learning_unit(2310) + fact_learning_card(241) = 2551，
         10% ⇒ 255 条，round 1-5 已扫完。
  units 模式（2026-11-20 确认的新分母）：30_知识单元/*_units_effective.jsonl = 19,738 条，
         10% ⇒ 1,974 条。★ 不接管旧台账的 done=255：那是 db 口径的游标，
         接到 units 上等于把"老口径已完成"冒充"新口径已完成"。两本台账并存，各自可追溯。
  取法   = 按 sha1(id) 排序取 offset，游标由各自台账 done 决定 —— 同一批 id 不会重复扫
           （不用 random：随机抽样无法回答"这条扫过没有"，也没法续跑）

判定只有三档，机器给建议、人给结论：
  keep    机器判为金融域且无 CTA → 建议保留
  drop    机器判为非金融域      → 建议剥离（reason=off_domain）
  cta     机器判为金融域但含 CTA → 建议保留正文、标 CTA（reason=cta）

★ 机器这列是"建议"，不是结论。上一轮的教训：tier3 复核 6854 条里 100 条 reject，
  64 条 off_domain —— 说明人工判的和机器判的不是一回事，台账必须留 verdict_manual。

用法：
  python tools/kb_corpus/_scan_round_20261120.py --round 1
  python tools/kb_corpus/_scan_round_20261120.py --round 1 --size 51 --write
  python tools/kb_corpus/_scan_round_20261120.py --round 6 --population units --write
"""
from __future__ import annotations

import argparse
import csv
import io
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

KB = Path(r"C:\项目\知识库")
DB = KB / "00_数据仓" / "learning.db"
UNIT_DIR = KB / "30_知识单元"
OUT_DIR = KB / "80_复核"
LEDGER = OUT_DIR / "scan_ledger_20261120.json"
LEDGER_UNITS = OUT_DIR / "scan_ledger_units_20261120.json"
TARGET_RATE = 0.10
SIZE_DEFAULT = 51

sys.path.insert(0, str(Path(__file__).resolve().parent))
from unit_classify import anchor_stats, is_finance_anchored  # noqa: E402


def population(mode: str = "db") -> list:
    """返回 [(kind, id, project, text)]，按 sha1(id) 排序。

    ★ 不能按 id 升序取：unit_id 前缀是项目名，`learn_laomu_notes_*` 排在最前，
      第 1 轮曾 51 条 100% 落在同一项目——那不是"全库 10%"，是"老木笔记 18%"。
      按哈希排序既确定、又能跨项目混抽，且 offset 续跑仍成立（同一 id 永远同一位置）。
    """
    if mode == "units":
        rows = []
        for p in sorted(UNIT_DIR.glob("*_units_effective.jsonl")):
            proj = p.name.replace("_units_effective.jsonl", "")
            with io.open(p, encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    r = json.loads(line)
                    rows.append(("unit", str(r.get("unit_id") or ""),
                                 str(r.get("project_id") or proj), r.get("claim") or ""))
        ids = [r[1] for r in rows]
        if len(set(ids)) != len(ids):
            raise ValueError("units 模式存在重复 unit_id，哈希游标会错位，先修数据")
        rows.sort(key=lambda r: hashlib.sha1(r[1].encode("utf-8")).hexdigest())
        return rows

    con = sqlite3.connect("file:" + str(DB).replace("\\", "/") + "?mode=ro", uri=True)
    rows = []
    for uid, pid, claim in con.execute(
            "select unit_id, project_id, claim from fact_learning_unit"):
        rows.append(("unit", uid, pid or "", claim or ""))
    for cid, pid, q, a in con.execute(
            "select card_id, project_id, q, a from fact_learning_card"):
        rows.append(("card", cid, pid or "", "%s %s" % (q or "", a or "")))
    con.close()
    rows.sort(key=lambda r: hashlib.sha1(r[1].encode("utf-8")).hexdigest())
    return rows


def load_ledger(path: Path) -> dict:
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"target_rate": TARGET_RATE, "rounds": [], "done": 0}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--round", type=int, required=True)
    ap.add_argument("--size", type=int, default=SIZE_DEFAULT)
    ap.add_argument("--population", choices=("db", "units"), default="db",
                    help="db=旧 learning.db 口径(2551)；units=单元档全量(19738，2026-11-20 确认)")
    ap.add_argument("--ledger", default=None, help="台账路径；缺省按 population 选")
    ap.add_argument("--write", action="store_true", help="落 CSV 与台账")
    args = ap.parse_args(argv)

    rows = population(args.population)
    ledger_path = Path(args.ledger) if args.ledger else (LEDGER_UNITS if args.population == "units" else LEDGER)
    total = len(rows)
    target = int(round(total * TARGET_RATE))
    ledger = load_ledger(ledger_path)
    if args.population == "units" and "population_source" not in ledger:
        ledger["population_source"] = "30_知识单元/*_units_effective.jsonl"
        ledger["legacy_db_ledger"] = {
            "file": LEDGER.name, "population": 2551, "target": 255, "done": 255,
            "note": "db 口径的 255 条已扫完，不与 units 口径共用游标",
        }

    start = ledger["done"]
    end = min(start + args.size, total)
    if start >= total:
        print(f"已扫完：{start}/{total}")
        return 0
    block = rows[start:end]

    out, stat = [], {"keep": 0, "drop": 0, "cta": 0}
    for i, (kind, rid, pid, text) in enumerate(block, start + 1):
        st = anchor_stats(text, "v2.1")
        fin = is_finance_anchored(text, st, "v2.1")
        if not fin:
            verdict, reason = "drop", "off_domain"
        elif st["cta_hit"]:
            verdict, reason = "cta", "cta"
        else:
            verdict, reason = "keep", ""
        stat[verdict] += 1
        out.append({
            "seq": i, "kind": kind, "id": rid, "project": pid,
            "claim_head": text[:100].replace("\n", " "),
            "anchor_score": st["anchor_score"],
            "anchor_strong": st["anchor_strong"],
            "suggested": verdict, "reason": reason,
            "rule_version": "v2.1", "wordlist_version": "v2.1",
            "verdict_manual": "", "note": "",
        })

    print(f"[{args.population}] 全库 {total} 条 / 10% 目标 {target} 条 / "
          f"台账 {ledger_path.name} 已完成 {start} 条（规则 v2.1）")
    print(f"本轮第 {args.round} 轮：取 {len(out)} 条（seq {start+1}-{end}）")
    print(f"机器建议：keep {stat['keep']} / drop {stat['drop']} / cta {stat['cta']}")

    if args.write:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        csv_path = OUT_DIR / (
            f"scan_units_round{args.round}_20261120.csv" if args.population == "units"
            else f"scan_round{args.round}_20261120.csv")
        with io.open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
            w.writeheader()
            w.writerows(out)
        ledger["rounds"].append({
            "round": args.round, "size": len(out), "seq_from": start + 1,
            "seq_to": end, "csv": csv_path.name,
            "population_mode": args.population, "rule_version": "v2.1",
            "machine": stat,
        })
        ledger["done"] = end
        ledger["population"] = total
        ledger["target"] = target
        ledger["remaining"] = max(0, target - end)
        ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"→ {csv_path}")
        print(f"→ {ledger_path}（已完成 {end}/{target}，还差 {max(0, target-end)} 条）")
    else:
        print("（干跑：加 --write 落 CSV 与台账）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
