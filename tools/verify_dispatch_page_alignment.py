# -*- coding: utf-8 -*-
"""派单账本 ↔ 前端 对齐验证器（2026-12-02 AI1）

用途
----
`work/p1/dispatch_queue.jsonl` 里的卡在 legion_command（:8796）界面上**完全不可见**：
serve.py 一处都没引用它，43 张卡在任何接口响应里都找不到。
本脚本把「对齐」变成一条可执行的判据 —— 谁把前端做出来，跑这个就知道做没做对。

判据（全部满足才算对齐，任一不满足 exit 非零）
----------------------------------------------
A1  接口存在且 HTTP 200
        GET /api/p1/dispatch
A2  张数一致
        接口返回的卡数 == 账本 fold 后的卡数（不允许"只显示最近 N 张"）
A3  每张卡的 status 与账本一致（逐卡比对，不是只看总数）
A4  状态计数一致
        accepted/dispatched/done/proposed/rejected 各计数逐项相等
A5  卡片带得起展示所需字段
        tid / status / desc 三样非空（desc 可截断到 80 字，但必须非空）
A6  页面可访问
        GET /ai1 或 /static/ai1.html 返回 200 且 Content-Type 含 text/html
A7  页面引用了那个接口
        HTML 源码里出现 /api/p1/dispatch
        （防"页面做出来了但读的是别的数据源"这种假对齐）

用法
----
    python -X utf8 tools/verify_dispatch_page_alignment.py
    python -X utf8 tools/verify_dispatch_page_alignment.py --base http://127.0.0.1:8796
    python -X utf8 tools/verify_dispatch_page_alignment.py --json

退出码
------
    0 = 全部对齐
    1 = 有判据不满足（逐条打印哪一条、差多少）
    2 = 前置不可达（服务没起来 / 账本读不到）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
QUEUE = REPO / "work" / "p1" / "dispatch_queue.jsonl"
STATUSES = ("proposed", "approved", "dispatched", "accepted", "done", "rejected")


def fold_ledger(queue: Path = None) -> dict:
    """与 tools/dispatch_task.fold 同口径：按 tid 折叠，后到的字段覆盖先到的。"""
    q = Path(queue or QUEUE)
    cur: dict = {}
    with q.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            tid = ev.get("tid")
            if not tid:
                continue
            row = cur.setdefault(tid, {"tid": tid, "events": []})
            row["events"].append(ev.get("event"))
            for k, v in ev.items():
                if k in ("event", "at", "by"):
                    continue
                if v not in (None, "", [], {}):
                    row[k] = v
            if ev.get("event") in STATUSES:
                row["status"] = ev["event"]
    return cur


def get(url: str, timeout: float = 10.0):
    req = urllib.request.Request(url, headers={"Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.headers.get("Content-Type", ""), resp.read()


def _free_port() -> int:
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _spawn_service(repo: Path, port: int, log_path: Path = None):
    """从 *repo* 起一个临时 serve.py（127.0.0.1:port），返回 Popen。

    为什么要这个：验收在 worker 的隔离 worktree 里跑，那边没有常驻服务；
    只做静态检查等于验"代码看起来对"。起一个临时实例才是真端到端。
    """
    import subprocess
    serve = Path(repo) / "agent_platform" / "legion_command" / "serve.py"
    if not serve.is_file():
        raise RuntimeError("serve.py 不存在：%s" % serve)
    log = open(log_path or os.devnull, "wb")
    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", str(serve), "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(repo), stdout=log, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
    )
    return proc, log


def _wait_ready(base: str, timeout: float = 40.0) -> bool:
    import time
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + "/", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="派单账本 ↔ 前端 对齐验证")
    ap.add_argument("--base", default="http://127.0.0.1:8796")
    ap.add_argument("--queue", default=str(QUEUE))
    ap.add_argument("--json", action="store_true", help="机读输出")
    ap.add_argument("--spawn", action="store_true",
                    help="从本仓起一个临时服务来验（worktree/CI 里用；验收命令用这个）")
    ap.add_argument("--spawn-log", default="", help="临时服务日志落盘路径（排障用）")
    a = ap.parse_args(argv)

    spawned = None
    spawn_log = None
    if a.spawn:
        port = _free_port()
        a.base = "http://127.0.0.1:%d" % port
        try:
            spawned, spawn_log = _spawn_service(REPO, port,
                                                Path(a.spawn_log) if a.spawn_log else None)
        except Exception as e:  # noqa: BLE001
            print("[前置失败] 起不来临时服务：%s: %s" % (type(e).__name__, e))
            return 2
        if not _wait_ready(a.base):
            print("[前置失败] 临时服务 40s 内未就绪（%s）" % a.base)
            try:
                spawned.kill()
            except Exception:  # noqa: BLE001
                pass
            return 2

    try:
        return _run_checks(a)
    finally:
        if spawned is not None:
            try:
                spawned.terminate()
                spawned.wait(timeout=10)
            except Exception:  # noqa: BLE001
                try:
                    spawned.kill()
                except Exception:  # noqa: BLE001
                    pass


def _run_checks(a) -> int:

    # ---- 前置：账本可读 ----
    try:
        ledger = fold_ledger(Path(a.queue))
    except Exception as e:  # noqa: BLE001
        print("[前置失败] 账本读不到：%s: %s" % (type(e).__name__, e))
        return 2
    if not ledger:
        print("[前置失败] 账本折叠后 0 张卡（路径 %s）" % a.queue)
        return 2

    want_counts = Counter(r.get("status") or "unknown" for r in ledger.values())
    fails = []
    notes = []

    # ---- A1 接口存在 ----
    api = a.base.rstrip("/") + "/api/p1/dispatch"
    payload = None
    try:
        status, ctype, body = get(api)
        if status != 200:
            fails.append("A1 接口 %s 返回 %s（期望 200）" % (api, status))
        else:
            notes.append("A1 接口存在：%s 200 / %s" % (api, ctype[:40]))
            try:
                payload = json.loads(body.decode("utf-8", "replace"))
            except ValueError as e:
                fails.append("A1 接口返回的不是 JSON：%s" % e)
    except urllib.error.HTTPError as e:
        fails.append("A1 接口 %s 返回 HTTP %s" % (api, e.code))
    except Exception as e:  # noqa: BLE001
        print("[前置失败] 服务不可达：%s（%s）" % (api, type(e).__name__))
        return 2

    if payload is not None:
        rows = payload.get("items") if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            fails.append("A1 接口结构不对：期望 {items:[...]} 或裸数组，实得 %s" % type(payload).__name__)
            rows = []

        # ---- A2 张数一致 ----
        if len(rows) != len(ledger):
            fails.append("A2 张数不一致：接口 %d / 账本 %d（差 %+d）"
                         % (len(rows), len(ledger), len(rows) - len(ledger)))
        else:
            notes.append("A2 张数一致：%d 张" % len(rows))

        # ---- A3 逐卡 status ----
        got = {str(r.get("tid") or ""): r for r in rows if isinstance(r, dict)}
        mism = []
        for tid, row in sorted(ledger.items()):
            w = row.get("status") or "unknown"
            g = got.get(tid)
            if g is None:
                mism.append("%s 接口里没有" % tid)
            elif (g.get("status") or "") != w:
                mism.append("%s 接口=%r 账本=%r" % (tid, g.get("status"), w))
        if mism:
            fails.append("A3 逐卡 status 不一致 %d 处：%s" % (len(mism), "; ".join(mism[:5])))
        else:
            notes.append("A3 逐卡 status 全部一致（%d 张）" % len(ledger))

        # ---- A4 状态计数 ----
        got_counts = Counter((r.get("status") or "unknown") for r in rows if isinstance(r, dict))
        diffs = {k: (want_counts.get(k, 0), got_counts.get(k, 0))
                 for k in set(want_counts) | set(got_counts)
                 if want_counts.get(k, 0) != got_counts.get(k, 0)}
        if diffs:
            fails.append("A4 状态计数不一致（账本/接口）：%s" % diffs)
        else:
            notes.append("A4 状态计数一致：%s" % dict(sorted(want_counts.items())))

        # ---- A5 展示字段 ----
        thin = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            tid = str(r.get("tid") or "").strip()
            st = str(r.get("status") or "").strip()
            ds = str(r.get("desc") or "").strip()
            if not tid or not st or not ds:
                thin.append(tid or "(无 tid)")
        if thin:
            fails.append("A5 缺展示字段（tid/status/desc 有空的）%d 张：%s" % (len(thin), thin[:5]))
        else:
            notes.append("A5 展示字段齐全（tid/status/desc 非空）")

    # ---- A6 页面可访问 ----
    page_body = None
    page_ok = False
    for path in ("/ai1", "/static/ai1.html"):
        try:
            status, ctype, body = get(a.base.rstrip("/") + path)
            if status == 200 and "html" in (ctype or "").lower():
                page_ok = True
                page_body = body.decode("utf-8", "replace")
                notes.append("A6 页面可访问：%s 200 / %s" % (path, ctype[:30]))
                break
        except Exception:  # noqa: BLE001
            continue
    if not page_ok:
        fails.append("A6 页面不可访问：/ai1 与 /static/ai1.html 都不是 200+html")

    # ---- A7 页面引用了接口 ----
    if page_body is not None:
        if "/api/p1/dispatch" in page_body:
            notes.append("A7 页面引用了 /api/p1/dispatch")
        else:
            fails.append("A7 页面没引用 /api/p1/dispatch —— 可能读的是别处数据（假对齐）")

    # ---- 输出 ----
    result = {"ok": not fails, "notes": notes, "fails": fails,
              "ledger_cards": len(ledger), "ledger_counts": dict(want_counts)}
    if a.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for n in notes:
            print("  [OK] %s" % n)
        for f in fails:
            print("  [FAIL] %s" % f)
        print()
        if fails:
            print("判据未全满足：%d 条不满足（账本 %d 张）" % (len(fails), len(ledger)))
        else:
            print("全部对齐：账本 %d 张卡在 /api/p1/dispatch 与 /ai1 页面上完全一致" % len(ledger))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
