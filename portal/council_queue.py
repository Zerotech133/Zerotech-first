# -*- coding: utf-8 -*-
"""议事队列：分级 + 攒批 + 到点一起开（2026-11-22）。

用户要的：「不是一有事就开会，而是好几个事儿汇聚在一起，再来完成一次探讨」。

四级分类：
  P0 立即   —— 资金/安全/不可逆。立刻开，不受静默窗限制。
  P1 当日   —— 影响本日生产。**攒到每日固定时段**一起开（默认 09:30 / 15:30）。
  P2 周会   —— 影响本周计划。攒到每周一 10:00。
  P3 月会   —— 战略级。攒到每月 1 日 10:00。

队列落盘：work/council_queue.jsonl（一行一个议题）
到点后由 flush_level() 取出该级别的全部议题，交给 council_v2 逐个开。

用法：
  python council_queue.py --add --chat <id> --topic "议题" --level P1 [--deadline 2026-11-22T15:30]
  python council_queue.py --list [--level P1]
  python council_queue.py --due              # 列出当前该开的（按时间窗）
  python council_queue.py --flush --level P1 # 把该级别的到期议题打包开
"""
import io
import json
import os
import sys
from datetime import datetime, timedelta

WORK = r"C:\aios\portal\work"
QUEUE = os.path.join(WORK, "council_queue.jsonl")

# 四级定义：级别 → (默认时段, 最迟延迟)
LEVELS = {
    "P0": {"name": "立即", "slots": [], "max_delay_min": 0,
           "desc": "资金/安全/不可逆 —— 立刻开"},
    "P1": {"name": "当日", "slots": ["09:30", "15:30"], "max_delay_min": 480,
           "desc": "影响本日生产 —— 攒到固定时段"},
    "P2": {"name": "周会", "slots": [], "weekday": 0, "hour": 10,
           "desc": "影响本周计划 —— 每周一 10:00"},
    "P3": {"name": "月会", "slots": [], "day": 1, "hour": 10,
           "desc": "战略级 —— 每月 1 日 10:00"},
}

DEFAULT_LEVEL = "P1"


def read_all():
    out = []
    try:
        for line in io.open(QUEUE, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    return out


def write_all(items):
    os.makedirs(WORK, exist_ok=True)
    with io.open(QUEUE, "w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")


def next_slot(level, now=None):
    """算某级别的下一个开会议时刻。"""
    now = now or datetime.now()
    lv = LEVELS.get(level, LEVELS[DEFAULT_LEVEL])

    if level == "P0":
        return now                      # 立即

    if level == "P1":
        # 当天的下一个时段；都过了就明天 09:30
        for s in lv["slots"]:
            hh, mm = map(int, s.split(":"))
            t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if t > now:
                return t
        hh, mm = map(int, lv["slots"][0].split(":"))
        return (now + timedelta(days=1)).replace(
            hour=hh, minute=mm, second=0, microsecond=0)

    if level == "P2":
        # 下一个周一 10:00
        days = (lv["weekday"] - now.weekday()) % 7
        t = (now + timedelta(days=days)).replace(
            hour=lv["hour"], minute=0, second=0, microsecond=0)
        if t <= now:
            t += timedelta(days=7)
        return t

    if level == "P3":
        # 下一个 1 日 10:00
        y, m = now.year, now.month
        t = now.replace(day=lv["day"], hour=lv["hour"], minute=0, second=0, microsecond=0)
        if t <= now:
            m += 1
            if m > 12:
                m = 1
                y += 1
            t = t.replace(year=y, month=m)
        return t

    return now


def add(chat_id, topic, level=DEFAULT_LEVEL, proposer="", deadline=None):
    """入队。返回议题记录。"""
    level = str(level or DEFAULT_LEVEL).upper()
    if level not in LEVELS:
        raise ValueError("level 必须是 P0/P1/P2/P3")
    slot = deadline or next_slot(level).isoformat(timespec="minutes")
    rec = {
        "id": "cq-%s-%s" % (level, datetime.now().strftime("%H%M%S%f")[:9]),
        "chat_id": chat_id,
        "topic": topic,
        "level": level,
        "proposer": proposer,
        "queued_at": datetime.now().isoformat(timespec="seconds"),
        "slot": slot,
        "status": "queued",
    }
    items = read_all()
    items.append(rec)
    write_all(items)
    return rec


def due(now=None):
    """列出当前已到点的议题（按 chat 分组）。"""
    now = now or datetime.now()
    out = {}
    for it in read_all():
        if it.get("status") != "queued":
            continue
        try:
            slot = datetime.fromisoformat(it.get("slot") or "")
        except ValueError:
            continue
        if slot <= now:
            out.setdefault(it["chat_id"], []).append(it)
    return out


def mark(ids, status):
    items = read_all()
    s = set(ids)
    for it in items:
        if it.get("id") in s:
            it["status"] = status
            it["updated_at"] = datetime.now().isoformat(timespec="seconds")
    write_all(items)


def fmt_batch(chat_id, items):
    """把一批议题格式化成一条议事公告。"""
    lines = ["【本场议事】共 %d 项议题（攒批）" % len(items), ""]
    for i, it in enumerate(items, 1):
        lv = LEVELS.get(it.get("level"), {})
        lines.append("%d. [%s %s] %s" % (i, it.get("level"), lv.get("name", ""),
                                          it.get("topic", "")))
        if it.get("proposer"):
            lines.append("   提议人：%s" % it["proposer"])
    lines += ["", "逐项表决，通过即流转。人工介入：发「暂停」。"]
    return "\n".join(lines)


# ── CLI ─────────────────────────────────────────────────────
if __name__ == "__main__":
    args = sys.argv[1:]

    def val(flag, default=None):
        if flag in args:
            i = args.index(flag)
            return args[i + 1] if i + 1 < len(args) else default
        return default

    if "--add" in args:
        chat = val("--chat")
        topic = val("--topic")
        level = val("--level", DEFAULT_LEVEL)
        if not chat or not topic:
            print("需要 --chat 和 --topic")
            sys.exit(2)
        rec = add(chat, topic, level, val("--proposer", ""), val("--deadline"))
        print(json.dumps(rec, ensure_ascii=False, indent=2))
        nxt = next_slot(level)
        print("\n下次开盘：%s（%s）" % (nxt.strftime("%Y-%m-%d %H:%M"), LEVELS[level]["desc"]))
        sys.exit(0)

    elif "--list" in args:
        lv = val("--level")
        items = read_all()
        if lv:
            items = [x for x in items if x.get("level") == lv]
        print("队列共 %d 条" % len(items))
        for it in items:
            print("  [%s] %-40s slot=%s status=%s" % (
                it.get("level"), it.get("topic", "")[:40],
                it.get("slot"), it.get("status")))
        sys.exit(0)

    elif "--due" in args:
        d = due()
        if not d:
            print("当前没有到点的议题")
            sys.exit(0)
        for chat, items in d.items():
            print("=== %s：%d 项待开 ===" % (chat, len(items)))
            print(fmt_batch(chat, items))
            print()
        sys.exit(0)

    elif "--flush" in args:
        lv = val("--level")
        d = due()
        ids = []
        for chat, items in d.items():
            if lv:
                items = [x for x in items if x.get("level") == lv]
            if not items:
                continue
            print(fmt_batch(chat, items))
            print()
            ids.extend(x["id"] for x in items)
        if not ids:
            print("没有可开的议题")
            sys.exit(0)
        mark(ids, "flushed")
        print("已标记 %d 项为 flushed（实际开盘由 council_v2 逐项发起）" % len(ids))
        sys.exit(0)

    else:
        print(__doc__)
        sys.exit(0)
