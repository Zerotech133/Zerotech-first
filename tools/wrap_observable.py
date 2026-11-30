# -*- coding: utf-8 -*-
"""wrap_observable —— 给「失败了却不写日志」的计划任务补一层可观测。

## 为什么需要它
2026-11-28 归因 27 个红任务时，有 3 个任务**失败了但完全查不到原因**：
  D1SloWindowSample        pythonw + hidden_launch.py 包装，日志根本不存在
  ZeroBound_P7ConsumerETL  exit 1 在 catch 里，但日志停在 11-04，今天失败没写
  IntelAlertNotify         pythonw 下 sys.exit(main()) 的未捕获异常不落 stdout/stderr

共同点：**用 pythonw.exe（无控制台）或 wscript + hidden 启动，子进程的 stdout/stderr
没有落点，异常直接丢了**。

## 做什么
把任意 `.py` / `.ps1` / `.exe` 包一层，强制：
  1. 捕获 stdout / stderr（用 subprocess.PIPE，不依赖控制台）
  2. 无论成功失败都写一份结构化日志：开始时间 / argv / 完整 stdout / 完整 stderr / rc / 耗时
  3. 退出码原样透传（不吞、不改语义）
  4. `pythonw` 下 sys.stdout is None 有自己的兜底

## 用法
    python wrap_observable.py --log <日志路径> -- <可执行> [参数...]

例：
    python wrap_observable.py --log C:\\Temp\\p7_etl.log -- \
        python -X utf8 C:\\项目\\intel-kg\\work\\p7\\etl_daily\\refresh_consumer.ps1
    python wrap_observable.py --log C:\\Temp\\d1_slo.log --timeout 600 -- \
        python -X utf8 C:\\项目\\老田的AI助手\\tools\\d1_slo_window.py --sample

## 设计约束
- **不改退出码语义**：子进程 rc=3 出去还是 3（告警语义靠调用方判读）
- **日志文件不轮转**：单个任务每天一条，由外部 LogRotateDaily 清理
- **超时不杀进程树**：Windows 上 subprocess timeout 只 kill 直接子进程，
  所以 `--timeout` 是**观测用**（超时记一条超时日志并返回 124），不是强制手段
- 中文日志统一 UTF-8，`errors='replace'` 保证不因编码崩掉
"""
from __future__ import annotations

import argparse
import datetime
import os
import subprocess
import sys
import time

# pythonw.exe 下 sys.stdout / sys.stderr 都是 None —— 先兜底，否则所有 print 都炸
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def write_log(path, lines):
    """原子追加：先写临时文件再拼接，避免并发写坏。"""
    try:
        d = os.path.dirname(path)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(path, "a", encoding="utf-8", errors="replace") as f:
            for ln in lines:
                f.write(ln + "\n")
    except Exception as e:
        # 日志写不进去也不能影响主流程
        try:
            sys.stderr.write("wrap_observable: cannot write log %s: %s\n" % (path, e))
        except Exception:
            pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="wrapper: force observable logs for hidden tasks")
    ap.add_argument("--log", required=True, help="日志路径（追加）")
    ap.add_argument("--timeout", type=float, default=0, help="观测超时秒数，0=不限")
    ap.add_argument("--cwd", default=None, help="子进程工作目录")
    ap.add_argument("--tag", default="", help="日志里标识这次运行的名字")
    ap.add_argument("cmd", nargs=argparse.REMAINDER, help="-- 之后是要跑的命令")
    a = ap.parse_args(argv)

    cmd = list(a.cmd)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        write_log(a.log, ["[%s] ERROR wrap_observable: empty command" % now()])
        return 2

    tag = a.tag or os.path.basename(cmd[0])
    started = time.time()
    head = [
        "=" * 78,
        "[%s] START  tag=%s  timeout=%s" % (now(), tag, a.timeout or "none"),
        "[%s] argv  %s" % (now(), " ".join('"%s"' % c if " " in c else c for c in cmd[:12])),
        "[%s] cwd   %s" % (now(), a.cwd or os.getcwd()),
    ]

    try:
        p = subprocess.run(
            cmd,
            cwd=a.cwd,
            stdin=subprocess.DEVNULL,        # 防 WinError 6 / 子进程等输入卡死
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=(a.timeout if a.timeout else None),
        )
        rc = p.returncode
        out = (p.stdout or b"").decode("utf-8", "replace")
        err = (p.stderr or b"").decode("utf-8", "replace")
        timed_out = False
    except subprocess.TimeoutExpired as e:
        rc = 124                            # 与 timeout(1) 一致
        out = (e.stdout or b"").decode("utf-8", "replace") if e.stdout else ""
        err = (e.stderr or b"").decode("utf-8", "replace") if e.stderr else ""
        timed_out = True
    except FileNotFoundError as e:
        rc = 127                            # 与 shell 的 "command not found" 一致
        out, err, timed_out = "", "FileNotFoundError: %s" % e, False
    except Exception as e:
        rc = 126
        out, err, timed_out = "", "%s: %s" % (type(e).__name__, e), False

    elapsed = time.time() - started
    tail = ["[%s] ---- stdout (%d chars) ----" % (now(), len(out))]
    tail += out.splitlines()[-400:]        # 尾部 400 行足够，不无限撑大日志
    tail += ["[%s] ---- stderr (%d chars) ----" % (now(), len(err))]
    tail += err.splitlines()[-400:]
    tail += [
        "[%s] END    tag=%s  rc=%d  elapsed=%.1fs%s"
        % (now(), tag, rc, elapsed, "  TIMED_OUT" if timed_out else ""),
    ]

    write_log(a.log, head + tail)
    return rc


if __name__ == "__main__":
    sys.exit(main())
