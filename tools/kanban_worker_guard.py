# -*- coding: utf-8 -*-
"""kanban worker 看护：心跳停顿 → 自动 reclaim + 重新派发。

## 为什么需要它
2026-11-27 实测：hermes gateway 反复被外部强杀（`rc=-1` = TerminateProcess，
无事件日志。详见 `gateway-exit-diag.log` + `gateway-svc.out.log` 的 46 条 exited 记录）。
gateway 一死，正在跑的 kanban worker 跟着 `exit 130`，任务卡在 `running` 僵尸态：

    黄忠  crashed×3 → 重试 3 次才成功
    赵云  crashed×2 → 重试 2 次才成功
    曹操  crashed×1 → 重试 1 次才成功
    鲁肃  crashed×1

**S4U 方案（B1）能治本但要管理员权限，尚未执行。** 本脚本是零权限兜底：
worker 心跳停顿超过阈值 → 判定为僵尸 → `reclaim` 释放 claim → 任务回 ready → dispatcher 重派。

## 判据（三条同时成立才算僵尸）
1. `status = running`
2. `last_heartbeat_at` 距今 > STALL_SECONDS（默认 180 秒）
3. `worker_pid` 对应的进程已不存在（防止把「正在跑但心跳延迟」误判）

## 用法
    python kanban_worker_guard.py                # 干跑：只报告，不动
    python kanban_worker_guard.py --apply        # 真 reclaim
    python kanban_worker_guard.py --apply --watch  # 每 60s 巡检一轮（常驻）
    python kanban_worker_guard.py --stall 300    # 自定义停顿阈值
    python kanban_worker_guard.py --skip-age 3600    # 静默跳过 1 小时才算异常（默认 30 分钟）
    python kanban_worker_guard.py --apply-skip-block # 跳过持续超 1h 自动 block 兜底（默认只告警不 block）
    python kanban_worker_guard.py --no-skip-alert    # 关掉跳过告警（只记日志）

## 跳过看护（2026-12-01 增）
dispatcher 把 ready 卡派给当前 home 不存在的 profile 时只写一条
skipped_nonspawnable 事件就跳过，卡永远停在 ready，外部看不出和正常排队
的区别。本脚本每次巡检顺带扫描：跳过持续超 30 分钟 → 记日志 + 平台事件层
guard_fail 告警（工单页可见）；--apply-skip-block 时对持续超 1 小时的卡
自动 block 并写明原因（可逆）。

## 不做的事
- 不手工 `dispatch`（会与 gateway 内置 dispatcher 抢 claim）
- 不 kill 任何进程
- 不动非 running 态的任务
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time

HERMES_HOME = os.environ.get("HERMES_HOME") or r"C:\Users\t\.hermes"
# 与 hermes CLI 同一真源：worker 会话会 pin HERMES_KANBAN_DB 到共享板，
# 计划任务环境无 pin 时退回默认 home。绝不能用 profile 子目录的 kanban.db。
DB = os.environ.get("HERMES_KANBAN_DB") or os.path.join(HERMES_HOME, "kanban.db")
HERMES = r"C:\Users\t\AppData\Local\hermes\bin\hermes.exe"
LOG = r"C:\Temp\kanban_worker_guard.log"

STALL_DEFAULT = 180           # 心跳停顿多少秒算僵尸
PID_REUSE_WINDOW = 3600 * 6   # PID 复用可能：进程启动时间晚于任务 started_at 太多则不算同一进程

# —— 静默跳过（skipped_nonspawnable）看护 ——
SKIP_ALERT_AGE_DEFAULT = 1800      # 跳过持续多少秒算异常（30 分钟）
SKIP_BLOCK_AGE_DEFAULT = 3600      # 持续超过 1 小时才考虑自动 block 兜底
SKIP_ALERT_REPEAT = 6 * 3600       # 同一卡已告警后，至少隔 6h 才再报一次
SKIP_ALERT_STATE = r"C:\Temp\kanban_skip_alert_state.json"
SKIP_BLOCK_STATE = r"C:\Temp\kanban_skip_block_state.json"

if sys.stdout is None:        # pythonw 兜底
    sys.stdout = open(os.devnull, "w", encoding="utf-8")


def log(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def connect():
    if not os.path.exists(DB):
        raise SystemExit("✗ kanban.db 不存在: %s" % DB)
    con = sqlite3.connect("file:%s?mode=ro" % DB.replace("\\", "/"), uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def pid_alive(pid):
    """Windows 上 0/None/负数 视为无效 pid。"""
    if not pid or pid <= 0:
        return False
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "PID eq %d" % pid, "/NH", "/FO", "CSV"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, timeout=20)
        return str(pid) in (out.stdout or "")
    except Exception:
        return False


def scan(stall_seconds):
    con = connect()
    now = time.time()
    rows = con.execute(
        "SELECT id, title, assignee, status, worker_pid, last_heartbeat_at, started_at "
        "FROM tasks WHERE status='running'").fetchall()
    con.close()

    zombies, healthy = [], []
    for r in rows:
        hb = r["last_heartbeat_at"]
        age = (now - hb) if hb else 1e9        # 没心跳记录 = 视为最老
        alive = pid_alive(r["worker_pid"])
        item = {
            "id": r["id"], "assignee": r["assignee"], "pid": r["worker_pid"],
            "title": (r["title"] or "")[:44],
            "hb_age": ("%.1f" % (age / 60)) if hb else "无记录",
            "alive": alive,
        }
        if age > stall_seconds and not alive:
            zombies.append(item)
        else:
            healthy.append(item)
    return zombies, healthy


def _hermes_env():
    """``hermes.exe`` 子进程环境：固定 HERMES_HOME 并清掉 worker 会话标记
    （计划任务里本来就没有；这里保证从任何上下文拉起都走 operator 路径）。"""
    env = dict(os.environ)
    env["HERMES_HOME"] = HERMES_HOME
    for k in ("HERMES_DELEGATED_CHILD_CONTEXT", "HERMES_SUPERVISED_CHILD",
              "HERMES_KANBAN_TASK"):
        env.pop(k, None)
    return env


def reclaim(task_id):
    r = subprocess.run([HERMES, "kanban", "reclaim", task_id],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, timeout=90, env=_hermes_env())
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


# ---------------------------------------------------------------------------
# 静默跳过（skipped_nonspawnable）看护
#
# dispatcher 把 ready 卡派给当前 home 不存在的 profile 时，只写一条
# skipped_nonspawnable 事件就跳过，卡永远停在 ready——从外面看和"还没轮到"
# 一模一样（2026-12-01 实测积了 14 张无人知晓）。这里负责让跳过可查询、
# 可告警、可（按需）兜底。
# ---------------------------------------------------------------------------

def _age_str(seconds):
    return ("%.1fh" % (seconds / 3600)) if seconds >= 3600 else ("%dm" % int(seconds // 60))


def scan_skipped(min_age_seconds):
    """ready 卡中被 dispatcher 静默跳过的，分两类：

    1) 有 skipped_nonspawnable 事件且距事件时间超过阈值 —— assignee 不在
       当前 home（事件去重写入，事件时间即本次跳过开始时间）；
    2) 无 assignee 且 created_at 超过阈值 —— dispatcher 对无主卡只计数
       （skipped_unassigned）不写事件，只能按创建时间追溯。

    返回 (nonspawnable, unassigned)，每项为 dict。
    """
    con = connect()
    now = time.time()
    rows = con.execute(
        "SELECT id, title, assignee, created_at FROM tasks WHERE status='ready'").fetchall()
    evs = {}
    for e in con.execute(
            "SELECT task_id, created_at FROM task_events "
            "WHERE kind='skipped_nonspawnable'"):
        evs.setdefault(e["task_id"], []).append(e)
    con.close()

    nonspawnable, unassigned = [], []
    for r in rows:
        tid = r["id"]
        skips = evs.get(tid, [])
        if skips:
            last_skip = max(int(e["created_at"]) for e in skips)
            if now - last_skip >= min_age_seconds:
                nonspawnable.append({
                    "id": tid, "assignee": (r["assignee"] or "").strip(),
                    "title": (r["title"] or "")[:44],
                    "skip_since": last_skip, "age": now - last_skip,
                    "reason": "assignee_not_in_home",
                })
        elif not (r["assignee"] or "").strip():
            created = int(r["created_at"] or 0)
            if created and now - created >= min_age_seconds:
                unassigned.append({
                    "id": tid, "assignee": "", "title": (r["title"] or "")[:44],
                    "skip_since": created, "age": now - created,
                    "reason": "unassigned",
                })
    return nonspawnable, unassigned


def _load_state(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.loads(fh.read() or "{}")
    except Exception:
        return {}


def _save_state(path, state):
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False)
    except Exception:
        pass


def emit_guard_event(items):
    """平台事件层 guard_fail：工单页（127.0.0.1:8734/devops）可见，
    与 merge 质量闸同一告警通道。事件层失败静默——永远不挡巡检。"""
    try:
        import events as platform_events
        for it in items:
            age = _age_str(it["age"])
            detail = "skipped_nonspawnable %s: %s — 卡 %s（assignee=%s）已在 ready 静默跳过 %s" % (
                it["reason"], it["title"], it["id"],
                it["assignee"] or "(无)", age)
            platform_events.emit("guard_fail", task=it["id"],
                                 agent="kanban_worker_guard", detail=detail[:300])
    except Exception as exc:
        log("guard_fail 事件写入失败: %s" % str(exc)[:120])


def _block_card(it):
    """把持续跳过的卡标 blocked 并写清原因（可逆：unblock 即恢复）。
    只对 nonspawnable 生效；无主卡不做（那是路由决策，不是跳过错）。"""
    reason = ("skipped_nonspawnable 自动兜底: assignee=%s 不在当前 home，"
              "已在 ready 静默跳过 %s；请修正 assignee 或创建 profile 后 unblock"
              % (it["assignee"], _age_str(it["age"])))
    r = subprocess.run([HERMES, "kanban", "block", it["id"], reason],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, timeout=90, env=_hermes_env())
    log("  [自愈] block %s rc=%d %s" % (it["id"], r.returncode,
                                        (r.stdout or "").strip()[:80]))
    return r.returncode == 0


def run_skipped(min_age, apply_block, block_age):
    """跳过巡检一轮：记录日志；有新跳过则发 guard_fail 告警（同一卡 6h 内
    不重复）；--apply-skip-block 时对持续超 1 小时的卡自动 block 兜底。"""
    nonspawnable, unassigned = scan_skipped(min_age)
    all_items = nonspawnable + unassigned
    log("跳过巡检: nonspawnable=%d unassigned=%d (阈值 %ds)"
        % (len(nonspawnable), len(unassigned), min_age))
    for it in all_items:
        log("  !! 静默跳过  %-12s  @%-16s  %s  原因=%s  已 %s"
            % (it["id"], it["assignee"] or "(无)", it["title"],
               it["reason"], _age_str(it["age"])))
    if not all_items:
        return 0

    state = _load_state(SKIP_ALERT_STATE)
    fresh = [it for it in all_items
             if it["id"] not in state or time.time() - state[it["id"]] >= SKIP_ALERT_REPEAT]
    if fresh:
        emit_guard_event(fresh)
        now = time.time()
        for it in fresh:
            state[it["id"]] = now
        _save_state(SKIP_ALERT_STATE, state)
        log("  已发出 guard_fail 告警 %d 张（同一卡 6h 内不重复告警）" % len(fresh))
    else:
        log("  无新卡需要告警（上一轮已告警，6h 内不重复）")

    if apply_block:
        blocked = _load_state(SKIP_BLOCK_STATE)
        for it in nonspawnable:
            if it["age"] < block_age or it["id"] in blocked:
                continue
            if _block_card(it):
                blocked[it["id"]] = time.time()
        _save_state(SKIP_BLOCK_STATE, blocked)
    return len(all_items)


def run_once(stall_seconds, apply, skip_age, apply_block, block_age, skip_alert=True):
    zombies, healthy = scan(stall_seconds)
    log("扫描: running=%d  僵尸=%d  正常=%d  (阈值 %ds)"
        % (len(zombies) + len(healthy), len(zombies), len(healthy), stall_seconds))
    for z in healthy:
        log("  正常  %-12s %-6s pid=%-7s 心跳=%s分前 %s"
            % (z["id"], z["assignee"], z["pid"] or "-", z["hb_age"], z["title"]))
    for z in zombies:
        log("  僵尸  %-12s %-6s pid=%-7s 心跳=%s分前 %s"
            % (z["id"], z["assignee"], z["pid"] or "-", z["hb_age"], z["title"]))
        if not apply:
            log("        [干跑] 将执行 reclaim %s" % z["id"])
            continue
        rc, out, err = reclaim(z["id"])
        log("        reclaim rc=%d %s %s" % (rc, out[:80], err[:80]))
    if skip_alert:
        run_skipped(skip_age, apply_block, block_age)
    return len(zombies)


def main():
    ap = argparse.ArgumentParser(description="kanban worker 心跳看护")
    ap.add_argument("--apply", action="store_true", help="真 reclaim（默认干跑）")
    ap.add_argument("--watch", action="store_true", help="常驻巡检")
    ap.add_argument("--stall", type=int, default=STALL_DEFAULT, help="心跳停顿秒数阈值")
    ap.add_argument("--interval", type=int, default=60, help="巡检间隔秒")
    ap.add_argument("--skip-age", type=int, default=SKIP_ALERT_AGE_DEFAULT,
                    help="静默跳过告警阈值秒数（默认 1800 = 30 分钟）")
    ap.add_argument("--skip-block-age", type=int, default=SKIP_BLOCK_AGE_DEFAULT,
                    help="自动 block 兜底阈值秒数（默认 3600 = 1 小时，需 --apply-skip-block）")
    ap.add_argument("--apply-skip-block", action="store_true",
                    help="对持续跳过的卡执行自动 block 兜底（默认只告警不 block）")
    ap.add_argument("--no-skip-alert", action="store_true",
                    help="关闭跳过告警与兜底（只记日志）")
    a = ap.parse_args()

    skip_alert = not a.no_skip_alert
    if not a.watch:
        n = run_once(a.stall, a.apply, a.skip_age, a.apply_skip_block,
                     a.skip_block_age, skip_alert)
        return 0 if n == 0 else (0 if a.apply else 1)

    log("=== 常驻看护启动（apply=%s stall=%ds interval=%ds skip_age=%ds skip_block=%s）==="
        % (a.apply, a.stall, a.interval, a.skip_age, a.apply_skip_block))
    while True:
        try:
            run_once(a.stall, a.apply, a.skip_age, a.apply_skip_block,
                     a.skip_block_age, skip_alert)
        except Exception as e:
            log("巡检异常: %s: %s" % (type(e).__name__, str(e)[:120]))
        time.sleep(a.interval)


if __name__ == "__main__":
    sys.exit(main())
