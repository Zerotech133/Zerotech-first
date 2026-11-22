# -*- coding: utf-8 -*-
"""自愈 Agent —— 只做「知道该怎么修」的那几件事。

为什么要有它（2026-11-12）
--------------------------
tdx_sector_daily 断供 25 天，四道防线全都没响。事后复盘发现：不是没人写检查，
是**检查报出来的东西没人能直接下手**——「dead」底下压着六种问题，修法互斥：

  上游没这张表 → 改契约        our_gap      → 自己补拉
  上游断供     → 等或切源      存量冻结     → 不该报
  自建表断供   → 修本地导出    账实不符     → 先修账

这个 Agent 只认「我方可控且有明确修法」的那三类，其余一律不动、只写进报告。
权限边界是硬的（用户 2026-11-12 裁定）：

  允许：resync（重跑增量）/ backfill（补缺口，含修账）/ switch（切备用源，只出建议）
  禁止：改容差、改口径、重建表、删数据、动 P0 名单。

三条保护（都是踩过的坑）
------------------------
1. **盘中不重跑**。11:30 重跑增量会拉到半截日线，把当天的半成品写进分片，
   收盘后同步又会 append 一次 → 同一天两条记录，图上的当日 K 线会跳。
   只允许 15:30 之后执行，盘前一律 dry-run。
2. **24h 防抖**。同表同动作一天最多一次。没有这个，一个持续断供的表会被
   每个小时重跑一次，日志被淹没，且真问题（上游没了）永远修不好。
3. **单轮最多 5 个动作**。防雪崩：真出大事时，20 张表同时重跑会把远端打挂，
   反而更晚恢复。

用法
----
  python heal_agent.py                 # 只看要做什么（默认 dry-run）
  python heal_agent.py --apply         # 真执行（仅 resync/backfill；switch 永远只出建议）
  python heal_agent.py --only ts_rt_min
  python heal_agent.py --history       # 看最近的执行记录

退出码恒 0：Task Scheduler 的退出码语义是「任务跑完了吗」，不是「业务结论好不好」。
业务结论写日志独立行 + JSON 字段（2026-11-12 判例，曾被 business rc 污染成假失败）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

REPORTS = os.path.join(HERE, "reports")
HEALTH = os.path.join(REPORTS, "contract_health.json")
LEDGER = os.path.join(REPORTS, "heal_log.jsonl")
MANIFEST = os.path.join(HERE, "data", "tdx", "_manifest.json")
DATA_DIR = os.path.join(HERE, "data", "tdx")
SYNC = os.path.join(HERE, "tdx_sync.py")

# 白名单：动作 -> 允许的 cause。不在表里的 cause 一律不动。
ALLOWED = {
    "resync": {"our_gap", "upstream_dead"},      # upstream_dead 也重跑一次：便宜，且能证伪
    "backfill": {"ledger_mismatch"},
    "switch": {"upstream_dead"},                 # 只出建议，不真切
}

# 按表硬排除：cause 判对了，但「按这个 cause 的通用修法」对这几张表是破坏性的。
# 2026-11-12 挂计划任务前逐条复核真实落盘链路时挖出来的，两条都是实证：
#   · 新闻三表写进 tdx_info.db（SQLite），且 CREATE TABLE 里【没有主键】。
#     sync_sqlite_table 用 INSERT OR IGNORE 去重，无主键时 IGNORE 不生效 ——
#     重置账本全量重拉 = 把 41万/22万/15万行整份复制一遍。
#     它们在 parquet 视角下"没有分片"是体检器的读法错了，不是账实不符。
#   · ts_rt_min 的 sync_rtmin() 只补「本地最新那一天」（滚动窗口），
#     本地停在 10-23 就永远只重拉 10-23，resync 不可能追上后面的日子；
#     而全量重拉要面对上游 7765 万行（本地只有 60 万），数小时起步，
#     远超本任务 PT2H 上限。必须单独排程，不能在夜间自愈里顺手做。
MANUAL_TABLES = {
    "stock_news": "SQLite 表由 TdxSync_C_低频 每晚增量；唯一索引已补(11-12)，无需 heal 补",
    "stock_notice": "SQLite 表由 TdxSync_C_低频 每晚增量；唯一索引已补(11-12)，无需 heal 补",
    "stock_report": "SQLite 表由 TdxSync_C_低频 每晚增量；唯一索引已补(11-12)，无需 heal 补",
    "ts_rt_min": "专用同步只补最新本地日；全量 7765万行数小时，超 PT2H，须单独排程",
}

# 永远不自动执行的动作原因（写清楚，免得下次有人以为忘了做）
MANUAL = {
    "upstream_frozen": "存量冻结：上游自己也停在很久以前，修不了也不该修",
    "local_built": "本地自建表：要修的是本地导出链路，不在同步任务里",
    "no_upstream_table": "契约写错表名：改名单，不是补数据",
    "contract_bug": "契约写错表名：改名单，不是补数据",
    "upstream_unreachable": "探不通上游：网络问题，重试无意义",
    "unknown": "判不出原因：先看清再说",
    "no_gap": "上游也没更多数据：本地不落后，无需动作",
}

# 切源候选：只出证据，不动口径（用户 2026-11-12 裁定：板块源先只做证据）
SWITCH_CANDIDATE = {
    "tdx_sector_daily": {"to": "ts_ths_daily",
                         "why": "同花顺板块日线，上游活跃（本地 lag=1），字段名不同需映射"},
    "tdx_sector_min": {"to": "ts_ths_daily",
                       "why": "分钟级无同源替代，只能退到日频"},
}

POST_CLOSE_HHMM = 1530
MAX_ACTIONS = 5

# 防抖窗口 20h，不是 24h。任务每天 19:20 跑，若窗口取 24h：
# 昨天 19:20:05 成功、今天 19:20:00 启动 → 19:20:05 >= 今天-24h(昨天19:20:00) 成立
# → 被自己昨天那条记录挡掉，变成「隔天补一次」。20h 留出 4h 余量，
# 日任务永远能重试，小时级看门狗仍然被限成一天一次。
DEFER_HOURS = 20


def _now():
    return dt.datetime.now()


def _in_trading_hours(now):
    """盘中不重跑增量：会拉到半截数据，收盘后再 append 一次，当天两条记录。"""
    if now.weekday() >= 5:
        return False
    return 900 <= now.hour * 100 + now.minute < POST_CLOSE_HHMM


def _load_health():
    if not os.path.exists(HEALTH):
        return None
    try:
        return json.load(open(HEALTH, encoding="utf-8"))
    except Exception:
        return None


def _history():
    if not os.path.exists(LEDGER):
        return []
    rows = []
    for line in open(LEDGER, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def _recent(tbl, action, hours=DEFER_HOURS):
    """24h 防抖：同表同动作只做一次。

    只认 apply=True 的记录 —— dry-run 写进日志的也算的话，第二天真跑时
    会被自己的计划挡掉（看得见「已执行过」却什么都没执行过）。
    """
    cut = _now() - dt.timedelta(hours=hours)
    for r in reversed(_history()):
        if r.get("table") != tbl or r.get("action") != action:
            continue
        if not r.get("apply"):
            continue
        try:
            if dt.datetime.strptime(r["at"], "%Y-%m-%d %H:%M:%S") >= cut:
                return True
        except Exception:
            continue
    return False


def _log(rec):
    os.makedirs(REPORTS, exist_ok=True)
    with open(LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _parts_empty(tbl):
    """分片目录里真的没有 parquet 才算「没落地」。"""
    d = os.path.join(DATA_DIR, tbl)
    if not os.path.isdir(d):
        return True
    return not any(x.endswith(".parquet") for x in os.listdir(d))


def _run(cmd, timeout=900):
    t0 = dt.datetime.now()
    try:
        p = subprocess.run(cmd, cwd=HERE, capture_output=True, timeout=timeout)
        out = (p.stdout or b"").decode("utf-8", "replace")[-800:]
        err = (p.stderr or b"").decode("utf-8", "replace")[-800:]
        return {"rc": p.returncode, "out": out, "err": err,
                "sec": round((dt.datetime.now() - t0).total_seconds(), 1)}
    except subprocess.TimeoutExpired:
        return {"rc": "timeout", "err": "超过 %ss" % timeout,
                "sec": round((dt.datetime.now() - t0).total_seconds(), 1)}
    except Exception as e:
        return {"rc": "exc", "err": str(e)[:300], "sec": 0}


def _snap(tbl):
    """(数据日, manifest 记的行数)：判「跑完了到底有没有前进」的两个独立证据。

    只看 asof 会误判 —— 分片不按日期排序，新行可能 append 进旧分片，末片 max 不动。
    只看 rows 会误判 —— 覆盖写不会让 rows 涨。
    两个一起看，任一前进就算前进。
    """
    asof = None
    try:
        import contract_health as H        # 延迟导入：pandas 不在本模块的启动路径上
        cols = H._schema(tbl)
        if cols:
            dcol, _ = H._resolve_dcol(tbl, cols)
            if dcol:
                asof = H._fast_asof(tbl, dcol)
    except Exception:
        pass
    rows = None
    try:
        rows = (json.load(open(MANIFEST, encoding="utf-8")).get(tbl) or {}).get("rows")
    except Exception:
        pass
    return {"asof": asof, "rows": rows}


def _verdict(before, after, rc):
    """rc=0 不等于修好了。

    这条判据专门挡「跑完了、数据没动」——2026-11-12 的教训是：任务显示成功、
    rc=0、日志一行不少，但目标状态没变，比报错更难发现（报错会重试，成功不会）。
    返回 (ok, note)：
      rc!=0               -> (False, None)
      有前进              -> (True,  "advanced")
      rc=0 但原地不动      -> (None,  "ran_no_progress")  不记成功，也不记失败
    """
    if rc != 0:
        return False, None
    moved = ((after.get("asof") or "") > (before.get("asof") or "")
             or (after.get("rows") or 0) > (before.get("rows") or 0))
    return (True if moved else None), ("advanced" if moved else "ran_no_progress")


def do_resync(rec, apply):
    """重跑增量：tdx_sync 自带进程锁，重复调用会静默退 0，安全。"""
    cmd = [sys.executable, SYNC, "--tables", rec["table"]]
    if not apply:
        return {"action": "resync", "ok": None, "cmd": " ".join(cmd), "skipped": "dry-run"}
    before = _snap(rec["table"])
    r = _run(cmd)
    after = _snap(rec["table"])
    ok, note = _verdict(before, after, r.get("rc"))
    return {"action": "resync", "ok": ok, "note": note,
            "asof_before": before.get("asof"), "asof_after": after.get("asof"),
            "cmd": " ".join(cmd), **r}


def do_backfill(rec, apply):
    """补缺口 = 修账 + 重拉。

    ledger_mismatch 的成因是 manifest 记着行数、分片却不存在（可能被清理过）。
    增量任务看到 done=True 就不再拉，所以必须先把这个表的账改成「没拉过」。
    改账前强制备份 manifest —— 这一步动的是账本，不能没有回退点。
    """
    tbl = rec["table"]
    if not _parts_empty(tbl):
        return {"action": "backfill", "ok": False,
                "skipped": "分片目录非空，重置账本会造成重复写入，改人工处理"}
    cmd = [sys.executable, SYNC, "--tables", tbl]
    if not apply:
        return {"action": "backfill", "ok": None, "cmd": " ".join(cmd),
                "skipped": "dry-run（会先备份 manifest 再重置该表条目）"}

    stamp = _now().strftime("%Y%m%d-%H%M%S")
    bak = "%s.bak-heal-%s" % (MANIFEST, stamp)
    shutil.copy2(MANIFEST, bak)
    try:
        m = json.load(open(MANIFEST, encoding="utf-8"))
        m[tbl] = {"offset": 0, "part": 0, "rows": 0, "done": False,
                  "reset_by": "heal_agent", "reset_at": stamp}
        with open(MANIFEST, "w", encoding="utf-8") as f:
            json.dump(m, f, ensure_ascii=False)
    except Exception as e:
        return {"action": "backfill", "ok": False, "err": "改账失败: %s" % str(e)[:200],
                "manifest_bak": bak}
    before = _snap(tbl)          # 此时账已重置为 rows=0，拉成功就一定有前进
    r = _run(cmd)
    after = _snap(tbl)
    ok, note = _verdict(before, after, r.get("rc"))
    return {"action": "backfill", "ok": ok, "note": note,
            "asof_before": before.get("asof"), "asof_after": after.get("asof"),
            "cmd": " ".join(cmd), "manifest_bak": bak, **r}


def do_switch(rec, apply):
    """切备用源：**永远只出建议**。

    切源不是换个表读那么简单 —— 字段映射、板块代码体系、覆盖范围都要重验，
    一动就会改结论。用户 2026-11-12 明确裁定：板块源先只做证据、不动口径。
    """
    cand = SWITCH_CANDIDATE.get(rec["table"])
    if not cand:
        return {"action": "switch", "ok": None, "skipped": "无登记的备用源"}
    return {"action": "switch", "ok": None, "proposal": cand,
            "skipped": "只出建议，不自动切（改口径需人工裁定）"}


DOERS = {"resync": do_resync, "backfill": do_backfill, "switch": do_switch}


def plan(rows, only=None):
    """给每条红项定一个动作（或明确记为「不动 + 为什么」）。"""
    out = []
    for r in rows:
        if only and r["table"] not in only:
            continue
        # contract_health 的 ALERT 含 shrink（日期在走但行数塌了），
        # 旧白名单漏掉它 -> 体检报警、自愈整条不接。
        if r["status"] not in ("dead", "absent", "late", "shrink"):
            continue
        cause = r.get("cause")
        if not cause or cause in MANUAL:
            continue
        if (r.get("n_consumers") or 0) == 0:
            continue                      # 没有下游在用，修了也是白修
        if r["table"] in MANUAL_TABLES:
            continue                      # 通用修法对这张表是破坏性的，见 MANUAL_TABLES
        for action, causes in ALLOWED.items():
            if cause in causes:
                out.append({"table": r["table"], "cause": cause, "action": action,
                            "tier": r["tier"], "lag": r["lag"],
                            "consumers": r["n_consumers"],
                            "owner": r["owner"]})
                break
    # 排序：先做「我方有明确修法」的，同级再按影响面。
    # 单轮只有 5 个名额，不能被「大概率白跑」的占掉 —— upstream_dead 表示上游
    # 自己也停了，重跑只是证伪（便宜，值得做，但不该排在能修好的前面）。
    # 2026-11-12 实测：纯按消费方排序，前 5 名里两个是 upstream_dead（板块日线 37 家），
    # 而 ts_rt_min / stock_news 这些真能补的排到下一轮去了。
    prefs = {"our_gap": 0, "ledger_mismatch": 0, "upstream_dead": 1}
    out.sort(key=lambda x: (prefs.get(x["cause"], 9), -x["consumers"], x["table"]))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真执行（默认只出计划）")
    ap.add_argument("--only", default="", help="只处理这些表，逗号分隔")
    ap.add_argument("--history", action="store_true")
    ap.add_argument("--max-actions", type=int, default=MAX_ACTIONS)
    args = ap.parse_args(argv)

    if args.history:
        rows = _history()[-40:]
        if not rows:
            print("（无执行记录）")
            return 0
        for r in rows:
            print("%-19s %-9s %-9s ok=%-5s %s"
                  % (r.get("at"), r.get("table"), r.get("action"),
                     r.get("ok"), (r.get("skipped") or r.get("err") or "")[:60]))
        return 0

    h = _load_health()
    if not h:
        print("没有体检结果，先跑 contract_health.py")
        return 0

    now = _now()
    trading = _in_trading_hours(now)
    only = {x.strip() for x in args.only.split(",") if x.strip()} or None
    tasks = plan(h["tables"], only)

    print("自愈计划 · %s   体检基准=%s   红项=%s"
          % (now.strftime("%Y-%m-%d %H:%M"), h.get("base_asof"), h.get("counts")))
    if trading:
        # 别用 hhmm 直接相减：1530-1152=378，那不是 3 小时 78 分。
        # 2026-11-12 实测打出过「还有 3 小时 78 分钟」。分钟必须走 timedelta。
        close = now.replace(hour=POST_CLOSE_HHMM // 100,
                            minute=POST_CLOSE_HHMM % 100, second=0, microsecond=0)
        mins = max(0, int((close - now).total_seconds() // 60))
        print("【盘中】还有 %d 小时 %d 分钟到收盘窗口。盘中重跑会拉到半截日线，"
              "收盘再 append 一次会写重当天记录 —— 本次一律 dry-run。"
              % (mins // 60, mins % 60))
    if not tasks:
        print("没有可自动处理的项（其余红项属于：上游断供/存量冻结/自建表/契约错，一律人工）")
        return 0

    applied, deferred = [], []
    for t in tasks:
        if len(applied) >= args.max_actions:
            deferred.append(t)
            continue
        if _recent(t["table"], t["action"]):
            t["skipped"] = "24h 内已执行过，防抖跳过"
            deferred.append(t)
            continue
        apply = args.apply and not trading
        res = DOERS[t["action"]]({"table": t["table"]}, apply)
        rec = {"at": now.strftime("%Y-%m-%d %H:%M:%S"), "table": t["table"],
               "cause": t["cause"], "action": t["action"], "apply": apply,
               "ok": res.get("ok"), "note": res.get("note"),
               "asof_after": res.get("asof_after"),
               "skipped": res.get("skipped"),
               "err": res.get("err") or (res.get("out") or "")[-200:] or res.get("proposal"),
               "sec": res.get("sec")}
        if apply:
            _log(rec)     # dry-run 不落 jsonl：否则日志里全是没发生的动作
        applied.append(rec)
        print("  %-8s %-22s cause=%-15s ok=%-5s %s"
              % (t["action"], t["table"], t["cause"], res.get("ok"),
                 (res.get("skipped") or res.get("note") or res.get("err") or "")[:56]))

    if deferred:
        print("\n留给下一轮 %d 项（防抖 / 超单轮上限 %d）："
              % (len(deferred), args.max_actions))
        for t in deferred[:10]:
            print("  %-22s %-8s %s" % (t["table"], t["action"], t.get("skipped", "超上限")))

    by_table = [r for r in h["tables"]
                if r["table"] in MANUAL_TABLES
                and r["status"] in ("dead", "absent", "late")]
    if by_table:
        print("\n按表硬排除 %d 项（cause 判对了，但通用修法会伤数据）：" % len(by_table))
        for r in sorted(by_table, key=lambda x: -(x.get("n_consumers") or 0)):
            print("  %-22s %-16s %s"
                  % (r["table"], r.get("cause"), MANUAL_TABLES[r["table"]]))

    manual = [r for r in h["tables"]
              if r["status"] in ("dead", "absent", "late")
              and r.get("cause") in MANUAL and (r.get("n_consumers") or 0) > 0]
    if manual:
        print("\n需要人工的 %d 项（Agent 不碰）：" % len(manual))
        seen = set()
        for r in sorted(manual, key=lambda x: -(x.get("n_consumers") or 0)):
            why = MANUAL[r["cause"]]
            if why in seen:
                continue
            seen.add(why)
            print("  %-22s %-16s %s" % (r["table"], r["cause"], why))

    print("\n本轮执行 %d 项（apply=%s）；记录 -> %s"
          % (len(applied), args.apply and not trading, LEDGER))
    return 0


if __name__ == "__main__":
    sys.exit(main())
