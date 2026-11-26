# -*- coding: utf-8 -*-
"""任务故障的自动取证 —— 把人肉查的动作变成一份 md。

背景（2026-11-26）：
    P0 把「有病没人知道」解决成「推到人面前」，但收到告警还得自己查：
        XmapSync 缺凭据 → 哪个凭据？在哪配？
        AnnHistoryWeekly 被终止 → 谁杀的？超时还是 OOM？
        GlobalFutSync 从未运行 → 故意的还是漏注册？
    P1 把这些「查」自动化：每类问题有专属取证模板，产出给人看的 md。

设计边界（不做什么）：
    · **不做判断**：只把证据摆齐，结论由人下。
      本次审计里我自己的判断错了 5 次（冻结快照当停采 / stocktwits 当视频号 /
      AST 判据写宽 / 覆盖退役脚本 / --json 后面又打文本），
      每一次都是「查一下就能避免」。所以取证的价值在于「证据齐」，不在于「替人判」。
    · **不自动修**：那是 P2，且只敢做幂等类。
    · **不猜**：每一条证据都来自真实读到的文件 / 命令输出，读不到就写「读不到」。

用法：
    python ops/diagnose.py AnnHistoryWeekly --rc 267014
    python ops/diagnose.py XmapSync --rc 3
    python ops/diagnose.py --all            # 把巡检里所有 failed/alert 都取证
    python ops/diagnose.py --from-health    # 直接吃 health_check_tasks --json 的结果

产物：
    reports/diagnose/<任务名>_<yyyymmdd_HHMM>.md
    并在 stdout 打印摘要（供计划任务日志）。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

import alert_semantics as AS  # noqa: E402

OUT_DIR = REPO / "reports" / "diagnose"

# ── 任务专属取证规则 ──
# kind:
#   credential  查环境变量 / 依赖模块 / 目标服务连通性
#   one_shot    查触发器是不是「一次性」（跑过就再也不会跑）
#   registered  查任务注册信息能不能读、脚本路径在不在
#   log_based   查日志文件在不在、尾部写了什么
TASK_RULES: list[tuple[str, dict]] = [
    (r"^XmapSync$", {
        "kind": "credential",
        "script": r"C:\aios\quant_backtest\xmap_sync.py",
        "env": ["CAINIAO_MYSQL_DSN"],
        "modules": ["pymysql"],
        "hint": ("缺 CAINIAO_MYSQL_DSN。三种可能：① 环境变量没设；"
                 "② 缺 pymysql 驱动；③ MySQL 不可达（内网 192.168.203.x 需 VPN）"),
    }),
    (r"^AnnHistoryWeekly$", {
        "kind": "one_shot",
        "script": r"C:\Users\t\dw_ops\ann_weekly_wrapper.ps1",
    }),
    (r"^GlobalFutSync$", {
        "kind": "registered",
        "script": str(REPO / "quant_backtest" / "global_fut_sync.py"),
    }),
    (r"^TdxSyncProbe$", {
        "kind": "log_based",
        "log_glob": r"C:\Temp\tdx_sync_probe_task.log",
    }),
    (r"^TdxSync_[A-Z]_", {"kind": "log_based",
                          "log_glob": r"C:\Temp\tdx_sync_*_out.log"}),
]


def rule_for(task_name: str) -> dict:
    for pattern, rule in TASK_RULES:
        if re.search(pattern, task_name):
            return rule
    return {}


def ps(cmd: str, timeout: int = 120) -> str:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", stdin=subprocess.DEVNULL, timeout=timeout)
        return ((r.stdout or "") + (r.stderr or "")).strip()
    except subprocess.TimeoutExpired:
        return "（PowerShell 超时）"


def read_tail(p: Path, n: int = 12) -> list[str]:
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        return [l[:160] for l in lines[-n:]]
    except OSError as e:
        return ["（读不到：%s）" % str(e)[:80]]


# ─────────────────────────── 各类取证 ───────────────────────────


def ev_task_config(task: str) -> list[str]:
    """任务自己的配置：状态 / 超时 / 触发器 / Principal。"""
    out = ps(
        "$t = Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue; "
        "if (-not $t) { 'TASK_NOT_FOUND'; exit }; "
        "'State=' + $t.State; "
        "'ExecTimeLimit=' + $t.Settings.ExecutionTimeLimit; "
        "'MultipleInstances=' + $t.Settings.MultipleInstancesPolicy; "
        "'Principal=' + $t.Principal.UserId + '/' + $t.Principal.LogonType; "
        "$t.Triggers | ForEach-Object { "
        "  'Trigger=' + $_.CimClass.CimClassName + ' start=' + $_.StartBoundary + "
        "  ' rep=' + $_.Repetition.Interval + ' dur=' + $_.Repetition.Duration } ; "
        "'Args=' + $t.Actions[0].Arguments" % task)
    lines = [l.strip()[:150] for l in out.splitlines() if l.strip()]
    return lines or ["（读不到任务配置）"]


def ev_task_info(task: str) -> list[str]:
    """Get-ScheduledTaskInfo：能不能读到、上次跑什么时候。"""
    out = ps("$i = Get-ScheduledTaskInfo -TaskName '%s' -ErrorAction SilentlyContinue; "
             "if (-not $i) { 'INFO_NOT_READABLE' } else { "
             "'LastRun=' + $i.LastRunTime; 'LastResult=' + $i.LastTaskResult; "
             "'NextRun=' + $i.NextRunTime; 'MissedRuns=' + $i.NumberOfMissedRuns }" % task)
    return [l.strip()[:150] for l in out.splitlines() if l.strip()] or ["（读不到）"]


def ev_exit_code_source(task: str, rule: dict) -> list[str]:
    """从脚本里找出 EXIT_* 常量定义 —— 退出码的语义出处。"""
    script = rule.get("script")
    if not script:
        return ["（未登记脚本路径）"]
    p = Path(script)
    if not p.exists():
        return ["脚本不存在：%s" % script]
    try:
        src = p.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return ["（读不到：%s）" % str(e)[:80]]
    hits = []
    for i, ln in enumerate(src.splitlines(), 1):
        if re.match(r"\s*EXIT_[A-Z_]+\s*=", ln):
            hits.append("L%d: %s" % (i, ln.strip()[:110]))
    return hits or ["（脚本里没有 EXIT_* 常量定义）"]


def ev_log_tail(task: str, rule: dict) -> list[str]:
    """日志文件在不在、尾部写了什么。"""
    glob_or_path = rule.get("log_glob")
    if not glob_or_path:
        # 从任务动作里猜日志路径
        arg = ps("(Get-ScheduledTask -TaskName '%s').Actions[0].Arguments" % task)
        m = re.search(r'>>\s*"?([^">]+\.(?:log|out|err))', arg)
        if not m:
            return ["（没有日志线索：动作里找不到 >> 重定向）"]
        p = Path(m.group(1).strip())
        if not p.exists():
            return ["日志不存在：%s  ← **说明这个任务从没真正跑过**" % p]
        return ["日志 %s（%d B）：" % (p, p.stat().st_size)] + read_tail(p)
    # glob 或单文件
    if "*" in glob_or_path:
        base = Path(glob_or_path).parent
        pat = Path(glob_or_path).name
        files = sorted(base.glob(pat)) if base.exists() else []
        if not files:
            return ["没有匹配 %s 的日志 ← **该任务从没真正跑过**" % glob_or_path]
        p = files[-1]
    else:
        p = Path(glob_or_path)
        if not p.exists():
            return ["日志不存在：%s  ← **该任务从没真正跑过**" % p]
    return ["日志 %s（%d B，mtime=%s）：" % (
        p, p.stat().st_size,
        datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")),
    ] + read_tail(p)


def ev_credential(rule: dict) -> list[str]:
    """凭据类：环境变量 / 依赖模块 / 目标服务。"""
    out = []
    for var in rule.get("env") or []:
        v = ps("[Environment]::GetEnvironmentVariable('%s','User'); "
               "[Environment]::GetEnvironmentVariable('%s','Machine')" % (var, var))
        vals = [x.strip() for x in v.splitlines() if x.strip()]
        if any(vals):
            # 不打印值本身（可能是密码），只说设了没
            out.append("%s：已设置（值不打印，长度 %d/%d）" %
                       (var, len(vals[0]) if vals else 0, len(vals[1]) if len(vals) > 1 else 0))
        else:
            out.append("%s：未设置（**但这不一定是原因** —— 见下）" % var)
    for mod in rule.get("modules") or []:
        r = subprocess.run([sys.executable, "-c", "import %s" % mod],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        out.append("%s：%s" % (mod, "已装" if r.returncode == 0 else "**未装**"))
    out.append("")
    out.append("注意：**环境变量没设 ≠ 没有凭据**。很多脚本从 .env / *_local.py 加载：")
    out.append("  xmap_sync.py 就有 _load_env_local_dsn()，DSN 可能来自配置文件。")
    out.append("  所以「未设置」只说明「不在这两个环境变量层级」，")
    out.append("  **真正的判据是日志里那行 [exit 3] 的具体报错**（见下面「日志尾部」）。")
    if rule.get("hint"):
        out.append("")
        out.append("排查方向：" + rule["hint"])
    return out


def ev_one_shot(task: str) -> list[str]:
    """任务还会不会再跑？

    **判据是 NextRun，不是 Repetition.Interval。**
    2026-11-26 第一版看 rep 为空就报「一次性」，结果把 MSFT_TaskWeeklyTrigger
    误判成一次性 —— Weekly/Daily 触发器本来就没有 Repetition，
    它的周期由 WeeklyTrigger 自身的 DaysOfWeek/Interval 表达。
    而当时那张表 NextRun=11/29 10:30，明明下周还会跑。

    真判据：NextRun 有值 = 会再跑；NextRun 为空 = 不会再跑（一次性已过期 / 已禁用）。
    """
    out = []
    cfg = ps("$t = Get-ScheduledTask -TaskName '%s'; "
             "$t.Triggers | ForEach-Object { "
             "  $_.CimClass.CimClassName + '|start=' + $_.StartBoundary + "
             "  '|rep=' + $_.Repetition.Interval }" % task)
    out += [l.strip()[:150] for l in cfg.splitlines() if l.strip()]

    nxt = ps("(Get-ScheduledTaskInfo -TaskName '%s' -ErrorAction SilentlyContinue).NextRunTime" % task)
    nxt = nxt.strip()
    out.append("NextRun=%s" % (nxt if nxt else "(空)"))
    if nxt:
        out.append("  → 还会再跑（NextRun 有值）。所以这次终止**不会**导致任务彻底停掉，")
        out.append("     但每次跑到 1.5 小时就被杀，等于**每周期都白跑**。要查为什么跑不完。")
    else:
        out.append("  ⚠️ **NextRun 为空 —— 这个任务不会再跑了。**")
        out.append("     若是 TimeTrigger 且已过期，就是「僵尸」：既不跑也不重试。")
    return out


def ev_readable(task: str) -> list[str]:
    """注册信息可读性：Get-ScheduledTaskInfo 读不到通常意味着任务注册损坏。"""
    out = []
    info = ps("try { $i = Get-ScheduledTaskInfo -TaskName '%s' -ErrorAction Stop; "
              "'OK' } catch { 'ERR: ' + $_.Exception.Message.Substring(0, [Math]::Min(80, $_.Exception.Message.Length)) }" % task)
    out.append("Get-ScheduledTaskInfo: " + (info.splitlines() or ["?"])[0].strip()[:140])
    if "ERR" in info or "找不到" in info:
        out.append("⚠️ **任务注册信息读不到** —— 计划任务面板里点它也可能报错。")
        out.append("   最常见原因：Principal 的 SID 已失效，或 Task XML 里的路径不存在。")
        out.append("   建议：删掉重新注册（Register-ScheduledTask -Force）。")
    return out


def ev_script_exists(rule: dict) -> list[str]:
    s = rule.get("script")
    if not s:
        return []
    p = Path(s)
    return ["脚本 %s：%s" % (s, "存在 ✅" if p.exists() else "**不存在** ❌")]


# ─────────────────────────── 组装 ───────────────────────────


def diagnose(task: str, rc: str | int | None) -> dict:
    rule = rule_for(task)
    kind = rule.get("kind", "")

    sections = []
    sections.append(("退出码语义", [
        "rc=%s → %s" % (rc if rc not in (None, "") else "(空)", AS.classify(task, rc)),
        AS.explain(task, rc),
    ]))
    sections.append(("退出码出处（脚本里的 EXIT_* 常量）", ev_exit_code_source(task, rule)))
    sections.append(("任务配置", ev_task_config(task)))
    sections.append(("任务运行信息", ev_task_info(task)))

    if kind == "credential":
        sections.append(("凭据 / 依赖检查", ev_credential(rule)))
    elif kind == "one_shot":
        sections.append(("触发器类型（是不是一次性）", ev_one_shot(task)))
    elif kind == "registered":
        sections.append(("注册信息可读性", ev_readable(task)))
        if ev_script_exists(rule):
            sections.append(("脚本路径", ev_script_exists(rule)))

    sections.append(("日志尾部", ev_log_tail(task, rule)))

    # 结论区：只说「证据指向什么」，不说「我建议你怎么做」
    actions = []
    if kind == "credential":
        actions.append(
            "**先看「日志尾部」里 [exit 3] 那行的具体报错**，它比环境变量更能说明问题。"
            "三种可能各对应不同修法："
            "① 报「缺少菜鸟凭据」→ 才需要去配 DSN；"
            "② 报「MySQL 不可达 (2003 ... timed out)」→ 是网络/VPN，不是凭据；"
            "③ 报「缺少驱动」→ pip install pymysql")
    elif kind == "one_shot":
        actions.append("确认这个任务该不该周期跑：该 → 改成 Daily/Weekly 触发器；不该 → 从巡检清单里摘掉，别再报")
    elif kind == "registered":
        actions.append("删掉重注册（Register-ScheduledTask -Force）；注册后用 Start-ScheduledTask 手工跑一次，确认 Rc=0")
    if AS.classify(task, rc) == AS.FAILED:
        actions.append("看日志尾部有没有异常栈；没有的话查 ExecutionTimeLimit 是不是被杀")

    return {
        "task": task,
        "rc": rc,
        "classified": AS.classify(task, rc),
        "kind": kind or "generic",
        "sections": sections,
        "actions": actions,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def render_md(d: dict) -> str:
    L = []
    L.append("# 任务取证：%s" % d["task"])
    L.append("")
    L.append("- 生成时间：%s" % d["generated_at"])
    L.append("- Rc：`%s`" % d["rc"])
    L.append("- 分类：**%s**" % d["classified"])
    L.append("- 取证类型：%s" % d["kind"])
    L.append("")
    L.append("> 只摆证据，不下结论。判断由人做。")
    L.append("")
    for title, items in d["sections"]:
        L.append("## %s" % title)
        L.append("")
        L.append("```")
        for it in items:
            L.append(str(it))
        L.append("```")
        L.append("")
    if d["actions"]:
        L.append("## 待办（按证据指向，不是最终结论）")
        L.append("")
        for a in d["actions"]:
            L.append("- %s" % a)
        L.append("")
    return "\n".join(L)


def write_and_print(d: dict) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    safe = re.sub(r"[^\w\-]", "_", d["task"])
    p = OUT_DIR / ("%s_%s.md" % (safe, stamp))
    p.write_text(render_md(d), encoding="utf-8", newline="\n")
    print("  %-24s rc=%-8s %-8s → %s" % (
        d["task"], d["rc"], d["classified"], p.relative_to(REPO)))
    return p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="任务故障自动取证")
    ap.add_argument("tasks", nargs="*", help="任务名（可多个）")
    ap.add_argument("--rc", help="退出码（单个任务时用）")
    ap.add_argument("--from-health", action="store_true",
                    help="吃 health_check_tasks --json 的结果，把 failed/alert 全取证")
    ap.add_argument("--all", action="store_true", help="同 --from-health")
    args = ap.parse_args(argv)

    targets: list[tuple[str, str]] = []
    if args.from_health or args.all:
        r = subprocess.run(
            [sys.executable, "-X", "utf8", str(HERE / "health_check_tasks.py"), "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, cwd=str(REPO), timeout=600)
        try:
            snap = json.loads(r.stdout or "{}")
        except ValueError as e:
            print("health_check --json 解析失败: %s" % e, file=sys.stderr)
            return 2
        for k in ("failed", "alerts"):
            for x in snap.get(k, []):
                targets.append((x["name"], x.get("rc", "")))
    else:
        if not args.tasks:
            ap.print_help()
            return 2
        for t in args.tasks:
            targets.append((t, args.rc if args.rc is not None else ""))
        if len(args.tasks) > 1 and args.rc:
            print("多个任务时 --rc 只作用于不指定 rc 的项，忽略", file=sys.stderr)

    if not targets:
        print("没有要取证的任务（巡检全绿？）")
        return 0

    print("取证 %d 个任务：" % len(targets))
    outs = []
    for t, rc in targets:
        d = diagnose(t, rc)
        outs.append(write_and_print(d))

    print("\n产物：")
    for p in outs:
        print("  %s" % p.relative_to(REPO))
    return 0


if __name__ == "__main__":
    sys.exit(main())
