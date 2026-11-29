# -*- coding: utf-8 -*-
"""MeetingToDispatch-1750 每日无人值守包装器。

职责（计划任务 MeetingToDispatch-1750，周一至周五 17:50 由 Task Scheduler 拉起）：
  ① 按**当天日期**拼复盘路径 work/council/review_YYYYMMDD.md；
     当天没产出 → 记一行「当天复盘不存在→跳过」并 **exit 0**（不报错、不惊动告警）
  ② 调 tools/meeting_to_dispatch.py：建卡 → 批（L1/L2 且审批人 A0）
  ③ 补一步 dispatch --devtask：meeting_to_dispatch 自己有「项目线闸」（general 未登记
     → 只批不建单，卡停在 approved）。2026-11-30 t6 已把 dispatch_task.py 修成
     「general/空 不拼 --project」（devtask 缺省即 general，不会再拒收），所以这里把
     那些「已批但没建单」的卡接着建单，链路才能真正走到 dispatched。
     幂等：已经 dispatched 的卡 dispatch_task 会返回 rc=3，按「跳过」处理。
  ④ 全流程落盘到 C:\\Temp\\meeting_dispatch_daily.log（pythonw 无控制台，日志是唯一取证）。

退出码语义（hidden_launch.py 会把本进程退出码透传给 Task Scheduler）：
  0 = 正常（含「当天复盘不存在→跳过」）｜ 2 = 参数/环境问题 ｜ 3 = 复盘文件解析不出动作
  4 = 没有可派条目 ｜ 1 = 有卡建单失败（需要人看）

设计纪律：
  · 默认 --apply（计划任务要真干活）；--dry 只预演，供注册前验证
  · 子进程 stdin 一律 DEVNULL（Windows 上继承已关闭句柄会 OSError [WinError 6]）
  · 队列写入一律委托 dispatch_task.py（单一真源），本脚本不拼事件
  · **归因闸**：devtask.py 在 AGENT_NAME 与 DEVTOOL_AGENT 都为空时 rc=2 拒建单，
    而 dispatch_task 收到 rc≠0 就 append 一条 rejected（拉不回来，且任务看起来还成功）。
    Task Scheduler 没有 per-task 环境变量字段，所以本包装器启动时 setdefault 兜底
    （缺则补 A0），子进程按承接席码再逐卡覆盖。

用法：
  python -X utf8 tools/run_meeting_dispatch_daily.py                # 真跑（当天）
  python -X utf8 tools/run_meeting_dispatch_daily.py --dry          # 只预演
  python -X utf8 tools/run_meeting_dispatch_daily.py --date 20261129 --dry
  python -X utf8 tools/run_meeting_dispatch_daily.py --review work/council/review_20261129.md
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
BEIJING = timezone(timedelta(hours=8))
DEFAULT_LOG = Path(r"C:\Temp\meeting_dispatch_daily.log")
PY_FALLBACK = Path(r"C:\Program Files\Python311\python.exe")
TASK_NAME = "MeetingToDispatch-1750"

sys.path.insert(0, str(TOOLS))


def _python() -> str:
    """计划任务里跑的是 Python311\\python.exe；直接用它，退化到固定路径。"""
    exe = sys.executable or ""
    if exe and Path(exe).is_file():
        return exe
    return str(PY_FALLBACK)


def log(msg: str, path: Path = None) -> None:
    line = "[%s] %s" % (datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    target = Path(path) if path else DEFAULT_LOG
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception as e:  # noqa: BLE001  日志失败不许挡住主流程
        print("[warn] 日志落盘失败：%s" % e)


def today_str() -> str:
    return datetime.now(BEIJING).strftime("%Y%m%d")


def review_path_for(date_str: str) -> Path:
    return REPO / "work" / "council" / ("review_%s.md" % date_str)


def _run(cmd: list, env_extra: dict = None, timeout: int = 900):
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(cmd, cwd=str(REPO), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env,
                          stdin=subprocess.DEVNULL, timeout=timeout)


def _tail(text: str, n: int = 40) -> str:
    lines = [l for l in (text or "").splitlines() if l.strip()]
    return "\n".join(lines[-n:])


def _trailing_json(stdout: str):
    """meeting_to_dispatch --json 会把 JSON 追加在最后；从末段第一个「{」所在行解析。"""
    lines = (stdout or "").splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].strip() == "{":
            try:
                return json.loads("\n".join(lines[i:]))
            except ValueError:
                continue
    return None


def _card_info(tid: str, queue: str = "", script: Path = None) -> dict:
    """从 dispatch_task --list --json 里取该卡的承接席码与项目线。

    assignee 给 AGENT_NAME 用；project 用来判断「补建单」安不安全（见 ③）。
    """
    cmd = [_python(), "-X", "utf8", str(script or (TOOLS / "dispatch_task.py")),
           "--list", "--json"]
    if queue:
        cmd += ["--queue", queue]
    try:
        r = _run(cmd, timeout=120)
        rows = json.loads(r.stdout or "[]")
        for row in rows:
            if isinstance(row, dict) and row.get("tid") == tid:
                return {"assignee": str(row.get("assignee") or "").strip(),
                        "project": str(row.get("project") or "").strip()}
    except Exception as e:  # noqa: BLE001
        log("  [warn] 取承接人/项目线失败（%s），AGENT_NAME 退回 A0" % e)
    return {"assignee": "", "project": ""}


def dispatch_agent(assignee: str, override: str = "") -> str:
    """devtask 账本 owner：显式覆盖 > 承接席码 > A0。TIANFENG 不是合法 owner（映射 A0）。"""
    if (override or "").strip():
        return override.strip()
    code = (assignee or "").strip().upper()
    return {"TIANFENG": "A0"}.get(code, code or "A0")


def ensure_agent_env() -> str:
    """保证本进程环境里有 AGENT_NAME。

    devtask.py 的归因闸：AGENT_NAME 与 DEVTOOL_AGENT 都为空 → rc=2 拒建单，
    而 dispatch_task 收到 rc≠0 会立刻 append 一条 rejected（append-only，拉不回来；
    表面上任务 rc 还是 0，很难发现）。Task Scheduler 没有「per-task 环境变量」字段，
    所以兜底只能放在本包装器里：缺就补 A0，子进程全部继承。
    """
    cur = (os.environ.get("AGENT_NAME") or os.environ.get("DEVTOOL_AGENT") or "").strip()
    if cur:
        return "继承 %s" % cur
    os.environ["AGENT_NAME"] = "A0"
    return "环境未带 AGENT_NAME/DEVTOOL_AGENT → 包装器补 A0"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="%s 每日包装器（建卡→批→建单）" % TASK_NAME)
    ap.add_argument("--date", default="", help="复盘日期 YYYYMMDD（缺省=今天，北京时区）")
    ap.add_argument("--review", default="", help="直接指定复盘文件（覆盖 --date 拼路径）")
    ap.add_argument("--project", default="", help="项目线（缺省不传 → 卡归 general）")
    ap.add_argument("--queue", default="", help="队列文件（验收/隔离用；缺省用生产队列）")
    ap.add_argument("--dry", action="store_true", help="只预演，不写队列、不建单")
    ap.add_argument("--dispatch-script", default="",
                    help="dispatch_task.py 替身（隔离演练用；缺省用真实脚本，会在 project 闸放行的卡上真建单）")
    ap.add_argument("--log", default="", help="日志路径（缺省 C:\\Temp\\meeting_dispatch_daily.log）")
    args = ap.parse_args(argv)

    lp = Path(args.log) if args.log else DEFAULT_LOG
    date_str = (args.date or "").strip() or today_str()
    if not (len(date_str) == 8 and date_str.isdigit()):
        log("参数错误：--date 必须是 8 位 YYYYMMDD，收到 %r → 退出 2" % date_str, lp)
        return 2
    try:
        datetime.strptime(date_str, "%Y%m%d")
    except ValueError:
        log("参数错误：--date 不是合法日期（%s）→ 退出 2" % date_str, lp)
        return 2

    rv = Path(args.review) if args.review else review_path_for(date_str)
    if not rv.is_absolute():
        rv = REPO / rv

    log("=" * 72, lp)
    log("%s 启动｜日期=%s｜模式=%s｜复盘=%s｜队列=%s"
        % (TASK_NAME, date_str, "DRY-RUN（不写盘）" if args.dry else "APPLY（真写）",
           rv, args.queue or "（生产默认）"), lp)
    log("归因环境：AGENT_NAME/DEVTOOL_AGENT %s" % ensure_agent_env(), lp)

    if not rv.is_file():
        # 这条是验收要求的判据行：当天没产出复盘 → 跳过且 exit 0，不报错
        log("当天复盘不存在→跳过（%s）" % rv, lp)
        return 0

    mt = TOOLS / "meeting_to_dispatch.py"
    if not mt.is_file():
        log("环境错误：%s 不存在 → 退出 2" % mt, lp)
        return 2

    dispatch_script = Path(args.dispatch_script) if args.dispatch_script else (TOOLS / "dispatch_task.py")
    if not dispatch_script.is_file():
        log("环境错误：dispatch 脚本不存在（%s）→ 退出 2" % dispatch_script, lp)
        return 2

    # ---------------- ① 建卡 → 批 ----------------
    cmd = [_python(), "-X", "utf8", str(mt), "--review", str(rv), "--json"]
    if args.project:
        cmd += ["--project", args.project]
    if args.queue:
        cmd += ["--queue", args.queue]
    if args.dispatch_script:
        cmd += ["--dispatch-script", str(dispatch_script)]
    if not args.dry:
        cmd += ["--apply"]
    log("① 调 meeting_to_dispatch：%s" % " ".join(cmd), lp)
    r = _run(cmd)
    log("   rc=%d" % r.returncode, lp)
    if (r.stdout or "").strip():
        log("   --- stdout ---\n" + _tail(r.stdout, 60), lp)
    if (r.stderr or "").strip():
        log("   --- stderr ---\n" + _tail(r.stderr, 20), lp)

    payload = _trailing_json(r.stdout)
    made = (payload or {}).get("made") or []
    approved = [m for m in made if isinstance(m, dict) and m.get("approve")]
    dispatched = [m for m in made if isinstance(m, dict) and m.get("dispatch")]
    log("② 建卡小结：解析出 %d 条动作｜已批 %d｜已由 meeting_to_dispatch 建单 %d"
        % (len(made), len(approved), len(dispatched)), lp)

    if r.returncode != 0:
        log("meeting_to_dispatch rc=%d → 本任务以该码退出（解析不出动作/缺参数需人看）"
            % r.returncode, lp)
        return r.returncode
    if args.dry:
        log("DRY-RUN 结束：未写队列、未建单。", lp)
        return 0

    # ---------------- ③ 补建单（项目线闸放行的卡） ----------------
    todo = [m for m in approved if not m.get("dispatch") and m.get("tid")]
    if not todo:
        log("③ 无需补建单：已批的卡都已建单，或本次没有可批的卡", lp)
    failures = []
    skipped_proj = []
    for m in todo:
        tid = m["tid"]
        info = _card_info(tid, args.queue, dispatch_script)
        proj = (info.get("project") or "").strip()
        # 安全护栏：只补 general / 空 的卡。非 general 且未登记时，meeting_to_dispatch 的
        # 项目线闸会拦住 dispatch —— 这里若强行补，devtask 会拒收、dispatch_task 立刻写一条
        # rejected（append-only 拉不回）。所以非 general 一律交回上游判断，不在这里补。
        if proj and proj.lower() != "general":
            skipped_proj.append((tid, proj))
            log("③ %s 跳过补建单：project=%s 非 general，留在上游项目线闸内判断"
                % (tid, proj), lp)
            continue
        agent = dispatch_agent(info.get("assignee"), m.get("agent") or "")
        d = [_python(), "-X", "utf8", str(dispatch_script),
             "--dispatch", tid, "--devtask", "--apply"]
        if args.queue:
            d += ["--queue", args.queue]
        rd = _run(d, env_extra={"AGENT_NAME": agent})
        first = (rd.stdout or rd.stderr or "").strip().splitlines()
        head = first[0] if first else ""
        if rd.returncode == 0:
            log("③ %s 建单成功（AGENT_NAME=%s）：%s" % (tid, agent, head), lp)
        elif rd.returncode == 3 and ("只有 approved" in head):
            log("③ %s 跳过：已不在 approved（幂等）：%s" % (tid, head), lp)
        else:
            failures.append((tid, rd.returncode, head))
            log("③ %s 建单失败 rc=%d（AGENT_NAME=%s）：%s"
                % (tid, rd.returncode, agent, head), lp)

    ok_n = len(todo) - len(failures) - len(skipped_proj)
    log("完成：建卡 %d 条 ｜ 已批 %d ｜ 本轮补建单 %d（成功 %d/失败 %d/非 general 跳过 %d）｜ 跳过 %d"
        % (len(made), len(approved), len(todo), ok_n, len(failures), len(skipped_proj),
           sum(1 for m in made if isinstance(m, dict) and m.get("skipped"))), lp)
    if failures:
        log("有建单失败，需人看：%s" % failures, lp)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
