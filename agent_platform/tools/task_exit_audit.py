"""task_exit_audit.py — 计划任务退出码告警闭环（决策书 D1，P0 新能力）。

背景：全项目审计实测 30 个计划任务 13 个非零退出且零告警闭环——
失败只写 stderr，计划任务不采集输出，任何人都不知情。本工具是
告警闭环的「账本 + 摘要」最小实现：扫描计划任务实态 → 统一 JSONL
账本（append-only）→ 当日摘要 JSON（供 OS 建议引擎与飞书卡片消费）。

设计纪律（判例集）：
- 只读扫描：不 Start/Stop/改任何计划任务（改任务须五要素，本工具不碰）；
- LastTaskResult=0 只证明正常退出不证明有产出（P3-4 判例），摘要单独列
  「零产出嫌疑」提示位，由人核对，不自动判定故障；
- 空态诚实：任务数为零/查询失败时如实报，不产出空摘要冒充健康；
- 账本原子写：tmp → os.replace，防半写损坏；
- 策略性状态不告警：Disabled 任务不进 failures（它没失败，只是没开）。

用法：
    python task_exit_audit.py --scan            # 扫描并落账本+摘要
    python task_exit_audit.py --scan --json     # 额外打印摘要 JSON
    python task_exit_audit.py --summary-only    # 只读已有账本出摘要
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

# 退出码语义表（来自 2026-10-22 全项目审计实测口径）
EXIT_SEMANTICS: dict[int, str] = {
    0: "正常退出",
    1: "一般失败",
    2: "一般错误/文件找不到/degraded",
    # 2026-10-22 新增：脚本**主动拒跑**，因为上游证据不足（不是它自己坏了）。
    # 缘起 AlertWatch 连续 4 天 rc=1——它每次都正确拒绝基于"无法证明完成"的
    # 上游数据报警，但账本把这种"正确拒跑"和"脚本崩溃"记成同一个 1，
    # 于是静默 4 天没人分得出来。约定：exit 3 = 上游不可信，不计失败、单列。
    3: "上游不可信(主动拒跑，非故障)",
    267009: "任务正在运行(0x41001)",
    267011: "任务尚未运行(0x41303)",
    267014: "任务被强制终止(0x41306)",
    # 2026-10-22 实测：AlertWatch 在 15:45 / 16:16 两轮都返回这个码。
    # 0x80070003 = ERROR_PATH_NOT_FOUND，含义是**任务的动作根本没起来**
    # （进程创建阶段就失败），不是脚本内部的错。常见成因：S4U 登录会话
    # 读不到 action 的 WorkingDirectory / 可执行文件（本例两者都在 junction
    # 路径 C:\aios\... 下）。它与 rc=1（脚本跑了但失败）性质完全不同，
    # 必须能分开看，否则会被误当成"业务逻辑报错"。
    2147942403: "进程未能启动(0x80070003 路径不存在)",
    # 2026-10-25 EXEC-R7（B3 口径修正）：它不是"业务失败"，单列不按 failure 计。
    # 0x800710E0 = HRESULT_FROM_WIN32(4320)=ERROR_REQUEST_REFUSED「启动请求被拒」：
    # 任务 MultipleInstances=IgnoreNew 时实例已在跑，再次 Start 即被拒——设计语义
    # ="启动器已在运行/已存在"，不代表服务死亡（N1 曾据它误判 instance hung）。
    2147946720: "启动器已在运行/请求被拒(0x800710E0，非失败)",
    # 0xC000013A = STATUS_CONTROL_C_EXIT：任务被 Cancel/强杀（含关机/注销打断、
    # ExecutionTimeLimit 强杀），属"被取消"而非服务失败。
    3221225786: "任务被取消/强杀(0xC000013A，非服务失败)",
}

# exit 3 的语义：拒跑不是故障。单列出来，既不进 failures，也不假装成功。
UPSTREAM_UNTRUSTED_EXIT = 3
# 2026-10-25 EXEC-R7：新增两类"非失败"退出码（只记账、单列，不进 failures）。
#   2147946720 = 0x800710E0 启动器已在运行/启动请求被拒
#   3221225786 = 0xC000013A 任务被取消/强杀
LAUNCHER_REFUSED_EXIT = 2147946720
CANCELLED_EXIT = 3221225786
# 2026-10-25 K-ORG-20261025-TASKMETA：两类"非失败"返回码此前被误计入 failures
# 0x41001 = 267009：上一轮实例仍在运行（IgnoreNew 并发保护），是正常态
RUNNING_EXIT = 267009
# 0x41306 = 267014：任务被强制终止（超时/手动结束/关机打断），不计服务失败
# 0x40010004 = 1073807364：DBG_TERMINATE_PROCESS，Task Scheduler 终止，同样非业务失败
TERMINATED_EXIT = 267014
TERMINATED_EXITS = frozenset({267014, 1073807364})
# 窗口对比（window_diff）里也按同一口径排除：非失败码不参与"新增/持续失败"差集。
NON_FAILURE_RC = frozenset(
    {
        0,
        267011,
        UPSTREAM_UNTRUSTED_EXIT,
        LAUNCHER_REFUSED_EXIT,
        CANCELLED_EXIT,
        RUNNING_EXIT,
        *TERMINATED_EXITS,
    }
)

# ══════════════════════════════════════════════════════════════════════════════
# 267014（被终止）的四个子类 —— 2026-12-12 t17：**本文件是这组语义的唯一真源**
#
# 老田口径（2026-12-12）：267014 不算「执行失败」；但必须区分「谁终止的」，
# 否则「关机被打断」和「跑一半被杀」混在一起，两头都看不清。
#
# Windows 不记录施动者（LastTaskResult 只有 267014 一个值，没有"谁杀的"字段），
# 只能靠**两条独立旁证 + 一个时长推断**：
#   · user_stopped          有人主动停（Stop-ScheduledTask / 任务管理器）
#                           → 证据：Task Scheduler 事件 111 带 UserContext
#   · shutdown_interrupted  关机/重启把外层进程带走（power 事件，机器级）
#                           → 证据：System 日志 1074/6006/6008/41 落在本次运行窗口内
#   · timeout_killed        无上面两条旁证，且实际运行时长 ≈ ExecutionTimeLimit
#                           → 证据：两个秒数都拿得到且比值 ≥ TIMEOUT_RATIO
#   · orphan_terminated     已查过事件日志、确实没有旁证 → 真"跑一半被杀"，要查
#   · unknown               根本没查 / 拿不到事件日志 —— **不猜**
#
# 优先级（同时命中时的裁决顺序）：关机 > 用户终止 > 超时 > 孤儿。
# 理由：关机是机器级原因，能解释"所有任务同时被终止"；111 是单任务级；
# 时长只是推断，最弱。
# ══════════════════════════════════════════════════════════════════════════════
TERM_USER_STOPPED = "user_stopped"
TERM_SHUTDOWN = "shutdown_interrupted"
TERM_TIMEOUT = "timeout_killed"
TERM_ORPHAN = "orphan_terminated"
TERM_UNKNOWN = "unknown"

TERM_SUBCLASS_LABELS: dict[str, str] = {
    TERM_USER_STOPPED: "用户终止（有人主动停）",
    TERM_SHUTDOWN: "关机打断（重启把进程带走，下次会自己重跑）",
    TERM_TIMEOUT: "超时被杀（运行时长≈ExecutionTimeLimit）",
    TERM_ORPHAN: "被终止且无旁证（真跑一半被杀，要查）",
    TERM_UNKNOWN: "被终止但未查事件日志（原因未知，不猜）",
}

# 仍算「执行失败」的子类：超时被杀、无旁证的孤儿终止。
# 用户终止 = 人的决定，关机打断 = 机器的正常事件，两者都不算失败。
TERM_FAILURE_SUBCLASSES = frozenset({TERM_TIMEOUT, TERM_ORPHAN})

# 「时长≈时限」的判据阈值：实际运行 ≥ 时限的 95% 即认定是被时限杀。
# 取 95% 而不是 100%：Task Scheduler 的强杀是异步的，实测会略早于时限触发。
TIMEOUT_RATIO = 0.95

# 关机/重启的 System 事件（与 ops/alert_semantics.SHUTDOWN_EVENT_IDS 同源，
# 由后者改为引用本表，不许两处各写一份）
SHUTDOWN_EVENT_IDS: dict[int, str] = {
    1074: "有进程发起了关机/重启",
    6006: "事件日志服务停止（正在关机）",
    6008: "上次关机是意外的",
    41: "内核意外重启",
}
# 「任务被终止」的 Task Scheduler 事件（111），其 UserContext 非空 = 有发起者
TASK_TERMINATED_EVENT_ID = 111


def terminated_subclass(
    rc: int | str | None,
    *,
    event111_user: str | None = None,
    shutdown_at: str | None = None,
    run_seconds: float | None = None,
    limit_seconds: float | None = None,
    checked: bool = False,
) -> str:
    """把 267014 分成五个子类（四个可判定 + unknown）。**纯函数，无 IO。**

    参数：
        rc             任务结果码；不是终止码时抛 ValueError（调错了要立刻发现）
        event111_user  Task Scheduler 事件 111 的 UserContext（非空 = 有人主动停）
        shutdown_at    本次运行窗口内的关机事件时间字符串（查到才传）
        run_seconds    本次实际运行秒数
        limit_seconds  该任务的 ExecutionTimeLimit 秒数
        checked        调用方**是否真的查过事件日志**。False/缺省 = 没查 → unknown。
                       这一位是本函数的诚实开关：没查就别给结论。

    返回 TERM_* 之一。判不出来时返回 unknown —— 绝不默认成 failed 或 noise。
    """
    try:
        code = int(rc)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise ValueError("terminated_subclass 只接受整数结果码，收到 %r" % (rc,))
    if code not in TERMINATED_EXITS:
        raise ValueError("%d 不是「终止」类结果码（应为 %s）"
                         % (code, sorted(TERMINATED_EXITS)))

    # 1) 关机是机器级原因，优先级最高
    if shutdown_at:
        return TERM_SHUTDOWN
    # 2) 事件 111 带发起者 = 有人主动停
    if event111_user:
        return TERM_USER_STOPPED
    # 3) 时长≈时限 = 被时限杀
    if run_seconds is not None and limit_seconds and float(limit_seconds) > 0:
        if float(run_seconds) >= TIMEOUT_RATIO * float(limit_seconds):
            return TERM_TIMEOUT
    # 4) 查过了、确实没旁证 = 孤儿终止（真事故）
    if checked:
        return TERM_ORPHAN
    # 5) 没查 = 不猜
    return TERM_UNKNOWN


def terminated_is_failure(subclass: str | None) -> bool:
    """该子类是否仍算「执行失败」（要人查）。unknown 不算失败 —— 它只是"还没查"。"""
    return subclass in TERM_FAILURE_SUBCLASSES


# ── Windows 调度器信息码（SCHED_S_*）：全仓只在这里写死数字 ──────────────
# 依据 Windows Task Scheduler 的 SCHED_S_*（winnt.h）；同一组数字在
# alert_semantics / api_common_sched / daily_ops_check 三处各写一份过，
# 2026-12-12 t17 收敛到这里，其余三处 import。
SCHED_READY_EXIT = 267008            # 0x41300 SCHED_S_TASK_READY
SCHED_DISABLED_EXIT = 267010         # 0x41302 SCHED_S_TASK_DISABLED
SCHED_NO_MORE_RUNS_EXIT = 267012     # 0x41304 SCHED_S_TASK_NO_MORE_RUNS
SCHED_NOT_SCHEDULED_EXIT = 267013    # 0x41305 SCHED_S_TASK_NOT_SCHEDULED
NEVER_RUN_EXIT = 267011              # 0x41303 SCHED_S_TASK_HAS_NOT_RUN
NO_VALID_TRIGGERS_EXIT = 267015      # 0x41307 SCHED_S_TASK_NO_VALID_TRIGGERS

# 名字 → 语义：给「一个码一个文案」的调用方（看板标签、巡检说明）统一取词
SCHED_STATE_LABELS: dict[int, str] = {
    SCHED_READY_EXIT: "任务已就绪（Ready）",
    RUNNING_EXIT: "任务正在运行（Running）",
    SCHED_DISABLED_EXIT: "任务已禁用（Disabled）",
    NEVER_RUN_EXIT: "任务尚未运行过（Never Run）",
    SCHED_NO_MORE_RUNS_EXIT: "任务没有更多运行（No More Runs）",
    SCHED_NOT_SCHEDULED_EXIT: "任务未排程（Not Scheduled）",
    TERMINATED_EXIT: "任务已被终止（Terminated）",
    NO_VALID_TRIGGERS_EXIT: "任务没有有效触发器（No Valid Triggers）",
}

# 2026-10-27 AUDIT-09（审计 L-7）：**按任务名+退出码**的 by-design「非任务失败」语义映射。
# 这些返回码表示"任务按设计完成、但结论是告警/已知基线失败"，不是任务本体失败：
#   KgChainWatchdog rc=1 = 发现坏链（告警本体已落 alerts_*.json + alert_latest.txt；
#       chain_watchdog.py 注释明确"发现坏链"≠"任务自身故障"）
#   PytestWeekly   rc=1 = 全量 pytest 周门命中 2 个 k_stock 既存失败（已知基线，
#       按设计每周红；见 2026-10-27 审计 00-lead-findings L-7）
# 单列成 alert_found / known_baseline：不计 failed、不进 window_diff 失败差集；
# 其它任务同码仍按通用语义（rc=1=一般失败）处理，保持既有口径不变。
TASK_RC_SEMANTICS: dict[tuple[str, int], tuple[str, str]] = {
    ("KgChainWatchdog", 1): ("alert_found", "发现坏链告警(by-design，非任务失败)"),
    ("PytestWeekly", 1): ("known_baseline", "已知基线：历史收集炸窗已修(61f51fe9)，待下轮复验；原 k_stock 归因错误"),
    # 2026-10-27 OS-FIX-TASKREG：设计内非失败码，标注真实语义，避免被当脚本崩溃。
    ("DeadlineWatch", 2): ("known_baseline", "设计内 pending(上游锚点未到，非脚本失败)"),
    ("x5-picks-publish-check", 2): ("known_baseline", "设计内线上滞后告警(DEPLOY_PENDING，非崩溃)"),
    ("ObservePointReviewOnce", 1): ("known_baseline", "一次性任务已过期(next_run 空，非当前失败)"),
    # A3 已泄露凭据 canary：rc=1 = 仍命中旧指纹（接受风险期间的预期告警），不是脚本失败。
    ("A3RotationCanary", 1): ("alert_found", "旧凭据指纹告警(by-design，非任务失败)"),
}


# ── 2026-11-24 P1-6：外部语义表接线 ────────────────────────────────────
# 背景：2026-11-24 团队 task-triage-1124 对 41 项非零任务做了逐项定性，产出 48 条规则，
# 写在 state/task_exit_semantics.json —— 但那份文件没有任何代码在读，成果等于白写。
# 现迁到 agent_platform/registry/task_exit_semantics.json（入库位置）并在此接线：
#   外部表优先 -> 内置表回退；两者都没有 -> None（走通用判据）。
# 关键约束：**「真故障」不覆盖**。它必须继续走通用判据、继续算 failed，
# 否则 16 个真故障会被这张表洗白。
_EXTERNAL_SEMANTICS_PATH = (
    Path(__file__).resolve().parents[1] / "registry" / "task_exit_semantics.json"
)

# 中文定性 -> (审计 bucket, 展示前缀)。没有列在这里的（含「真故障」「人的问题」）不覆盖。
_SEMANTICS_BUCKET: dict[str, tuple[str, str]] = {
    "假失败": ("known_baseline", "假失败"),
    "告警本体": ("alert_found", "告警本体"),
    "已裁定接受": ("alert_found", "已裁定接受"),
    "外部依赖": ("known_baseline", "外部依赖"),
}


def _load_external_semantics() -> dict:
    try:
        d = json.loads(_EXTERNAL_SEMANTICS_PATH.read_text(encoding="utf-8"))
        rules = d.get("rules") or {}
        return rules if isinstance(rules, dict) else {}
    except Exception:  # noqa: BLE001 —— 读不到就静默回退内置表，不阻断审计
        return {}


_EXTERNAL_RULES = _load_external_semantics()


def classify_task_by_design(name: str, code: int) -> tuple[str, str] | None:
    """任务级 by-design 语义：返回 (bucket, semantics) 或 None（走通用口径）。

    优先级：外部定性表 -> 内置 TASK_RC_SEMANTICS -> None。
    外部表里「真故障」显式返回 None，确保它继续被当失败统计。
    """
    key = str(name or "")
    rule = _EXTERNAL_RULES.get(key)
    if isinstance(rule, dict):
        sem = str(rule.get("semantics") or "")
        ext_code = str(rule.get("exit_code") or "").strip()
        # 退出码对不上就不采信（同任务不同码的语义可能完全不同）
        code_ok = (not ext_code) or (ext_code == str(int(code)))
        if code_ok:
            if sem == "真故障":
                return None          # 不覆盖：真故障必须继续算 failed
            mapped = _SEMANTICS_BUCKET.get(sem)
            if mapped:
                bucket, label = mapped
                ev = (rule.get("evidence") or "").strip().replace("\n", " ")[:140]
                return (bucket, "%s（2026-11-24 定性）：%s" % (label, ev))
    return TASK_RC_SEMANTICS.get((key, int(code)))

KNOWN_SCHED_FAMILIES = (
    "Legion",
    "Agent",
    "Quant",
    "Alert",
    "Xueqiu",
    "Hermes",
    "KgChain",
    "Space",
    "KG-",
    "Ollama",
    "CnOpenData",
    "Daily",
    # 2026-10-22 补：这两个任务当天都被 ExecutionTimeLimit 杀掉
    # （Event ID 329 实证），却因前缀不在名单而从未入账。
    "AI工作站门户",
    "Notice",
    # 2026-10-27 OS-FIX-TASKREG：11 个业务任务前缀未登记导致 canonical 审计漏报
    # （Kg×6 + SeatHeartbeat + DeadlineWatch + x5-picks + PytestWeekly + ObservePointReviewOnce）。
    "Kg",
    "SeatHeartbeat",
    "DeadlineWatch",
    "x5-picks",
    "PytestWeekly",
    "ObservePointReviewOnce",
)

# 落盘到 portal/data（与 result_evidence 同域）：nginx 静态直服 /data/task_exit_audit/*，
# OS 首页零后端依赖可消费（D5 地基状态灯数据源）；不走 8091（避免 SYSTEM 进程重启滞后）。
DATA_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..",
    "..",
    "portal",
    "data",
    "task_exit_audit",
)
LEDGER_NAME = "task_exit_ledger.jsonl"
SUMMARY_NAME = "task_exit_summary.json"
# 2026-10-27 OS-FIX-TASKAUDIT-SCOPE：--all-families 全量扫描必须写独立文件，
# 否则会覆盖 canonical（军团系）摘要，让健康卡把 Windows 系统任务误判成真失败
# （实测：14:11 全量扫描 371 任务 → 健康卡 failed 25，恢复 canonical 后仅 2）。
LEDGER_ALL_NAME = "task_exit_ledger_all.jsonl"
SUMMARY_ALL_NAME = "task_exit_summary_all.json"


def _now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _atomic_write_json(path: str, payload: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _append_ledger(path: str, record: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def query_tasks_via_powershell() -> list[dict[str, Any]]:
    """通过 PowerShell 只读查询计划任务实态。

    不用 schtasks.exe（黑名单判例）；不用 Get-ScheduledTask 的 -TaskName
    参数注入面；输出 JSON 由本进程解析，避免文本列对齐歧义。
    """
    import subprocess

    ps = (
        "$ErrorActionPreference='Stop';"
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "Get-ScheduledTask | ForEach-Object {"
        "  $i = $_ | Get-ScheduledTaskInfo -ErrorAction SilentlyContinue;"
        "  $lr = -1;"
        "  if ($null -ne $i.LastTaskResult) { $lr = [int64]$i.LastTaskResult };"
        "  [PSCustomObject]@{"
        "    name=$_.TaskName; state=[string]$_.State;"
        "    last_result=$lr;"
        "    last_run=if($i.LastRunTime){$i.LastRunTime.ToString('yyyy-MM-dd HH:mm:ss')}else{''};"
        "    next_run=if($i.NextRunTime){$i.NextRunTime.ToString('yyyy-MM-dd HH:mm:ss')}else{''}"
        "  }"
        "} | ConvertTo-Json -Compress"
    )
    # 中文 Windows 下 PowerShell 输出可能是 GBK（实测 byte 0xce 报 UTF-8 解码失败）；
    # 命令内已强制 [Console]::OutputEncoding=UTF8，这里再以 errors=replace 兜底防个别环境回退。
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
        # 2026-11-24 审计：同 increment_guard.run() —— pytest 捕获期 stdin 已关闭，
        # 不显式 DEVNULL 会在 Windows 上抛 OSError [WinError 6]。放在列表参数之后。
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=120,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("gbk", errors="replace")
        raise RuntimeError(f"PowerShell 查询失败 rc={proc.returncode}: {err[:300]}")
    raw = proc.stdout.decode("utf-8", errors="replace").strip()
    if not raw:
        return []
    data = json.loads(raw)
    if isinstance(data, dict):
        data = [data]
    return [x for x in data if isinstance(x, dict)]


def scan(audit_family_only: bool = True) -> dict[str, Any]:
    """扫描一次并落账本与摘要。返回摘要。"""
    tasks = query_tasks_via_powershell()
    if audit_family_only:
        tasks = [
            t
            for t in tasks
            if any(str(t.get("name", "")).startswith(f) for f in KNOWN_SCHED_FAMILIES)
        ]

    # canonical（军团系）与全量扫描分文件落盘：健康卡只读 canonical，防污染。
    ledger_name = LEDGER_NAME if audit_family_only else LEDGER_ALL_NAME
    summary_name = SUMMARY_NAME if audit_family_only else SUMMARY_ALL_NAME
    ledger_path = os.path.join(DATA_DIR, ledger_name)
    summary_path = os.path.join(DATA_DIR, summary_name)

    failures: list[dict[str, Any]] = []
    upstream_hold: list[dict[str, Any]] = []
    launcher_refused: list[dict[str, Any]] = []
    cancelled: list[dict[str, Any]] = []
    running: list[dict[str, Any]] = []
    terminated: list[dict[str, Any]] = []
    alert_found: list[dict[str, Any]] = []
    known_baseline: list[dict[str, Any]] = []
    ok_count = 0
    disabled_count = 0
    never_run = 0

    for t in tasks:
        name = str(t.get("name", ""))
        code = int(t.get("last_result", -1))
        state = str(t.get("state", ""))
        rec = {
            "at": _now_iso(),
            "name": name,
            "state": state,
            "last_result": code,
            "exit_semantics": EXIT_SEMANTICS.get(code, "未知退出码"),
            "last_run": t.get("last_run", ""),
            "next_run": t.get("next_run", ""),
        }
        sem_hit = classify_task_by_design(name, code)
        if sem_hit is not None:
            rec["task_semantics"] = sem_hit[1]
        _append_ledger(ledger_path, rec)

        if state.lower() == "disabled":
            disabled_count += 1
            continue
        if code == 0:
            ok_count += 1
        elif code == 267011:  # 尚未运行：不是失败
            never_run += 1
        elif code == UPSTREAM_UNTRUSTED_EXIT:  # 主动拒跑：不是失败，单独记账
            upstream_hold.append(rec)
        elif code == LAUNCHER_REFUSED_EXIT:  # 0x800710E0 启动器已在运行/被拒
            launcher_refused.append(rec)
        elif code == CANCELLED_EXIT:  # 0xC000013A 任务被取消/强杀
            cancelled.append(rec)
        elif code == RUNNING_EXIT:  # 0x41001 上一轮仍在跑（并发保护）：不是失败
            running.append(rec)
        elif code in TERMINATED_EXITS:  # 0x41306/0x40010004 被强制终止：单列，不计失败
            terminated.append(rec)
        elif sem_hit is not None:
            # 2026-10-27 AUDIT-09：任务级 by-design 语义（发现告警/已知基线），不计 failed
            if sem_hit[0] == "alert_found":
                alert_found.append(rec)
            else:  # known_baseline
                known_baseline.append(rec)
        else:
            failures.append(rec)

    summary = {
        "generated_at": _now_iso(),
        "canonical": audit_family_only,
        "scope": f"军团系计划任务（前缀 {', '.join(KNOWN_SCHED_FAMILIES)}）"
        if audit_family_only
        else "全部计划任务",
        "total_scanned": len(tasks),
        "ok": ok_count,
        "failed": len(failures),
        "upstream_hold": len(upstream_hold),
        "launcher_refused": len(launcher_refused),
        "cancelled": len(cancelled),
        "running": len(running),
        "terminated": len(terminated),
        "alert_found": len(alert_found),
        "known_baseline": len(known_baseline),
        "disabled": disabled_count,
        "never_run": never_run,
        "failures": [
            {
                "name": f["name"],
                "last_result": f["last_result"],
                "exit_semantics": f["exit_semantics"],
                "last_run": f["last_run"],
                "next_run": f["next_run"],
            }
            for f in failures
        ],
        "upstream": [
            {
                "name": f["name"],
                "last_result": f["last_result"],
                "exit_semantics": f["exit_semantics"],
                "last_run": f["last_run"],
            }
            for f in upstream_hold
        ],
        "launcher_refused_tasks": [
            {
                "name": f["name"],
                "last_result": f["last_result"],
                "exit_semantics": f["exit_semantics"],
                "last_run": f["last_run"],
            }
            for f in launcher_refused
        ],
        "cancelled_tasks": [
            {
                "name": f["name"],
                "last_result": f["last_result"],
                "exit_semantics": f["exit_semantics"],
                "last_run": f["last_run"],
            }
            for f in cancelled
        ],
        "running_tasks": [
            {
                "name": f["name"],
                "last_result": f["last_result"],
                "exit_semantics": f["exit_semantics"],
                "last_run": f["last_run"],
            }
            for f in running
        ],
        "terminated_tasks": [
            {
                "name": f["name"],
                "last_result": f["last_result"],
                "exit_semantics": f["exit_semantics"],
                "last_run": f["last_run"],
            }
            for f in terminated
        ],
        "alert_found_tasks": [
            {
                "name": f["name"],
                "last_result": f["last_result"],
                "exit_semantics": f.get("task_semantics", "发现告警(by-design)"),
                "last_run": f["last_run"],
            }
            for f in alert_found
        ],
        "known_baseline_tasks": [
            {
                "name": f["name"],
                "last_result": f["last_result"],
                "exit_semantics": f.get("task_semantics", "已知基线(by-design)"),
                "last_run": f["last_run"],
            }
            for f in known_baseline
        ],
        "note": "LastTaskResult=0 只证明正常退出不证明有产出；产出核对仍需人工或产物探针。"
        "Disabled 任务未计失败（它没失败，只是没开）。"
        "exit 3 = 脚本主动拒跑（上游证据不足），不计失败、单列 upstream；"
        "它的处置方向在数据管线，不在脚本本身。"
        "0x800710E0 = 启动器已在运行/启动请求被拒（IgnoreNew），单列 launcher_refused；"
        "0xC000013A = 任务被取消/强杀，单列 cancelled——两者均非服务失败、不计 failed。"
        "0x41001 = 上一轮实例仍在运行（IgnoreNew 并发保护），单列 running；"
        "0x41306/0x40010004 = 任务被强制终止（超时/手动结束/关机打断），单列 terminated——"
        "两者同样不计 failed（2026-10-25 实测：8 个 failed 里有 3 个属于这两类误计）。"
        "任务级 by-design 语义（2026-10-27 AUDIT-09 L-7）：KgChainWatchdog rc=1 ="
        "发现坏链 → 单列 alert_found；PytestWeekly rc=1 = k_stock 2 个既存失败的"
        "已知基线 → 单列 known_baseline——两者均不计 failed、不进窗口失败差集。"
        "账本 append-only 可回放。",
        "ledger": os.path.relpath(
            ledger_path, os.path.join(DATA_DIR, "..", "..", "..")
        ),
    }
    _atomic_write_json(summary_path, summary)
    return summary


def summary_only() -> dict[str, Any]:
    path = os.path.join(DATA_DIR, SUMMARY_NAME)
    if not os.path.isfile(path):
        return {"error": "尚无摘要文件，请先 --scan", "path": path}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def window_diff(hours: float = 24.0) -> dict[str, Any]:
    """基于账本历史做窗口对比：新增失败 / 持续失败 / 已修复。

    P3-2（2026-10-22 审计「快照→窗口统计」）：快照只答「现在几个失败」，
    窗口对比才能答「变好还是变坏」。取窗口起点前后各一次扫描的失败集合
    做差集；账本不足两次扫描时如实报 insufficient，不硬算。
    """
    ledger_path = os.path.join(DATA_DIR, LEDGER_NAME)
    if not os.path.isfile(ledger_path):
        return {"error": "账本不存在，请先 --scan"}
    cutoff = dt.datetime.now().astimezone() - dt.timedelta(hours=hours)
    scans: list[tuple[dt.datetime, dict[str, int]]] = []
    with open(ledger_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            at = rec.get("at", "")
            try:
                ts = dt.datetime.fromisoformat(at)
            except ValueError:
                continue
            if ts.tzinfo is None:
                ts = ts.astimezone()
            scans.append((ts, rec))
    if len(scans) < 2:
        return {"error": f"账本仅 {len(scans)} 条，不足两次扫描，无法窗口对比"}

    # 窗口内最后一次 vs 窗口外最后一次（各按任务名取末次退出码）
    def failures_upto(limit_ts: dt.datetime) -> set[str]:
        last: dict[str, int] = {}
        state: dict[str, str] = {}
        for ts, rec in scans:
            if ts > limit_ts:
                break
            name = str(rec.get("name", ""))
            last[name] = int(rec.get("last_result", -1))
            state[name] = str(rec.get("state", ""))
        return {
            n
            for n, code in last.items()
            if state.get(n, "").lower() != "disabled"
            and code not in NON_FAILURE_RC
            # 2026-10-27 AUDIT-09：任务级 by-design（发现告警/已知基线）不进失败差集
            and classify_task_by_design(n, code) is None
        }

    dt.datetime.now().astimezone()
    in_window = [(ts, r) for ts, r in scans if ts > cutoff]
    if not in_window:
        return {"error": f"窗口 {hours}h 内无扫描记录"}
    before = [(ts, r) for ts, r in scans if ts <= cutoff]
    if not before:
        return {"error": "窗口外无更早扫描，无法对比"}

    latest_fail = failures_upto(max(ts for ts, _ in scans))
    prior_fail = failures_upto(max(ts for ts, _ in before))
    return {
        "window_hours": hours,
        "compared": {
            "latest_scan_at": str(max(ts for ts, _ in scans)),
            "prior_scan_at": str(max(ts for ts, _ in before)),
        },
        "new_failures": sorted(latest_fail - prior_fail),
        "persisting_failures": sorted(latest_fail & prior_fail),
        "fixed_in_window": sorted(prior_fail - latest_fail),
        "note": "new=窗口内新失败；fixed=上窗口失败现已恢复；persisting=两窗口都失败。",
    }


def _print_scan_result(result: dict) -> None:
    """打印一次扫描摘要（扁平结构）。"""
    print(
        f"扫描 {result['total_scanned']} 任务：正常 {result['ok']} / 失败 {result['failed']} / "
        f"上游拒跑 {result.get('upstream_hold', 0)} / 启动器已在跑 {result.get('launcher_refused', 0)} / "
        f"被取消 {result.get('cancelled', 0)} / 跑批中 {result.get('running', 0)} / 被终止 {result.get('terminated', 0)} / "
        f"告警发现 {result.get('alert_found', 0)} / 已知基线 {result.get('known_baseline', 0)} / "
        f"禁用 {result['disabled']} / 未跑 {result['never_run']}（旧摘要无新字段时按 0 显示）"
    )
    for f in result["failures"]:
        print(
            f"  [FAIL] {f['name']} exit={f['last_result']} ({f['exit_semantics']}) last={f['last_run']}"
        )
    for f in result.get("launcher_refused_tasks", []):
        print(
            f"  [RUNNING] {f['name']} exit={f['last_result']} ({f['exit_semantics']}) last={f['last_run']}"
        )
    for f in result.get("cancelled_tasks", []):
        print(
            f"  [CANCELLED] {f['name']} exit={f['last_result']} ({f['exit_semantics']}) last={f['last_run']}"
        )
    for f in result.get("running_tasks", []):
        print(
            f"  [RUNNING] {f['name']} exit={f['last_result']} ({f['exit_semantics']}) last={f['last_run']}"
        )
    for f in result.get("terminated_tasks", []):
        print(
            f"  [TERMINATED] {f['name']} exit={f['last_result']} ({f['exit_semantics']}) last={f['last_run']}"
        )
    for f in result.get("alert_found_tasks", []):
        print(
            f"  [ALERT_FOUND] {f['name']} exit={f['last_result']} ({f['exit_semantics']}) last={f['last_run']}"
        )
    for f in result.get("known_baseline_tasks", []):
        print(
            f"  [BASELINE] {f['name']} exit={f['last_result']} ({f['exit_semantics']}) last={f['last_run']}"
        )


def _print_window_result(result: dict) -> None:
    """打印一次窗口对比（扁平结构）。"""
    print(
        f"窗口 {result['window_hours']}h 对比（{result['compared']['prior_scan_at']} → {result['compared']['latest_scan_at']}）"
    )
    print(
        f"  新增失败 {len(result['new_failures'])}：{'、'.join(result['new_failures']) or '无'}"
    )
    print(
        f"  持续失败 {len(result['persisting_failures'])}：{'、'.join(result['persisting_failures']) or '无'}"
    )
    print(
        f"  窗口内修复 {len(result['fixed_in_window'])}：{'、'.join(result['fixed_in_window']) or '无'}"
    )


def main(argv: list[str] | None = None) -> int:
    """CLI 入口。

    P0-1 修复（WO-LEGION-P0FIX-20261026）：旧实现 `if --scan / elif --window`
    在两者同给时**静默丢弃 --window**——用组合命令做收口却只落快照，正是
    "快照假绿"判例要防的假绿。现改为：--scan 先扫；若同时给 --window，
    再跑窗口对比并以 `{"scan": …, "window": …}` 输出（--json 同构）。
    单参数行为与旧版逐字节一致（扁平输出，不破坏既有消费者）。
    """
    ap = argparse.ArgumentParser(
        description="计划任务退出码告警闭环（只读扫描+账本+摘要）"
    )
    ap.add_argument("--scan", action="store_true", help="执行扫描并落账本与摘要")
    ap.add_argument("--summary-only", action="store_true", help="只读已有摘要")
    ap.add_argument(
        "--window",
        type=float,
        metavar="HOURS",
        nargs="?",
        const=24.0,
        help="窗口对比：新增/持续/已修复失败（默认 24h，可传小时数）",
    )
    ap.add_argument(
        "--all-families",
        action="store_true",
        help="扫描全部计划任务（默认仅军团系前缀）",
    )
    ap.add_argument("--json", action="store_true", help="打印摘要 JSON")
    args = ap.parse_args(argv)

    if not args.scan and not args.summary_only and args.window is None:
        ap.print_help()
        return 2

    try:
        if args.scan:
            scan_result = scan(audit_family_only=not args.all_families)
            if args.window is not None:
                result: dict = {
                    "scan": scan_result,
                    "window": window_diff(hours=args.window),
                }
            else:
                result = scan_result
        elif args.window is not None:
            result = window_diff(hours=args.window)
        else:
            result = summary_only()
    except RuntimeError as e:
        print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    combined = "scan" in result and "window" in result

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif combined:
        _print_scan_result(result["scan"])
        print()
        if "error" in result["window"]:
            print(result["window"]["error"])
        else:
            _print_window_result(result["window"])
    elif "error" in result:
        print(result["error"])
    elif "window_hours" in result:
        _print_window_result(result)
    else:
        _print_scan_result(result)

    # 错误口径：组合模式任一子结果报错即非零（--json 同样适用）
    if combined:
        return 1 if ("error" in result["window"] or "error" in result["scan"]) else 0
    if isinstance(result, dict) and "error" in result:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
