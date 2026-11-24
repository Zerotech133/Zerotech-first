# -*- coding: utf-8 -*-
"""存量卡回填责任人（2026-11-24）。

30 张卡建于 SLA 功能上线之前，卡片里没有 owner/sla。
按 ref_questions[].target_task → devtask 账本 owner 反推，
以 owner_assigned 事件**追加**进账本（不改历史行）。

用法：
  python -X utf8 tools/backfill_card_owner.py            # dry-run
  python -X utf8 tools/backfill_card_owner.py --apply    # 真写
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import zhuge_challenge as Z  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真写账本（默认 dry-run）")
    ap.add_argument("--ledger", default="", help="账本路径，默认 work/zhuge_challenge/cards.jsonl")
    ap.add_argument("--by", default="DSH-Lead", help="谁做的回填（写进事件留痕）")
    args = ap.parse_args(argv)

    ledger = args.ledger or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "work", "zhuge_challenge", "cards.jsonl")
    if not os.path.isfile(ledger):
        print("账本不存在：%s" % ledger, file=sys.stderr)
        return 2

    cards, events = Z.load_ledger(ledger)
    owners = Z.load_task_owners()
    print("账本：%s" % ledger)
    print("卡片：%d 张 / 事件：%d 条 / 任务账本 owner：%d 个"
          % (len(cards), len(events), len(owners)))

    # 已回填过的 card_id（幂等）
    done = {e.get("card_id") for e in events if e.get("event") == "owner_assigned"}

    todo, skipped = [], []
    for cid, card in sorted(cards.items()):
        if cid in done:
            skipped.append((cid, "已回填"))
            continue
        if card.get("owner"):
            skipped.append((cid, "卡内已有 owner=%s" % card["owner"]))
            continue
        sla = Z.card_sla(card, owners=owners)
        owner = sla.get("owner")
        if not owner or owner in Z.UNOWNED_TOKENS:
            skipped.append((cid, "解析不到责任人（%s）" % owner))
            continue
        todo.append({
            "event": "owner_assigned",
            "card_id": cid,
            "at": Z.now_iso(),
            "owner": owner,
            "owners_all": sla.get("owners_all"),
            "basis": "ref_questions[].target_task → devtask 账本 owner（回填，非新增判定）",
            "by": args.by,
            "backfill": True,
        })

    print("\n=== 待回填 %d 张 ===" % len(todo))
    for ev in todo:
        print("  %-22s → %-28s 依据 %s" % (
            ev["card_id"], ev["owner"],
            ",".join(ev.get("owners_all") or [])[:40]))

    print("\n=== 跳过 %d 张 ===" % len(skipped))
    dist = Counter(reason.split("（")[0] for _cid, reason in skipped)
    for r, n in dist.most_common():
        print("  %-30s %d" % (r, n))
    for cid, reason in skipped[:8]:
        print("    %-22s %s" % (cid, reason))

    if not todo:
        print("\n无需回填")
        return 0

    if not args.apply:
        print("\n[dry-run] 未写账本。加 --apply 真写。")
        return 0

    Z.append_events(ledger, todo)
    print("\n已追加 %d 条 owner_assigned 事件" % len(todo))

    # 回读校验
    cards2, events2 = Z.load_ledger(ledger)
    have = sum(1 for c in cards2.values() if c.get("owner"))
    print("回读：事件 %d → %d；带 owner 的卡 %d / %d"
          % (len(events), len(events2), have, len(cards2)))
    dist2 = Counter(
        "UNOWNED" if str(c.get("owner") or "").startswith("UNOWNED") else "有主"
        for c in cards2.values())
    print("责任人分布：", dict(dist2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
