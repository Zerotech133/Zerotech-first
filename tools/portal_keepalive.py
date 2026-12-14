# -*- coding: utf-8 -*-
"""门户族服务保活（2026-11-16 WO-PORTAL-KEEPALIVE）。

背景：8091 portal-api / 8098 model-admin / 8789 watch-admin 是 D1 接口面的宿主；
2026-11-15 起多次出现「夜里进程没了、端口不监听」，接口面整段不可用
（Q2 SLO 读接口 availability 违约的根因之一就是这段 downtime）。

本脚本只做一件事：**端口不监听就拉起，监听就只看一眼**。
- 幂等：端口在监听 → 直接 OK 退出，不起第二个实例；
- 只启动本项目内的服务脚本，不杀进程、不改系统配置；
- 供计划任务每分钟 `--once` 调用；也可手动 / --status 查看。

用法::

    python -X utf8 tools/portal_keepalive.py --once            # 保活一轮
    python -X utf8 tools/portal_keepalive.py --once --dry-run  # 只看不做
    python -X utf8 tools/portal_keepalive.py --status --json   # 只看状态
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PORTAL = REPO / "portal"
LOG = REPO / "logs" / "portal_keepalive.log"
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
START_WAIT_SEC = 12.0
PROBE_TIMEOUT_SEC = 3.0

#: 端口 / 启动脚本 / 工作目录 / 轻探活 URL（None = 只用端口判活）/ 子进程专属环境变量
#:
#: `env`（2026-12-14 t109）：计划任务（Task Scheduler）没有 per-task 环境变量字段，
#: `start_service` 原本也没传 `env=` ⇒ 被拉起的服务只继承 keepalive 自身进程的环境。
#: ⇒ 在用户 shell 里 `set GENERAL_BT_SNAPSHOT_ROOT=...` 对生产 8091 **不生效**，
#: 服务一重启就丢授权根，通用回测整段 400。这里把授权根写进「拉起时注入」，
#: 使它不依赖任何人的交互式会话。
#:
#: 取值必须是**父目录**（`quant_backtest/snapshots`），不是单个快照目录：
#: `resolve_snapshot` 按 `root/snapshot_id` 解析，把快照子目录当 root 会解析失败。
#: 只授权这一个父目录，**不扩大到仓根/备份根**（`D:\quant_backup\snapshots`、
#: `quant_backtest/data` 均不得进入白名单）。
SNAPSHOT_ROOT = REPO / "quant_backtest" / "snapshots"

SERVICES = [
    {"name": "portal-api", "port": 8091, "script": "portal_api.py",
     "workdir": PORTAL, "health": "http://127.0.0.1:8091/health", "critical": True,
     "env": {"GENERAL_BT_SNAPSHOT_ROOT": str(SNAPSHOT_ROOT)}},
    {"name": "model-admin", "port": 8098, "script": "api_model_admin.py",
     "workdir": PORTAL, "health": "http://127.0.0.1:8098/api/agents", "critical": False},
    {"name": "watch-admin", "port": 8789, "script": "watch_admin_server.py",
     "workdir": PORTAL, "health": "http://127.0.0.1:8789/watch-admin", "critical": True},
]


def child_env(svc: dict) -> dict:
    """拉起子进程用的环境：**继承 + 本服务专属覆盖**。

    覆盖而不是依赖 `setx`/会话环境，是因为计划任务进程不会读交互式 shell 的变量。
    """
    env = dict(os.environ)
    env.update(svc.get("env") or {})
    return env


def env_report(svc: dict) -> dict:
    """给 --dry-run / --status 用的可读证据：注入什么、目录在不在。"""
    return {k: {"value": v, "exists": os.path.isdir(v)}
            for k, v in (svc.get("env") or {}).items()}


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    line = "%s %s" % (_now(), msg)
    print(line)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def listening(port: int, host: str = "127.0.0.1", timeout: float = 0.4) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def owner_pid(port: int) -> int | None:
    """尽力取监听进程 pid（Windows netstat 版；失败返回 None）。

    netstat 在本机输出为 OEM/GBK 码页，用 bytes 读取后宽松解码，
    避免 text=True 默认 utf-8 解码失败（2026-11-16 实测 0xbb 报错）。
    """
    try:
        raw = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, stdin=subprocess.DEVNULL,
                             timeout=10).stdout or b""
    except Exception:  # noqa: BLE001
        return None
    text = raw.decode("gbk", errors="replace") if isinstance(raw, bytes) else str(raw)
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(":" + str(port)) and parts[3] == "LISTENING":
            try:
                return int(parts[4])
            except ValueError:
                return None
    return None


def http_probe(url: str | None, timeout: float = PROBE_TIMEOUT_SEC) -> tuple[int | None, str]:
    if not url:
        return None, ""
    try:
        req = urllib.request.Request(url, method="GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as resp:
            return int(resp.status), ""
    except urllib.error.HTTPError as exc:
        return int(getattr(exc, "code", 0)), ""
    except Exception as exc:  # noqa: BLE001
        return None, type(exc).__name__


def start_service(svc: dict, python: str, dry_run: bool) -> dict:
    script = svc["workdir"] / svc["script"]
    if not script.is_file():
        return {"started": False, "error": "script_missing:%s" % script}
    injected = env_report(svc)
    if dry_run:
        return {"started": False, "dry_run": True, "would_start": str(script),
                "would_env": injected}
    out_log = REPO / "logs" / ("%s.out.log" % svc["name"])
    out_log.parent.mkdir(parents=True, exist_ok=True)
    env = child_env(svc)
    if injected:
        # 留痕：注入的是什么、目录此刻在不在（不在了也不静默跳过，交由调用方判）
        log("[%s] env inject %s" % (svc["name"],
                                    ", ".join("%s=%s(exists=%s)"
                                              % (k, v["value"], v["exists"])
                                              for k, v in injected.items())))
    with out_log.open("ab") as out:
        proc = subprocess.Popen(
            [python, "-X", "utf8", svc["script"]],
            cwd=str(svc["workdir"]),
            env=env,
            # stdin 必须显式 DEVNULL：pytest/计划任务捕获期 fd0 可能已被关闭，
            # 继承会抛 `OSError: [WinError 6] 句柄无效`（2026-12-14 t109 实测）。
            stdin=subprocess.DEVNULL,
            stdout=out, stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
            close_fds=True,
        )
    return {"started": True, "pid": proc.pid, "env": injected}


def wait_listen(port: int, seconds: float = START_WAIT_SEC) -> float | None:
    t0 = time.time()
    while time.time() - t0 < seconds:
        if listening(port):
            return round(time.time() - t0, 2)
        time.sleep(0.4)
    return None


def check_one(svc: dict, python: str, dry_run: bool) -> dict:
    name, port = svc["name"], svc["port"]
    row = {"name": name, "port": port, "action": "none", "ok": False}
    if listening(port):
        pid = owner_pid(port)
        status, err = http_probe(svc.get("health"))
        row.update({"action": "already_alive", "ok": status == 200 or status is None,
                    "pid": pid, "http": status, "probe_error": err,
                    # 已在跑的进程**改不了**它的环境；这里只报「配置要求注入什么」，
                    # 是否真生效必须由服务自己暴露（如 /api/general_bt/schema 200）
                    "env_required": env_report(svc)})
        log("[%s:%d] OK alive pid=%s http=%s（env 改动需重启该服务才生效）"
            % (name, port, pid, status))
        return row
    log("[%s:%d] DOWN -> starting %s" % (name, port, svc["script"]))
    started = start_service(svc, python, dry_run)
    if dry_run:
        # dry-run 也如实报缺脚本：不假装「会成功」
        if started.get("error"):
            row.update({"action": "start_failed", "error": started["error"]})
            log("[%s:%d] DRY-RUN script missing: %s" % (name, port, started["error"]))
            return row
        row.update({"action": "dry_run_would_start", "ok": True,
                    "would_start": started.get("would_start")})
        log("[%s:%d] DRY-RUN would start" % (name, port))
        return row
    if started.get("error"):
        row.update({"action": "start_failed", "error": started["error"]})
        log("[%s:%d] START FAIL %s" % (name, port, started["error"]))
        return row
    took = wait_listen(port)
    status, err = http_probe(svc.get("health")) if took is not None else (None, "")
    row.update({"action": "started", "pid": started.get("pid"), "wait_s": took,
                "http": status, "probe_error": err, "ok": took is not None,
                "env": started.get("env")})
    if took is None:
        log("[%s:%d] STARTED pid=%s but port still closed after %.0fs"
            % (name, port, started.get("pid"), START_WAIT_SEC))
    else:
        log("[%s:%d] STARTED pid=%s listening after %ss http=%s"
            % (name, port, started.get("pid"), took, status))
    return row


def run_once(python: str, dry_run: bool, as_json: bool) -> int:
    rows = [check_one(svc, python, dry_run) for svc in SERVICES]
    critical_bad = [r for r in rows if not r.get("ok") and r["port"] in
                    {s["port"] for s in SERVICES if s.get("critical")}]
    if as_json:
        print(json.dumps({"schema": "portal_keepalive/v1", "at": _now(),
                          "dry_run": dry_run, "services": rows,
                          "ok": not critical_bad}, ensure_ascii=False, indent=1))
    log("SUMMARY ok=%s down=%s" % (not critical_bad,
                                   [r["name"] for r in rows if not r.get("ok")]))
    return 0 if not critical_bad else 1


def status_doc() -> dict:
    """当刻状态快照（--status 与 --out 共用同一个构造，避免两条路径各写一遍）。"""
    rows = []
    for svc in SERVICES:
        alive = listening(svc["port"])
        status, err = http_probe(svc.get("health")) if alive else (None, "down")
        rows.append({"name": svc["name"], "port": svc["port"], "listening": alive,
                     "pid": owner_pid(svc["port"]) if alive else None,
                     "http": status, "probe_error": err,
                     "env_required": env_report(svc)})
    return {"schema": "portal_keepalive_status/v1", "at": _now(), "services": rows}


def dump_evidence(path, doc) -> int:
    """把状态 JSON 写到 path。失败**必须非 0 退出并说清原因**，不许静默成功。"""
    try:
        d = os.path.dirname(os.path.abspath(path))
        if d:
            os.makedirs(d, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=1)
    except Exception as exc:
        sys.stderr.write("dump_evidence failed: %s: %s\n" % (path, exc))
        return 2
    print("evidence written: %s" % os.path.abspath(path))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="门户族服务保活（端口不监听则拉起）")
    ap.add_argument("--once", action="store_true", help="保活一轮（计划任务用）")
    ap.add_argument("--status", action="store_true", help="只报状态，不起服务")
    ap.add_argument("--dry-run", action="store_true", help="只打印将做什么")
    ap.add_argument("--json", action="store_true", help="结构化输出")
    ap.add_argument("--python", default=sys.executable, help="拉起服务用的解释器")
    ap.add_argument("--out", default=None,
                    help="把状态 JSON 落盘到该路径（门2 证据载体，可复查）；不指定则只打印")
    args = ap.parse_args(argv)
    if args.status:
        doc = status_doc()
        if args.json:
            print(json.dumps(doc, ensure_ascii=False, indent=1))
        else:
            for r in doc["services"]:
                print("%-14s :%-5d %-9s pid=%-7s http=%s" % (
                    r["name"], r["port"], "LISTEN" if r["listening"] else "DOWN",
                    r["pid"], r["http"]))
        if args.out:
            return dump_evidence(args.out, doc)
        return 0
    if args.once and args.out:
        # --once 时也允许顺手落一份**当刻状态快照**（不是「这次做了什么」的日志）
        code = run_once(args.python, args.dry_run, args.json)
        return dump_evidence(args.out, status_doc()) or code
    if args.once:
        return run_once(args.python, args.dry_run, args.json)
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
