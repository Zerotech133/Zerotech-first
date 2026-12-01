# -*- coding: utf-8 -*-
"""staging 上一代目录回收（2026-12-01 t_761cddcf）。

背景：staging_health 对 age_days > PREV_KEEP_DAYS(30) 的上一代回滚目录
（名称含 _prev_ / .prev）报 prev_gen_reclaim。回收**不直接 rmtree**——
项目判例 refresh_curated.py（2026-11-20 T52，老田批准）：被轮换掉的上一代
整目录 rename 进 <parent>/_archive_prev/<stamp>/ 做离线归档；同卷 rename 是
元数据操作（0 字节 0 秒），解档一条 rename 即回。本脚本同一判据。

用法：
  python tools/datawarehouse/reclaim_prev_gen.py --dry-run \
      --refs "引用检查证据" --reason "回收原因"
  python tools/datawarehouse/reclaim_prev_gen.py \
      --refs "..." --reason "..."

默认处理 staging 根下全部超期 prev 代；--dir NAME 只处理指定目录。
产出：归档目录 + 回执 JSON（留痕），绝不物理删除。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
import staging_health  # noqa: E402

STAGING = staging_health.STAGING
PREV_MARKS = staging_health.PREV_MARKS
PREV_KEEP_DAYS = staging_health.PREV_KEEP_DAYS
ARCHIVE_DIRNAME = "_archive_prev"  # 与 refresh_curated.py 同命名


def _age_days(ts: float) -> float:
    return (time.time() - ts) / 86400.0 if ts else 0.0


def _dir_size(p: Path) -> tuple[int, int]:
    n = sz = 0
    try:
        for f in p.rglob("*"):
            if f.is_file():
                st = f.stat()
                sz += st.st_size
                n += 1
    except OSError:
        pass
    return n, sz


def collect_candidates() -> list[Path]:
    if not STAGING.is_dir():
        return []
    out = []
    for p in sorted(STAGING.iterdir()):
        if not p.is_dir():
            continue
        if not any(mk in p.name for mk in PREV_MARKS):
            continue
        try:
            mt = max((f.stat().st_mtime for f in p.rglob("*") if f.is_file()), default=p.stat().st_mtime)
        except OSError:
            mt = p.stat().st_mtime
        if _age_days(mt) > PREV_KEEP_DAYS:
            out.append(p)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="staging 上一代目录回收（改名归档，留痕）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--dir", help="只处理指定目录名（默认全部超期 prev 代）")
    ap.add_argument("--refs", default="", help="引用检查证据（写入回执）")
    ap.add_argument("--reason", default="", help="回收原因（写入回执）")
    args = ap.parse_args(argv)

    candidates = collect_candidates()
    if args.dir:
        candidates = [p for p in candidates if p.name == args.dir]
        if not candidates:
            print("未找到超期 prev 代目录: %s" % args.dir)
            return 2
    if not candidates:
        print("无超期 prev 代目录，无需回收")
        return 0

    archive_root = STAGING / ARCHIVE_DIRNAME
    stamp = time.strftime("%Y%m%d_%H%M%S")
    print("== staging 上一代回收（改名归档）==")
    print("staging      : %s" % STAGING)
    print("归档根        : %s" % archive_root)
    for p in candidates:
        n, sz = _dir_size(p)
        age = _age_days(max((f.stat().st_mtime for f in p.rglob("*") if f.is_file()), default=p.stat().st_mtime))
        print("  %-28s %.2f GB / %d files / age=%.1fd" % (p.name, sz / 1024 ** 3, n, age))

    if args.dry_run:
        print("\n（dry-run，未执行任何动作）")
        return 0

    archive_root.mkdir(parents=True, exist_ok=True)
    receipts = []
    for p in candidates:
        n, sz = _dir_size(p)
        target = archive_root / ("%s_%s" % (stamp, p.name))
        if target.exists():
            print("目标已存在，跳过: %s" % target)
            return 2
        p.rename(target)
        receipt = {
            "script": "reclaim_prev_gen.py",
            "task": "t_761cddcf",
            "executed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": str(p),
            "target": str(target),
            "bytes": sz,
            "files": n,
            "age_days": round(_age_days(max(
                (f.stat().st_mtime for f in target.rglob("*") if f.is_file()),
                default=target.stat().st_mtime)), 1),
            "rule": "prev_gen age > PREV_KEEP_DAYS(%d)" % PREV_KEEP_DAYS,
            "reference_check": args.refs,
            "reason": args.reason,
        }
        rc_path = archive_root / ("%s_%s.receipt.json" % (stamp, p.name))
        rc_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=1), encoding="utf-8")
        receipts.append(receipt)
        print("  [OK] %s -> %s  (回执 %s)" % (p.name, target.name, rc_path.name))
    print("\n回收完成：%d 项 / %.2f GB（已归档，未物理删除）" % (
        len(receipts), sum(r["bytes"] for r in receipts) / 1024 ** 3))
    return 0


if __name__ == "__main__":
    sys.exit(main())
