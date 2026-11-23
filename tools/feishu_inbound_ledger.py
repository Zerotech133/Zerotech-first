#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""飞书入站「日账」采集器：把"收到了但没处理"变成可对账、且能区分「被拒 / 丢了 / 看不见」。

为什么需要它
------------
`feishu_seen_message_ids.json` 只记「收到过哪些 message_id」（**24h TTL + 2048 容量，是滚动窗不是账本**），
`state.db` 只记「哪些真的变成了会话」——两者之间**没有任何关联字段**。准入拒绝的日志在
`profiles/<p>/logs/gateway.log`（INFO，含 reason/chat/msg），但没人读、也过不了夜。

本工具把三方对账落成我们自己的历史账，并**自带"证据源失效"自检**：
补丁丢了/上游改了日志格式时，"未解释"必须显示为 **未知(null)**，绝不能显示成 0——
否则会得出"一切正常"的错误结论（这正是本工具存在的理由）。

三方来源（全部只读）
--------------------
1. `profiles/<p>/feishu_seen_message_ids.json` → `{"message_ids": {id: seen_at_unix}}`（24h 滚动）
2. `profiles/<p>/logs/{gateway,agent}.log` → `[Feishu] DROP inbound event: reason=… chat=… msg=…`
   （两份日志同一条会各写一遍 → 按 (msg, ts) 去重）
3. `profiles/<p>/state.db` → `sessions where source='feishu'` + `messages.role='user'`（按日窗）

指标
----
处置率  = processed / seen
被拒率  = dropped   / seen
未解释率 = (seen - dropped - processed) / seen   ← **主报警指标**；证据不可用时为 null

用法
----
    python -X utf8 tools/feishu_inbound_ledger.py                # 今天，写账 + 追加历史
    python -X utf8 tools/feishu_inbound_ledger.py --date 2026-11-21 --json
    python -X utf8 tools/feishu_inbound_ledger.py --no-write     # 只打印
退出码：0=正常；1=有告警（未解释>0 或 证据不可用 或 数据缺口）；2=参数/环境错误。

history.jsonl 字段
------------------
date              账期（本地日）
first_generated_at 这一天**第一次**算出来的时间（同日重算不覆盖）
last_generated_at 这一天**最新一次**重算的时间（同日重算会更新）
generated_at      与 last_generated_at 同值（向后兼容别名，勿按字面理解成"首次"）
runs              同日累计重算次数（含首次）
content_hash      只覆盖指标、剔除时间戳；同数据同值，用于判定幂等
idempotent        本次重算与上次指标一致时为 true
verdict / checks  结论与自检命中项
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER_DIR = ROOT / "agent_platform" / "data" / "feishu_ledger"
HISTORY = LEDGER_DIR / "history.jsonl"
PROFILES_HOME = Path(os.environ.get("HERMES_PROFILES_DIR") or (Path.home() / ".hermes" / "profiles"))

DEDUP_CACHE_SIZE = 2048          # adapter: _DEFAULT_DEDUP_CACHE_SIZE
SEEN_TTL_HOURS = 24              # adapter: _FEISHU_DEDUP_TTL_SECONDS

# 新格式（补丁后）：带 msg，INFO 级
DROP_RE = re.compile(
    r"^(?P<ts>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+\s+\w+\s+(?P<logger>\S+):\s+\[Feishu\] DROP inbound event: "
    r"reason=(?P<reason>\S+)(?P<rest>.*)$")
MSG_RE = re.compile(r"msg=(\S+)")
CHAT_RE = re.compile(r"chat=(\S+)")
# 旧格式（上游默认）：DEBUG 且不含 msg —— 出现即说明补丁丢失
LEGACY_RE = re.compile(r"\[Feishu\] dropping inbound event:")


def _parse_ts(value) -> dt.datetime | None:
    if value is None:
        return None
    s = str(value)
    try:
        num = float(s)
        if num > 1e9:                       # unix 秒
            return dt.datetime.fromtimestamp(num)
    except ValueError:
        pass
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _seen(prof_dir: Path, day: dt.date) -> dict:
    p = prof_dir / "feishu_seen_message_ids.json"
    out = {}
    if not p.is_file():
        return {"total": 0, "in_window": {}, "max_hit": False}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"total": 0, "in_window": {}, "max_hit": False}
    ids = raw.get("message_ids") if isinstance(raw, dict) else None
    if not isinstance(ids, dict):
        return {"total": 0, "in_window": {}, "max_hit": False}
    for mid, ts in ids.items():
        when = _parse_ts(ts)
        if when and when.date() == day:
            out[mid] = when
    return {"total": len(ids), "in_window": out, "max_hit": len(ids) >= DEDUP_CACHE_SIZE}


def _drops(prof_dir: Path, day: dt.date) -> dict:
    """返回 {msg: {ts, reason, chat}}；同一个 (msg, ts) 出现在两份日志里只记一次。"""
    seen_keys, drops = set(), {}
    stats = {"lines": 0, "legacy": 0, "unparsed": 0}
    for name in ("gateway.log", "agent.log"):
        p = prof_dir / "logs" / name
        if not p.is_file():
            continue
        try:
            fh = open(p, encoding="utf-8", errors="ignore")
        except OSError:
            continue
        with fh:
            for line in fh:
                if "[Feishu]" not in line:
                    continue
                if LEGACY_RE.search(line):
                    stats["legacy"] += 1
                    continue
                m = DROP_RE.match(line.rstrip("\n"))
                if not m:
                    if "DROP inbound event" in line:
                        stats["unparsed"] += 1
                    continue
                ts = m.group("ts")
                if not ts.startswith(day.isoformat()):
                    continue
                msg_m, chat_m = MSG_RE.search(m.group("rest") or ""), CHAT_RE.search(m.group("rest") or "")
                msg = msg_m.group(1) if msg_m else ""
                key = (msg, ts)
                stats["lines"] += 1
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                drops[msg or ("%s@%s" % (m.group("reason"), ts))] = {
                    "ts": ts, "reason": m.group("reason"),
                    "chat": chat_m.group(1) if chat_m else ""}
    return {"by_msg": drops, "stats": stats}


def _processed(prof_dir: Path, day: dt.date) -> dict:
    """今日被处理的飞书消息数。

    2026-11-23 修正：原判据按「每个 feishu session 的 min(m.timestamp) 是否落在今天」统计，
    对持续多天的 DM 会话必然为假 —— 实测 zhaoyun 的 session 起于 11-22 00:33、
    11-23 08:20 与 09:41 各收到一条并已回复，但 min 仍是 11-22，导致 processed=0、
    verdict 被判成 unknown（"证据不可用"）。改为**按消息时间**统计今日窗口内的消息。
    """
    db = prof_dir / "state.db"
    if not db.is_file():
        return {"sessions": 0, "user_messages": 0}
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db.as_posix(), uri=True)
    except sqlite3.Error:
        return {"sessions": 0, "user_messages": 0}
    sids, user_msgs = set(), 0
    try:
        # 宽松窗口预过滤（±1 天）避免全表扫；精判仍交给 _parse_ts
        lo = dt.datetime.combine(day, dt.time.min).timestamp() - 86400
        hi = lo + 3 * 86400
        rows = con.execute(
            "select m.session_id, m.role, m.timestamp from messages m "
            "join sessions s on s.id = m.session_id "
            "where s.source = 'feishu' and m.timestamp >= ? and m.timestamp < ?",
            (lo, hi)).fetchall()
        for sid, role, ts in rows:
            when = _parse_ts(ts)
            if not when or when.date() != day:
                continue
            sids.add(sid)
            if (role or "").strip() == "user":
                user_msgs += 1
    except sqlite3.Error:
        pass
    finally:
        con.close()
    return {"sessions": len(sids), "user_messages": user_msgs}


def collect(day: dt.date, profiles: list[str] | None = None, profiles_home: Path | None = None) -> dict:
    home = Path(profiles_home) if profiles_home else PROFILES_HOME
    prof_dirs = sorted(p for p in home.iterdir() if p.is_dir()) if home.is_dir() else []
    if profiles:
        want = {p.lower() for p in profiles}
        prof_dirs = [p for p in prof_dirs if p.name.lower() in want]

    per, total = {}, {"seen": 0, "dropped": 0, "processed": 0, "sessions": 0,
                      "legacy_lines": 0, "unparsed_lines": 0, "reasons": {}, "unknown_profiles": []}
    for pd in prof_dirs:
        seen = _seen(pd, day)
        drop = _drops(pd, day)
        proc = _processed(pd, day)
        n_seen, n_drop = len(seen["in_window"]), len(drop["by_msg"])
        n_proc = proc["user_messages"]
        # 2026-11-23 修正：原来只认 drop 一条证据链 —— seen>0 且 drop=0 就判「证据不可用」，
        # 但「全部消息都正常处理、一条都没被拒」恰恰是这个形态（实测 zhaoyun seen=2/drop=0/proc=2）。
        # 改为 drop 与 processed 任一有迹可循即视为证据可用；两者都空才判未知。
        available = (n_seen == 0) or (n_drop > 0) or (n_proc > 0)
        unexplained = None if not available else max(0, n_seen - n_drop - n_proc)
        status = "ok"
        if n_seen and n_drop == 0 and n_proc == 0:
            status = "unknown"        # 两个证据源都空：绝不能报成 0
        elif unexplained:
            status = "unexplained"
        if n_seen or n_drop or n_proc or drop["stats"]["legacy"]:
            per[pd.name] = {
                "seen": n_seen, "dropped": n_drop, "processed": n_proc,
                "sessions": proc["sessions"], "unexplained": unexplained, "status": status,
                "evidence_available": available, "seen_cache_total": seen["total"],
                "seen_cache_full": seen["max_hit"],
                "drop_lines": drop["stats"]["lines"], "legacy_debug_lines": drop["stats"]["legacy"],
                "unparsed_lines": drop["stats"]["unparsed"],
                "drops": drop["by_msg"],
                "seen_ids": {k: v.strftime("%H:%M:%S") for k, v in sorted(seen["in_window"].items(), key=lambda kv: kv[1])},
            }
            total["seen"] += n_seen
            total["dropped"] += n_drop
            total["processed"] += n_proc
            total["sessions"] += proc["sessions"]
            total["legacy_lines"] += drop["stats"]["legacy"]
            total["unparsed_lines"] += drop["stats"]["unparsed"]
            for meta in drop["by_msg"].values():
                total["reasons"][meta["reason"]] = total["reasons"].get(meta["reason"], 0) + 1
            if not available:
                total["unknown_profiles"].append(pd.name)

    generated_at = dt.datetime.now().replace(microsecond=0).isoformat()
    # ---- 四项自检 ----
    checks = []
    if total["legacy_lines"]:
        checks.append({"id": "parse_rate", "level": "alert",
                       "detail": "出现 %d 行旧格式（DEBUG、无 msg）——补丁已丢失，reason 可看但无法关联 msg；"
                                 "修复：python -X utf8 tools/apply_hermes_patches.py --apply"
                                 % total["legacy_lines"]})
    if total["seen"] and not total["dropped"] and not total["unknown_profiles"]:
        checks.append({"id": "drop_line_missing", "level": "alert",
                       "detail": "seen=%d 但 dropped=0：要么真没丢，要么补丁/日志格式失效——未解释记为「未知」"
                                 % total["seen"]})
    elif total["seen"] and not total["dropped"]:
        checks.append({"id": "drop_line_missing", "level": "alert",
                       "detail": "seen=%d 但 dropped=0（涉及 profile：%s）：证据源不可用，未解释记为「未知」"
                                 % (total["seen"], total["unknown_profiles"])})
    gap = total["seen"] - total["dropped"] - total["processed"]
    if gap > 0 and not total["unknown_profiles"]:
        checks.append({"id": "unexplained_gap", "level": "alert",
                       "detail": "seen=%d 中 %d 条既无 DROP 行也无对应会话：真的可能被静默丢弃，需人工追"
                                 % (total["seen"], gap)})
    if total["unparsed_lines"]:
        checks.append({"id": "parse_rate", "level": "warn",
                       "detail": "%d 行含 'DROP inbound event' 但不符合当前格式（上游可能改了行格式）"
                                 % total["unparsed_lines"]})
    full = [p for p, v in per.items() if v["seen_cache_full"]]
    if full:
        checks.append({"id": "seen_overflow", "level": "warn",
                       "detail": "以下 profile 的去重缓存已满（%d），分母被截断：%s" % (DEDUP_CACHE_SIZE, full)})
    if not HISTORY.exists():
        pass
    else:
        last = None
        for line in HISTORY.read_text(encoding="utf-8").splitlines()[-20:]:
            try:
                rec = json.loads(line)
                last = max(last, rec.get("generated_at", "")) if last else rec.get("generated_at")
            except ValueError:
                continue
        if last:
            try:
                gap = (_parse_ts(generated_at) or dt.datetime.now()) - (_parse_ts(last) or dt.datetime.now())
            except (TypeError, ValueError):
                gap = None
            if gap and gap > dt.timedelta(hours=SEEN_TTL_HOURS):
                checks.append({"id": "ttl_gap", "level": "warn",
                               "detail": "距上次采集 %s（>%dh）：期间数据已过 TTL，不可补算"
                                         % (str(gap).split(".")[0], SEEN_TTL_HOURS)})

    rec = {
        "schema": "feishu_inbound_ledger/v1",
        "date": day.isoformat(),
        "generated_at": generated_at,
        "profiles_home": str(home),
        "window": "local-day; seen 来自 24h 滚动窗（TTL=%dh, cap=%d）" % (SEEN_TTL_HOURS, DEDUP_CACHE_SIZE),
        "profiles": per,
        "total": {k: total[k] for k in ("seen", "dropped", "processed", "sessions",
                                        "legacy_lines", "unparsed_lines", "reasons", "unknown_profiles")},
        "ratios": {
            "processed_over_seen": (round(total["processed"] / total["seen"], 3) if total["seen"] else None),
            "dropped_over_seen": (round(total["dropped"] / total["seen"], 3) if total["seen"] else None),
            "unexplained_over_seen": (None if total["unknown_profiles"]
                                      else (round(max(0, total["seen"] - total["dropped"] - total["processed"])
                                                  / total["seen"], 3) if total["seen"] else 0.0)),
        },
        "checks": checks,
        "verdict": ("unknown（证据源不可用）" if total["unknown_profiles"]
                    else ("alert" if any(c["level"] == "alert" for c in checks)
                          else ("warn" if checks else "ok"))),
    }
    # content_hash 只覆盖"数据"，不含 generated_at —— 同日同数据重算必须得到同一个值
    rec["content_hash"] = content_hash(rec)
    rec["last_generated_at"] = rec["generated_at"]     # 同值别名，见 write_ledger 的命名纪律
    return rec


def content_hash(rec: dict) -> str:
    payload = {
        "date": rec.get("date"),
        "total": rec.get("total"),
        "ratios": rec.get("ratios"),
        "checks": [(c.get("id"), c.get("level")) for c in rec.get("checks") or []],
        "profiles": {k: {kk: vv for kk, vv in v.items()
                         if kk in ("seen", "dropped", "processed", "sessions", "unexplained",
                                   "status", "evidence_available", "seen_cache_full",
                                   "drop_lines", "legacy_debug_lines", "unparsed_lines")}
                     for k, v in (rec.get("profiles") or {}).items()},
    }
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True)
                          .encode("utf-8")).hexdigest()[:16]


def write_ledger(rec: dict, directory: Path, history: Path) -> dict:
    """落账：当日 JSON 覆盖写；history.jsonl **按 date 去重**（同日重跑替换该行）。

    返回 {"daily": path, "history_rows": n, "replaced": bool, "runs": n}
    """
    directory.mkdir(parents=True, exist_ok=True)
    daily = directory / ("%s.json" % rec["date"])
    daily.write_text(json.dumps(rec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    rows, prev = [], None
    if history.exists():
        for line in history.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if item.get("date") == rec["date"]:
                prev = item          # 同日旧行：丢弃，稍后用新行替换
                continue
            rows.append(item)
    # 命名纪律（2026-11-21 t21）：本行的 generated_at 指"最新一次重算"，与 first_generated_at 相对。
    # 为免误读（名字像"首次"、实际是"最新"），加 last_generated_at 作为主字段；
    # generated_at 保留为同值别名，向后兼容既有消费方。
    compact = {"date": rec["date"],
               "last_generated_at": rec["generated_at"],
               "generated_at": rec["generated_at"],
               "total": rec["total"], "ratios": rec["ratios"],
               "verdict": rec["verdict"], "content_hash": rec["content_hash"],
               "checks": [c["id"] for c in rec["checks"]]}
    if prev:
        compact["first_generated_at"] = prev.get("first_generated_at") or prev.get("generated_at")
        compact["runs"] = int(prev.get("runs") or 1) + 1
        if prev.get("content_hash") == rec["content_hash"]:
            compact["idempotent"] = True
    else:
        compact["first_generated_at"] = rec["generated_at"]
        compact["runs"] = 1
    rows.append(compact)
    rows.sort(key=lambda r: r.get("date") or "")
    history.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                       encoding="utf-8")
    return {"daily": daily, "history_rows": len(rows), "replaced": bool(prev),
            "runs": compact["runs"], "idempotent": compact.get("idempotent", False)}


def _write_ledger_compat(rec: dict) -> dict:
    return write_ledger(rec, LEDGER_DIR, HISTORY)


def render(rec: dict) -> str:
    t = rec["total"]
    lines = ["[feishu_inbound_ledger] %s  verdict=%s" % (rec["date"], rec["verdict"]),
             "  seen=%d dropped=%d processed=%d 未解释=%s"
             % (t["seen"], t["dropped"], t["processed"],
                "未知" if rec["ratios"]["unexplained_over_seen"] is None
                else rec["ratios"]["unexplained_over_seen"]),
             "  处置率=%s 被拒率=%s"
             % (rec["ratios"]["processed_over_seen"], rec["ratios"]["dropped_over_seen"])]
    for name, v in sorted(rec["profiles"].items()):
        lines.append("   %-12s seen=%-3d dropped=%-3d processed=%-3d 未解释=%-5s %s"
                     % (name, v["seen"], v["dropped"], v["processed"],
                        "未知" if v["unexplained"] is None else v["unexplained"], v["status"]))
    if rec["checks"]:
        lines.append("  自检:")
        for c in rec["checks"]:
            lines.append("    [%s] %s: %s" % (c["level"], c["id"], c["detail"]))
    return "\n".join(lines)


def _emit_alert(rec: dict) -> str:
    """非 ok 时把告警落 outbox（可审计），并尝试走飞书 webhook。

    走 agent_platform.notify.outbox：没有 webhook 凭据时返回 webhook_not_configured，
    消息保持 queued——**不假装发送**（该模块的既有纪律）。
    """
    body = render(rec)
    try:
        sys.path.insert(0, str(ROOT / "agent_platform"))
        from notify import outbox  # type: ignore
        mid = outbox.enqueue(
            title="飞书入站对账异常 → A0（%s）" % rec["date"],
            body=body, kind="notify", ref="feishu_ledger:%s" % rec["date"])
        try:
            res = outbox.send(mid)
            return "enqueued:%s send:%s" % (mid, (res or {}).get("status") or res)
        except Exception as exc:                      # noqa: BLE001
            return "enqueued:%s send-failed:%s" % (mid, type(exc).__name__)
    except Exception as exc:                          # noqa: BLE001
        path = LEDGER_DIR / "alerts.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="") as fh:
            fh.write(json.dumps({"date": rec["date"], "verdict": rec["verdict"],
                                 "body": body, "error": str(exc)[:200]},
                                ensure_ascii=False) + "\n")
        return "fellback-to-file:%s" % path.name


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="飞书入站日账采集器（只读）")
    ap.add_argument("--date", default="today", help="today 或 YYYY-MM-DD")
    ap.add_argument("--profiles", default="", help="逗号分隔，默认全部")
    ap.add_argument("--no-write", action="store_true", help="只打印不落盘")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--profiles-home", default="", help="覆盖 profiles 根")
    ap.add_argument("--alert", action="store_true", help="非 ok 时落 outbox 并尝试飞书告警")
    ap.add_argument("--out-dir", default="", help="覆盖落盘目录（测试用；history 落在同目录）")
    args = ap.parse_args(argv)

    global PROFILES_HOME
    if args.profiles_home:
        PROFILES_HOME = Path(args.profiles_home)
    if not PROFILES_HOME.is_dir():
        print("ERROR: profiles 根不存在：%s" % PROFILES_HOME, file=sys.stderr)
        return 2
    day = dt.date.today() if args.date == "today" else dt.date.fromisoformat(args.date)
    rec = collect(day, [p for p in args.profiles.split(",") if p] or None)

    if args.json:
        print(json.dumps(rec, ensure_ascii=False, indent=1))
    else:
        print(render(rec))

    if not args.no_write:
        out_dir = Path(args.out_dir) if args.out_dir else LEDGER_DIR
        w = write_ledger(rec, out_dir, out_dir / "history.jsonl")
        print("\n已写：%s（content_hash=%s%s）"
              % (w["daily"], rec["content_hash"],
                 "；同日重算，history 已替换该行并计为第 %d 次" % w["runs"] if w["replaced"] else "；history 新增 1 行"))
        if w["replaced"]:
            print("幂等：%s（history 行数保持 %d）"
                  % ("数据一致" if w.get("idempotent") else "数据有变化，已覆盖当日行", w["history_rows"]))

    if args.alert and rec["verdict"] != "ok":
        print("告警：" + _emit_alert(rec))
    return 0 if rec["verdict"] in ("ok", "warn") else 1


if __name__ == "__main__":
    raise SystemExit(main())
