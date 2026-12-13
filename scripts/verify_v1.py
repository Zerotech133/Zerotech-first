#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""V1 可跑版 · 五条断言机检（只读，不写任何业务账本）

用法：
    python -X utf8 scripts/verify_v1.py                 # 当日（Asia/Shanghai）
    python -X utf8 scripts/verify_v1.py --day 2026-12-04
    python -X utf8 scripts/verify_v1.py --json           # 机读
    python -X utf8 scripts/verify_v1.py --selftest       # 负向自测：故意弄坏一条，断言 rc=1
    python -X utf8 scripts/verify_v1.py --only C3 --inject-fail C3   # 单条 + 注入故障

判据（2026-12-04 与队长定稿，不是最初计划版）：
  A 全链：当日 run 目录产物齐 + 每步 rc 有记录（rc≠0 只允许「测试套件」白名单）+ 第 11 步这类
          设计内跳过有明确留痕 + 第 12/13 步三态（written 必须产物在 / skipped 必须留痕）
  B 五态：dispatch --list ≥1 张 done，且 tasks.json 该条 legion_worker=true
          （该卡账本是 aborted —— 「队列 done」≠「账本闭环」，两者必须分开读）
  C1 私聊通道可用：push_flow.jsonl 有 ok=true / evidence=receiver_verified
  C2 告警穿透静默窗：22:00-07:30 内有一条告警类送达（ok=true + receiver_verified）
  C3 非 critical 不静默消失：当日有 deny 记录；告警类 deny 必须落 dead_letter（可查），
      但**不主张「补达必然」**（12-03 有 29 条 skip:max_retry 重试耗尽是反例）
  D 报告可重算：同日两次 ops_report dry-run 的 body_sha 逐字一致
  E 数据自证：datasource_stale.json as_of=当日 + 分诊表 unclassified=0；
      负向两向用**日粒度等价构造**（20 天前必 stale / 1 分钟前必 fresh），
      原计划的 3h/1m 在 fresh<=3 下不成立（检测器按 date 算天数），这里以 E3b 记录该纠正。

退出码：0=全 PASS；1=有 FAIL；2=无 FAIL 但有 UNVERIFIED（**不是全绿**）。
UNVERIFIED 只在「机制没到可判定点」时出现（例如当日无告警流量）；证据缺失一律判 FAIL，不判 UNVERIFIED。

**本机读退出码的坑（实测）**：本机 `python` = `C:\PythonSilent\python.exe`、`C:\Program Files\Python311\python.exe`
也是 GUI 子系统 exe —— 在 PowerShell 里 `& python ...; $LASTEXITCODE` **读不到真实退出码**（变量不会被更新，
且管道重定向会出现 `OSError: [Errno 22] Invalid argument`）。要机读 rc，用下面两种之一：
    $p = Start-Process -FilePath "C:\Program Files\Python311\python.exe" `
         -ArgumentList '-X','utf8','scripts/verify_v1.py','--day','2026-12-04' `
         -NoNewWindow -Wait -PassThru -RedirectStandardOutput $env:TEMP\v1.out.txt
    "exit=$($p.ExitCode)"
    # 或在任意 Python 父进程里 subprocess.run(...).returncode
屏幕最后一行 `汇总：… → rc=N` 与退出码同源，可当人读兜底。

只读保证：本脚本只 open(...,'r')/subprocess 只读命令（dispatch --list、ops_report dry-run、
check_datasource_stale 的 scan/classify 函数），临时夹具只写系统 TEMP 并在结束时删除。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

CN_TZ = timezone(timedelta(hours=8))
PASS, FAIL, UNVERIFIED = "PASS", "FAIL", "UNVERIFIED"

# 静默窗（与 push_admin_server.py 闸1 一致）：22:00-07:30
SILENT_START = 22 * 60
SILENT_END = 7 * 60 + 30

# 14 段（以代码标号为准：[1/14]…[14/14]，见 work/daily_accumulate.py）
STEPS = [
    (1, "全链"), (2, "测试套件"), (3, "数据源新鲜度"), (4, "次日对账"), (5, "本地冷备"),
    (6, "链路指纹"), (7, "提取裁决"), (8, "子系统状态"), (9, "授权签发"), (10, "模拟撮合"),
    (11, "模拟市场日结"), (12, "运营日报"), (13, "组合复盘"), (14, "生成日报"),
]
# rc≠0 白名单：按命令特征判，不按步号 —— 测试套件失败是「代码质量问题」，设计内不阻塞累积
RC_WHITELIST_CMD = ("test_suite.py",)


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
class Ctx:
    def __init__(self, args):
        self.args = args
        self.day = args.day
        self.console = Path(args.console_root)
        self.repo = Path(args.repo_root)
        self.deliver = Path(args.deliverables_root)
        self.ws = Path(args.workspace_root)
        self.inj = set(x.strip() for x in (args.inject_fail or "").split(",") if x.strip())
        self.details: dict[str, list[str]] = {}

    def note(self, key: str, msg: str) -> None:
        self.details.setdefault(key, []).append(msg)

    # 注入故障：让某条断言按其正常代码路径失败（负向自测用，不硬写 FAIL）
    def broken(self, key: str) -> bool:
        return key in self.inj


def read_json(p: Path):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def read_jsonl(p: Path) -> list[dict]:
    out = []
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return out


def read_text_any(p: Path) -> str:
    """日志可能是 UTF-16（t4 的 runner 用 utf-16 落盘）——按 BOM 猜，读不到就退 utf-8。"""
    try:
        b = Path(p).read_bytes()
    except OSError:
        return ""
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", errors="replace")


def run_cmd(cmd: list[str], cwd: Path, timeout: int = 180):
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout or "", p.stderr or ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, "", f"{type(exc).__name__}: {exc}"


def sha256_text(t: str) -> str:
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


def in_silent_window(ts: str) -> bool:
    m = re.search(r"[T ](\d{1,2}):(\d{2})", str(ts or ""))
    if not m:
        return False
    mins = int(m.group(1)) * 60 + int(m.group(2))
    return mins >= SILENT_START or mins <= SILENT_END


def ymd(day: str) -> str:
    return day.replace("-", "")


def window_bounds(day: str, lookback: int) -> tuple[str, str]:
    """证据窗口 [day-lookback, day] —— 上界必须封在 day，否则「未来记录」会替历史日作证。"""
    d = datetime.strptime(day, "%Y-%m-%d")
    return (d - timedelta(days=max(0, lookback))).strftime("%Y-%m-%d"), day


def in_window(ts, day: str, lookback: int) -> bool:
    lo, hi = window_bounds(day, lookback)
    d = str(ts or "")[:10]
    return bool(d) and lo <= d <= hi


# --------------------------------------------------------------------------- #
# A 全链
# --------------------------------------------------------------------------- #
def check_A(ctx: Ctx) -> dict:
    key = "A"
    day = ctx.day
    console = ctx.console
    sub: dict[str, str] = {}

    # ---- A1 当日 run 目录产物齐 ----
    if ctx.broken("A"):
        console = console / "__inject_no_such_console__"
    idx_path = console / "data" / "daily" / "index.json"
    idx = read_json(idx_path)
    rec = ((idx or {}).get("days") or {}).get(day) or {}
    run_id = str(rec.get("run_id") or "")
    run_dir = console / "data" / "runs" / run_id if run_id else None
    need = ["collect.jsonl", "derive.jsonl", "analyze.jsonl", "judge.jsonl", "merge.jsonl", "ranking.json"]
    missing, sizes = [], {}
    if run_dir is None or not run_dir.is_dir():
        missing = list(need)
        # 2026-12-14 修（判据三态）：当日无 run 不等于失败。
        #   · 交易日且已过 18:10 仍无 run → 该跑没跑，判 FAIL
        #   · 其他（凌晨/盘前/周末/节假日）→ 还没到可判定点，判 UNVERIFIED
        #   原实现一律 FAIL，于是「凌晨查当天」永远红，人会以为链路断了。
        import datetime as _dt
        _now = _dt.datetime.now()
        _due = _now.weekday() < 5 and _now.hour >= 18
        sub["A1"] = FAIL if _due else UNVERIFIED
        ctx.note(key, f"A1 产物  {sub['A1']}  run 目录不存在（index 无当日记录或 run_id={run_id!r}）；"
                      f"当前 {_now:%Y-%m-%d %H:%M} 工作日={_now.weekday() < 5} 过18点={_now.hour >= 18}"
                      f" → {'该跑没跑' if _due else '还没到可判定点'}")
    else:
        for name in need:
            p = run_dir / name
            if not p.is_file() or p.stat().st_size == 0:
                missing.append(name)
            else:
                sizes[name] = p.stat().st_size
        total = len(list(run_dir.iterdir()))
        chain_ok = rec.get("chain_ok")
        ok = (not missing) and chain_ok is True
        sub["A1"] = PASS if ok else FAIL
        ctx.note(key, f"A1 产物  {sub['A1']}  run={run_id}  {total} 个文件，核心 {len(sizes)}/{len(need)} 非空"
                      + (f"，缺 {missing}" if missing else "")
                      + f"，index.chain_ok={chain_ok}，at_regime={rec.get('at_regime')}")

    # ---- A2 每步 rc / 跳过留痕 ----
    day_log = sorted((console / "logs").glob(f"daily_accumulate_{ymd(day)}_*.log"))
    run_log = Path(ctx.args.run_log) if ctx.args.run_log else (
        ctx.deliver / "t4_dailyrun_20261204" / "t4_run_20261204.log")
    log_text, log_src = "", ""
    if day_log:
        log_text, log_src = read_text_any(day_log[-1]), str(day_log[-1])
    elif run_log.is_file():
        log_text, log_src = read_text_any(run_log), str(run_log)

    markers = sorted(set(int(m) for m in re.findall(r"\[(\d{1,2})/14\]", log_text)))
    steps_rc = read_json(Path(ctx.args.steps_rc)) if ctx.args.steps_rc else \
        read_json(ctx.deliver / "t4_dailyrun_20261204" / "t4_steps_rc_20261204.json")
    calls = ((steps_rc or {}).get("subprocess_calls") or [])
    bad_rc = []
    if calls:
        for c in calls:
            cmd = " ".join(str(x) for x in (c.get("cmd") or []))
            if c.get("rc") not in (0, None) and not any(w in cmd for w in RC_WHITELIST_CMD):
                bad_rc.append((c.get("rc"), cmd[-70:]))
    else:
        # 没有外部观测记录时退回产品日志本身：只允许「第 2 步测试套件」出现 ✗
        for n, name in STEPS:
            m = re.search(r"\[%d/14\](.*?)(?=\[\d{1,2}/14\]|\Z)" % n, log_text, re.S)
            body = m.group(1) if m else ""
            if "✗" in body and n != 2:
                bad_rc.append((-1, f"第{n}步 {name}: {body.strip()[:60]}"))

    skip_marks = [t for t in ("跳过留痕", "[skip]", "skipped_non_trading_day") if t in log_text]
    rc_src = (Path(ctx.args.steps_rc).name if calls and ctx.args.steps_rc else
              ("产品日志 ✗ 标记" if not calls else "t4_steps_rc_20261204.json"))
    ok_a2 = len(markers) == 14 and not bad_rc
    sub["A2"] = PASS if ok_a2 else FAIL
    ctx.note(key, f"A2 步级   {sub['A2']}  段留痕 {len(markers)}/14（源 {Path(log_src).name if log_src else '无'}）"
                  f"；rc 记录 {len(calls) or '—'} 条（源 {rc_src}）；非零未白名单 {len(bad_rc)} 条；"
                  f"跳过留痕 {skip_marks or '无'}")
    if bad_rc:
        for rc, cmd in bad_rc[:4]:
            ctx.note(key, f"        ✗ rc={rc}  {cmd}")

    # ---- A3 第 12/13 步三态（written 必须产物在 / skipped 必须留痕）----
    def seg(n: int) -> str:
        m = re.search(r"\[%d/14\](.*?)(?=\[\d{1,2}/14\]|\Z)" % n, log_text, re.S)
        return (m.group(1) if m else "").strip()

    ops_path = console / "data" / "reports" / f"ops_daily_{ymd(day)}.json"
    s12 = "no_trace"
    if ops_path.is_file():
        ops = read_json(ops_path) or {}
        s12 = "written" if str(ops.get("date") or "") == day else "failed(wrong_date)"
    elif "跳过" in seg(12) or "skipped" in seg(12):
        s12 = "skipped"
    elif "已重算落盘" in seg(12):
        s12 = "fake_success_pre_t7"
    elif seg(12):
        s12 = "failed"

    rev_rows = [r for r in read_jsonl(console / "data" / "review.jsonl") if str(r.get("date")) == day]
    s13 = "written" if rev_rows else ("skipped" if ("跳过" in seg(13) or "skipped" in seg(13)) else
                                      ("no_trace" if not seg(13) else "failed"))
    sub["A3"] = PASS if s12 in ("written", "skipped", "fake_success_pre_t7") and s13 in ("written", "skipped") else FAIL
    ctx.note(key, f"A3 三态   {sub['A3']}  第12步={s12}（ops_daily_{ymd(day)}.json "
                  f"{'在' if ops_path.is_file() else '缺'}）；第13步={s13}（review.jsonl 当日 {len(rev_rows)} 行）")

    # ---- A4 现行代码是否已消除「假成功」路径（t7 修复的静态门）----
    src = read_text_any(console / "work" / "daily_accumulate.py")
    has_state = "def _ops_report_state" in src
    has_skip_branch = 'state") == "skipped"' in src or "state') == 'skipped'" in src
    has_write = '"--write"' in src
    sub["A4"] = PASS if (has_state and has_skip_branch and has_write) else FAIL
    ctx.note(key, f"A4 修复门 {sub['A4']}  _ops_report_state={has_state} / skipped 分支={has_skip_branch}"
                  f" / 第13步 --write={has_write}（t7 提交 35900eb）")

    # 2026-12-14 修：当日无 run 时，A2/A3 没有可判数据（日志和账本都是空的或来自旧 run），
    # 一律判 UNVERIFIED，不判 FAIL —— 「还没跑」和「跑了但失败」必须分开。
    # 只有 A1 已判 FAIL（交易日过 18 点仍无 run）时才保持原判定。
    if not run_id and sub.get("A1") != FAIL:
        for _k in ("A2", "A3"):
            sub[_k] = UNVERIFIED
        ctx.note(key, "A2/A3  UNVERIFIED  当日无 run，无可判数据（不是失败）")

    # 2026-12-14 修（判据三态）：子项全 PASS 才 PASS；有任一 FAIL 则 FAIL；
    # 否则（只有 UNVERIFIED）= 还没到可判定点，不能报成 FAIL，也不能报成 PASS。
    if all(v == PASS for v in sub.values()):
        status = PASS
    elif any(v == FAIL for v in sub.values()):
        status = FAIL
    else:
        status = UNVERIFIED
    labels = []
    if s12 in ("fake_success_pre_t7", "no_trace") and sub["A4"] == PASS:
        labels.append("pre_t7_run")
    if rec.get("at_regime") and rec.get("at_regime") != "official":
        labels.append(f"口径={rec.get('at_regime')}（不作官方样本）")
    summary = f"run={run_id} 产物齐={sub['A1']} 步级={sub['A2']} 三态={sub['A3']}"
    return {"key": key, "title": "A 全链（当日 run 产物齐 + 每步 rc/跳过留痕）",
            "status": status, "summary": summary, "labels": labels}


# --------------------------------------------------------------------------- #
# B 五态闭环
# --------------------------------------------------------------------------- #
def check_B(ctx: Ctx) -> dict:
    key = "B"
    queue = Path(ctx.args.queue)
    if not queue.is_file():
        # 2026-12-14 修（判据假红）：t2 的取证副本落在 deliverables/t2_five_states_20261204/，
        # 而默认的 C:\Temp\t2_e2e_queue.jsonl 当天收尾就被清理。原回退只找 workspace，
        # 于是 7 天后 B 判「队列缺失」——功能没坏，是判据找不到自己的证据。
        # 改为按「workspace → deliverables 取证包」逐个试，并报出实际用了哪一处。
        cands = [
            ctx.ws / "five_state_queue.jsonl",
            ctx.deliver / "t2_five_states_20261204" / "five_state_queue.jsonl",
        ]
        alt = next((c for c in cands if c.is_file()), cands[0])
        ctx.note(key, f"队列 {queue} 不存在，回退取证副本 {alt}"
                      f"（{sum(1 for c in cands if c.is_file())}/{len(cands)} 处命中）")
        queue = alt
    if ctx.broken("B"):
        queue = Path(str(queue) + ".__inject_missing__")
    if not queue.is_file():
        ctx.note(key, f"B FAIL  队列不存在：{queue}（禁改 tasks.json，故到此为止）")
        return {"key": key, "title": "B 五态闭环（队列 done + 账本 legion_worker）",
                "status": FAIL, "summary": "队列缺失", "labels": []}

    rc, out, err = run_cmd([ctx.args.python, "-X", "utf8", str(ctx.repo / "tools" / "dispatch_task.py"),
                            "--list", "--queue", str(queue)], cwd=ctx.repo, timeout=120)
    counts = {}
    m = re.search(r"\{[^{}]*\"done\"[^{}]*\}", out)
    if m:
        try:
            counts = json.loads(m.group(0))
        except json.JSONDecodeError:
            counts = {}
    done_tids = [r.get("tid") or r.get("task_id") or r.get("id")
                 for r in read_jsonl(queue) if str(r.get("status")) == "done"]
    done_tids = [t for t in done_tids if t]

    ledger = read_json(ctx.repo / ".worktrees" / "tasks.json") or {}
    if isinstance(ledger, dict) and "tasks" in ledger:
        ledger = ledger.get("tasks") or {}
    ledger_rows, unproven = [], []
    for tid in done_tids:
        row = ledger.get(tid) if isinstance(ledger, dict) else None
        if row is None and isinstance(ledger, dict):
            pref = sorted(k for k in ledger if str(k).startswith(tid + "-"))
            row = ledger.get(pref[-1]) if pref else None
            if row is not None:
                ctx.note(key, f"账本无 {tid} 本体，取最新同号记录 {pref[-1]}")
        if row is None:
            unproven.append(tid)
            continue
        ledger_rows.append((tid, row.get("legion_worker"), row.get("status"), row.get("abort_reason")))

    ok = bool(done_tids) and bool(counts.get("done", len(done_tids)) >= 1) and not unproven \
        and all(lw is True for _, lw, _, _ in ledger_rows)
    ctx.note(key, f"--list rc={rc}；队列 {queue.name} 计数={counts or '解析失败'}")
    for tid, lw, st, why in ledger_rows:
        ctx.note(key, f"  卡 {tid}  队列=done  账本 legion_worker={lw} status={st}"
                      + (f"（abort_reason={why}）" if why else "")
                      + ("  ← aborted ≠ 闭环成功，见 EVIDENCE.md §3.1" if st == "aborted" else ""))
    for tid in unproven:
        ctx.note(key, f"  ✗ 卡 {tid} 在队列 done，但账本查不到（无法证明 legion_worker）")
    labels = ["队列done≠账本闭环"] if any(st == "aborted" for *_, st, _ in ledger_rows) else []
    return {"key": key, "title": "B 五态闭环（队列 done + 账本 legion_worker=true）",
            "status": PASS if ok else FAIL,
            "summary": f"done {len(done_tids)} 张；账本 legion_worker 证明 {len(ledger_rows)}/{len(done_tids)}",
            "labels": labels}


# --------------------------------------------------------------------------- #
# C 告警（三条分开判，不合成一条）
# --------------------------------------------------------------------------- #
def _flow(ctx: Ctx, name: str, key: str) -> Path:
    p = ctx.repo / "portal" / "work" / name
    if ctx.broken("C") or ctx.broken(key):
        return Path(str(p) + ".__inject_missing__")
    return p


def check_C1(ctx: Ctx) -> dict:
    key = "C1"
    p = _flow(ctx, "push_flow.jsonl", key)
    rows = read_jsonl(p)
    if not rows:
        ctx.note(key, f"C1 FAIL  送达账本不可读或为空：{p}")
        return {"key": key, "title": "C1 私聊通道可用", "status": FAIL, "summary": "账本缺失", "labels": []}
    good = [r for r in rows if r.get("ok") is True and r.get("evidence") == "receiver_verified"]
    latest = max((str(r.get("ts")) for r in good), default="")
    lookback = int(ctx.args.lookback_days)
    recent = [r for r in good if in_window(r.get("ts"), ctx.day, lookback)]
    ctx.note(key, f"账本 {p.name}：{len(rows)} 行，ok=true+receiver_verified {len(good)} 条，"
                  f"最近一条 {latest}；窗口 {window_bounds(ctx.day, lookback)[0]}..{ctx.day} 内 {len(recent)} 条")
    return {"key": key, "title": "C1 私聊通道可用（ok=true / receiver_verified）",
            "status": PASS if recent else FAIL,
            "summary": f"最近 ok 记录 {latest or '无'}", "labels": []}


def check_C2(ctx: Ctx) -> dict:
    key = "C2"
    p = _flow(ctx, "push_flow.jsonl", key)
    rows = read_jsonl(p)
    if not rows:
        ctx.note(key, f"C2 FAIL  送达账本不可读或为空：{p}")
        return {"key": key, "title": "C2 告警穿透静默窗", "status": FAIL, "summary": "账本缺失", "labels": []}
    lookback = int(ctx.args.lookback_days)
    hits = [r for r in rows
            if r.get("ok") is True and r.get("evidence") == "receiver_verified"
            and "alert" in str(r.get("kind", "")) and in_silent_window(r.get("ts"))
            and in_window(r.get("ts"), ctx.day, lookback)]
    hits.sort(key=lambda r: str(r.get("ts")))
    for r in hits[-3:]:
        ctx.note(key, f"  {r.get('ts')}  {r.get('kind')}  {r.get('channel')}  "
                      f"msg={r.get('message_id')}  窗内={'是' if in_silent_window(r.get('ts')) else '否'}")
    if not hits:
        ctx.note(key, f"C2 无告警类在静默窗（22:00-07:30）内的送达记录 → 机制没到可判定点（不是失败）")
        return {"key": key, "title": "C2 告警穿透静默窗（22:00-07:30）", "status": UNVERIFIED,
                "summary": "窗口内无告警流量", "labels": []}
    return {"key": key, "title": "C2 告警穿透静默窗（22:00-07:30）", "status": PASS,
            "summary": f"{len(hits)} 条窗内告警送达，最近 {hits[-1].get('ts')}", "labels": []}


def check_C3(ctx: Ctx) -> dict:
    key = "C3"
    p = _flow(ctx, "push_flow.jsonl", key)
    dl = _flow(ctx, "dead_letters.jsonl", key)
    # 2026-12-14 修（判据假红）：死信账会被轮转到 dead_letters.archive.jsonl
    # （12-11 单日就轮转 163 行，其中 why=silent window 90 条）。原判据只读 active 文件，
    # 于是把「已经落了死信、只是被归档」判成「没落」→ C3b 假红。
    # 两处合并读，仍按日期过滤，不改变判据语义。
    # 注：negative selftest 注入 C3 时 dl 带 .__inject_missing__ 后缀，
    #     替换后 archive 路径同样不存在 → 两个来源都空 → 负向仍会红，注入语义不被破坏。
    dl_archive = Path(str(dl).replace("dead_letters.jsonl", "dead_letters.archive.jsonl"))
    rows = read_jsonl(p)
    dead = read_jsonl(dl) + read_jsonl(dl_archive)
    if not rows:
        ctx.note(key, f"C3 FAIL  送达账本不可读或为空：{p}")
        return {"key": key, "title": "C3 非 critical 不静默消失", "status": FAIL, "summary": "账本缺失", "labels": []}
    lookback = int(ctx.args.lookback_days)
    lo, hi = window_bounds(ctx.day, lookback)

    def day_of(r):
        return str(r.get("ts") or r.get("date") or "")[:10]

    # 优先只看当日：跨日汇总会把 t1 修复前的历史 deny 掺进来，判据就变糊了
    scope_day = ctx.day
    denies = [r for r in rows if "deny" in str(r.get("kind", "")).lower() and day_of(r) == scope_day]
    dead_silent = [r for r in dead if "silent window" in str(r.get("why", "")) and day_of(r) == scope_day]
    if not denies:
        scope_day = f"{lo}..{hi}"
        denies = [r for r in rows if "deny" in str(r.get("kind", "")).lower() and lo <= day_of(r) <= hi]
        dead_silent = [r for r in dead if "silent window" in str(r.get("why", "")) and lo <= day_of(r) <= hi]
    alert_denies = [r for r in denies if "alert" in str(r.get("kind", "")).lower()]
    max_retry = [r for r in rows
                 if "max_retry" in json.dumps(r, ensure_ascii=False) and lo <= day_of(r) <= hi]

    ctx.note(key, f"判据范围 {scope_day}：deny {len(denies)} 条（其中告警类 {len(alert_denies)} 条）；"
                  f"dead_letter why=silent window {len(dead_silent)} 条")
    for r in alert_denies[:3]:
        ctx.note(key, f"  deny {r.get('ts')}  {r.get('kind')}  ok={r.get('ok')}  target={r.get('target')}")
    for r in dead_silent[:3]:
        ctx.note(key, f"  dead {r.get('dead_id')}  why={r.get('why')}  redelivered_at={r.get('redelivered_at')}")
    if max_retry:
        ctx.note(key, f"  注意：窗口内另有 {len(max_retry)} 条 skip:max_retry（重试耗尽是「补达」的反例）"
                      f"→ 本断言只主张「deny 必留可查记录」，不主张「补达必然」")
    if not denies:
        return {"key": key, "title": "C3 非 critical 不静默消失", "status": UNVERIFIED,
                "summary": "窗口内无 deny 流量", "labels": []}
    # C3a：deny 有记录；C3b：告警类 deny 必须落 dead_letter（无告警类 deny 时只能判「未验证」）
    c3a = PASS
    if not alert_denies:
        c3b = UNVERIFIED
        ctx.note(key, "  C3b 未验证：窗口内没有告警类 deny，告警那一段机制没被走到")
    else:
        c3b = PASS if len(dead_silent) >= len(alert_denies) else FAIL
        ctx.note(key, f"  C3b {c3b}：告警类 deny {len(alert_denies)} 条 / dead_letter {len(dead_silent)} 条")
    status = FAIL if FAIL in (c3a, c3b) else (UNVERIFIED if UNVERIFIED in (c3a, c3b) else PASS)
    return {"key": key, "title": "C3 非 critical 不静默消失（deny 必留可查记录）",
            "status": status,
            "summary": f"C3a={c3a} C3b={c3b}；deny {len(denies)}（告警类 {len(alert_denies)}） / dead_letter {len(dead_silent)}",
            "labels": []}


# --------------------------------------------------------------------------- #
# D 报告可重算
# --------------------------------------------------------------------------- #
def check_D(ctx: Ctx) -> dict:
    key = "D"
    if ctx.broken("D"):
        ctx.note(key, f"D 注入故障：把期望 sha 换成 deadbeef…（负向自测）")
    script = ctx.console / "work" / "ops_report.py"
    if not script.is_file():
        ctx.note(key, f"D FAIL  找不到 {script}")
        return {"key": key, "title": "D 报告可重算（body_sha 两次一致）", "status": FAIL,
                "summary": "脚本缺失", "labels": []}
    shas, errs = [], []
    for i in (1, 2):
        rc, out, err = run_cmd([ctx.args.python, "-X", "utf8", str(script), "--date", ctx.day, "--json"],
                               cwd=ctx.console, timeout=300)
        try:
            rep = json.loads(out)
        except json.JSONDecodeError:
            rep = {}
        shas.append(str(rep.get("body_sha") or ""))
        if rc != 0 or not shas[-1]:
            errs.append(f"第{i}次 rc={rc} err={(err or '')[:120]}")
        secs = list(((rep.get("body") or {}).get("sections") or {}))
        ctx.note(key, f"  第{i}次 rc={rc}  body_sha={shas[-1][:32] or '空'}  段数={len(secs)}")
    if ctx.broken("D"):
        shas = [shas[0] if shas else "", "deadbeef"]
    ok = len(shas) == 2 and shas[0] and shas[0] == shas[1] and not errs
    ctx.note(key, f"口径：dry-run 不写盘；body_sha 是「输入账本的函数」，账本长了 sha 就会变 —— "
                  f"断言是「同输入两次相等」，不是「等于某个历史常数」")
    return {"key": key, "title": "D 报告可重算（同日两次 ops_report dry-run body_sha 逐字一致）",
            "status": PASS if ok else FAIL,
            "summary": f"body_sha={shas[0][:16] if shas else '无'}… 一致={len(shas) == 2 and shas[0] == shas[1]}",
            "labels": errs}


# --------------------------------------------------------------------------- #
# E 数据自证
# --------------------------------------------------------------------------- #
def check_E(ctx: Ctx) -> dict:
    key = "E"
    sub: dict[str, str] = {}

    # E1 快照当日
    stale_p = ctx.console / "data" / "datasource_stale.json"
    stale = read_json(stale_p)
    as_of = str((stale or {}).get("as_of") or "")
    summ = (stale or {}).get("summary") or {}
    # 2026-12-14 修（判据对历史日误判）：快照会被下一次 run 覆盖，历史日的 as_of 无法回验。
    # 原判据「as_of != day → FAIL」把两种情况都判成失败：
    #   · 快照已滚动到更晚（查历史日时必然发生）——这是不可回验，不是坏
    #   · 当天还没到 18:10（周末/盘前）——这是还没跑，也不是坏
    # 三态化，只有「当天有 run 却没快照」才是真断：
    day_compact = ctx.day.replace("-", "")
    has_run_today = any((ctx.console / "data" / "runs").glob(f"run-{day_compact}-*"))
    if as_of == ctx.day:
        e1_state = PASS
    elif as_of > ctx.day:
        e1_state = UNVERIFIED          # 快照已滚动到更晚，历史日不可回验
    elif has_run_today:
        e1_state = FAIL                # 当天跑了 run，但快照没更新到当日 = 真断
    else:
        e1_state = UNVERIFIED          # 当天还没跑（周末/盘前）
    sub["E1"] = e1_state
    ctx.note(key, f"E1 快照   {e1_state}  {stale_p.name} as_of={as_of or '无'}（期望 {ctx.day}；"
                  f"当日 run={'有' if has_run_today else '无'}）"
                  f" / total={summ.get('total')} stale={summ.get('stale')} missing={summ.get('missing')}"
                  f" / thresholds={((stale or {}).get('thresholds') or {}).get('fresh_days')}"
                  f"&{((stale or {}).get('thresholds') or {}).get('aging_days')}")

    # E2 分诊表 unclassified=0
    tri_p = Path(ctx.args.triage) if ctx.args.triage else (ctx.ws / "t3_欠账分诊表_20261204.json")
    if ctx.broken("E"):
        tri_p = Path(str(tri_p) + ".__inject_missing__")
    tri = read_json(tri_p)
    rows = (tri or {}).get("rows") or []
    disc = (tri or {}).get("disposition_counts") or {}
    checks = (tri or {}).get("checks") or {}
    unclassified = (tri or {}).get("unclassified")
    bad_rows = [r for r in rows if not str(r.get("class") or "").strip() or not str(r.get("disposition") or "").strip()]
    ok2 = (unclassified == 0 and bool(rows) and len(bad_rows) == 0
           and sum(disc.values()) == len(rows) and (tri or {}).get("all_pass") is True)
    sub["E2"] = PASS if ok2 else FAIL
    ctx.note(key, f"E2 分诊   {sub['E2']}  {tri_p.name} unclassified={unclassified} 行数={len(rows)}"
                  f" 处置合计={sum(disc.values())} all_pass={(tri or {}).get('all_pass')}"
                  f" 空分类/空处置={len(bad_rows)}")
    if checks:
        ctx.note(key, f"        自检项 {' '.join(f'{k}={v}' for k, v in list(checks.items())[:6])}")

    # E3 负向两向（日粒度等价构造：20 天前必 stale / 1 分钟前必 fresh）
    sub["E3"] = UNVERIFIED
    cds = ctx.console / "work" / "check_datasource_stale.py"
    if not cds.is_file():
        ctx.note(key, f"E3 双向   {sub['E3']}  找不到检测器 {cds}")
    else:
        tmp = tempfile.mkdtemp(prefix="v1_stale_")
        try:
            mod = _load_module("v1_check_datasource_stale", cds)
            # 2026-12-14 修（判据对历史日假红）：负向夹具测的是「检测器现在会不会报」，
            # 必须相对今天。原来用 date.fromisoformat(ctx.day)，对 --day 2026-12-04 跑时，
            # 20 天前的文件相对那天只有 10 天 → 判 aging 而非 stale → E3 假红。
            as_of = date.today()
            old, new, h3 = Path(tmp) / "old", Path(tmp) / "new", Path(tmp) / "h3"
            for d in (old, new, h3):
                d.mkdir()
                (d / "f.parquet").write_bytes(b"x")
            now = time.time()
            os.utime(old / "f.parquet", (now - 20 * 86400, now - 20 * 86400))
            os.utime(new / "f.parquet", (now - 60, now - 60))
            os.utime(h3 / "f.parquet", (now - 3 * 3600, now - 3 * 3600))

            def kind_of(path: Path, f=3, a=10) -> tuple[str, int]:
                rep = mod.scan(as_of, f, a, overrides={"anns_pdf": str(path)}, only_keys={"anns_pdf"})
                row = rep["sources"][0]
                return row["kind"], row["days_behind"]

            k_old, d_old = kind_of(old)
            k_new, d_new = kind_of(new)
            k_h3, d_h3 = kind_of(h3)
            k_h3_strict, d_h3_strict = kind_of(h3, 0, 0)
            ok3 = (k_old == "stale" and k_new == "fresh" and k_h3 == "fresh")
            sub["E3"] = PASS if ok3 else FAIL
            ctx.note(key, f"E3 双向   {sub['E3']}  mtime=20 天前 → {k_old}(days_behind={d_old}) 期望 stale；"
                          f"mtime=1 分钟前 → {k_new}(days_behind={d_new}) 期望 fresh")
            # E3b：只断言「3h 在产线阈值下不可能是 stale」这一稳健部分。
            # 不断言 strict 模式的结果 —— 它取决于跑的时刻有没有跨零点，写死会假红。
            sub["E3b"] = PASS if k_h3 == "fresh" else FAIL
            ctx.note(key, f"E3b 纠正  {sub['E3b']}  mtime=3 小时前 @3&10 → {k_h3}(days_behind={d_h3})，"
                          f"与 1 分钟前同判 fresh ⇒ 「3h 必 stale」在日粒度下不成立；"
                          f"（参考：@0&0 时同一条为 {k_h3_strict}/days_behind={d_h3_strict}，"
                          f"它取决于是否跨零点，故不作断言）")
        except Exception as exc:                                   # noqa: BLE001
            ctx.note(key, f"E3 双向   UNVERIFIED  负向夹具执行失败：{type(exc).__name__}: {exc}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    if FAIL in sub.values():
        status = FAIL
    elif UNVERIFIED in sub.values():
        status = UNVERIFIED
    else:
        status = PASS
    return {"key": key, "title": "E 数据自证（快照当日 + 分诊 unclassified=0 + 负向双向）",
            "status": status, "summary": " ".join(f"{k}={v}" for k, v in sub.items()), "labels": []}


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
CHECKS = [
    ("A", check_A, "A 全链"),
    ("B", check_B, "B 五态闭环"),
    ("C1", check_C1, "C1 私聊通道"),
    ("C2", check_C2, "C2 穿透静默窗"),
    ("C3", check_C3, "C3 非 critical 不静默消失"),
    ("D", check_D, "D 报告可重算"),
    ("E", check_E, "E 数据自证"),
]


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="V1 可跑版 五条断言机检（只读）")
    ap.add_argument("--day", default=datetime.now(CN_TZ).date().isoformat())
    ap.add_argument("--console-root", default=r"C:\项目\multiagent-console")
    ap.add_argument("--repo-root", default=None, help="默认=本脚本所在仓根（scripts/ 的上一级）")
    ap.add_argument("--deliverables-root", default=r"C:\项目\deliverables")
    ap.add_argument("--workspace-root",
                    default=r"C:\Users\t\Documents\deepseek-harness\default-workspace")
    ap.add_argument("--queue", default=r"C:\Temp\t2_e2e_queue.jsonl")
    ap.add_argument("--steps-rc", default=r"C:\项目\deliverables\t4_dailyrun_20261204\t4_steps_rc_20261204.json")
    ap.add_argument("--run-log", default=r"C:\项目\deliverables\t4_dailyrun_20261204\t4_run_20261204.log")
    ap.add_argument("--triage", default="")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--lookback-days", type=int, default=2, help="C1/C2/C3 的证据窗口（天）")
    ap.add_argument("--only", default="", help="只跑指定断言，逗号分隔：A,B,C1,C2,C3,D,E")
    ap.add_argument("--inject-fail", default="", help="负向自测：让指定断言按其正常路径失败")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true", help="负向自测：注入故障后必须 rc=1")
    return ap


def run_all(args) -> tuple[list[dict], int]:
    ctx = Ctx(args)
    only = [x.strip().upper() for x in (args.only or "").split(",") if x.strip()]
    results = []
    for key, fn, _label in CHECKS:
        if only and key not in only:
            continue
        try:
            r = fn(ctx)
        except Exception as exc:                                    # noqa: BLE001
            r = {"key": key, "title": key, "status": FAIL,
                 "summary": f"断言执行异常：{type(exc).__name__}: {exc}", "labels": []}
        r["details"] = ctx.details.get(key, [])
        results.append(r)
    statuses = [r["status"] for r in results]
    rc = 1 if FAIL in statuses else (2 if UNVERIFIED in statuses else 0)
    return results, rc


def emit(results: list[dict], rc: int, day: str, args) -> None:
    if args.json:
        print(json.dumps({"schema": "v1_verify/v1", "day": day, "rc": rc,
                          "checks": results, "at": datetime.now(CN_TZ).isoformat(timespec="seconds")},
                         ensure_ascii=False, indent=1))
        return
    print("=" * 96)
    print(f"V1 可跑版 · 五条断言机检（day={day}，只读；判据 2026-12-04 定稿版）")
    print("=" * 96)
    for r in results:
        print(f"[{r['status']:<10}] {r['title']}")
        print(f"             → {r['summary']}")
        for line in r.get("details", []):
            print(f"             {line}")
        if r.get("labels"):
            print(f"             标签: {', '.join(r['labels'])}")
        print()
    n = {k: sum(1 for r in results if r["status"] == k) for k in (PASS, FAIL, UNVERIFIED)}
    print("-" * 96)
    print(f"汇总：PASS {n[PASS]} / FAIL {n[FAIL]} / UNVERIFIED {n[UNVERIFIED]}  → rc={rc}"
          + ("（全绿）" if rc == 0 else ("（有 FAIL，下游不得放行）" if rc == 1 else "（无 FAIL 但有未验证项，不是全绿）")))
    print("复跑：python -X utf8 scripts/verify_v1.py" + ("" if day == datetime.now(CN_TZ).date().isoformat()
                                                         else f" --day {day}"))


def selftest(args) -> int:
    """负向自测：对若干断言注入故障，断言子进程 rc 必须为 1。"""
    print("=" * 96)
    print("SELFTEST · 故意弄坏一条断言时 rc 必须为 1（不许假绿）")
    print("=" * 96)
    ok_all = True
    for key in ("A", "B", "C1", "C3", "D", "E"):
        cmd = [sys.executable, "-X", "utf8", os.path.abspath(__file__),
               "--day", args.day, "--only", key, "--inject-fail", key,
               "--console-root", args.console_root, "--repo-root", args.repo_root or str(ROOT),
               "--deliverables-root", args.deliverables_root,
               "--workspace-root", args.workspace_root,
               "--queue", args.queue, "--steps-rc", args.steps_rc, "--run-log", args.run_log]
        if args.triage:
            cmd += ["--triage", args.triage]
        rc, out, err = run_cmd(cmd, cwd=ROOT, timeout=300)
        got = re.search(r"^\[FAIL\s*\]", out, re.M) is not None
        ok = rc == 1 and got
        ok_all &= ok
        print(f"  {'PASS' if ok else 'FAIL'}  inject={key:<3} 子进程 rc={rc} 打印FAIL={got}"
              + ("" if ok else f"  stderr={err[:120]}"))
    print("-" * 96)
    print(f"SELFTEST {'PASS' if ok_all else 'FAIL'}（rc={'0' if ok_all else '1'}）")
    return 0 if ok_all else 1


ROOT = Path(__file__).resolve().parent.parent


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:                                               # noqa: BLE001
        pass
    args = build_parser().parse_args(argv)
    if not args.repo_root:
        args.repo_root = str(ROOT)
    date.fromisoformat(args.day)                                    # 早失败：--day 必须合法
    if args.selftest:
        return selftest(args)
    results, rc = run_all(args)
    emit(results, rc, args.day, args)
    return rc


if __name__ == "__main__":
    sys.exit(main())
