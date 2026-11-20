"""席位批次卡生成器（A 起步 · 唤醒治理 · A0 令 2026-11-21 03:3x）。

背景（台账 §85 动力系统盘点）：军情司 12 席中 9 席零回执——席位不是常驻进程，
是"会话不被打开就不存在的人"。本工具把零回执席位的待办工单清点成**批次卡**：
老田开谁的工作会话，就把谁的卡贴进去（会话开场第一件事=清 inbox 的具体化）。

用法：
  python tools/seat_batch_cards.py            # 生成全部批次卡（打印+落盘）
  python tools/seat_batch_cards.py --seat KGMAP1   # 只看一席

产物：agent_platform/data/seat_batch_cards/<SEAT>_<date>.md
纪律：只读 inbox/pending_seat（不消费、不改状态）；卡是视图不是工单。
"""
import argparse
import json
import sys
import time
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1] / "agent_platform"
STORE = PLATFORM / "bridge_inbox"
OUT = PLATFORM / "data" / "seat_batch_cards"

# 军情司零回执九席（§85 盘点口径；马良/马谡活跃不列，主官本席自持）
SEATS = ["MAJUN1", "MADAI1", "KGMAP1", "LINEAGE1", "BEACON1",
         "MANCHONG1", "TDX1", "WORDC1", "XQ1"]


def _fmt_age(hours: float) -> str:
    if hours < 24:
        return "%dh" % round(hours)
    return "%dd" % round(hours / 24)


def build_card(seat: str, now: float) -> dict:
    rows = []
    for f in (STORE / "inbox").glob("*.json"):
        try:
            o = json.loads(f.read_bytes())
        except Exception:
            continue
        p = o.get("payload") or {}
        if p.get("target") != seat:
            continue
        rows.append({
            "age_h": (now - f.stat().st_mtime) / 3600,
            "title": str(p.get("title") or "")[:60],
            "mid": o.get("id") or f.stem,
            "kind": p.get("origin_kind") or o.get("kind") or "",
        })
    rows.sort(key=lambda r: -r["age_h"])
    return {"seat": seat, "items": rows}


def render(card: dict) -> str:
    seat = card["seat"]
    L = ["# 席位批次卡 · %s（%s）" % (seat, time.strftime("%Y-%m-%d %H:%M"))]
    L.append("")
    L.append("> 唤醒治理（台账 §85）：本卡=你名下全部待回执工单。会话已开，第一件事=逐件处理：")
    L.append("> 能做的做完回执；做不了的写明阻塞原因回执；纯通知件直接 ACK。")
    L.append("> 24h 未回执将升级推 A0（digest 超时分支）。")
    L.append("")
    items = card["items"]
    if not items:
        L.append("（无待办——工单箱干净）")
    else:
        L.append("| # | 工龄 | 标题 | 信件ID |")
        L.append("|---|---|---|---|")
        for i, r in enumerate(items, 1):
            L.append("| %d | %s | %s | `%s` |" % (i, _fmt_age(r["age_h"]), r["title"], r["mid"]))
        L.append("")
        act = [r for r in items if r["kind"] in ("task_request",)]
        if act:
            L.append("**需实质动作 %d 件**（其余为通知/同步件，ACK 即可）" % len(act))
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seat", default=None, help="只出一席的卡")
    a = ap.parse_args(argv)
    now = time.time()
    seats = [a.seat] if a.seat else SEATS
    OUT.mkdir(parents=True, exist_ok=True)
    total = 0
    for seat in seats:
        card = build_card(seat, now)
        text = render(card)
        out = OUT / ("%s_%s.md" % (seat, time.strftime("%Y%m%d")))
        out.write_text(text, encoding="utf-8")
        total += len(card["items"])
        print("%-10s %2d 件 -> %s" % (seat, len(card["items"]), out.name))
    print("TOTAL %d 件 / %d 席" % (total, len(seats)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
