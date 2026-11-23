# -*- coding: utf-8 -*-
"""
_vault 每日快照保留策略（滚动降级）。

背景（2026-11-23 实测）：
  BackupDaily 每天 08:00 往 C:\\项目\\_vault\\YYYY-MM-DD\\ 写 8 个文件，其中
  aios-YYYYMMDD.bundle 就有 763~872 MB（主仓 git 全历史），合计每天约 +890 MB。
  15 天累积 13 GB，按此速度一年 325 GB —— 磁盘会在一年多内被这一项吃光。

策略（三级）：
  ≤7 天   全量保留
  8~30 天 只保留 MANIFEST.txt / data_manifest.json / offsite_vault_receipt.txt
          （MANIFEST 里逐文件记了 bytes + sha256，删掉 bundle 仍可证明"曾经有什么"）
  >30 天  整个目录删除

安全前提（已核实 2026-11-23）：
  · 主仓有 4 个 remote（origin/gh-https → GitHub，selfgit → git@qgit-aios），
    每日 aios bundle 不是唯一副本
  · MANIFEST.txt 记录每个文件的 sha256，可追溯
  · 本脚本只动 YYYY-MM-DD 形式的目录，不碰 secrets/ keys/ sign_requests/ 等

用法：
  python -X utf8 tools/vault_snapshot_retention.py            # dry-run
  python -X utf8 tools/vault_snapshot_retention.py --apply    # 执行
  python -X utf8 tools/vault_snapshot_retention.py --keep-days 7 --drop-days 30
"""
import argparse
import json
import os
import re
import shutil
import sys
from datetime import date, datetime

# pythonw.exe 下 sys.stdout / sys.stderr 为 None，print() 会抛 AttributeError
# （实测：Feishu-Ledger-Hourly 用 pythonw 直接跑脚本，rc=1 可能就是这个原因）
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

VAULT = r"C:\项目\_vault"
KEEP_NAMES = {"MANIFEST.txt", "data_manifest.json", "offsite_vault_receipt.txt"}
DATE_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def dir_size(p):
    total = n = 0
    for root, _, files in os.walk(p):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
                n += 1
            except OSError:
                pass
    return total, n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", default=VAULT)
    ap.add_argument("--keep-days", type=int, default=7, help="全量保留天数")
    ap.add_argument("--drop-days", type=int, default=30, help="整目录删除阈值天数")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--json", default=None)
    ns = ap.parse_args()

    today = date.today()
    plan = {"full": [], "trim": [], "drop": []}

    for name in sorted(os.listdir(ns.vault)):
        p = os.path.join(ns.vault, name)
        if not (os.path.isdir(p) and DATE_DIR.match(name)):
            continue
        try:
            d = datetime.strptime(name, "%Y-%m-%d").date()
        except ValueError:
            continue
        age = (today - d).days
        size, cnt = dir_size(p)
        rec = {"dir": name, "age_days": age, "files": cnt, "mb": round(size / 1048576, 1)}
        if age <= ns.keep_days:
            plan["full"].append(rec)
        elif age <= ns.drop_days:
            victims = [f for f in os.listdir(p)
                       if os.path.isfile(os.path.join(p, f)) and f not in KEEP_NAMES]
            vmb = sum(os.path.getsize(os.path.join(p, f)) for f in victims) / 1048576
            rec["victims"] = sorted(victims)
            rec["victim_mb"] = round(vmb, 1)
            plan["trim"].append(rec)
        else:
            plan["drop"].append(rec)

    total_trim = sum(r["victim_mb"] for r in plan["trim"])
    total_drop = sum(r["mb"] for r in plan["drop"])

    print("今天 %s  策略：≤%d 天全量 / %d-%d 天只留 manifest / >%d 天整删"
          % (today, ns.keep_days, ns.keep_days + 1, ns.drop_days, ns.drop_days))
    print("\n-- 全量保留（%d 天）--" % len(plan["full"]))
    for r in plan["full"]:
        print("   %s  age=%2d  %6.1f MB  %d 文件" % (r["dir"], r["age_days"], r["mb"], r["files"]))
    print("\n-- 降级为仅 manifest（%d 天，回收 %.1f MB）--" % (len(plan["trim"]), total_trim))
    for r in plan["trim"]:
        print("   %s  age=%2d  删 %d 个 %.1f MB → 留 3 个 manifest"
              % (r["dir"], r["age_days"], len(r["victims"]), r["victim_mb"]))
    if plan["drop"]:
        print("\n-- 整目录删除（%d 天，%.1f MB）--" % (len(plan["drop"]), total_drop))
        for r in plan["drop"]:
            print("   %s  age=%d  %.1f MB" % (r["dir"], r["age_days"], r["mb"]))

    print("\n合计可回收: %.1f MB" % (total_trim + total_drop))

    if ns.json:
        with open(ns.json, "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
        print("清单已写: %s" % ns.json)

    if not ns.apply:
        print("\n[DRY-RUN] 加 --apply 执行")
        return 0

    freed = deleted = failed = 0
    for r in plan["trim"]:
        p = os.path.join(ns.vault, r["dir"])
        for f in r["victims"]:
            try:
                sz = os.path.getsize(os.path.join(p, f))
                os.remove(os.path.join(p, f))
                freed += sz
                deleted += 1
            except OSError as e:
                failed += 1
                print("  [失败] %s/%s -> %r" % (r["dir"], f, e))
    for r in plan["drop"]:
        try:
            freed += int(r["mb"] * 1048576)
            shutil.rmtree(os.path.join(ns.vault, r["dir"]))
            deleted += 1
        except OSError as e:
            failed += 1
            print("  [失败] %s -> %r" % (r["dir"], e))

    print("\n[APPLIED] 删除 %d 项，失败 %d，回收 %.1f MB" % (deleted, failed, freed / 1048576))
    left, left_mb = 0, 0.0
    for name in os.listdir(ns.vault):
        p = os.path.join(ns.vault, name)
        if os.path.isdir(p) and DATE_DIR.match(name):
            s, c = dir_size(p)
            left += c
            left_mb += s / 1048576
    print("复查：日期快照目录仍有 %d 个文件 / %.1f MB" % (left, left_mb))
    return 0


if __name__ == "__main__":
    sys.exit(main())
