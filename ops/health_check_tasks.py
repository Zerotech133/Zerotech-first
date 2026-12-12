# -*- coding: utf-8 -*-
"""数据仓健康巡检 —— 把「已经存在但没人看见」的问题推到人面前。

背景（2026-11-26 盘点）：
    43 个数据仓相关计划任务里，只有 5 个会主动告警，其余 38 个只写日志。
    盘点当场就发现两个例子：
        XmapSync         Rc=3 = EXIT_MISSING_CREDENTIAL（缺凭据，挂了不知道多久）
        TdxSync_B_财务   Rc=4 = NO-ROWS（这个是正常的，报出去反而是噪音）

所以本脚本做三件事：
    ① 扫所有数据仓计划任务，按 ops/alert_semantics.py 的四档语义分类
    ② 扫 catalog 的真滞后（只认 verified_stale，不报 placeholder_empty）
    ③ 有 failed 或需要人处理的 alert 时，走 notify_hub 直发到人

**不做的事**（避免变成噪音源）：
    · 不报 NOISE（无新数据 / 锁跳过）—— 每天都会出现，报出去三天就没人看
    · 不报 placeholder_empty / manifest_missing —— 那些是「表本身是空壳」，
      不是「数据陈旧」，属于另一个议题
    · 不做风暴抑制以外的聚合 —— 一次运行最多一条消息

用法：
    python ops/health_check.py              # 真跑，有问题就发飞书
    python ops/health_check.py --dry-run    # 只打印不发
    python ops/health_check.py --json       # 机器可读

退出码：
    0  全绿，或有告警但已成功送达
    1  有 failed / alert，且发送失败（fail-visible：发不出去要能被外层看见）
    2  巡检本身跑不起来
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

import alert_semantics as AS  # noqa: E402

# 2026-12-12 t17：267014 四子类的语义真源（也是唯一实现判定函数的地方）。
# 本文件负责**取证**（查 System 关机事件 / TaskScheduler 111 事件），真源负责判定。
_TEA_DIR = REPO / "agent_platform" / "tools"
if str(_TEA_DIR) not in sys.path:
    sys.path.insert(0, str(_TEA_DIR))
import task_exit_audit as TEA  # noqa: E402

# 计划任务用 pythonw.exe 跑，无控制台，print 会直接丢掉。
# 不落文件的话，出问题时没有任何线索可查。
_LOG_FILE = REPO / "quant_backtest" / "data" / "_inbox" / "_auto" / (
    "health_check_%s.log" % __import__("datetime").datetime.now().strftime("%Y%m%d"))


def log(msg: str = "") -> None:
    """同时打屏与落文件。"""
    print(msg)
    try:
        _LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with _LOG_FILE.open("a", encoding="utf-8", newline="\n") as f:
            f.write(msg + "\n")
    except OSError:
        pass


# 只关心这些前缀的任务（数据仓 / 采集 / 同步 / t-engine 数据侧）
TASK_PATTERNS = (
    "DataHub", "TdxSync", "TdxTail", "Tushare", "Xueqiu", "Crypto",
    "KgDaily", "KgCl1", "AnnHistory", "AdjFactor", "QuantMeta",
    "TsfFactor", "GlobalFut", "Xmap", "Offsite",
    "TEngine-Daily", "TEngine-Decision", "TEngine-MoneyFlow",
    "TEngine-Pull1Min", "TEngine-PlanBeforeOpen", "TEngine-VerifyPlan",
    "TEngine-Heartbeat",
)

# 已停用/非本仓的任务，扫到也跳过
SKIP_TASKS = {"OffsiteSync", "__wake__"}

# 巡检任务自己：排除自己，否则第一次跑必然报「DataHub-HealthCheck 从未运行」——
# 它当然从未运行，因为这次就是第一次。**自指条目是巡检自己的假阳性。**
SELF_TASK = "DataHub-HealthCheck"
SKIP_TASKS.add(SELF_TASK)

# Windows Task Scheduler 的「正在运行」状态码
RC_RUNNING = 267009

# ── 可实时监控输出的任务（2026-11-26 起）──
# 只登记**确认过日志会实时增长**的：
#   ann_weekly_wrapper.ps1 原本 Start-Process -Wait + 跑完才写日志，
#   跑的过程中正式日志只有 START，看起来像卡死。2026-11-26 改成 5 秒轮询增量转发，
#   之后 ann_sync-*.log 才会实时长。没改成实时转发的任务不能登记在这里。
OUTPUT_PROBES: list[tuple[str, dict]] = [
    (r"^AnnHistoryWeekly$", {
        "log_glob": r"C:\aios\work\dw_governance\ann_sync-*.log",
        # 正常 PROGRESS 约每 1~3 分钟一行（5908 只 / 47 分钟）；
        # 给到 10 分钟余量，避免网络抖动把「正在重试」误判成「卡死」
        "stall_min": 10,
        "warmup_min": 3,
    }),
]


def probe_for(task_name: str) -> dict:
    for pattern, rule in OUTPUT_PROBES:
        if re.search(pattern, task_name):
            return rule
    return {}


def check_output_stall(task_name: str, rc) -> dict | None:
    """只对「正在运行且登记了实时日志」的任务检查输出是否停滞。

    返回 None = 不适用；{'stalled': bool, 'detail': str} = 结论。
    """
    rule = probe_for(task_name)
    if not rule:
        return None
    if str(rc) != str(RC_RUNNING):
        return None

    from datetime import datetime as _dt
    now = _dt.now()
    base = Path(rule["log_glob"]).parent
    pat = Path(rule["log_glob"]).name
    if not base.exists():
        return {"stalled": False, "detail": "日志目录不存在"}
    logs = sorted(base.glob(pat), key=lambda p: p.stat().st_mtime, reverse=True)
    if not logs:
        return {"stalled": False, "detail": "没有日志文件（可能刚启动）"}

    lf = logs[0]
    st = lf.stat()
    idle_min = (now - _dt.fromtimestamp(st.st_mtime)).total_seconds() / 60.0

    if idle_min < rule.get("warmup_min", 3) and st.st_size < 500:
        return {"stalled": False,
                "detail": "刚启动（%.1f 分钟前有写入，%d B）" % (idle_min, st.st_size)}

    if idle_min >= rule["stall_min"]:
        try:
            lines = lf.read_text(encoding="utf-8", errors="replace").splitlines()
            last = (lines[-1][:90] if lines else "(空)")
        except OSError:
            last = "(读不到)"
        return {
            "stalled": True,
            "detail": "%s 已 %.0f 分钟无写入（阈值 %d）；末行：%s"
                      % (lf.name, idle_min, rule["stall_min"], last),
        }
    return {"stalled": False, "detail": "%.1f 分钟前有写入（正常）" % idle_min}


@dataclass
class TaskState:
    name: str
    state: str
    last_run: str
    rc: str

    @property
    def sem(self) -> str:
        return AS.classify(self.name, self.rc if self.rc != "" else None)


def _ps(cmd: str, timeout: int = 180) -> str:
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL, timeout=timeout)
    return (r.stdout or "") + (r.stderr or "")


def collect_tasks() -> list[TaskState]:
    """扫所有匹配前缀的计划任务，返回 name/state/lastRun/rc。"""
    pattern = "|".join(TASK_PATTERNS)
    # 用 `|` 而不是 Tab 分隔：PowerShell 单引号字符串里 `t **不转义**，
    # 会原样输出反引号 + t 两个字符，split("\t") 永远切不出来。
    cmd = (
        "Get-ScheduledTask | Where-Object { $_.TaskName -match '%s' } | "
        "ForEach-Object { "
        "  $i = Get-ScheduledTaskInfo -TaskName $_.TaskName -ErrorAction SilentlyContinue; "
        "  '{0}|{1}|{2}|{3}' -f $_.TaskName, $_.State, $i.LastRunTime, $i.LastTaskResult "
        "}" % pattern
    )
    out = _ps(cmd)
    tasks = []
    for ln in out.splitlines():
        p = ln.strip().split("|")
        if len(p) < 4:
            continue
        name, state, last, rc = p[0], p[1], p[2], p[3].strip()
        if name in SKIP_TASKS:
            continue
        tasks.append(TaskState(name=name, state=state, last_run=last, rc=rc))
    return tasks


def check_shutdown_kill(last_run: str) -> str:
    """Rc=267014 时，查任务启动之后有没有系统关机/重启事件。

    返回关机事件的时间字符串（找到时），否则空串。

    为什么要有这个：
        Rc=267014 的两种成因（任务崩 / 机器关机）在任务日志上无法区分，
        只能查 System 事件日志。2026-11-27 实测 AnnHistoryWeekly 的两次
        267014 全部对应 ID=1074 关机事件，是正常关机不是故障。

    只在有 267014 的任务上调用（每次约 1~2 秒），不是每个任务都查。
    """
    if not last_run:
        return ""
    # last_run 形如 "11/22/2026 10:30:00"
    cmd = (
        "try { "
        "  $t = [datetime]::Parse('%s'); "
        "  $ids = @(1074,6006,6008,41); "
        "  $e = Get-WinEvent -FilterHashtable @{LogName='System'; ID=$ids; "
        "        StartTime=$t; EndTime=$t.AddHours(24)} -ErrorAction Stop | "
        "        Sort-Object TimeCreated | Select-Object -First 1; "
        "  if ($e) { $e.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss') + '|' + $e.Id } "
        "  else { '' } "
        "} catch { '' }" % last_run.replace("'", "''")
    )
    out = _ps(cmd).strip()
    return out


def check_user_stop(last_run: str) -> str:
    """Rc=267014 时，查 Task Scheduler 事件 111（Task terminated）的发起者。

    返回发起者字符串（非空 = 有人主动停），否则空串。

    为什么要有它（2026-12-12 t17）：
        267014 的四种成因里，「用户主动停」和「跑一半被杀」在 LastTaskResult
        上一模一样，唯一的区别是事件 111 带不带 UserContext。不查这一条，
        「我 Stop 了一下」会被当成真故障（误报），而「真被杀」又可能被当成
        「我自己停的」（漏报）—— 2026-11-26 那次「我杀错了」就属于后者。

    只在有 267014 的任务上调用（每次约 1~2 秒）；关机事件已命中时不调用。
    """
    if not last_run:
        return ""
    # last_run 形如 "11/22/2026 10:30:00"
    cmd = (
        "try { "
        "  $t = [datetime]::Parse('%s'); "
        "  $e = Get-WinEvent -FilterHashtable @{"
        "        LogName='Microsoft-Windows-TaskScheduler/Operational'; ID=111; "
        "        StartTime=$t; EndTime=$t.AddHours(24)} -ErrorAction Stop | "
        "        Sort-Object TimeCreated | Select-Object -First 1; "
        "  if ($e) { "
        "     $x = [xml]$e.ToXml(); "
        "     $u = $x.Event.EventData.Data | Where-Object { "
        "            $_.Name -eq 'UserName' -or $_.Name -eq 'UserContext' } | "
        "            Select-Object -First 1; "
        "     if ($u) { [string]$u.'#text' } else { '' } "
        "  } else { '' } "
        "} catch { '' }" % last_run.replace("'", "''")
    )
    out = _ps(cmd).strip()
    # 系统账户发起的终止不算「有人主动停」——它没人可追责，按孤儿处理（要查）
    if out.upper() in ("SYSTEM", "NT AUTHORITY\\SYSTEM", "-"):
        return ""
    return out


def collect_stale() -> list[dict]:
    """跑 catalog --stale，只留需要人动手的（verified_stale）。

    为什么只认 verified_stale：
        placeholder_empty（11 个）/ manifest_missing（2 个）是「表本身是空壳」，
        天天在，报进来就变成噪音。verified_stale 才是「本来该有数据、现在落后了」。
    """
    r = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "data_hub", "catalog", "--stale",
         "--json", "--limit", "0"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL, cwd=str(REPO / "tools"), timeout=300)
    if r.returncode not in (0, 1):
        print("  catalog --stale rc=%d %s" % (r.returncode, (r.stderr or "")[:120]))
        return []
    try:
        rows = json.loads(r.stdout or "[]")
    except ValueError:
        return []
    return [x for x in rows if x.get("status") == "verified_stale"]


# 给用户看的短标签（不带「出处」，那是开发者视角）
_SHORT = {
    "跳过（锁占用或凭据缺失）": "跳过/缺凭据",
    "从未运行（LastRunTime 为空）": "从未运行",
    # 2026-12-12 t17：267014 的文案改为带子类（见 _why），旧整串保留兼容
    "任务已被终止（Terminated）": "被终止",
    "任务尚未运行过（Never Run）": "从未运行",
}


def _short_why(task: TaskState) -> str:
    """把 explain() 的结果压成一句人话，去掉出处与 rc 重复。

    2026-12-12 t17：改为先走 `_why()`。原因：267014 的结论是 snapshot 里取证
    （查事件日志）之后得出的，若这里再调不带证据的 AS.explain()，会输出
    「未查事件日志（原因未知）」—— 与同一个任务在 failed/alerts 里的判定自相矛盾，
    人会照着"原因未知"再去查一遍。
    """
    e = _why(task)
    # explain 的形如 "rc=3 告警语义：xxx  [出处 yyy]"，只留冒号后那段
    if "：" in e:
        e = e.split("：", 1)[1]
    e = e.split("[出处", 1)[0].strip()
    for k, v in _SHORT.items():
        if k in e:
            return v
    # 没命中短标签时，按句读截断，别切在词中间
    for sep in ("——", "（", "，", "；"):
        if sep in e:
            e = e.split(sep, 1)[0]
    return e[:24]


def _root_cause(diag: dict | None) -> str:
    """从取证结果里提炼一行**真因**，供告警正文用。

    为什么必须这样做：
        `Rc=3` 对 xmap_sync 是 EXIT_MISSING_CREDENTIAL，
        但真实原因有四种（没设 DSN / 缺 pymysql / MySQL 不可达 / 锁跳过）。
        只看 rc 分不清，`_short_why` 就只会说「跳过/缺凭据」——
        2026-11-26 实测真因是 **MySQL 192.168.203.48 连不上**，不是凭据。
        **告警说错话比不说更糟**：人会按错的方向修。

    取证已经读过日志了，真因就在里面，直接拽出来。
    """
    if not diag:
        return ""
    secs = diag.get("sections") or []

    # 1. 日志尾部里的 [exit N] 那行 —— 信息量最大
    for title, items in secs:
        if "日志" in title:
            for it in items:
                s = str(it)
                if "[exit" in s and "]" in s:
                    tail = s.split("]", 1)[1].strip()
                    tail = tail.split("（host 见")[0].strip()
                    # 按语义切，不硬切字数：
                    #   "菜鸟 MySQL 不可达：(2003, "Can't connect ...")（host 见 ...）"
                    #   → "菜鸟 MySQL 不可达"
                    for sep in ("：", ":", "（", "("):
                        if sep in tail:
                            head = tail.split(sep, 1)[0].strip()
                            if len(head) >= 4:
                                return head[:28]
                    return tail[:28]
    # 2. 凭据 / 依赖：明确说出「未装」的
    for title, items in secs:
        if ("凭据" in title) or ("依赖" in title):
            for it in items:
                s = str(it)
                if "未装" in s:
                    return s.split("：")[0][:20] + " 未装"
    # 3. 注册信息读不到
    for title, items in secs:
        if "注册" in title:
            joined = " ".join(str(x) for x in items)
            if ("读不到" in joined) or ("找不到" in joined):
                return "任务注册损坏"
    # 4. 触发器：NextRun 为空
    for title, items in secs:
        if "触发" in title:
            joined = " ".join(str(x) for x in items)
            if "NextRun 为空" in joined:
                return "触发器已失效，不会再跑"
    # 5. 脚本不存在
    for title, items in secs:
        if "脚本" in title:
            joined = " ".join(str(x) for x in items)
            if "不存在" in joined:
                return "脚本路径不存在"
    return ""


def build_message(failed: list[TaskState], alerts: list[TaskState],
                  stale: list[dict],
                  diags: dict | None = None) -> str:
    """拼一条人能一眼看懂的消息。总长控制在 500 字符内（飞书单条别太长）。"""
    parts = []
    diags = diags or {}

    def _why(t: TaskState) -> str:
        """优先用取证里的真因；取证没有才退回 _short_why。"""
        rc_ = _root_cause(diags.get(t.name))
        return rc_ if rc_ else _short_why(t)

    if failed:
        parts.append("【失败 %d】%s" % (
            len(failed),
            "；".join("%s: %s" % (t.name, _why(t)) for t in failed[:4])))
    if alerts:
        parts.append("【待办 %d】%s" % (
            len(alerts),
            "；".join("%s: %s" % (t.name, _why(t)) for t in alerts[:5])))
    if stale:
        parts.append("【滞后 %d】%s" % (
            len(stale),
            "；".join("%s(%s)" % (x.get("key"), x.get("freshness"))
                     for x in stale[:6])))
    msg = "\n".join(parts)
    if len(msg) > 500:
        msg = msg[:497] + "..."
    return msg


def snapshot() -> dict:
    tasks = collect_tasks()
    stale = collect_stale()

    # 2026-12-12 t17：267014 按四子类分档（真源 = agent_platform/tools/task_exit_audit.py）
    # 收敛前的写法是「先一律判 FAILED，再把关机那一半从 failed 挪到 noise」：
    #   · 只有关机这一种降级路径 → 「用户主动停」永远显示成真故障
    #   · 「跑一半被杀」和「我停的」分不开
    # 现在四类各有档位：关机→noise / 用户停→alert / 超时或孤儿→failed / 没查→unknown。
    failed: list[TaskState] = []
    alerts: list[TaskState] = []
    noise: list[TaskState] = []
    shutdown_moved = []
    user_stopped = []
    hard_terminated = []
    for t in tasks:
        tier = t.sem
        if str(t.rc) in {str(x) for x in TEA.TERMINATED_EXITS}:
            hit = check_shutdown_kill(t.last_run)
            stop = "" if hit else check_user_stop(t.last_run)
            sub = TEA.terminated_subclass(t.rc, shutdown_at=hit or None,
                                         event111_user=stop or None, checked=True)
            tier = AS.classify(t.name, t.rc, shutdown_at=hit or None,
                               event111_user=stop or None, evidence_checked=True)
            rec = {"name": t.name, "rc": t.rc, "subclass": sub,
                   "subclass_label": TEA.TERM_SUBCLASS_LABELS.get(sub, sub),
                   "tier": tier}
            if sub == TEA.TERM_SHUTDOWN:
                shutdown_moved.append({"name": t.name, "shutdown_at": hit})
            elif sub == TEA.TERM_USER_STOPPED:
                user_stopped.append(rec)
            else:                      # 超时被杀 / 孤儿终止 / （理论上的 unknown）
                hard_terminated.append(rec)
        if tier == AS.FAILED:
            failed.append(t)
        elif tier == AS.ALERT:
            alerts.append(t)
        elif tier == AS.NOISE:
            noise.append(t)
        # ok / unknown 不进任何桶；267014 的取证结论单列在 terminated 里

    # 输出停滞检查：把「正在运行但日志不动」的从 ok/noise 提到 alerts
    # 判 ALERT 不是 FAILED：慢和死从外部看不出区别，由人定要不要处置。
    # **不自动杀** —— 2026-11-26 我杀错过一次（跑到 81% 被当僵尸）。
    stall_hits = []
    for t in tasks:
        r = check_output_stall(t.name, t.rc)
        if r and r["stalled"]:
            stall_hits.append({"name": t.name, "rc": t.rc, "why": r["detail"]})
    if stall_hits:
        for h in stall_hits:
            # 已经在 alerts 里就补说明，否则新增
            found = next((x for x in alerts if x.name == h["name"]), None)
            if found is None:
                from types import SimpleNamespace
                alerts.append(SimpleNamespace(name=h["name"], rc=h["rc"],
                                              last_run="", sem=AS.ALERT))
                noise[:] = [x for x in noise if x.name != h["name"]]

    return {
        "tasks_total": len(tasks),
        "failed": [{"name": t.name, "rc": t.rc, "last": t.last_run,
                    "why": _why(t)} for t in failed],
        "alerts": [{"name": t.name, "rc": t.rc, "last": t.last_run,
                    "why": _why(t)} for t in alerts],
        "noise": [{"name": t.name, "rc": t.rc} for t in noise],
        "stale": stale,
        "output_stall": stall_hits,
        "shutdown_caused": shutdown_moved,
        # 2026-12-12 t17：267014 的取证结论（四子类），给人看"为什么这么判"
        "terminated": {
            "user_stopped": user_stopped,
            "hard": hard_terminated,
        },
    }


def _why(task: TaskState) -> str:
    """failed/alerts 里的说明：267014 这类带证据的要用带证据的 explain。

    不带证据调 explain() 会得到「未查事件日志」—— 但 snapshot 里其实查过了，
    所以说的话要和判的一致，否则人看到「原因未知」会去重复查一遍。
    """
    if str(task.rc) in {str(x) for x in TEA.TERMINATED_EXITS}:
        return "rc=%s 被终止（%s）" % (
            task.rc, TEA.TERM_SUBCLASS_LABELS.get(
                TEA.terminated_subclass(task.rc), "原因待查"))
    return AS.explain(task.name, task.rc)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="数据仓健康巡检")
    ap.add_argument("--dry-run", action="store_true", help="只打印不发")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    ap.add_argument("--with-diagnose", dest="with_diagnose", action="store_true",
                    default=True, help="对 failed/alert 自动取证（默认开）")
    ap.add_argument("--no-diagnose", dest="with_diagnose", action="store_false",
                    help="不做自动取证（只推送）")
    args = ap.parse_args(argv)

    try:
        snap = snapshot()
    except Exception as e:  # noqa: BLE001
        log("巡检本身失败: %s" % str(e)[:200])
        return 2

    if args.json:
        # --json 必须是**纯 JSON**，后面不能再打任何东西 ——
        # 2026-11-26 验收时发现：不加 return 会把「消息正文」「--dry-run 不发送」
        # 也打到 stdout，json.loads 直接 Extra data 报错，CI 消费方拿到就崩。
        print(json.dumps(snap, ensure_ascii=False, indent=1))
        return 0
    else:
        log("扫到 %d 个任务：failed=%d alert=%d noise=%d  滞后表=%d"
              % (snap["tasks_total"], len(snap["failed"]), len(snap["alerts"]),
                 len(snap["noise"]), len(snap["stale"])))
        for t in snap["failed"]:
            log("  [失败] %-24s rc=%-4s %s" % (t["name"], t["rc"], t["why"][:70]))
        for t in snap["alerts"]:
            log("  [待办] %-24s rc=%-4s %s" % (t["name"], t["rc"], t["why"][:70]))
        for t in snap["noise"]:
            log("  [正常] %-24s rc=%-4s（不告警）" % (t["name"], t["rc"]))
        for x in snap["stale"]:
            log("  [滞后] %-24s freshness=%s" % (x.get("key"), x.get("freshness")))

    need = snap["failed"] or snap["alerts"] or snap["stale"]
    if not need:
        log("\n全绿，不告警")
        return 0

    # 指纹：让同一种问题在窗口内只报一次
    fp = "%d-%d-%d-%s" % (
        len(snap["failed"]), len(snap["alerts"]), len(snap["stale"]),
        ",".join(sorted(x.get("key") or "" for x in snap["stale"]))[:80])
    # ── P1：先取证，再拼消息 ──
    # 顺序不能反：`Rc=3` 对 xmap_sync 可能意味着「没设 DSN / 缺 pymysql /
    # MySQL 不可达 / 锁跳过」四种，只看 rc 分不清。
    # 取证读过日志了，真因在里面 —— **告警说错话比不说更糟**，
    # 人会按错的方向修（2026-11-26 实测真因是 MySQL 连不上，不是凭据）。
    diag_paths = []
    diag_map = {}
    if getattr(args, "with_diagnose", True) and (snap["failed"] or snap["alerts"]):
        try:
            import diagnose as DG
            for x in snap["failed"] + snap["alerts"]:
                d = DG.diagnose(x["name"], x.get("rc"))
                diag_map[x["name"]] = d
                p = DG.write_and_print(d)
                diag_paths.append(str(p))
            log("  取证 %d 份 → reports/diagnose/" % len(diag_paths))
        except Exception as e:  # noqa: BLE001 —— 取证失败不该阻断告警
            log("  ⚠️ 取证失败（不影响告警）: %s" % str(e)[:120])

    msg = build_message(
        [TaskState(t["name"], "", t["last"], t["rc"]) for t in snap["failed"]],
        [TaskState(t["name"], "", t["last"], t["rc"]) for t in snap["alerts"]],
        snap["stale"], diags=diag_map)

    log("\n消息正文：\n  %s" % msg)

    if args.dry_run:
        log("\n--dry-run，不发送")
        return 0

    sys.path.insert(0, str(REPO / "tools"))
    try:
        from notify_hub import notify_red
    except ImportError as e:
        log("notify_hub 导入失败: %s" % str(e)[:150], file=sys.stderr)
        return 1

    if diag_paths:
        msg = msg + "\n取证 %d 份：reports/diagnose/" % len(diag_paths)
    ok = notify_red("datahub_health", msg, key=fp)
    log("\n发送: %s" % ("成功（或窗口内已发过）" if ok else "失败"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
