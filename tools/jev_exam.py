# -*- coding: utf-8 -*-
"""tools/jev_exam.py —— JEV-4 双模型对照考卷：复核队列最难样本分发器。

用法：
  python tools/jev_exam.py --build 100        # 从 pending/unreviewed_legacy 抽 100 条建考卷
  python tools/jev_exam.py --export          # 导出待判题目（题面=标题，不附原判读答案）
  python tools/jev_exam.py --submit A <file> # 提交模型 A（马超侧）答卷
  python tools/jev_exam.py --submit B <file> # 提交模型 B（马谡侧）答卷
  python tools/jev_exam.py --compare         # 对照：A vs B vs 原判读，分歧标注

考卷落 agent_platform/data/jev_exam/（JSONL，append-only）；
答卷格式：[{"id": "...", "bias": "bull|bear|neutral", "event_type": "...", "conf": 0.x}, ...]
对照口径：bias 三类一致率 / A-原 / B-原 / A-B 分歧清单（= 双模型调校样本）。
"""
from __future__ import annotations

import argparse
import json
import random
import sqlite3
import sys
import time
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / "news_collector" / "news.db"
EXAM_DIR = Path(__file__).resolve().parents[1] / "agent_platform" / "data" / "jev_exam"


def _db():
    con = sqlite3.connect("file:%s?mode=ro" % DB.as_posix(), uri=True)
    con.row_factory = sqlite3.Row
    return con


def build(n: int, seed: int = 42):
    """抽题：conf 最低（最难）优先，status in (pending, unreviewed_legacy)。"""
    con = _db()
    rows = con.execute(
        "SELECT id, title, conf, bias, stocks, original_jev FROM jev_review_queue "
        "WHERE status IN ('pending','unreviewed_legacy') "
        "ORDER BY conf ASC LIMIT ?", [n]).fetchall()
    EXAM_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    exam = {
        "schema": "jev-exam/v1", "built_at": stamp, "n": len(rows),
        "seed": seed,
        "items": [],
    }
    for r in rows:
        try:
            orig = json.loads(r["original_jev"] or "{}")
        except Exception:  # noqa: BLE001
            orig = {}
        exam["items"].append({
            "id": r["id"],
            "question": r["title"],           # 题面：只有标题
            "answer_key": {  # 阅卷参考：原判读（不发给模型）
                "bias": orig.get("bias") or r["bias"],
                "event_type": orig.get("event_type"),
                "conf": r["conf"],
            },
        })
    out = EXAM_DIR / ("exam_%s.json" % stamp)
    out.write_text(json.dumps(exam, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"ok": True, "exam": str(out), "n": len(rows)}, ensure_ascii=False))
    return 0


def export():
    """导出题面（无答案版）——发双模型的输入。"""
    exams = sorted(EXAM_DIR.glob("exam_*.json"))
    if not exams:
        print(json.dumps({"ok": False, "error": "no_exam"}))
        return 1
    exam = json.loads(exams[-1].read_text(encoding="utf-8"))
    blind = [{"id": i["id"], "question": i["question"]} for i in exam["items"]]
    out = EXAM_DIR / "exam_blind.jsonl"
    out.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in blind),
                   encoding="utf-8")
    print(json.dumps({"ok": True, "export": str(out), "n": len(blind)}, ensure_ascii=False))
    return 0


def submit(side: str, path: str):
    assert side in ("A", "B"), "side must be A(马超) or B(马谡)"
    answers = [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip()]
    out = EXAM_DIR / ("answers_%s.jsonl" % side)
    with out.open("a", encoding="utf-8") as fh:
        for a in answers:
            fh.write(json.dumps(a, ensure_ascii=False) + "\n")
    print(json.dumps({"ok": True, "side": side, "submitted": len(answers)}, ensure_ascii=False))
    return 0


def _load_answers(path: Path) -> dict:
    """容错读取答卷：支持逐行 JSONL 与单行拼接两种落盘形态。"""
    text = path.read_text(encoding="utf-8").strip()
    out = {}
    dec = json.JSONDecoder()
    idx, n = 0, len(text)
    while idx < n:
        while idx < n and text[idx] in " \r\n\t":
            idx += 1
        if idx >= n:
            break
        obj, end = dec.raw_decode(text, idx)
        out[obj["id"]] = obj
        idx = end
    return out


def compare():
    exams = sorted(EXAM_DIR.glob("exam_*.json"))
    exam = json.loads(exams[-1].read_text(encoding="utf-8"))
    key = {i["id"]: i["answer_key"] for i in exam["items"]}
    res = {}
    for side in ("A", "B"):
        f = EXAM_DIR / ("answers_%s.jsonl" % side)
        if not f.exists():
            print(json.dumps({"ok": False, "error": "missing_answers_%s" % side}))
            return 1
        res[side] = _load_answers(f)
    n = agree_ab = agree_a = agree_b = 0
    disputes = []
    for qid, k in key.items():
        a, b = res["A"].get(qid), res["B"].get(qid)
        if not a or not b:
            continue
        n += 1
        same_ab = a.get("bias") == b.get("bias")
        same_a = a.get("bias") == k.get("bias")
        same_b = b.get("bias") == k.get("bias")
        agree_ab += same_ab
        agree_a += same_a
        agree_b += same_b
        if not same_ab:
            disputes.append({"id": qid, "question": next(
                i["question"] for i in exam["items"] if i["id"] == qid),
                "A": a.get("bias"), "B": b.get("bias"),
                "orig": k.get("bias"), "conf_orig": k.get("conf")})
    report = {
        "ok": True, "n": n,
        "agree_AB": round(agree_ab / n, 3) if n else None,
        "agree_A_vs_orig": round(agree_a / n, 3) if n else None,
        "agree_B_vs_orig": round(agree_b / n, 3) if n else None,
        "disputes": disputes[:50],
        "note": "分歧清单=双模型调校样本；agree_*_vs_orig 以原判读为参考非金标准",
    }
    out = EXAM_DIR / "compare_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("ok", "n", "agree_AB",
                                             "agree_A_vs_orig", "agree_B_vs_orig")},
                     ensure_ascii=False))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="JEV 双模型对照考卷")
    ap.add_argument("--build", type=int, metavar="N")
    ap.add_argument("--export", action="store_true")
    ap.add_argument("--submit", nargs=2, metavar=("SIDE", "FILE"))
    ap.add_argument("--compare", action="store_true")
    a = ap.parse_args(argv)
    if a.build:
        return build(a.build)
    if a.export:
        return export()
    if a.submit:
        return submit(a.submit[0], a.submit[1])
    if a.compare:
        return compare()
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
