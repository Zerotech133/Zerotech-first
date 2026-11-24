# -*- coding: utf-8 -*-
"""push_capture_drafts.py — 把逾期质询卡催办汇总推给主公（2026-11-24）。

为什么要单独一个脚本：
`work/console/drafts/capture_drafts_*.md` 是按责任人分好组的 175 条草稿，
但 `push_targets` 只登记了两个收件人（个人 open_id + 内部测试群），
**没有 14 个责任人的 open_id**，所以无法按人分发。

因此本脚本的定位是：给主公发一份**督办汇总**，他决定转给谁。
逐人分发要么补 push_targets 映射，要么走群——两者都需要人拍板。

边界：
- 默认 dry-run，`--send` 才真发；
- 发送后把 latest.json 的 sent 置 true（只改这个标记，不动账本）；
- 不伪造送达：SEND_FAIL 就如实报，不改 sent。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LATEST = os.path.join(REPO, "work", "console", "drafts", "latest.json")


def now():
    return datetime.now(BEIJING)


def load():
    if not os.path.isfile(LATEST):
        raise SystemExit("找不到草稿：%s（先跑 tools/build_capture_drafts.py）" % LATEST)
    with open(LATEST, encoding="utf-8") as fh:
        return json.load(fh)


def build_text(d):
    owners = []
    for o, ts in (d.get("groups") or {}).items():
        ts = ts or []
        rounds = sum((t.get("rounds") or 0) for t in ts)
        mx = max([(t.get("max_overdue") or 0) for t in ts] or [0])
        owners.append((o, len(ts), rounds, mx))
    owners.sort(key=lambda x: -x[3])
    top = owners[:8]
    lines = [
        "【逾期质询卡督办】%s" % now().strftime("%m-%d %H:%M"),
        "",
        "%d 个责任人 / %d 个任务 / %d 条问题超期未答"
        % (d.get("owners") or 0, d.get("tasks") or 0, d.get("total_rows") or 0),
        "",
        "按超期天数：",
    ]
    for o, nt, rounds, mx in top:
        lines.append("· %-14s %d 任务 / %d 轮 / +%.1f 天" % (o, nt, rounds, mx))
    if len(owners) > len(top):
        lines.append("· …另 %d 个责任人" % (len(owners) - len(top)))
    lines += [
        "",
        "说明：",
        "1) 每条都要「已完成/未完成 + 原因 + 下一步 + 完成日期」，缺一不算答复；",
        "2) 已按责任人分好组的完整草稿在：",
        "   work\\console\\drafts\\ 下最新的 capture_drafts_*.md；",
        "3) 本消息只是汇总，未逐人发送（系统里没有责任人 open_id 映射）。",
        "",
        "状态：draft · 由你决定转给谁",
    ]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true", help="真实发送（默认 dry-run）")
    ap.add_argument("--to", default="个人", help="push_targets 里的收件人名（默认 个人）")
    args = ap.parse_args(argv)

    d = load()
    text = build_text(d)
    print("===== 消息正文（%d 字）=====" % len(text))
    print(text)
    print("===== 结束 =====")

    if not args.send:
        print("\n[dry-run] 未发送。加 --send 才发。")
        return 0

    news = os.path.join(REPO, "news_collector")
    if news not in sys.path:
        sys.path.insert(0, news)
    import push_targets
    from send_feishu import send_content_to

    rid = push_targets.target_id(args.to)
    if not rid:
        print("[FAIL] 收件人 %r 不在 push_targets" % args.to)
        return 2
    ok = send_content_to(rid, "open_id", text, "text", kind="zhuge:capture_drafts")
    print("\n发送结果：", "SEND_OK" if ok else "SEND_FAIL")
    if ok:
        d["sent"] = True
        d["sent_at"] = now().isoformat(timespec="seconds")
        d["sent_to"] = args.to
        with open(LATEST, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False, indent=1)
        # B：发送记录另存追加式日志——重生成 latest.json 会重置 sent，
        # 但历史发送事实不能丢（否则界面永远显示「从未发送」）
        log = os.path.join(os.path.dirname(LATEST), "sent_log.jsonl")
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "sent_at": d["sent_at"], "to": args.to,
                "owners": d.get("owners"), "tasks": d.get("tasks"),
                "rows": d.get("total_rows"), "md": d.get("md"),
                "text_chars": len(text),
            }, ensure_ascii=False) + chr(10))
        print("latest.json sent=true（sent_at=%s to=%s）；sent_log 已追加" % (d["sent_at"], args.to))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
