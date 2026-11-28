# -*- coding: utf-8 -*-
"""four_machine_patrol.py —— 四机日巡检（CMP-39）。

来源：老田 2026-11-27 指令「4台远端电脑，数据调度起来」→ CMP-4 plan v1 §三/§五。
席位：田丰 2026-11-28。

职责（只读探测 + append-only 回执，全绿静默、异常才由 aggregate 报飞书）：
  remote02  SSH 连通 + 产线落地新鲜度（manifest / sync_cache）
  remote04  :1235 LM Studio + :11434 Ollama 探活（GET only）
  m5        :11434 探活 + 0745 备份落地 + m5_sync.log 新鲜度
  zeroq     SSH 探活 + ZeroQ-Daily-GitBundle 异地备份回执核对（MANIFEST/log）
  aggregate 汇总四机当日回执 → 全绿静默 / 红 → news_collector/send_feishu.py

红线：
  * 全程只读（TCP/HTTP GET/ssh echo/本地文件 stat），不写远端任何状态；
  * 凭据只记位置不读值（SSH key 路径、%USERPROFILE%\\.m5_sync.json 不打开）；
  * 回执 ops/patrol_receipts/<machine>.jsonl 逐行 append，不改旧行。

用法：
  python ops/four_machine_patrol.py --machine remote02|remote04|m5|zeroq|aggregate
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RECEIPT_DIR = REPO / "ops" / "patrol_receipts"

# ---- 目标（凭据只记位置，不读值） ----------------------------------------
HOST_REMOTE02 = "10.8.0.2"
HOST_REMOTE04 = "10.8.0.4"
HOST_M5 = "10.8.0.5"
HOST_ZEROQ = "10.205.0.118"

SSH_KEY_REMOTE02 = Path.home() / ".ssh" / "id_ed25519_10_8_0_4"
SSH_USER_REMOTE02 = "admin"
SSH_OPTS = ["-o", "ConnectTimeout=10", "-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=no", "-o", "LogLevel=ERROR"]

REMOTE02_ACCUM = REPO / "quant_backtest" / "data" / "_sync_cache" / "vid1" / "daily_clean" / "daily_clean.jsonl"

M5_BACKUP_STAGE = REPO / "backups"
# 钉死到用户级 TEMP：调度任务与会话环境都解析到同一路径（会话级 TEMP 会漂移）
M5_SYNC_LOG = Path.home() / "AppData" / "Local" / "Temp" / "m5_sync.log"

REMOTE02_AUTO_DIR = REPO / "quant_backtest" / "data" / "_inbox" / "_auto"

ZEROQ_BACKUP_DIR = Path(r"C:\项目\backup")
ZEROQ_LOG_DIR = Path(r"C:\项目\backup\logs")

FEISHU_SENDER = REPO / "news_collector" / "send_feishu.py"

TCP_TIMEOUT = 5.0
HTTP_TIMEOUT = 8.0
SSH_TIMEOUT = 25.0
AGE_RED_HOURS = 36.0  # 每日链路：回执/落地超 36h 视为断链


def now() -> datetime:
    return datetime.now().astimezone()


def age_hours(p: Path):
    try:
        return round((datetime.now().timestamp() - p.stat().st_mtime) / 3600.0, 2)
    except OSError:
        return None


def check(name: str, ok, detail=None, warn: bool = False):
    d = {"name": name, "ok": bool(ok), "detail": detail}
    if warn:
        d["warn"] = True
    return d


def tcp_probe(host: str, port: int) -> dict:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=TCP_TIMEOUT):
            ms = round((time.perf_counter() - t0) * 1000)
        return {"name": "tcp%d" % port, "ok": True, "ms": ms, "detail": "%s:%d reachable" % (host, port)}
    except OSError as e:
        ms = round((time.perf_counter() - t0) * 1000)
        return {"name": "tcp%d" % port, "ok": False, "ms": ms, "detail": "%s:%d %s" % (host, port, e)}


def http_get(url: str) -> dict:
    name = url.split("//", 1)[-1]
    t0 = time.perf_counter()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 绕过系统代理，内网直连
        with opener.open(url, timeout=HTTP_TIMEOUT) as resp:
            body = resp.read(1 << 20).decode("utf-8", errors="replace")
            ms = round((time.perf_counter() - t0) * 1000)
            n_models = None
            if body.lstrip().startswith("{"):
                try:
                    j = json.loads(body)
                except Exception:
                    j = None
                if isinstance(j, dict):
                    for k in ("data", "models"):
                        if isinstance(j.get(k), list):
                            n_models = len(j[k])
            det = "HTTP %s" % resp.status
            if n_models is not None:
                det += " models=%d" % n_models
            return {"name": "http " + name, "ok": resp.status == 200, "ms": ms, "detail": det}
    except Exception as e:
        ms = round((time.perf_counter() - t0) * 1000)
        return {"name": "http " + name, "ok": False, "ms": ms, "detail": "%s: %s" % (type(e).__name__, e)}


def ssh_echo(host: str, user: str, key: Path, label: str) -> dict:
    t0 = time.perf_counter()
    if not key.exists():
        return {"name": "ssh " + label, "ok": False, "ms": 0,
                "detail": "key missing: %s (位置记录, 不读值)" % key}
    try:
        r = subprocess.run(
            ["ssh"] + SSH_OPTS + ["-i", str(key), "%s@%s" % (user, host), "echo patrol_ok"],
            timeout=SSH_TIMEOUT, capture_output=True, text=True,
            encoding="utf-8", errors="replace")
        ms = round((time.perf_counter() - t0) * 1000)
        ok = (r.returncode == 0) and ("patrol_ok" in (r.stdout or ""))
        det = "rc=%d" % r.returncode
        if not ok and r.stderr:
            det += " " + (r.stderr or "").strip().splitlines()[-1][:120]
        return {"name": "ssh " + label, "ok": ok, "ms": ms, "detail": det}
    except Exception as e:
        ms = round((time.perf_counter() - t0) * 1000)
        return {"name": "ssh " + label, "ok": False, "ms": ms, "detail": "%s: %s" % (type(e).__name__, e)}


def latest_dir(base: Path, pattern: str):
    try:
        cands = [p for p in base.iterdir() if p.is_dir() and p.match(pattern)]
    except OSError:
        return None
    if not cands:
        return None
    return max(cands, key=lambda p: p.stat().st_mtime)


def latest_file(base: Path, pattern: str):
    try:
        cands = [p for p in base.iterdir() if p.is_file() and p.match(pattern)]
    except OSError:
        return None
    if not cands:
        return None
    return max(cands, key=lambda p: p.stat().st_mtime)


# ---- 各机巡检 ------------------------------------------------------------
def patrol_remote02() -> list:
    out = [tcp_probe(HOST_REMOTE02, 22),
           ssh_echo(HOST_REMOTE02, SSH_USER_REMOTE02, SSH_KEY_REMOTE02, "remote02")]
    # 每日同步执行证据：_inbox/_auto/sync_remote02_YYYYMMDD.log（manifest 是瞬态文件，被 ingest 消费后消失，不作日检）
    sync_log = REMOTE02_AUTO_DIR / ("sync_remote02_%s.log" % now().strftime("%Y%m%d"))
    a = age_hours(sync_log)
    out.append(check("remote02_sync_log_today", a is not None and a <= AGE_RED_HOURS,
                     {"path": str(sync_log), "age_hours": a}))
    sz = None
    try:
        sz = REMOTE02_ACCUM.stat().st_size
    except OSError:
        pass
    out.append(check("remote02_sync_cache_accum", sz is not None and sz > 0,
                     {"path": str(REMOTE02_ACCUM), "bytes": sz,
                      "age_hours": age_hours(REMOTE02_ACCUM)}))
    return out


def patrol_remote04() -> list:
    return [tcp_probe(HOST_REMOTE04, 22),
            http_get("http://%s:1235/v1/models" % HOST_REMOTE04),
            http_get("http://%s:11434/api/tags" % HOST_REMOTE04)]


def patrol_m5() -> list:
    out = [tcp_probe(HOST_M5, 22),
           http_get("http://%s:11434/api/tags" % HOST_M5)]
    d = latest_dir(M5_BACKUP_STAGE, "20[0-9][0-9]-[0-9][0-9]-[0-9][0-9]_0745")
    a = age_hours(d) if d else None
    out.append(check("m5_backup_stage_0745_fresh", a is not None and a <= AGE_RED_HOURS,
                     {"path": str(d) if d else None, "age_hours": a}))
    a2 = age_hours(M5_SYNC_LOG)
    # warn 层级：m5 异地备份链是机会性同步（plan §四.3 已知遗留），日志陈旧不翻红，但如实记录
    out.append(check("m5_sync_log_fresh", a2 is not None and a2 <= AGE_RED_HOURS,
                     {"path": str(M5_SYNC_LOG), "age_hours": a2}, warn=True))
    return out


def patrol_zeroq() -> list:
    out = [tcp_probe(HOST_ZEROQ, 22)]
    mf = latest_file(ZEROQ_BACKUP_DIR, "MANIFEST_*.txt")
    a = age_hours(mf) if mf else None
    out.append(check("zeroq_manifest_fresh", a is not None and a <= AGE_RED_HOURS,
                     {"path": str(mf) if mf else None, "age_hours": a}))
    log_ok = False
    det = "no log"
    if mf is not None:
        stamp = mf.stem.replace("MANIFEST_", "")
        lg = ZEROQ_LOG_DIR / ("daily_bundle_%s.log" % stamp)
        try:
            txt = lg.read_text(encoding="utf-8", errors="replace")
            log_ok = ("UPLOAD_OK" in txt) and ("DONE rc=0" in txt)
            det = "%s UPLOAD_OK=%s DONE_rc0=%s" % (lg.name, "UPLOAD_OK" in txt, "DONE rc=0" in txt)
        except OSError as e:
            det = "%s unreadable: %s" % (lg.name, e)
    out.append(check("zeroq_bundle_log_ok", log_ok, det))
    return out


# ---- 回执 ---------------------------------------------------------------
def append_receipt(machine: str, status: str, checks: list, extra: dict = None) -> Path:
    RECEIPT_DIR.mkdir(parents=True, exist_ok=True)
    line = {"ts": now().isoformat(timespec="seconds"), "date": now().strftime("%Y-%m-%d"),
            "machine": machine, "status": status,
            "checks": checks}
    if extra:
        line.update(extra)
    p = RECEIPT_DIR / (machine + ".jsonl")
    with p.open("a", encoding="utf-8") as f:  # append-only：只追加，不改旧行
        f.write(json.dumps(line, ensure_ascii=False) + "\n")
    return p


def run_machine(machine: str) -> int:
    fns = {"remote02": patrol_remote02, "remote04": patrol_remote04,
           "m5": patrol_m5, "zeroq": patrol_zeroq}
    checks = fns[machine]()
    status = "green" if all(c.get("ok") or c.get("warn") for c in checks) else "red"
    p = append_receipt(machine, status, checks)
    print("[%s] %s -> %s" % (machine, status, p))
    for c in checks:
        print("  %-28s %s  %s" % (c["name"], "OK  " if c.get("ok") else "FAIL", c.get("detail", "")))
    return 0  # 回执已落盘即 rc=0；红绿看回执，不靠退出码


# ---- 汇总 ---------------------------------------------------------------
def read_today(machine: str):
    p = RECEIPT_DIR / (machine + ".jsonl")
    today = now().strftime("%Y-%m-%d")
    try:
        rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    except OSError:
        return None
    rows = [r for r in rows if r.get("date") == today]
    return rows[-1] if rows else None


def run_aggregate() -> int:
    machines = ["remote02", "remote04", "m5", "zeroq"]
    per = {}
    checks = []
    for m in machines:
        r = read_today(m)
        if r is None:
            per[m] = "missing"
            checks.append(check("receipt_" + m, False, "no receipt today"))
        else:
            per[m] = r.get("status")
            bad = [c["name"] for c in r.get("checks", []) if not c.get("ok")]
            checks.append(check("receipt_" + m, r.get("status") == "green",
                                {"status": r.get("status"), "ts": r.get("ts"), "failed": bad}))
    red = [m for m in machines if per.get(m) != "green"]
    status = "green" if not red else "red"
    extra = {"machines": per, "alert_sent": False}
    p = append_receipt("aggregate", status, checks, extra)
    print("[aggregate] %s -> %s (%s)" % (status, p, per))
    if status == "red":
        rc_feishu = _alert(per, checks)
        # 回执里的 alert_sent 补一行（append-only，不改旧行）
        with (RECEIPT_DIR / "aggregate.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": now().isoformat(timespec="seconds"), "date": now().strftime("%Y-%m-%d"),
                                "machine": "aggregate", "status": "alert-done", "alert_sent": True,
                                "feishu_rc": rc_feishu}, ensure_ascii=False) + "\n")
    return 0


def _alert(per: dict, checks: list) -> int:
    lines = ["[四机巡检] %s RED" % now().strftime("%Y-%m-%d")]
    for c in checks:
        if not c["ok"]:
            lines.append("- %s: %s" % (c["name"].replace("receipt_", ""), json.dumps(c["detail"], ensure_ascii=False)))
    lines.append("机器态: %s" % per)
    lines.append("回执: ops/patrol_receipts/*.jsonl")
    alert = Path(now().strftime("%Y%m%d_%H%M%S") + "_patrol_alert.txt")
    alert = Path(os.environ.get("TEMP", ".")) / alert.name
    alert.write_text("\n".join(lines), encoding="utf-8")
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", str(FEISHU_SENDER), str(alert), "--kind=daily:alert"],
                           timeout=120, capture_output=True, text=True, encoding="utf-8", errors="replace")
        print("feishu rc=%d out=%s err=%s" % (r.returncode, (r.stdout or "").strip()[:200], (r.stderr or "").strip()[:200]))
        return r.returncode
    except Exception as e:
        print("feishu call failed: %s" % e)
        return -1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--machine", required=True,
                    choices=["remote02", "remote04", "m5", "zeroq", "aggregate"])
    a = ap.parse_args()
    if a.machine == "aggregate":
        return run_aggregate()
    return run_machine(a.machine)


if __name__ == "__main__":
    sys.exit(main())
