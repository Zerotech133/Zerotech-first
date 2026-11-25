# -*- coding: utf-8 -*-
"""audit_seat_landing.py — 全编制落地盘点（只读）。

判据与台面同源：直接复用 tools/build_console_data.py 的 `_build_all_seats_live`，
避免出现「盘点说 8 席无载体、台面说 0 席」这种两套口径。

三类载体：
  profile  有 ~/.hermes/profiles/<name> 且 .env 非空（gateway 拉得起）
  script   计划任务名以 agent_id / profile / carrier_name 开头或包含（脚本驱动）
  none     两者都无

用法：
  python -X utf8 tools/audit_seat_landing.py            # 人读
  python -X utf8 tools/audit_seat_landing.py --json     # 机器读
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import build_console_data as B  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="全编制落地盘点（只读）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    tasks = B.load_tasks()
    d = B._build_all_seats_live(tasks)
    t = d["tally"]
    rows = d["rows"]

    if args.json:
        print(json.dumps(d, ensure_ascii=False, indent=1))
        return 0

    print("编制席位 = %d 席 / %d 个部门" % (d["total"], t.get("departments", 0)))
    print("载体分布：profile %d ｜ script %d ｜ profile_empty %d ｜ none %d" % (
        (t.get("by_carrier") or {}).get("profile", 0),
        (t.get("by_carrier") or {}).get("script", 0),
        (t.get("by_carrier") or {}).get("profile_empty", 0),
        (t.get("by_carrier") or {}).get("none", 0)))
    print("落地四态：在跑 %d ｜ 空转 %d ｜ 无载体 %d" % (
        t.get("running", 0), t.get("idle", 0), t.get("no_carrier", 0)))
    print("其他：有 legion 工作区 %d ｜ 有能力卡 %d ｜ 接过任务 %d ｜ 命中脚本任务 %d 条" % (
        t.get("has_legion", 0), t.get("with_cap", 0),
        t.get("with_tasks", 0), t.get("script_tasks_total", 0)))

    print("\n--- A. 无载体（编制在册、平台拉不起来）---")
    a = [r for r in rows if r["landing"] == "no_carrier"]
    for r in a:
        print("  %-20s %-10s %s" % (r["agent_id"], r["cn"] or "-", r["dept"]))
    print("  小计 = %d" % len(a))

    print("\n--- B. 空转（有载体、零在办任务）---")
    b = [r for r in rows if r["landing"] == "idle"]
    for r in b:
        print("  %-20s %-10s carrier=%-8s 累计任务=%-4d 能力卡=%s" % (
            r["agent_id"], r["cn"] or "-", r["carrier"], r["tasks"],
            r["cap_total"] if r["cap_total"] is not None else "-"))
    print("  小计 = %d" % len(b))

    print("\n--- C. 无能力卡（有载体但没声明能干什么）---")
    c = [r for r in rows if r["cap_total"] is None]
    for r in c:
        print("  %-20s %-10s %s" % (r["agent_id"], r["cn"] or "-", r["dept"]))
    print("  小计 = %d" % len(c))

    print("\n--- 部门分布 ---")
    for x in d["by_department"]:
        print("  %-14s 总 %-3d 在跑 %-2d 空转 %-3d 无载体 %-2d 任务 %d" % (
            x["dept"], x["total"], x["running"], x["idle"], x["no_carrier"], x["tasks"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
