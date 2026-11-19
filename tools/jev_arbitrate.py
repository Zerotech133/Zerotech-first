# -*- coding: utf-8 -*-
"""tools/jev_arbitrate.py —— 分歧仲裁环：评审写回 review 字段的读写通道。

用法：
  python tools/jev_arbitrate.py --list              # 列 32 条待裁分歧（编号+题面）
  python tools/jev_arbitrate.py --write 3 A_correct "降级触发利空，A 对"  --by 马超
  python tools/jev_arbitrate.py --write 5 third_party "双方都错，应 bull"  --by 马谡
  python tools/jev_arbitrate.py --stat              # 裁决进度与分布

裁决枚举：A_correct / B_correct / orig_correct / third_party（全错第三答案）。
落盘：dispute_review_packet.json 内每条 disputes_for_review[i].review 字段
      {verdict, note, by, at}；--stat 汇总全/待裁数与分歧模式。
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

PKT = Path(__file__).resolve().parents[1] / "agent_platform" / "data" / "jev_exam" / "dispute_review_packet.json"
VERDICTS = ("A_correct", "B_correct", "orig_correct", "third_party")


def _load():
    return json.loads(PKT.read_text(encoding="utf-8"))


def _save(p):
    PKT.write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")


def do_list():
    p = _load()
    for i, d in enumerate(p["disputes_for_review"]):
        rv = (d.get("review") or {})
        mark = "[%s]" % rv.get("verdict", "待裁") if rv else "[待裁]"
        print("%2d %s A=%s B=%s 原=%s | %s" % (
            i, mark, d.get("A"), d.get("B"), d.get("orig"),
            (d.get("question") or "")[:38]))


def do_write(idx: int, verdict: str, note: str, by: str):
    assert verdict in VERDICTS, "verdict must in %s" % "/".join(VERDICTS)
    p = _load()
    d = p["disputes_for_review"][idx]
    d["review"] = {"verdict": verdict, "note": note, "by": by,
                   "at": time.strftime("%Y-%m-%d %H:%M")}
    _save(p)
    print(json.dumps({"ok": True, "idx": idx, "verdict": verdict,
                      "by": by}, ensure_ascii=False))


def do_stat():
    p = _load()
    from collections import Counter
    c = Counter()
    pending = done = 0
    for d in p["disputes_for_review"]:
        rv = d.get("review")
        if rv:
            done += 1
            c[rv["verdict"]] += 1
        else:
            pending += 1
    print(json.dumps({
        "ok": True, "total": len(p["disputes_for_review"]),
        "done": done, "pending": pending,
        "verdicts": dict(c),
        "reviewers": sorted({d["review"]["by"] for d in p["disputes_for_review"]
                             if d.get("review")}),
    }, ensure_ascii=False, indent=1))


def main(argv=None):
    ap = argparse.ArgumentParser(description="JEV 分歧仲裁通道")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--write", nargs=4, metavar=("IDX", "VERDICT", "NOTE", "BY前须--by"))
    ap.add_argument("--verdict", help="配合 --write：A_correct/B_correct/orig_correct/third_party")
    ap.add_argument("--note", help="裁决理由")
    ap.add_argument("--by", help="裁决人（席位名）")
    ap.add_argument("--idx", type=int, help="分歧序号")
    ap.add_argument("--stat", action="store_true")
    a = ap.parse_args(argv)
    if a.list:
        return do_list()
    if a.stat:
        return do_stat()
    if a.idx is not None and a.verdict:
        return do_write(a.idx, a.verdict, a.note or "", a.by or "unknown")
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
