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
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))

import alert_semantics as AS  # noqa: E402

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
    "任务已被终止（Terminated）—— 被 kill 或超时被杀，要查为什么": "被终止",
    "任务尚未运行过（Never Run）": "从未运行",
}


def _short_why(task: TaskState) -> str:
    """把 explain() 的结果压成一句人话，去掉出处与 rc 重复。"""
    e = AS.explain(task.name, task.rc)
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


def build_message(failed: list[TaskState], alerts: list[TaskState],
                  stale: list[dict]) -> str:
    """拼一条人能一眼看懂的消息。总长控制在 500 字符内（飞书单条别太长）。"""
    parts = []
    if failed:
        parts.append("【失败 %d】%s" % (
            len(failed),
            "；".join("%s: %s" % (t.name, _short_why(t)) for t in failed[:4])))
    if alerts:
        parts.append("【待办 %d】%s" % (
            len(alerts),
            "；".join("%s: %s" % (t.name, _short_why(t)) for t in alerts[:5])))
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
    failed = [t for t in tasks if t.sem == AS.FAILED]
    alerts = [t for t in tasks if t.sem == AS.ALERT]
    noise = [t for t in tasks if t.sem == AS.NOISE]
    stale = collect_stale()
    return {
        "tasks_total": len(tasks),
        "failed": [{"name": t.name, "rc": t.rc, "last": t.last_run,
                    "why": AS.explain(t.name, t.rc)} for t in failed],
        "alerts": [{"name": t.name, "rc": t.rc, "last": t.last_run,
                    "why": AS.explain(t.name, t.rc)} for t in alerts],
        "noise": [{"name": t.name, "rc": t.rc} for t in noise],
        "stale": stale,
    }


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
        log("巡检本身失败: %s" % str(e)[:200], file=sys.stderr)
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
    msg = build_message(
        [TaskState(t["name"], "", t["last"], t["rc"]) for t in snap["failed"]],
        [TaskState(t["name"], "", t["last"], t["rc"]) for t in snap["alerts"]],
        snap["stale"])

    log("\n消息正文：\n  %s" % msg)

    # ── P1：对 failed / alert 自动取证 ──
    # 放在 --dry-run 判断**之前**：取证只是写文件、不是发送，
    # --dry-run 也该看得到全貌（否则「预演」只能看到消息，看不到证据）。
    # 目的不是替人下结论，是把「要查的东西」摆齐 ——
    # 本次审计里我自己的判断错了 5 次，每次都是查一下就能避免的。
    diag_paths = []
    if getattr(args, "with_diagnose", True) and (snap["failed"] or snap["alerts"]):
        try:
            import diagnose as DG
            for x in snap["failed"] + snap["alerts"]:
                d = DG.diagnose(x["name"], x.get("rc"))
                p = DG.write_and_print(d)
                diag_paths.append(str(p))
            log("  取证 %d 份 → reports/diagnose/" % len(diag_paths))
        except Exception as e:  # noqa: BLE001 —— 取证失败不该阻断告警
            log("  ⚠️ 取证失败（不影响告警）: %s" % str(e)[:120])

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
