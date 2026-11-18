# -*- coding: utf-8 -*-
"""run_jev_remote_daily.py — 远端 GPU 判读日更驱动（export→remote-judge→backfill）。

流程（三段各自幂等，串联 fail-loud）：
  ① jev_export_judge.py --limit 0   导出 jev IS NULL 全量快照（按 id）
  ② jev_remote_judge.py             远端 LM Studio 批量判读（trust_env 直连）
  ③ jev_backfill_results.py         按 id 回填本机 news.db（单写者，只填 NULL）

纪律：
- 任一段 rc!=0 即停，整链 rc=1；日志 append 到 data/jev_judge/_daily.log；
- 零待判读 → rc=0 no-op，不空跑远端；
- 锁文件防并行：前轮未结束时再次触发直接让路 rc=0；锁龄>24h 视为残留可抢
  （判例：沙箱测不了跨进程锁，锁语义只在生产自动化环境生效，见台账）；
- 与 JevNight（21:50）并存：回填幂等只填 NULL，重叠仅浪费不冲突。

产能基线（2026-11-18 试跑）：2265 rows/h vs 本机 Ollama 1300/h = +74%。

用法:
  python run_jev_remote_daily.py                    # 全量消化
  python run_jev_remote_daily.py --dryrun           # 只出计划不执行
"""

import argparse
import datetime
import glob
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable
DATA = os.path.join(HERE, "data", "jev_judge")
LOG = os.path.join(DATA, "_daily.log")
LOCK = os.path.join(DATA, "_daily.lock")
LOCK_STALE_S = 24 * 3600

EXPORT = os.path.join(HERE, "jev_export_judge.py")
JUDGE = os.path.join(HERE, "jev_remote_judge.py")
BACKFILL = os.path.join(HERE, "jev_backfill_results.py")


def log(msg):
    line = "%s %s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                      msg)
    os.makedirs(DATA, exist_ok=True)
    with open(LOG, "a", encoding="utf-8", newline="\n") as f:
        f.write(line + "\n")
    print(line, flush=True)


def _pid_alive(pid):
    """探测 pid 是否存活。

    判例（2026-11-18，pytest 实证）：Windows 的 os.kill(pid, 0) 不是 POSIX
    语义的探活——除 CTRL_C/CTRL_BREAK 外一律走 TerminateProcess，会把目标
    进程（甚至是自己）直接杀掉。必须用 OpenProcess+GetExitCodeProcess。
    """
    if os.name == "nt":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        k = ctypes.windll.kernel32
        h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False,
                          int(pid))
        if not h:
            return False
        try:
            ec = ctypes.c_ulong()
            if k.GetExitCodeProcess(h, ctypes.byref(ec)):
                return ec.value == STILL_ACTIVE
            return True
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def acquire_lock():
    """抢锁。前轮存活 → False；持锁进程已死或锁龄>24h → 残留抢占。

    判例（2026-11-18）：前轮 mid-chain 死亡会留下「锁龄<24h 但进程已死」的
    死锁——只看锁龄会让次日触发误让路跳空一整天，故必须验 PID 存活。
    """
    if os.path.exists(LOCK):
        age = time.time() - os.path.getmtime(LOCK)
        try:
            pid = int(open(LOCK, encoding="utf-8").read().strip())
        except (OSError, ValueError):
            pid = 0
        if age < LOCK_STALE_S and pid and _pid_alive(pid):
            return False
        log("stale lock stolen, age=%.0fs pid=%s alive=%s"
            % (age, pid, _pid_alive(pid) if pid else "?"))
    with open(LOCK, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    return True


def release_lock():
    try:
        os.remove(LOCK)
    except OSError:
        pass


def newest(pattern):
    fs = sorted(glob.glob(pattern))
    return fs[-1] if fs else None


def _run(cmd, timeout_s):
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout_s)
    out = (p.stdout or "").strip().splitlines()
    detail = {}
    for line in reversed(out):
        line = line.strip()
        if line.startswith("{"):
            try:
                detail = json.loads(line)
                break
            except Exception:
                continue
    return p.returncode, detail, (p.stdout or "")[-500:], (p.stderr or "")[-300:]


def run_chain(db, api=None, model=None, limit=0, timeout_s=72 * 3600):
    """执行三段。返回 (rc, summary)。"""
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    # ① 导出
    rc1, d1, out1, err1 = _run(
        [PY, "-X", "utf8", EXPORT, "--db", db, "--limit", str(limit)],
        timeout_s=600)
    if rc1 != 0:
        log("STAGE1 export FAIL rc=%d %s %s" % (rc1, out1, err1))
        return 1, {"stage": "export", "rc": rc1}
    if d1.get("rows", 0) == 0:
        log("no pending rows, no-op")
        return 0, {"noop": True, "stage": "export"}
    exp = d1["path"]
    log("stage1 export ok rows=%s path=%s" % (d1["rows"], exp))
    # ② 远端判读
    res = os.path.join(DATA, "results_daily_%s.jsonl" % stamp)
    cmd2 = [PY, "-X", "utf8", JUDGE, "--in", exp, "--out", res,
            "--progress-every", "200"]
    if api:
        cmd2 += ["--api", api]
    if model:
        cmd2 += ["--model", model]
    rc2, d2, out2, err2 = _run(cmd2, timeout_s=timeout_s)
    if rc2 != 0:
        log("STAGE2 judge FAIL rc=%d %s %s" % (rc2, out2, err2))
        return 1, {"stage": "judge", "rc": rc2, "exp": exp}
    log("stage2 judge ok %s" % json.dumps(d2, ensure_ascii=False)[:300])
    # ③ 回填
    rc3, d3, out3, err3 = _run(
        [PY, "-X", "utf8", BACKFILL, "--in", res, "--db", db], timeout_s=600)
    if rc3 != 0:
        log("STAGE3 backfill FAIL rc=%d %s %s" % (rc3, out3, err3))
        return 1, {"stage": "backfill", "rc": rc3, "results": res}
    log("stage3 backfill ok %s" % json.dumps(d3, ensure_ascii=False)[:300])
    return 0, {"stage": "all", "export": d1, "judge": d2, "backfill": d3}


def main():
    ap = argparse.ArgumentParser(
        description="daily remote GPU judge chain driver")
    ap.add_argument("--db", default=os.path.join(HERE, "news.db"))
    ap.add_argument("--api", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--limit", type=int, default=0,
                    help="<=0 = 全量消化")
    ap.add_argument("--dryrun", action="store_true")
    a = ap.parse_args()
    if a.dryrun:
        print(json.dumps({"dryrun": True, "db": a.db, "api": a.api,
                          "model": a.model, "limit": a.limit},
                         ensure_ascii=False))
        return 0
    if not acquire_lock():
        log("previous run alive (lock held), skip this trigger")
        return 0
    try:
        rc, summary = run_chain(a.db, a.api, a.model, a.limit)
        log("chain done rc=%d %s" % (rc, json.dumps(summary,
                                                    ensure_ascii=False)[:400]))
        return rc
    finally:
        release_lock()


if __name__ == "__main__":
    sys.exit(main())
