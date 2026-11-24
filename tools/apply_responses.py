# -*- coding: utf-8 -*-
"""apply_responses.py — 把答复批量回填到质询卡账本（2026-11-24）。

用途：`work/console/drafts/by_owner/*.md` 转给人之后，对方填完「答：」回传，
把答复整理成 responses.json，本脚本批量走 `respond` + `close`。

输入格式（responses.json）：
[
  {"card_id": "ZQ-20261027-01", "by": "GUANYU",
   "note": "已完成：X；原因：…；下一步：…；完成日期：2026-11-30",
   "outcome": "accepted"},
  ...
]

约束（照 tools/zhuge_challenge.py 的状态机，不得绕过）：
- respond 只能 open → answered；close 只能 answered → closed
- 同一 card 重复 respond（同 by+note）会被幂等挡掉，不会重复记账
- outcome 只接受 accepted / rejected；"未整改"也记 accepted（问题已答复），
  真正的未通过要写 rejected 并在 note 里说清

用法：
  python -X utf8 tools/apply_responses.py --file responses.json --dry-run
  python -X utf8 tools/apply_responses.py --file responses.json
  python -X utf8 tools/apply_responses.py --template      # 生成空模板
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(REPO, "tools", "zhuge_challenge.py")
PY = sys.executable or "python"


def run_cli(*args):
    r = subprocess.run([PY, "-X", "utf8", TOOL] + list(args) + ["--json"],
                       cwd=REPO, capture_output=True, text=True,
                       encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL)
    out = (r.stdout or "").strip()
    try:
        payload = json.loads(out.splitlines()[-1]) if out else {}
    except json.JSONDecodeError:
        payload = {"raw": out[:400]}
    return r.returncode, payload


def template():
    cards_path = os.path.join(REPO, "work", "zhuge_challenge", "cards.jsonl")
    rows = []
    if os.path.isfile(cards_path):
        for line in open(cards_path, encoding="utf-8", errors="replace"):
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("event") == "created" and isinstance(ev.get("card"), dict):
                c = ev["card"]
                if c.get("status") == "open":
                    rows.append({
                        "card_id": c.get("card_id"),
                        "by": "",
                        "note": "已完成：…；原因：…；下一步：…；完成日期：YYYY-MM-DD",
                        "outcome": "accepted",
                    })
    print(json.dumps(rows, ensure_ascii=False, indent=1))
    print("\n# 共 %d 张待答复的卡。填 by / note 后存成 responses.json 再跑 --file。" % len(rows),
          file=sys.stderr)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default="", help="responses.json 路径")
    ap.add_argument("--dry-run", action="store_true", help="只校验不写")
    ap.add_argument("--template", action="store_true", help="输出空模板到 stdout")
    ap.add_argument("--no-close", action="store_true", help="只 respond，不 close")
    args = ap.parse_args(argv)

    if args.template:
        template()
        return 0

    if not args.file or not os.path.isfile(args.file):
        print("缺少 --file 或文件不存在：%r" % args.file, file=sys.stderr)
        return 2
    rows = json.load(open(args.file, encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        print("responses.json 必须是非空数组", file=sys.stderr)
        return 2

    ok = bad = 0
    for i, r in enumerate(rows, 1):
        cid = str(r.get("card_id") or "").strip()
        by = str(r.get("by") or "").strip()
        note = str(r.get("note") or "").strip()
        outcome = str(r.get("outcome") or "accepted").strip()
        if not cid or not by or not note:
            print("[%02d] SKIP：缺 card_id/by/note" % i)
            bad += 1
            continue
        if outcome not in ("accepted", "rejected"):
            print("[%02d] SKIP：outcome 非法 %r" % (i, outcome))
            bad += 1
            continue

        base = ["--card-id", cid, "--by", by]
        rc1, p1 = run_cli("respond", *(base + ["--note", note, "--verdict", "respond"]),
                          *(["--dry-run"] if args.dry_run else []))
        state1 = ("dup" if p1.get("duplicate")
                  else "planned" if p1.get("dry_run")
                  else "written" if p1.get("written")
                  else p1.get("error", {}).get("code", "?"))
        print("[%02d] respond %-18s rc=%s %s" % (i, cid, rc1, state1))
        if rc1 != 0:
            bad += 1
            continue

        if args.no_close:
            ok += 1
            continue

        rc2, p2 = run_cli("close", *(base + ["--outcome", outcome, "--note", note]),
                          *(["--dry-run"] if args.dry_run else []))
        code2 = p2.get("error", {}).get("code")
        state2 = ("dup" if p2.get("duplicate")
                  else "planned" if p2.get("dry_run")
                  else "written" if p2.get("written")
                  else code2 or "?")
        if args.dry_run and rc2 != 0 and code2 == "illegal_transition":
            print("      close   %-18s rc=%s （dry-run 预期：respond 未真写，卡仍 open）" % (cid, rc2))
            ok += 1
        else:
            print("      close   %-18s rc=%s %s" % (cid, rc2, state2))
            if rc2 == 0:
                ok += 1
            else:
                bad += 1

    print("\n完成：成功 %d / 失败 %d %s" % (ok, bad, "（dry-run，未写账本）" if args.dry_run else ""))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
