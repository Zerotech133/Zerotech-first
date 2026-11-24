# -*- coding: utf-8 -*-
"""push_challenge_cards.py — 把诸葛亮质询卡按责任人分发出去（2026-11-25）。

为什么单独一个脚本（而不是改 push_capture_drafts.py）：
`push_capture_drafts.py` 的输入是 `capture_drafts latest.json`，口径是
「按问题资产聚合」（175 条 / 14 责任人），发的是**一份汇总**；它明确写着
「本消息只是汇总，未逐人发送（系统里没有责任人 open_id 映射）」。

本脚本换口径：**按卡**（work/zhuge_challenge/cards.jsonl 的 open 卡），
每张卡必须能被责任人看见 card_id / 任务 / 3 个问题要点 / 到期时刻 / 答复入口，
所以它是「按责任人分组 + 每组只看自己的卡」逐段渲染，而不是一份汇总。

## 为什么质询卡**不走** critical（2026-11-25 判例纠错，t7）

推送中台 8097 有全局静默窗（portal/work/schedule.json：22:00-07:30），
非 critical 消息在窗内被吞。t1 交付时我拿
`portal/approval_card.py:121`「审批卡是发给老田本人的动作请求，静默窗吞卡
会让审批流 22:00-07:30 瘫痪」来套质询卡，**这是类比错误**：

  - 审批卡有时间效性，吞了流程立刻停摆；
  - 质询卡是「请回答问题」，晚 8 小时答，损失是零。

所以本脚本的默认行为是：**窗内不发**，打印
「当前在静默窗内（HH:MM-HH:MM），未发送；请 HH:MM 后跑」并返回 rc=4
（可区分值，便于计划任务/看板区分「被静默窗挡住」和「真失败」）。
人工确有急事要现在发，必须显式两道开关：
`--force-now --confirm yes-send-in-quiet-hours`（只有这条路径才带 critical=True，
且 sent_log 里记 force_now=true 留痕）。默认永不偷开。

## 事实边界（不许含糊）

1) cards.jsonl **只读**——本脚本对它读写前后各算一次 sha256，不一致直接
   报错退出（rc=3），绝不静默。
2) 收件人只有 news_config.json 的 push_targets（个人 / 内部测试 / 量化群）。
   AI 席位（DEV1/A0/ZHAOYUN…）在本系统里**没有 open_id**，所以逐段消息全部
   落到收件人（默认「个人」），段首标注 owner、段末再写一次「本段由 X 代收，
   请转达给 <owner>」——由主公转达。这是「送不到人」的诚实写法，不是假装送达。
3) 发送失败不写 sent_log 的「成功」记录；全部失败 rc=1 并打印
   `未发送：<原因>`。

用法：
    python -X utf8 tools/push_challenge_cards.py --dry-run         # 只生成不发送
    python -X utf8 tools/push_challenge_cards.py --send            # 真发（默认「个人」）
    python -X utf8 tools/push_challenge_cards.py --send --to 内部测试
    python -X utf8 tools/push_challenge_cards.py --dry-run --group-by person
    python -X utf8 tools/push_challenge_cards.py --dry-run --now 2026-11-25T08:00:00+08:00
    # 静默窗内确需现在发（人工两道确认）：
    python -X utf8 tools/push_challenge_cards.py --send --force-now --confirm yes-send-in-quiet-hours
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))
TOOLS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TOOLS)
CARDS = os.path.join(REPO, "work", "zhuge_challenge", "cards.jsonl")
OUT_DIR = os.path.join(REPO, "work", "console", "drafts", "cards_by_owner")
SENT_LOG = os.path.join(REPO, "work", "console", "drafts", "sent_log.jsonl")
SCHEDULE = os.path.join(REPO, "portal", "work", "schedule.json")
SRC_NAME = "cards.jsonl"

# 静默窗默认口径：与 portal/push_admin_server.py DEFAULT_SCHEDULE 一致；
# 真源是 portal/work/schedule.json（闸门每次热加载），读不到才回落到这里。
QUIET_START_DEFAULT = "22:00"
QUIET_END_DEFAULT = "07:30"
# --force-now 的二次确认口令（写死，避免手滑/脚本默认开）
FORCE_CONFIRM = "yes-send-in-quiet-hours"

# 答复入口（实测存在，别改成猜的地址）：
#   网页：tools/console_server.py 的只读台，卡片区带 respond 弹窗 → POST /api/respond
#   命令：tools/zhuge_challenge.py respond（全量校验都在它里面）
CONSOLE_URL = "http://127.0.0.1:8099/"
CLI_TPL = ('python -X utf8 tools/zhuge_challenge.py respond --card-id {cid} '
           '--by <你的席位> --note "已完成=…；原因=…；下一步=…；完成日期=…"')
ANSWER_RULE = "答复格式（缺一不算答复）：已完成/未完成 + 原因 + 下一步 + 完成日期"

DIM_LABEL = {"goal_deviation": "目标偏差", "risk": "风险", "budget": "预算",
             "model": "模型"}
DIM_ORDER = ("goal_deviation", "risk", "budget", "model")


def now():
    return datetime.now(BEIJING)


def _parse_now(raw):
    """宽松解析 --now（ISO8601，可带 Z / +08:00）；失败返回 None，不抛。"""
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BEIJING)
    return dt


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _zc():
    """复用 zhuge_challenge 的 load_ledger / sla_days_for（同一套口径，不重写）。"""
    if TOOLS not in sys.path:
        sys.path.insert(0, TOOLS)
    import zhuge_challenge  # noqa: PLC0415
    return zhuge_challenge


# ---------------------------------------------------------------------------
# 静默窗（真源 = 8097 闸门读的 schedule.json，读不到才回落默认）
# ---------------------------------------------------------------------------
def quiet_window():
    """→ (start, end, source)。source 说明读的是文件还是默认值，便于报告。"""
    try:
        with open(SCHEDULE, encoding="utf-8") as fh:
            s = json.load(fh)
        a = str(s.get("silent_start") or "").strip()
        b = str(s.get("silent_end") or "").strip()
        if a and b:
            return a, b, SCHEDULE
    except (OSError, ValueError, AttributeError):
        pass
    return QUIET_START_DEFAULT, QUIET_END_DEFAULT, "default"


def in_quiet_window(at, start=None, end=None):
    """at 是否落在静默窗内。支持跨午夜（22:00-07:30）。→ bool"""
    if start is None or end is None:
        s, e, _src = quiet_window()
        start = start if start is not None else s
        end = end if end is not None else e
    cur = at.strftime("%H:%M")
    if start <= end:            # 同日窗，如 12:00-13:30
        return start <= cur < end
    return cur >= start or cur < end   # 跨午夜窗，如 22:00-07:30


# ---------------------------------------------------------------------------
# 读卡 + 定责任人
# ---------------------------------------------------------------------------
def load_cards(path):
    zc = _zc()
    cards, events = zc.load_ledger(path)
    return cards, events, zc


def resolve_owner(card):
    """责任人解析（按可信度递减），返回 (owner, source)。

    1) owner_assigned 事件 → 折叠后 card["owner"] + card["owner_assigned_at"]
       （2026-11-24 回填，账本级真源）
    2) card["owner"]（新卡 emit 时直接内嵌，没有独立事件）
    3) card["sla"]["owner"] ← emit 挂的 SLA 快照
    4) UNOWNED ← 三条都没有，不许猜
    """
    zc = _zc()
    owner = str(card.get("owner") or "").strip()
    if owner:
        return owner, ("owner_assigned" if card.get("owner_assigned_at")
                       else "card.owner")
    sla = card.get("sla") or {}
    owner = str(sla.get("owner") or "").strip() if isinstance(sla, dict) else ""
    if owner:
        return owner, "card.sla.owner"
    return zc.UNOWNED, "none"


def card_due(card, zc, at):
    """到期时刻 = created_at + sla_days_for(severity)（与 card_sla 同一公式）。"""
    days = zc.sla_days_for(card.get("severity"))
    created = zc._parse_iso(card.get("created_at"))
    if not created:
        return None, days, None
    due = created + timedelta(days=days)
    overdue = round((at - due).total_seconds() / 86400.0, 2)
    return due, days, overdue


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------
def _trim(text, width=88):
    s = " ".join(str(text or "").split())
    s = s.replace("《《", "《").replace("》》", "》")
    return s if len(s) <= width else s[: width - 1] + "…"


def card_questions(card):
    """按 target_task 首次出现顺序分组：[{task, qs:[{dimension, question}]}]。"""
    groups = {}
    order = []
    for q in card.get("ref_questions") or []:
        if not isinstance(q, dict):
            continue
        task = str(q.get("target_task") or "").strip() or "(未标任务)"
        if task not in groups:
            groups[task] = []
            order.append(task)
        groups[task].append({"dimension": q.get("dimension") or "",
                             "question": q.get("question") or ""})
    out = []
    for task in order:
        qs = sorted(groups[task],
                    key=lambda x: DIM_ORDER.index(x["dimension"])
                    if x["dimension"] in DIM_ORDER else len(DIM_ORDER))
        out.append({"task": task, "qs": qs})
    return out


def pick_points(groups, limit=3):
    """跨任务挑要点：每个维度先取 1 条（目标偏差→风险→预算→模型），
    不足 limit 再用剩余问题按出现顺序补，绝不重复同一问。
    → [(task, dimension, question)]"""
    flat = [(g["task"], q["dimension"], q["question"])
            for g in groups for q in g["qs"]]
    picked, used, seen_dim = [], set(), set()
    for i, (_task, dim, _q) in enumerate(flat):
        if dim in seen_dim:
            continue
        seen_dim.add(dim)
        picked.append(flat[i])
        used.add(i)
        if len(picked) >= limit:
            return picked
    for i, item in enumerate(flat):
        if i in used:
            continue
        picked.append(item)
        used.add(i)
        if len(picked) >= limit:
            return picked
    return picked


def render_card(idx, card, owner, owner_src, zc, at, detail=False):
    """单卡 5 要素：card_id / 任务 / 3 个问题要点 / 到期时刻 / 答复入口。"""
    cid = card.get("card_id") or "?"
    due, days, overdue = card_due(card, zc, at)
    if due is None:
        due_txt = "到期：未知（created_at 缺失）"
    elif overdue is not None and overdue > 0:
        due_txt = "到期 %s（SLA %d 天，已超期 +%.1f 天）" % (
            due.strftime("%Y-%m-%d %H:%M"), days, overdue)
    else:
        due_txt = "到期 %s（SLA %d 天，剩 %.1f 天）" % (
            due.strftime("%Y-%m-%d %H:%M"), days, -(overdue or 0))

    groups = card_questions(card)
    nq = sum(len(g["qs"]) for g in groups)
    multi = len(groups) > 1
    head_task = groups[0]["task"] if groups else "(无问题)"
    if multi:
        task_txt = "%s 等 %d 个任务 / 共 %d 问" % (head_task, len(groups), nq)
    else:
        task_txt = "%s / 共 %d 问" % (head_task, nq)

    lines = ["%d) %s · %s · %s" % (idx, cid,
                                    card.get("severity") or "-", due_txt),
             "   任务：%s" % task_txt]
    points = pick_points(groups, 3)
    marks = "①②③"
    for i, (task, dim, question) in enumerate(points):
        tag = DIM_LABEL.get(dim, dim or "-")
        if multi:
            tag = "%s｜%s" % (tag, _trim(task, 26))
        lines.append("   %s[%s] %s" % (marks[i], tag, _trim(question)))
    if not points:
        lines.append("   ①②③ （该卡问题列表为空，需先修账本）")
    rest = nq - len(points)
    if rest > 0:
        lines.append("   另 %d 问（该卡共 %d 个任务）见全卡：show --card-id %s"
                     % (rest, max(len(groups), 1), cid))
    lines.append("   答复入口：%s" % CLI_TPL.format(cid=cid))
    if detail:
        lines.append("   owner=%s（来源 %s）" % (owner, owner_src))
    return "\n".join(lines)


def render_owner_block(owner, items, at, to_name, group_note="", collector="老田"):
    n_over = sum(1 for it in items if (it["overdue"] or 0) > 0)
    head = [
        "【诸葛亮质询卡 · 待你答复】责任人 %s" % owner,
        "%s · 共 %d 张 open 卡（其中已超期 %d 张）" % (
            at.strftime("%Y-%m-%d %H:%M"), len(items), n_over),
        "收件渠道：%s（该责任人无飞书 open_id，本段请转达）" % to_name,
        ANSWER_RULE,
        "答复入口二选一：",
        "  · 网页主公台 %s（质询卡区点「答复」，填 by + note 提交）" % CONSOLE_URL,
        "  · 命令（把 <你的席位> 换成实际答复人）",
    ]
    if group_note:
        head.append("  · %s" % group_note)
    body = [render_card(i, it["card"], owner, it["owner_src"], it["zc"], at)
            for i, it in enumerate(items, 1)]
    tail = ["——",
            "本段由 %s 代收（渠道：%s），请转达给 %s。" % (collector, to_name, owner),
            "转达时请连 card_id 一起转，对方按上面的答复入口提交即可。"]
    return "\n".join(head) + "\n\n" + "\n\n".join(body) + "\n\n" + "\n".join(tail)


def chunk_text(text, limit):
    """按空行切块，单块超限再按行切；绝不切坏一行。"""
    if len(text) <= limit:
        return [text]
    parts, buf = [], ""
    for block in text.split("\n\n"):
        while len(block) > limit:
            cut = block.rfind("\n", 0, limit)
            cut = cut if cut > 0 else limit
            if buf:
                parts.append(buf)
                buf = ""
            parts.append(block[:cut])
            block = block[cut:].lstrip("\n")
        cand = (buf + "\n\n" + block) if buf else block
        if len(cand) > limit:
            parts.append(buf)
            buf = block
        else:
            buf = cand
    if buf:
        parts.append(buf)
    return parts


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def collect(at=None, cards_path=CARDS):
    """→ (groups, meta)。groups: owner → [item]，按超期天数降序。"""
    at = at or now()
    cards, _events, zc = load_cards(cards_path)
    open_cards = {cid: c for cid, c in cards.items() if c.get("status") == "open"}
    groups, src_stat = {}, {"owner_assigned": 0, "card.owner": 0,
                            "card.sla.owner": 0, "none": 0}
    for cid, card in sorted(open_cards.items()):
        owner, src = resolve_owner(card)
        src_stat[src] = src_stat.get(src, 0) + 1
        _due, _days, overdue = card_due(card, zc, at)
        groups.setdefault(owner, []).append(
            {"card": card, "owner_src": src, "overdue": overdue, "zc": zc})
    for owner in groups:
        groups[owner].sort(key=lambda it: -((it["overdue"] or 0)))
    ordered = sorted(groups.items(),
                     key=lambda kv: (-max([(it["overdue"] or 0) for it in kv[1]] or [0]),
                                     -len(kv[1])))
    meta = {"at": at, "open_cards": len(open_cards), "all_cards": len(cards),
            "owner_src": src_stat,
            "owners": {o: len(v) for o, v in ordered},
            "cards_by_owner": {o: [it["card"]["card_id"] for it in v]
                               for o, v in ordered}}
    return ordered, meta


def expand_person(groups):
    """--group-by person：把 MULTI:a,b,c 拆成 a/b/c 各一份（卡会重复出现在多人名下）。"""
    out = {}
    for owner, items in groups:
        for token in (owner.split(":", 1)[1].split(",") if owner.startswith("MULTI:")
                      else [owner]):
            token = token.strip()
            if token:
                out.setdefault(token, []).extend(items)
    for t in out:
        out[t].sort(key=lambda it: -((it["overdue"] or 0)))
    return sorted(out.items(), key=lambda kv: (-max([(it["overdue"] or 0) for it in kv[1]] or [0]),
                                               -len(kv[1])))


def write_md(groups, at, out_dir, to_name="个人", collector="老田"):
    """每人一份稳定文件名（<owner>.md，每次覆盖；快照时间写在正文首行里）。

    不按时间戳命名：这个目录是「本次要发什么」的当前视图，历史发送事实由
    sent_log.jsonl（追加式）承担，两者分工，避免目录里堆几十份近似文件。
    """
    os.makedirs(out_dir, exist_ok=True)
    written = []
    for owner, items in groups:
        safe = "".join(ch if (ch.isalnum() or ch in "-_.") else "_" for ch in owner)
        path = os.path.join(out_dir, "%s.md" % safe)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(render_owner_block(owner, items, at, to_name,
                                        collector=collector) + "\n")
        written.append(path)
    return written


def send_one(text, to_name, limit, critical=False):
    """→ (ok_count, fail_count, detail[], reason)。feishu 通道不可用时不假装成功。

    critical=True **只对应人工强制通路**（main 里只有 --force-now + 二次确认
    才会传进来）。它借用 8097 的 critical 豁免把消息送出静默窗；语义上等于
    「人已明确决定此刻叫醒收件人」，因此必须在 sent_log 里落 force_now=true。

    质询卡**默认不传 critical** 的理由写在模块 docstring「为什么质询卡不走
    critical」：审批卡吞了会停摆（有时效性），质询卡吞了晚 8 小时零损失。
    """
    news = os.path.join(REPO, "news_collector")
    if news not in sys.path:
        sys.path.insert(0, news)
    try:
        import push_targets  # noqa: PLC0415
        if critical:
            from feishu_client import send_msg  # noqa: PLC0415
        else:
            from send_feishu import send_content_to  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        return 0, 0, [], "feishu 模块导入失败：%r" % (exc,)

    entry = push_targets.target_entry(to_name)
    if not entry or not entry.get("id"):
        return 0, 0, [], "收件人 %r 不在 push_targets（news_config.json）" % to_name
    rid, rtype = entry["id"], entry.get("type") or "open_id"

    parts = chunk_text(text, limit)
    ok = fail = 0
    detail = []
    for i, part in enumerate(parts, 1):
        body = part if len(parts) == 1 else "%s\n（第 %d/%d 段）" % (part, i, len(parts))
        if i > 1:
            time.sleep(0.35)  # 飞书 5 QPS 量级，分段别打满
        try:
            if critical:
                good, why = send_msg(body, "text", rid, rtype,
                                     kind="zhuge:challenge_cards", critical=True)
                if not good:
                    detail.append("段%d %s" % (i, str(why)[:80]))
            else:
                good = send_content_to(rid, rtype, body, "text",
                                       kind="zhuge:challenge_cards")
        except Exception as exc:  # noqa: BLE001
            good = False
            detail.append("段%d 异常 %r" % (i, exc))
        if good:
            ok += 1
        else:
            fail += 1
    return ok, fail, detail, ""


def append_sent_log(record):
    os.makedirs(os.path.dirname(SENT_LOG), exist_ok=True)
    with open(SENT_LOG, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser(description="按责任人分发诸葛亮质询卡（默认 dry-run）")
    ap.add_argument("--cards", default=CARDS, help="卡片账本（只读）")
    ap.add_argument("--send", action="store_true", help="真实发送（默认只生成）")
    ap.add_argument("--dry-run", action="store_true", help="显式 dry-run（与默认相同）")
    ap.add_argument("--to", default="个人", help="push_targets 收件人名（个人/内部测试/量化群）")
    ap.add_argument("--group-by", choices=("owner", "person"), default="owner",
                    help="owner=按责任人字段分组（默认，MULTI 视为联合责任组）；"
                         "person=把 MULTI 拆成每人一份")
    ap.add_argument("--mode", choices=("per-owner", "digest"), default="per-owner",
                    help="per-owner=每人一段单独发（默认）；digest=合并成一段")
    ap.add_argument("--only-owner", default=None, help="只推这些责任人（逗号分隔）")
    ap.add_argument("--max-chars", type=int, default=3000, help="单条消息上限（超了自动分段）")
    ap.add_argument("--out-dir", default=OUT_DIR, help="per-owner 草稿输出目录")
    ap.add_argument("--no-write-md", action="store_true", help="不落 md 草稿")
    ap.add_argument("--collector", default="老田",
                    help="段末「本段由 X 代收」里的代收人（默认 老田）")
    ap.add_argument("--now", default=None,
                    help="注入当前时刻（ISO8601 带时区），用于回放/测试静默窗判断")
    ap.add_argument("--force-now", action="store_true",
                    help="【人工强制】静默窗内也要发。必须同时给 --confirm %s" % FORCE_CONFIRM)
    ap.add_argument("--confirm", default="",
                    help="--force-now 的二次确认口令，必须等于 %r" % FORCE_CONFIRM)
    ap.add_argument("--json", action="store_true", help="末尾追加一行 JSON 摘要")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.cards):
        print("找不到卡片账本：%s" % args.cards, file=sys.stderr)
        return 2

    # --force-now 的第二道闸：口令不对就一步都不走（防止脚本/习惯默认开）
    if args.force_now and args.confirm.strip() != FORCE_CONFIRM:
        print("拒绝执行：--force-now 必须配二次确认口令 --confirm %s（当前 %r）。"
              % (FORCE_CONFIRM, args.confirm), file=sys.stderr)
        print("理由：静默窗 22:00-07:30 是既有全局策略；质询卡没有时效性，"
              "默认应当等窗口结束。", file=sys.stderr)
        return 2

    inject_at = None
    if args.now:
        inject_at = _parse_now(args.now)
        if inject_at is None:
            print("--now 解析失败（要 ISO8601 带时区，如 2026-11-25T08:00:00+08:00）",
                  file=sys.stderr)
            return 2

    before = sha256_file(args.cards)

    groups, meta = collect(at=inject_at, cards_path=args.cards)
    if args.group_by == "person":
        groups = expand_person(groups)
    if args.only_owner:
        want = {x.strip() for x in args.only_owner.split(",") if x.strip()}
        groups = [(o, v) for o, v in groups if o in want]
        if not groups:
            print("--only-owner 过滤后为空：%s" % args.only_owner, file=sys.stderr)
            return 2

    at = meta["at"]
    n_owner = len(groups)
    n_cards = meta["open_cards"]
    cards_total_in_groups = sum(len(v) for _o, v in groups)
    print("待推送 %d 人 / %d 张卡" % (n_owner, n_cards))
    print("口径：账本 %d 卡 / open %d 卡；owner 去重（%s 分组）%d 组；"
          "归属来源 owner_assigned=%d / card.owner=%d / card.sla.owner=%d / UNOWNED=%d"
          % (meta["all_cards"], n_cards, args.group_by, n_owner,
             meta["owner_src"].get("owner_assigned", 0),
             meta["owner_src"].get("card.owner", 0),
             meta["owner_src"].get("card.sla.owner", 0),
             meta["owner_src"].get("none", 0)))
    # 机检：N 必须等于 open 卡 owner 去重数（同一解析口径），否则账本口径漂了
    # （--only-owner 是人为取子集，不适用这条）
    if (args.group_by == "owner" and not args.only_owner
            and n_owner != len(meta["owners"])):
        print("!! owner 去重数不一致：N=%d vs 解析后 %d" % (n_owner, len(meta["owners"])),
              file=sys.stderr)
        return 6
    if args.group_by == "person":
        print("注意：person 分组会把 MULTI 卡同时列进多人名下，"
              "卡条数合计 %d > open 卡 %d" % (cards_total_in_groups, n_cards))
    print("责任人分布：" + "、".join("%s=%d" % (o, len(v)) for o, v in groups))

    blocks = {}
    for owner, items in groups:
        blocks[owner] = render_owner_block(owner, items, at, args.to,
                                           collector=args.collector)

    if not args.no_write_md:
        paths = write_md([(o, v) for o, v in groups], at, args.out_dir,
                         to_name=args.to, collector=args.collector)
        print("草稿已落盘：%d 份 → %s" % (len(paths), args.out_dir))

    print("")
    for owner, text in blocks.items():
        print("=" * 66)
        print(text if not args.send else text[:400] + "\n…（%d 字，发送时全文）" % len(text))
    print("=" * 66)

    # 静默窗闸：默认「不发 + 提示 + rc=4」，不偷吞也不强行叫醒
    q_start, q_end, q_src = quiet_window()
    quiet = in_quiet_window(at, q_start, q_end)
    print("静默窗：%s-%s（口径来源 %s）· 当前 %s · %s"
          % (q_start, q_end, q_src, at.strftime("%H:%M"),
             "窗内" if quiet else "窗外"))
    if quiet and not args.force_now:
        print("当前在静默窗内（%s-%s），未发送。请 %s 后重跑；"
              "确需现在发请显式 --force-now --confirm %s。"
              % (q_start, q_end, q_end, FORCE_CONFIRM))
        print("理由：质询卡不是审批卡，晚到窗口结束再发不会让任何流程停摆；"
              "审批类（有停摆风险）才用 critical 豁免。")
        after = sha256_file(args.cards)
        if before != after:
            print("!! cards.jsonl 被改动（sha256 不一致），立即停止", file=sys.stderr)
            return 3
        if args.json:
            print(json.dumps({"ok": False, "sent": False, "blocked": "quiet_window",
                              "quiet_window": [q_start, q_end], "owners": n_owner,
                              "cards": n_cards, "rc": 4}, ensure_ascii=False))
        return 4
    if quiet and args.force_now:
        print("!! 已启用人工强制通路（--force-now）：本条消息将在静默窗内送达，"
              "sent_log 落 force_now=true。")

    if not args.send:
        print("[dry-run] 未发送。加 --send 才发（收件人：%s）。" % args.to)
        after = sha256_file(args.cards)
        print("cards.jsonl 未改动：sha256 %s…%s" % (before[:12], "" if before == after
                                                    else " ≠ " + after[:12]))
        if before != after:
            return 3
        if args.json:
            print(json.dumps({"ok": True, "sent": False, "owners": n_owner,
                              "cards": n_cards, "to": args.to,
                              "group_by": args.group_by,
                              "ledger_sha256": before}, ensure_ascii=False))
        return 0

    payload = blocks if args.mode == "per-owner" else {"ALL": "\n\n".join(blocks.values())}
    # digest 模式：合并成一段（仍是每段只含该 owner 的卡，没有串卡）
    if args.mode == "digest":
        merged = ["【诸葛亮质询卡督办 · 全量 %d 张 / %d 个责任人】%s"
                  % (n_cards, n_owner, at.strftime("%Y-%m-%d %H:%M")),
                  "收件渠道：%s（各责任人无飞书 open_id，请按段转达）" % args.to,
                  ANSWER_RULE, "答复入口：%s 或 CLI respond --card-id <CARD_ID>" % CONSOLE_URL]
        merged.append("\n\n".join(blocks.values()))
        merged.append("——本消息由 %s 代收（渠道：%s），请按上面的责任人分段转达。"
                      % (args.collector, args.to))
        payload = {"ALL": "\n\n".join(merged)}

    ok_total = fail_total = 0
    per_owner = {}
    reasons = []
    failures = []
    for owner, text in payload.items():
        ok, fail, detail, reason = send_one(text, args.to, args.max_chars,
                                            critical=bool(args.force_now))
        ok_total += ok
        fail_total += fail
        failures.extend(detail)
        per_owner[owner] = {"ok": ok, "fail": fail,
                            "cards": len(groups) if owner == "ALL"
                            else len([1 for o, v in groups if o == owner for _ in v])}
        if reason:
            reasons.append("%s: %s" % (owner, reason))
        print("[SEND] %-28s ok=%d fail=%d%s" % (
            owner, ok, fail, ("  " + "; ".join(detail)) if detail else ""))

    after = sha256_file(args.cards)
    if before != after:
        print("!! cards.jsonl 被改动（sha256 不一致），立即停止", file=sys.stderr)
        return 3

    if ok_total == 0:
        print("未发送：%s" % ("; ".join(reasons) or
                             ("; ".join(failures[:3]) or "全部消息 SEND_FAIL")))
        if any("silent window" in f for f in failures):
            print("提示：推送中台 8097 在 %s-%s 静默期吞非 critical 消息；"
                  "本脚本默认不撞窗（窗内直接 rc=4 不发），"
                  "确需现在发用 --force-now --confirm %s。"
                  % (q_start, q_end, FORCE_CONFIRM))
        if args.json:
            print(json.dumps({"ok": False, "sent": False, "owners": n_owner,
                              "cards": n_cards, "reasons": reasons,
                              "failures": failures[:5]},
                             ensure_ascii=False))
        return 1

    record = {
        "at": at.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "sent_at": at.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "to": args.to,
        "owners": n_owner,
        "cards": n_cards,
        "source": SRC_NAME,
        "mode": args.mode,
        "group_by": args.group_by,
        # 默认 false；只有 --force-now 的人工强制通路才可能为 true（留痕，便于事后追「谁在夜里发过」）
        "critical": bool(args.force_now),
        "force_now": bool(args.force_now),
        "quiet_window": [q_start, q_end],
        "collector": args.collector,
        "owners_detail": meta["owners"] if args.group_by == "owner"
        else {o: len(v) for o, v in groups},
        "cards_by_owner": {o: [it["card"]["card_id"] for it in v] for o, v in groups},
        "messages": ok_total + fail_total,
        "messages_ok": ok_total,
        "messages_fail": fail_total,
        "per_owner": per_owner,
        "kind": "zhuge:challenge_cards",
        "ledger_sha256": before,
        "send_script": "tools/push_challenge_cards.py",
    }
    append_sent_log(record)
    print("sent_log 已追加 1 条：owners=%d cards=%d to=%s ok=%d fail=%d source=%s"
          % (n_owner, n_cards, args.to, ok_total, fail_total, SRC_NAME))
    print("cards.jsonl 未改动：sha256 %s…" % before[:12])
    if args.json:
        print(json.dumps({"ok": fail_total == 0, "sent": True, "owners": n_owner,
                          "cards": n_cards, "to": args.to,
                          "messages_ok": ok_total, "messages_fail": fail_total,
                          "sent_log": SENT_LOG}, ensure_ascii=False))
    return 0 if fail_total == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
