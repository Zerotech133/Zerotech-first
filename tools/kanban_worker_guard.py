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

## 不做的事
- 不手工 `dispatch`（会与 gateway 内置 dispatcher 抢 claim）
- 不 kill 任何进程
- 不动非 running 态的任务
"""
import argparse
import os
import sqlite3
import subprocess
import sys
import time

HERMES_HOME = os.environ.get("HERMES_HOME") or r"C:\Users\t\.hermes"
DB = os.path.join(HERMES_HOME, "kanban.db")
HERMES = r"C:\Users\t\AppData\Local\hermes\bin\hermes.exe"
LOG = r"C:\Temp\kanban_worker_guard.log"

STALL_DEFAULT = 180           # 心跳停顿多少秒算僵尸
PID_REUSE_WINDOW = 3600 * 6   # PID 复用可能：进程启动时间晚于任务 started_at 太多则不算同一进程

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


def reclaim(task_id):
    env = dict(os.environ)
    env["HERMES_HOME"] = HERMES_HOME
    r = subprocess.run([HERMES, "kanban", "reclaim", task_id],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, timeout=90, env=env)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def run_once(stall_seconds, apply):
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
    return len(zombies)


def main():
    ap = argparse.ArgumentParser(description="kanban worker 心跳看护")
    ap.add_argument("--apply", action="store_true", help="真 reclaim（默认干跑）")
    ap.add_argument("--watch", action="store_true", help="常驻巡检")
    ap.add_argument("--stall", type=int, default=STALL_DEFAULT, help="心跳停顿秒数阈值")
    ap.add_argument("--interval", type=int, default=60, help="巡检间隔秒")
    a = ap.parse_args()

    if not a.watch:
        n = run_once(a.stall, a.apply)
        return 0 if n == 0 else (0 if a.apply else 1)

    log("=== 常驻看护启动（apply=%s stall=%ds interval=%ds）==="
        % (a.apply, a.stall, a.interval))
    while True:
        try:
            run_once(a.stall, a.apply)
        except Exception as e:
            log("巡检异常: %s: %s" % (type(e).__name__, str(e)[:120]))
        time.sleep(a.interval)


if __name__ == "__main__":
    sys.exit(main())
