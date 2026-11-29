# -*- coding: utf-8 -*-
"""MeetingToDispatch 每日无人值守包装器（计划任务 MeetingToDispatch-1750，实际触发 21:10）。

为什么是 21:10 而不是 17:50：
  本脚本吃的是 `work/council/review_YYYYMMDD.md`（关羽晚会复盘），实测生成时刻
  11-23 20:47 / 11-24 20:49 / 11-26 20:50 / 11-27 20:47 / 11-28 20:48 / 11-29 20:50，
  文件首行自述「生成 … 20:51 CST」。17:50 触发时该文件必然还不存在。21:10 留 ~20 分钟余量。
  （LegionDailyReview 17:40 写的是 agent_platform/data/daily_review/… 的每席位日报，
   与这个文件是两套东西，不要互相借用时间。）

职责：
  ① 按**当天日期**拼复盘路径 work/council/review_YYYYMMDD.md
     · 存在 → 先过「内容日期校验」，再正常处理
     · 不存在 → **exit 3（红）**，日志写「当天复盘缺失，可能是复盘生产者未跑」
       （21:10 之后文件本该存在；再静默 exit 0 就是把故障伪装成成功）
     · 例外一：`--allow-missing` 显式放行（非工作日手动跑），日志留痕并 exit 0
     · 例外二：**补跑**。机器休眠/关机错过 21:10 时，Task Scheduler 的
       StartWhenAvailable 会在下次开机补触发，那时「今天」已经是第二天，
       按当天路径找必然缺失。所以这里回看 7 天，取**最新一份尚未处理过**的复盘补跑
       （状态记在 state 文件里，同一份复盘不会处理两次）。
  ①′ **防伪造护栏（t12）**：读复盘文件头，取它自述的日期；与请求日期不符 → **exit 5**
     并写「复盘文件内容日期与请求日期不符，疑似测试拷贝误入」。
     背景：2026-11-30 05:24 有人把 review_20261129.md 原样复制成 review_20261130.md
     放进生产复盘目录，文件名对、内容旧；一次 APPLY 就会造出 meeting_id=REVIEW-20261130
     的伪造决议卡，且走的是无人值守路径，来源看起来完全合法。
     配套：`--review-dir` 把复盘目录指到临时目录（验证/测试**禁止**往 work/council 写），
     `--skip-date-check` 只作人工救急并留痕。
  ② 调 tools/meeting_to_dispatch.py：建卡 → 批（L1/L2 且审批人 A0）→ dispatch --devtask
  ③ 自检：对「已批但没建单」的卡只做判定与告警，**不再自己补建单**。
     2026-11-30 t8 指出：meeting_to_dispatch 现在自己就会 dispatch（general 线已放行），
     包装器再补一遍是双写/双份逻辑。这里改成：general 卡「已批未建单」= 异常 → exit 1；
     非 general 卡停在 approved 是上游项目线闸的预期行为 → 只记一行、不算异常。
  ④ 全流程落盘到 C:\\Temp\\meeting_dispatch_daily.log（pythonw 无控制台，日志是唯一取证）。

退出码语义（hidden_launch.py 把本进程退出码透传给 Task Scheduler）：
  0 = 正常（含 --allow-missing 显式放行、含补跑成功）
  1 = 自检发现异常（general 卡已批未建单 / meeting_to_dispatch 报建单失败）
  2 = 参数或环境问题
  3 = 当天复盘缺失（21:10 之后本该存在，红）
  4 = 复盘解析不出动作（meeting_to_dispatch 原样透传）
  5 = 复盘文件内容日期与请求日期不符（疑似测试拷贝误入 / 生产者写错日期）

设计纪律：
  · 默认 --apply（计划任务要真干活）；--dry 只预演，供注册前验证
  · 子进程 stdin 一律 DEVNULL（Windows 上继承已关闭句柄会 OSError [WinError 6]）
  · 队列写入一律委托 dispatch_task.py（单一真源），本脚本不拼事件、不补写
  · **归因闸**：devtask.py 在 AGENT_NAME 与 DEVTOOL_AGENT 都为空时 rc=2 拒建单，
    而 dispatch_task 收到 rc≠0 就 append 一条 rejected（拉不回来，且任务看起来还成功）。
    Task Scheduler 没有 per-task 环境变量字段，所以本包装器启动时 setdefault 兜底
    （缺则补 A0），子进程继承。

用法：
  python -X utf8 tools/run_meeting_dispatch_daily.py                # 真跑（当天）
  python -X utf8 tools/run_meeting_dispatch_daily.py --dry          # 只预演
  python -X utf8 tools/run_meeting_dispatch_daily.py --allow-missing # 非工作日手动放行
  python -X utf8 tools/run_meeting_dispatch_daily.py --date 20261129 --dry
  python -X utf8 tools/run_meeting_dispatch_daily.py --review work/council/review_20261129.md
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
BEIJING = timezone(timedelta(hours=8))
DEFAULT_LOG = Path(r"C:\Temp\meeting_dispatch_daily.log")
DEFAULT_STATE = Path(r"C:\Temp\meeting_dispatch_daily_state.json")
DEFAULT_REVIEW_DIR = REPO / "work" / "council"
PY_FALLBACK = Path(r"C:\Program Files\Python311\python.exe")
TASK_NAME = "MeetingToDispatch-1750"
CATCHUP_DAYS = 7          # 补跑回看窗口：覆盖「周五 21:10 错过、周一开机补跑」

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


def review_path_for(date_str: str, base_dir: Path = None) -> Path:
    """复盘路径：<base>/review_YYYYMMDD.md。

    base 缺省 work/council（生产）。验证/测试必须用 --review-dir 指到临时目录 ——
    往生产复盘目录写测试拷贝会直接造假决议卡（2026-11-30 t5 审计发现的事故形态）。
    """
    base = Path(base_dir) if base_dir else DEFAULT_REVIEW_DIR
    return base / ("review_%s.md" % date_str)


def extract_declared_date(text: str) -> str:
    """从复盘文件头部提取它自述的日期（YYYYMMDD）；提取不到返回 ''。

    实测头部形态：
      `# 复盘 2026-11-29`
      `> 关羽晚会复盘 · 生成 2026-11-29 20:51 CST（…）`
      `> 关羽（研太学·…）晚会复盘 · 2026-11-28 20:45 CST 实测`
    先认标题行，再退回「前 20 行里第一个日期」，兼容 2026-11-29 / 20261129 两种写法。
    """
    head_lines = (text or "").splitlines()[:20]
    head = "\n".join(head_lines)
    m = re.search(r"^#\s*复盘\s*(20\d{2})-(\d{1,2})-(\d{1,2})", head, re.M)
    if not m:
        m = re.search(r"(20\d{2})-(\d{1,2})-(\d{1,2})", head)
    if m:
        y, mo, d = m.groups()
        return "%s%02d%02d" % (y, int(mo), int(d))
    m = re.search(r"\b(20\d{2})(\d{2})(\d{2})\b", head)
    return m.group(0) if m else ""


def check_review_date(path: Path, expected_date: str) -> tuple[bool, str]:
    """硬护栏：复盘文件**内容自述的日期**必须等于请求日期。

    为什么要有这条：2026-11-30 05:24 有人把 review_20261129.md 原样复制成
    review_20261130.md 放进生产复盘目录，文件名对、内容是旧的；一次 APPLY 运行就会
    造出 4 张 meeting_id=REVIEW-20261130 的伪造决议卡（来源看起来完全合法）。
    返回值 (ok, 说明)。
    """
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001
        return False, "复盘文件读不出来（%s）" % e
    declared = extract_declared_date(text)
    if not declared:
        return False, "复盘文件头里没有自述日期，无法确认是当天决议（%s）" % Path(path).name
    if declared != expected_date:
        return False, ("复盘文件内容日期与请求日期不符，疑似测试拷贝误入："
                       "文件名=%s，文件内自述=%s，请求=%s"
                       % (Path(path).name, declared, expected_date))
    return True, "内容日期=%s 与请求一致" % declared


def load_state(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001  坏状态文件当作没处理过
        return {}


def save_state(path: Path, data: dict) -> None:
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log("  [warn] 状态落盘失败（%s），下次可能重复补跑" % e)


def resolve_review(date_str: str, state: dict, allow_missing: bool = False,
                   explicit: Path = None, base_dir: Path = None) -> dict:
    """决定这次处理哪份复盘。返回 {mode, date, path}。

    mode: today（当天就有）/ catchup（补跑最近未处理）/ allow_missing / missing
    base_dir：复盘目录（缺省 work/council；验证必须用 --review-dir 指到临时目录）
    """
    if explicit is not None:
        return {"mode": "today" if Path(explicit).is_file() else "missing",
                "date": date_str, "path": Path(explicit)}
    rv = review_path_for(date_str, base_dir)
    if rv.is_file():
        return {"mode": "today", "date": date_str, "path": rv}
    if allow_missing:
        return {"mode": "allow_missing", "date": date_str, "path": rv}
    last = str(state.get("last_processed") or "")
    base = datetime.strptime(date_str, "%Y%m%d")
    for i in range(1, CATCHUP_DAYS + 1):
        d = (base - timedelta(days=i)).strftime("%Y%m%d")
        p = review_path_for(d, base_dir)
        if p.is_file() and d > last:
            return {"mode": "catchup", "date": d, "path": p}
    return {"mode": "missing", "date": date_str, "path": rv}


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
    """从 dispatch_task --list --json 里取该卡的承接席码与项目线（只读，用于自检）。"""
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
        log("  [warn] 取承接人/项目线失败（%s）" % e)
    return {"assignee": "", "project": ""}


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
    ap.add_argument("--allow-missing", action="store_true",
                    help="当天复盘缺失时显式放行（exit 0，日志留痕）；默认不放行 → exit 3")
    ap.add_argument("--dispatch-script", default="",
                    help="dispatch_task.py 替身（隔离演练用；缺省用真实脚本）")
    ap.add_argument("--state", default="",
                    help="补跑状态文件（缺省 C:\\Temp\\meeting_dispatch_daily_state.json）")
    ap.add_argument("--review-dir", default="",
                    help="复盘目录（缺省 work/council 生产目录）。验证/测试必须指到临时目录，"
                         "往生产复盘目录写测试拷贝会造假决议卡")
    ap.add_argument("--skip-date-check", action="store_true",
                    help="跳过「文件内自述日期必须等于请求日期」的护栏（默认不放行；仅人工救急）")
    ap.add_argument("--log", default="", help="日志路径（缺省 C:\\Temp\\meeting_dispatch_daily.log）")
    args = ap.parse_args(argv)

    lp = Path(args.log) if args.log else DEFAULT_LOG
    sp = Path(args.state) if args.state else DEFAULT_STATE
    review_dir = Path(args.review_dir) if args.review_dir else DEFAULT_REVIEW_DIR
    if args.review_dir and not review_dir.is_absolute():
        review_dir = REPO / review_dir
    date_str = (args.date or "").strip() or today_str()
    if not (len(date_str) == 8 and date_str.isdigit()):
        log("参数错误：--date 必须是 8 位 YYYYMMDD，收到 %r → 退出 2" % date_str, lp)
        return 2
    try:
        datetime.strptime(date_str, "%Y%m%d")
    except ValueError:
        log("参数错误：--date 不是合法日期（%s）→ 退出 2" % date_str, lp)
        return 2

    explicit = None
    if args.review:
        explicit = Path(args.review)
        if not explicit.is_absolute():
            explicit = REPO / explicit

    state = load_state(sp)
    pick = resolve_review(date_str, state, args.allow_missing, explicit, review_dir)
    rv = pick["path"]

    log("=" * 72, lp)
    log("%s 启动｜请求日期=%s｜模式=%s｜复盘目录=%s｜复盘=%s｜队列=%s｜state=%s"
        % (TASK_NAME, date_str, "DRY-RUN（不写盘）" if args.dry else "APPLY（真写）",
           review_dir, rv, args.queue or "（生产默认）", sp), lp)
    log("归因环境：AGENT_NAME/DEVTOOL_AGENT %s" % ensure_agent_env(), lp)

    if pick["mode"] == "missing":
        # 21:10 之后文件本该存在：静默 exit 0 等于把「复盘生产者没跑」伪装成成功
        log("当天复盘缺失，可能是复盘生产者未跑（%s）；回看 %d 天也没有未处理的历史复盘 → 退出 3"
            % (rv, CATCHUP_DAYS), lp)
        log("（非工作日需要手动跳过：加 --allow-missing）", lp)
        return 3
    if pick["mode"] == "allow_missing":
        log("当天复盘缺失，但显式给了 --allow-missing → 放行，退出 0（%s）" % rv, lp)
        return 0
    if pick["mode"] == "catchup":
        log("当天复盘缺失 → 补跑最近未处理复盘（%s，上次已处理=%s）"
            % (pick["date"], state.get("last_processed") or "（无记录）"), lp)

    # ---- 硬护栏：文件名对、内容是旧的（测试拷贝误入）一律拒绝 ----
    if args.skip_date_check:
        log("⚠ 已显式 --skip-date-check：跳过「内容日期=请求日期」校验（仅人工救急，日志留痕）", lp)
    else:
        ok_date, why_date = check_review_date(rv, pick["date"])
        if not ok_date:
            log("拒绝处理：%s → 退出 5" % why_date, lp)
            log("（确认这份复盘没写错日期后，可人工加 --skip-date-check 放行）", lp)
            return 5
        log("内容日期校验通过：%s" % why_date, lp)

    mt = TOOLS / "meeting_to_dispatch.py"
    if not mt.is_file():
        log("环境错误：%s 不存在 → 退出 2" % mt, lp)
        return 2

    dispatch_script = Path(args.dispatch_script) if args.dispatch_script else (TOOLS / "dispatch_task.py")
    if not dispatch_script.is_file():
        log("环境错误：dispatch 脚本不存在（%s）→ 退出 2" % dispatch_script, lp)
        return 2

    # ---------------- ① 建卡 → 批 → dispatch（全部由 meeting_to_dispatch 负责） ----------------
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
    log("② 建卡小结：解析出 %d 条动作｜已批 %d｜已建单 %d"
        % (len(made), len(approved), len(dispatched)), lp)

    if r.returncode != 0:
        log("meeting_to_dispatch rc=%d → 本任务以该码退出（解析不出动作/缺参数需人看）"
            % r.returncode, lp)
        return r.returncode
    if args.dry:
        log("DRY-RUN 结束：未写队列、未建单。", lp)
        return 0

    # ---------------- ③ 自检（不再补建单：避免与 meeting_to_dispatch 双写） ----------------
    # t8 结论：meeting_to_dispatch 自己就会对「已批」的卡 dispatch --devtask，
    # 包装器再补一遍是两份逻辑并存。这里只判定、只告警。
    left = [m for m in approved if not m.get("dispatch") and m.get("tid")]
    anomaly = []
    for m in left:
        tid = m["tid"]
        info = _card_info(tid, args.queue, dispatch_script)
        proj = (info.get("project") or "").strip()
        if proj and proj.lower() != "general":
            log("③ %s 已批未建单：project=%s 非 general，属上游项目线闸的预期行为（不计异常）"
                % (tid, proj), lp)
        else:
            anomaly.append(tid)
            log("③ %s 已批但未建单（project=%s）→ 异常：meeting_to_dispatch 应在批后立即建单"
                % (tid, proj or "general"), lp)
    if not left:
        log("③ 自检通过：本次没有「已批未建单」的卡", lp)

    log("完成：建卡 %d 条 ｜ 已批 %d ｜ 已建单 %d ｜ 已批未建单 %d（异常 %d）｜ 跳过 %d"
        % (len(made), len(approved), len(dispatched), len(left), len(anomaly),
           sum(1 for m in made if isinstance(m, dict) and m.get("skipped"))), lp)

    if anomaly:
        log("自检失败，需人看：%s" % anomaly, lp)
        return 1

    # 只有真跑成功才记「已处理」，失败的下次还能重试
    state["last_processed"] = pick["date"]
    state["last_processed_at"] = datetime.now(BEIJING).isoformat(timespec="seconds")
    save_state(sp, state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
