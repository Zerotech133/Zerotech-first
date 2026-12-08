#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""告警分级消费管线（D-20261130-002 落地清单 #3/#5）。

读发送侧台账（push_flow.jsonl + huangzhong events.jsonl + redeliver_alerts.jsonl
+ redeliver_attempts.json + dead_letters.jsonl + 实时端口探针）→ 按
portal/work/alert_grade_rules.json 分级（P0/P1/P2/unknown_source）→
P0 私聊直达老田（8097 /api/send，critical 豁免静默窗）+ JEV_GATE 派单请求；
P1 每小时汇总进群；P2 每日汇总进群。全部动作 dry-run 默认。

红线（本文件零违反）：
  · 只读发送侧台账，不改 hermes-adapter / hermes 工作区
  · 不碰 _hub_send / 8097 闸门代码（只作为 /api/send 客户端调用）
  · 分级规则全部在 alert_grade_rules.json，热改回滚

用法：
  python alert_grade_consumer.py --grade --date 2026-11-29 [--outdir DIR]
  python alert_grade_consumer.py --emit-p0 --dry-run            # 打印将发老田的 DM
  python alert_grade_consumer.py --emit-p0 --send               # 真发（验收后）
  python alert_grade_consumer.py --summary-p1 --since 2026-11-29T00:00 --dry-run
  python alert_grade_consumer.py --summary-p2 --date 2026-11-29 --dry-run
  python alert_grade_consumer.py --selftest
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import sys
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta

STATION = r"C:/项目/老田的AI助手"
PUSH_FLOW = os.path.join(STATION, "portal", "work", "push_flow.jsonl")
HUANGZHONG = os.path.join(STATION, "work", "huangzhong", "events.jsonl")
REDELIVER_ALERTS = os.path.join(STATION, "portal", "work", "redeliver_alerts.jsonl")
REDELIVER_ATTEMPTS = os.path.join(STATION, "portal", "work", "redeliver_attempts.json")
DEAD_LETTERS = os.path.join(STATION, "portal", "work", "dead_letters.jsonl")
SECRETS = os.path.join(STATION, "portal", "work", "push_secrets.json")
DEFAULT_RULES = os.path.join(STATION, "portal", "work", "alert_grade_rules.json")
HUB_SEND_URL = "http://127.0.0.1:8097/api/send"
LAOTIAN_OU = "ou_50a95455c7dffec1090ade400886d0d4"
# 黄忠信息治理 2026-12-08（REC-20261208-130436-6ead832c，老田批准）：
# 移除 oc_6b97bee8（内部测试，30 天 0 人类消费，问询公告无异议）；
# 主群 oc_16ed7597 保留。恢复时将该群 id 加回本元组即可。
MIRROR_GROUPS = ("oc_16ed759795430734a90a7850ba33bec1",)

# ---------------------------------------------------------------- io helpers


def read_jsonl(path):
    rows = []
    if not os.path.isfile(path):
        return rows
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    return rows


def load_rules(path=DEFAULT_RULES):
    """热改回滚：每次运行重读规则文件。"""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def ts_to_local(ts):
    """统一成无时区 CST 本地时间。ts 可能带 +08:00 或裸。"""
    if not ts:
        return None
    try:
        d = datetime.fromisoformat(ts)
        if d.tzinfo is not None:
            d = d.astimezone().replace(tzinfo=None)
        return d
    except Exception:
        return None


def in_night_window(now, rules):
    nw = rules.get("night_window", {})
    try:
        s = datetime.strptime(nw.get("start", "22:00"), "%H:%M").time()
        e = datetime.strptime(nw.get("end", "08:00"), "%H:%M").time()
    except Exception:
        return False
    t = now.time()
    if s <= e:
        return s <= t < e
    return t >= s or t < e


def port_alive(port, timeout=1.5):
    try:
        s = socket.socket()
        s.settimeout(timeout)
        up = s.connect_ex(("127.0.0.1", port)) == 0
        s.close()
        return up
    except Exception:
        return False


# ---------------------------------------------------------------- sources


def load_push_flow():
    return read_jsonl(PUSH_FLOW)


def load_huangzhong():
    return read_jsonl(HUANGZHONG)


def load_redeliver_alerts():
    return read_jsonl(REDELIVER_ALERTS)


def load_redeliver_attempts():
    try:
        with open(REDELIVER_ATTEMPTS, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def load_dead_letters():
    return read_jsonl(DEAD_LETTERS)


def hub_send(content, receive_id, receive_id_type, kind, critical=False,
             domain="ops", dry_run=True):
    """客户端调 8097 /api/send（唯一闸门，代码不动）。dry_run 只打印不发。"""
    try:
        with open(SECRETS, encoding="utf-8") as f:
            key = json.load(f).get("push_hub_key", "")
    except Exception:
        key = ""
    body = {
        "content": content,
        "msg_type": "text",
        "receive_id": receive_id,
        "receive_id_type": receive_id_type,
        "kind": kind,
        "critical": critical,
        "domain": domain,
    }
    req_repr = {
        "POST": HUB_SEND_URL,
        "X-Push-Hub-Key": (key[:6] + "…" + key[-4:]) if key else "MISSING",
        "body": body,
    }
    print("[hub_send] dry_run=%s 请求：" % dry_run)
    print("  " + json.dumps(req_repr, ensure_ascii=False, indent=2))
    if dry_run:
        return {"ok": True, "dry_run": True}
    if not key:
        return {"ok": False, "why": "push_hub_key missing"}
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        HUB_SEND_URL, data=data,
        headers={"Content-Type": "application/json", "X-Push-Hub-Key": key})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as exc:
        return {"ok": False, "why": "%s: %s" % (type(exc).__name__, exc)}


# ---------------------------------------------------------------- grading


def _text_of(row):
    """行文本指纹：kind+reason+evidence+why+advice，用于关键词命中。"""
    parts = [str(row.get(k, "")) for k in ("kind", "reason", "evidence", "why", "advice", "target")]
    return " ".join(p for p in parts if p)


def _is_intentional_deny(row, rules):
    kind = str(row.get("kind", ""))
    return any(m in kind for m in rules.get("intentional_deny_markers", []))


def grade_row(row, rules, ctx):
    """返回 (grade, rule_id, note)。优先级 P0 > P1 > P2 > unknown_source > routine。"""
    p0_rules = {r["id"]: r for r in rules.get("p0", {}).get("rules", [])}
    text = _text_of(row)
    kind = str(row.get("kind", ""))
    ok = bool(row.get("ok", True))

    # ---- P0
    r = p0_rules.get("p0-2")
    if r and r.get("enabled"):
        if kind.startswith("redeliver_cap_alert") or "skip:max_retry" in kind or row.get("reason") == "max_retry":
            return ("P0", "p0-2", "死信重投到上限")
    r = p0_rules.get("p0-3")
    if r and r.get("enabled"):
        for term in r.get("terms", []):
            if term in text:
                return ("P0", "p0-3", "关键词 %s" % term)
    r = p0_rules.get("p0-4")
    if r and r.get("enabled") and ctx.get("live_probe"):
        down = [p for p in r.get("ports", []) if not port_alive(p)]
        if down:
            return ("P0", "p0-4", "核心服务下线 %s" % down)

    # ---- P1
    p1_rules = {r["id"]: r for r in rules.get("p1", {}).get("rules", [])}
    if not _is_intentional_deny(row, rules):
        r = p1_rules.get("p1-1")
        if r and r.get("enabled") and not ok:
            terms = [t for t in r.get("terms", []) if t in text]
            note = "发送/任务失败 ok=false" + (" 命中词:%s" % "/".join(terms) if terms else "")
            return ("P1", "p1-1", note)
        r = p1_rules.get("p1-2")
        if r and r.get("enabled"):
            z = ctx.get("zombie", {}).get((row.get("target"), kind, row.get("evidence"),
                                           row.get("reason")), 0)
            if z >= r.get("same_target_kind_evidence_60min", 3):
                return ("P1", "p1-2", "僵尸重复 60min x%d" % z)
        r = p1_rules.get("p1-3")
        if r and r.get("enabled"):
            fp = ctx.get("multitarget", {}).get((kind, row.get("reason"), row.get("evidence")))
            if fp and fp.get("targets", 0) >= r.get("min_targets", 2):
                return ("P1", "p1-3", "多目标同 payload x%d" % fp["targets"])

    # ---- P2
    p2_kinds = rules.get("p2", {}).get("kinds", [])
    verdict = row.get("verdict")
    hz_ok = verdict in rules.get("p2", {}).get("huangzhong_verdicts", [])
    if ok and (kind in p2_kinds or hz_ok):
        return ("P2", "p2", "例行: %s" % (verdict if hz_ok else kind))

    # ---- unknown_source（命中镜像群 target 且无规则匹配 → 对账缺口候选）
    target = str(row.get("target", ""))
    if target in MIRROR_GROUPS and not _is_intentional_deny(row, rules):
        kr = rules.get("known_routine_kinds", {})
        is_known = (kind in kr.get("exact", [])
                    or any(kind.startswith(p) for p in kr.get("prefix", [])))
        if not is_known:
            return ("unknown_source", "u-1", "群消息在发送侧台账无已识别来源")

    # ---- routine
    return ("routine", "-", "正常发送/无需关注")


def _is_failure_candidate(row, rules):
    """僵尸/多目标判据只对『失败候选』行生效：ok=false / dead_letter /
    命中失败词 —— 例行广播不算重复告警。"""
    if not row.get("ok", True):
        return True
    if row.get("evidence") == "dead_letter":
        return True
    text = _text_of(row)
    terms = []
    for r in rules.get("p1", {}).get("rules", []):
        if r.get("id") == "p1-1":
            terms = r.get("terms", [])
            break
    return any(t in text for t in terms)


def build_context(push_rows, rules, date=None, since=None, until=None):
    """60min 窗口僵尸计数 + 多目标指纹，只统计失败候选行（窗口内）。"""
    ctx = {"zombie": {}, "multitarget": {}}
    fp = defaultdict(set)
    by_ts = []
    for r in push_rows:
        d = ts_to_local(r.get("ts"))
        if d is None:
            continue
        if date and r.get("date") != date:
            continue
        if since and d < ts_to_local(since):
            continue
        if until and d >= ts_to_local(until):
            continue
        by_ts.append((d, r))
    by_ts.sort(key=lambda x: x[0] or datetime.min)
    rows = [r for _, r in by_ts]
    n = len(rows)
    for i, r in enumerate(rows):
        if not _is_failure_candidate(r, rules) or _is_intentional_deny(r, rules):
            continue
        d0 = ts_to_local(r.get("ts"))
        if d0 is None:
            continue
        t_end = d0 + timedelta(minutes=60)
        key = (r.get("target"), r.get("kind"), r.get("evidence"), r.get("reason"))
        c = 1
        for j in range(i + 1, n):
            dj = ts_to_local(rows[j].get("ts"))
            if dj is None or dj > t_end:
                break
            if (rows[j].get("target"), rows[j].get("kind"), rows[j].get("evidence"),
                    rows[j].get("reason")) == key:
                c += 1
        if c > 1:
            ctx["zombie"][key] = max(ctx["zombie"].get(key, 0), c)
        fk = (r.get("kind"), r.get("reason"), r.get("evidence"))
        fp[fk].add(str(r.get("target")))
    ctx["multitarget"] = {k: {"targets": len(v)} for k, v in fp.items() if len(v) >= 2}
    return ctx


def grade_window(rules, date=None, since=None, until=None, live_probe=False):
    """读真实台账，逐行分级。返回 (graded_rows, stats)。"""
    push_rows = load_push_flow()
    dead = load_dead_letters()
    why_by = {}
    for d in dead:
        why_by[d.get("dead_id")] = d.get("why")

    # 补充字段：dead_letter 行的 why（关键词判据 p0-3 的正文范围）
    for r in push_rows:
        if r.get("evidence") == "dead_letter":
            r["why"] = why_by.get(r.get("message_id")) or why_by.get(r.get("dead_id")) or ""

    hz = load_huangzhong()
    ctx = build_context(push_rows, rules, date=date, since=since, until=until)
    ctx["live_probe"] = live_probe

    graded = []
    for r in push_rows:
        if date and r.get("date") != date:
            continue
        if since or until:
            d = ts_to_local(r.get("ts"))
            if d is None:
                continue
            if since and d < ts_to_local(since):
                continue
            if until and d >= ts_to_local(until):
                continue
        grade, rule, note = grade_row(r, rules, ctx)
        if grade == "P2" and not r.get("ok"):
            grade, rule, note = "P1", "p1-1", "P2 类发送失败→按 P1"
        row = dict(r)
        row["grade"] = grade
        row["rule"] = rule
        row["grade_note"] = note
        graded.append(row)

    # huangzhong verdict=REJECT → P0-1（独立于 push_flow 的判据①）
    for e in hz:
        d = ts_to_local(e.get("ts"))
        if d is None:
            continue
        if date and d.strftime("%Y-%m-%d") != date:
            continue
        if since and d < ts_to_local(since):
            continue
        if until and d >= ts_to_local(until):
            continue
        r = rules.get("p0", {}).get("rules", [])
        r1 = next((x for x in r if x.get("id") == "p0-1"), None)
        if r1 and r1.get("enabled") and e.get("verdict") == "REJECT":
            graded.append({
                "ts": e.get("ts"), "date": d.strftime("%Y-%m-%d"),
                "kind": "huangzhong:" + str(e.get("kind")), "target": "huangzhong",
                "ok": False, "grade": "P0", "rule": "p0-1",
                "grade_note": "huangzhong verdict=REJECT: %s" % "/".join(e.get("reasons") or []),
                "commit": e.get("commit"), "verdict": e.get("verdict"),
                "reasons": e.get("reasons"),
            })

    # redeliver_alerts.jsonl → P0-2（判据②专用告警文件）
    r2 = next((x for x in rules.get("p0", {}).get("rules", []) if x.get("id") == "p0-2"), None)
    if r2 and r2.get("enabled"):
        for e in load_redeliver_alerts():
            d = ts_to_local(e.get("ts"))
            if d is None:
                continue
            if date and d.strftime("%Y-%m-%d") != date:
                continue
            if since and d < ts_to_local(since):
                continue
            if until and d >= ts_to_local(until):
                continue
            graded.append({
                "ts": e.get("ts"), "date": d.strftime("%Y-%m-%d"),
                "kind": "redeliver_cap_alert", "target": e.get("target"),
                "ok": False, "grade": "P0", "rule": "p0-2",
                "grade_note": "死信重投到上限 attempts=%s cap=%s" % (e.get("attempts"), e.get("cap")),
                "key": e.get("key"), "advice": e.get("advice"),
            })

    graded.sort(key=lambda x: x.get("ts", ""))
    stats = build_stats(graded, rules)
    return graded, stats


def build_stats(graded, rules):
    by_grade = Counter(r["grade"] for r in graded)
    by_rule = Counter((r["grade"], r["rule"]) for r in graded)
    by_source = Counter((r["grade"], r["kind"]) for r in graded)
    unknown_gap = [r for r in graded if r["grade"] == "unknown_source"]
    return {
        "total_rows": len(graded),
        "by_grade": dict(by_grade),
        "by_rule": {f"{g}:{rule}": n for (g, rule), n in sorted(by_rule.items())},
        "by_source": {f"{g}:{k}": n for (g, k), n in sorted(by_source.items(), key=lambda x: -x[1])[:40]},
        "unknown_source_gap": [{"ts": r.get("ts"), "kind": r.get("kind"), "target": r.get("target")}
                               for r in unknown_gap],
    }


# ---------------------------------------------------------------- 汇总文本


def render_p0_dm(r, rules):
    lines = [
        "【P0 告警 · %s】" % r.get("ts", ""),
        "级: P0（%s）" % r.get("grade_note", ""),
        "来源: %s" % r.get("kind", ""),
        "目标: %s" % r.get("target", ""),
    ]
    if r.get("advice"):
        lines.append("建议: %s" % r["advice"])
    if r.get("reasons"):
        lines.append("原因: %s" % "; ".join(r["reasons"]))
    if r.get("key"):
        lines.append("key: %s" % r["key"][:16])
    lines.append("（由告警分级管线 D-20261130-002 生成 · JEV_GATE 派单已请求）")
    return "\n".join(lines)


def render_p1_summary(p1_rows, rules):
    if not p1_rows:
        return None
    by_kind = Counter(r.get("kind") for r in p1_rows)
    by_target = Counter(r.get("target") for r in p1_rows)
    head = "【P1 告警小时汇总 · %s 条】" % len(p1_rows)
    lines = [head, "按来源: " + "、".join(f"{k} x{n}" for k, n in by_kind.most_common(12))]
    lines.append("按目标: " + "、".join(f"{k} x{n}" for k, n in by_target.most_common(6)))
    sample = p1_rows[:6]
    for r in sample:
        lines.append("- %s %s %s (%s)" % (r.get("ts"), r.get("kind"), r.get("target"),
                                           r.get("grade_note")))
    if len(p1_rows) > 6:
        lines.append("…共 %d 条（僵尸重复已合并计数）" % len(p1_rows))
    lines.append("（告警分级管线 P1 汇总 · 明细见 portal/work/alert_graded.jsonl）")
    return "\n".join(lines)


def render_p2_summary(p2_rows, rules):
    if not p2_rows:
        return None
    by_kind = Counter(r.get("kind") for r in p2_rows)
    head = "【P2 例行日报汇总 · %s 条】" % len(p2_rows)
    lines = [head, "按来源: " + "、".join(f"{k} x{n}" for k, n in by_kind.most_common(20))]
    lines.append("（告警分级管线 P2 汇总 · 明细见 portal/work/alert_graded.jsonl）")
    return "\n".join(lines)


# ---------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser(description="告警分级消费管线")
    ap.add_argument("--rules", default=DEFAULT_RULES)
    ap.add_argument("--grade", action="store_true", help="回放分级")
    ap.add_argument("--date", default=None)
    ap.add_argument("--since", default=None)
    ap.add_argument("--until", default=None)
    ap.add_argument("--outdir", default=os.path.join(STATION, "portal", "work"))
    ap.add_argument("--emit-p0", action="store_true")
    ap.add_argument("--summary-p1", action="store_true")
    ap.add_argument("--summary-p2", action="store_true")
    ap.add_argument("--dry-run", dest="dry_run", action="store_true", default=True)
    ap.add_argument("--send", dest="dry_run", action="store_false",
                    help="真发（默认 dry-run；验收后由 A0 决定开启）")
    ap.add_argument("--live-probe", action="store_true", help="P0-4 实时端口探针")
    ap.add_argument("--hub-selftest", action="store_true",
                    help="E2E：向内部测试群（零真人镜像群）发一条标记 selftest 的测试消息，"
                         "验证 8097 /api/send 全链路（鉴权/静默豁免/OpenAPI/message_id），不发给老田")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    rules = load_rules(args.rules)

    if args.hub_selftest:
        content = (
            "【告警分级管线 E2E selftest】\n"
            "时间: %s\n"
            "路径: 8097 /api/send（X-Push-Hub-Key 鉴权 → critical 静默豁免 → OpenAPI 直发）\n"
            "用途: 验证 P0 私聊链路（D-20261130-002 落地判据3），非真实告警，可忽略。"
            % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        res = hub_send(content, MIRROR_GROUPS[0], "chat_id", "selftest:alert_grade_p0",
                       critical=True, domain="ops", dry_run=False)
        print("hub 返回:", json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args.selftest:
        return selftest(rules)

    graded, stats = grade_window(rules, date=args.date, since=args.since,
                                 until=args.until, live_probe=args.live_probe)

    if args.grade:
        os.makedirs(args.outdir, exist_ok=True)
        graded_path = os.path.join(args.outdir, "alert_graded.jsonl")
        with open(graded_path, "w", encoding="utf-8") as f:
            for r in graded:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        stats_path = os.path.join(args.outdir, "alert_grade_stats_%s.json" % (args.date or "window"))
        with open(stats_path, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
        print("== 分级统计 ==")
        print(json.dumps(stats["by_grade"], ensure_ascii=False))
        print("== 按规则 ==")
        for k, n in sorted(stats["by_rule"].items()):
            print("  %-18s %d" % (k, n))
        print("== 按来源 top ==")
        for k, n in sorted(stats["by_source"].items(), key=lambda x: -x[1])[:20]:
            print("  %-40s %d" % (k, n))
        if stats["unknown_source_gap"]:
            print("== unknown_source 对账缺口 ==")
            for g in stats["unknown_source_gap"][:10]:
                print("  %s %s %s" % (g["ts"], g["kind"], g["target"]))
        print("产物:", graded_path, stats_path)
        return 0

    if args.emit_p0:
        p0 = [r for r in graded if r["grade"] == "P0"]
        # redeliver_policy 对同一 key 只写一次 cap alert；push_flow 的
        # skip:max_retry 行是同一事件的台账回声 → 不回头发重复 DM。
        p0_dm = [r for r in p0
                 if not (r.get("rule") == "p0-2" and "skip:max_retry" in str(r.get("kind", "")))]
        print("== P0 私聊直达老田（台账 %d 条 → DM %d 条，skip:max_retry 回声已并）=="
              % (len(p0), len(p0_dm)))
        for r in p0_dm:
            content = render_p0_dm(r, rules)
            print("----")
            print(content)
            res = hub_send(content, LAOTIAN_OU, "open_id", "alert:p0",
                           critical=True, domain="ops", dry_run=args.dry_run)
            print("hub 返回:", json.dumps(res, ensure_ascii=False))
            if args.dry_run is False:
                dispatch_note = ("请建卡 assignee=jev_gate 标题=【P0】%s %s"
                                 % (r.get("kind"), r.get("grade_note")))
                print("[JEV_GATE 派单] %s" % dispatch_note)
        if not p0:
            print("窗口内无 P0。")
        return 0

    if args.summary_p1:
        p1 = [r for r in graded if r["grade"] == "P1"]
        content = render_p1_summary(p1, rules)
        if not content:
            print("窗口内无 P1。")
            return 0
        now = datetime.now()
        fold = rules.get("night_window", {}).get("p1_fold_into_next_morning", True)
        if in_night_window(now, rules) and fold:
            print("夜间窗口：P1 汇总并入次日晨检，不单独发送。")
            print(content)
            return 0
        print(content)
        for tgt in rules.get("p1", {}).get("group_summary", {}).get("targets", []):
            res = hub_send(content, tgt, "chat_id", "alert:p1_summary",
                           critical=False, domain="ops", dry_run=args.dry_run)
            print("-> %s hub 返回: %s" % (tgt, json.dumps(res, ensure_ascii=False)))
        return 0

    if args.summary_p2:
        p2 = [r for r in graded if r["grade"] == "P2"]
        content = render_p2_summary(p2, rules)
        if not content:
            print("窗口内无 P2。")
            return 0
        print(content)
        for tgt in rules.get("p2", {}).get("group_summary", {}).get("targets", []):
            res = hub_send(content, tgt, "chat_id", "alert:p2_summary",
                           critical=False, domain="ops", dry_run=args.dry_run)
            print("-> %s hub 返回: %s" % (tgt, json.dumps(res, ensure_ascii=False)))
        return 0

    ap.print_help()
    return 1


def selftest(rules):
    """合成行过分级器，验证规则接线。"""
    cases = [
        ({"kind": "redeliver_cap_alert", "reason": "max_retry", "target": "oc_x", "ok": False}, "P0", "p0-2"),
        ({"kind": "hub", "reason": "", "target": "ou_x", "ok": True, "evidence": "receiver_verified"}, "routine", "-"),
        ({"kind": "auto:morning_report", "target": "ou_x", "ok": True}, "P2", "p2"),
        ({"kind": "hub", "target": "ou_x", "ok": False, "evidence": "dead_letter"}, "P1", "p1-1"),
        ({"kind": "auto:alert_watch", "target": "ou_x", "ok": False}, "P1", "p1-1"),
        ({"kind": "hub|deny:silent window", "target": "ou_x", "ok": False}, "routine", "-"),
        ({"kind": "auto:send_feishu|skip:max_retry", "reason": "max_retry", "target": "ou_x", "ok": False}, "P0", "p0-2"),
        ({"kind": "weird:unmapped_kind", "target": "oc_6b97bee8b5340e071d0fc10cc6c8569f", "ok": True}, "unknown_source", "u-1"),
        ({"kind": "auto:morning_report", "target": "ou_x", "ok": False}, "P1", "p1-1"),
        ({"kind": "hub", "target": "ou_x", "ok": False, "evidence": "dead_letter"}, "P1", "p1-1"),
    ]
    ctx = {"live_probe": False}
    bad = 0
    for row, want_grade, want_rule in cases:
        g, rule, note = grade_row(row, rules, ctx)
        ok = (g == want_grade and rule == want_rule)
        if not ok:
            bad += 1
            print("FAIL: %s -> %s/%s (want %s/%s) %s" %
                  (json.dumps(row, ensure_ascii=False), g, rule, want_grade, want_rule, note))
        else:
            print("ok  : %-10s %s" % (g, row.get("kind")))
    print("selftest: %d/%d pass" % (len(cases) - bad, len(cases)))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
