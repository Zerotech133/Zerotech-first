# -*- coding: utf-8 -*-
"""收件箱自动准入 —— 每 N 分钟扫一次，ready 的直接进仓。

为什么需要：通道建好后还得人记得跑 `ingest --from`。投递方放完文件、
以为「交了就完事」，实际躺在收件箱里没人管。自动化把这一步补上。

策略（宁可少做，不要瞎做）：
    · `ready`            → 自动准入
    · `will_reject`      → **不动**，留在收件箱等人看（自动拒收会掩盖问题）
    · `error`            → 不动，记日志

退出码语义（供计划任务判断）：
    0  本次无事可做，或全部成功
    1  有准入失败的（真故障，要看日志）
    2  有 will_reject 待人工处理（不是故障，是待办）

日志：`<DATA>/_inbox/_auto/ingest_auto_<yyyymmdd>.log`，一行一次运行，追加。
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

from . import ingest as I


def log_path() -> Path:
    d = I.INBOX / "_auto"
    d.mkdir(parents=True, exist_ok=True)
    return d / ("ingest_auto_%s.log" % datetime.now().strftime("%Y%m%d"))


def main(*, dry_run: bool = False, quiet: bool = False) -> int:
    t0 = time.time()
    rows = I.scan_inbox()

    ready = [r for r in rows if r.get("status") == "ready"]
    reject = [r for r in rows if r.get("status") == "will_reject"]
    err = [r for r in rows if r.get("status") == "error"]

    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    head = "[%s] scan=%d ready=%d will_reject=%d error=%d" % (
        ts, len(rows), len(ready), len(reject), len(err))
    if not quiet:
        print(head)

    accepted, failed = [], []
    for r in ready:
        src = "%s/%s" % (r["team"], r["dataset"])
        try:
            res = I.ingest(src, dry_run=dry_run, replace=False)
            accepted.append(res)
            if not quiet:
                print("  ✅ %-28s rows=%-8s %s" % (
                    src, res.get("rows"), res.get("dest") if not dry_run else "(dry-run)"))
        except I.Reject as e:
            failed.append({"src": src, "gate": e.gate, "issues": e.issues})
            if not quiet:
                print("  ❌ %-28s %s: %s" % (src, e.gate, "; ".join(e.issues)[:90]))
        except Exception as e:  # noqa: BLE001 —— 单个数据集出意外不该拖垮整批
            failed.append({"src": src, "gate": "异常", "issues": [str(e)[:120]]})
            if not quiet:
                print("  ❌ %-28s 异常: %s" % (src, str(e)[:90]))

    for r in reject:
        if not quiet:
            print("  ⏸ %-28s 待人工: %s %s" % (
                "%s/%s" % (r["team"], r["dataset"]),
                r.get("gate"), "; ".join(r.get("issues") or [])[:80]))
    for r in err:
        if not quiet:
            print("  ⚠️ %-28s 扫描异常: %s" % (
                "%s/%s" % (r["team"], r["dataset"]),
                "; ".join(r.get("issues") or [])[:80]))

    elapsed = time.time() - t0
    tail = "  accepted=%d failed=%d elapsed=%.1fs" % (len(accepted), len(failed), elapsed)
    if not quiet:
        print(tail)

    # 落日志（静默模式也要落，供事后查）
    try:
        with log_path().open("a", encoding="utf-8", newline="\n") as f:
            f.write("%s%s\n" % (head, tail))
            for a in accepted:
                f.write("  ACCEPT %s rows=%s -> %s\n" % (
                    a.get("dataset"), a.get("rows"), a.get("dest")))
            for b in failed:
                f.write("  FAILED %s %s: %s\n" % (
                    b["src"], b["gate"], "; ".join(b["issues"])[:200]))
            for r in reject:
                f.write("  PENDING %s/%s %s\n" % (r["team"], r["dataset"], r.get("gate")))
    except OSError:
        pass

    if failed:
        return 1
    if reject:
        return 2
    return 0


if __name__ == "__main__":
    dr = "--dry-run" in sys.argv
    q = "--quiet" in sys.argv
    sys.exit(main(dry_run=dr, quiet=q))
