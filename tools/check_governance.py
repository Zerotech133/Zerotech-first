# -*- coding: utf-8 -*-
"""治理检查总入口 —— 一条命令代替 17 个分散的 check_*.py。

## 为什么需要
本仓 tools/ 下有 17 个 check_*.py，各管一摊，但**没有任何统一入口**：
  · 不知道总共有哪些检查、各管什么（只能 ls）
  · 不知道哪些是快的（可以进 pre-commit）、哪些是全盘的（只能定期跑）
  · 2026-11-24 之前只有 2 个挂在 pre-commit 上 —— 其余 15 个「建了但没接电」

## 用法
  python -X utf8 tools/check_governance.py --list      列出全部检查与分级
  python -X utf8 tools/check_governance.py --fast      只跑秒级的（给 pre-commit / 手动快检）
  python -X utf8 tools/check_governance.py --full      跑全部（给每日计划任务）
  python -X utf8 tools/check_governance.py --only NAME 只跑指定的一/多个（逗号分隔）
  --timeout N    单个检查的超时秒数，默认 300
  --json         机器可读

## 分级依据
FAST  = 只读索引/少量文件、秒级返回
SLOW  = 全盘扫描或需要遍历大量文件（数十秒~数分钟）
UNKNOWN = 尚未实测耗时（保守归入 SLOW，不会误挂进 pre-commit）
     实测记录（2026-11-24）：plan_registry 0.2s / name_unique 0.1s / syntax 7.7s 属 fast；
     format_args >240s（全盘 os.walk）属 slow —— 它最初被误归 fast，是本入口发现的。

## 退出码
0 全部通过 / 1 有失败 / 2 入口自身故障
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable

# ── 检查清单 ───────────────────────────────────────────────────────────
# (id, 脚本, 参数, 分级, 一句话作用)
# 分级依据见模块 docstring。新增检查只在这里登记一行。
CHECKS = [
    # ===== FAST：秒级，可进 pre-commit =====
    ("plan_registry", "tools/check_plan_registry.py", ["--changed"], "fast",
     "计划登记 R1/R2/R3/R4（只查本次改动）"),
    ("syntax",        "tools/check_syntax.py",        [],            "fast",
     "语法检查"),
    ("name_unique",   "tools/check_name_uniqueness.py", [],          "fast",
     "名称唯一性"),

    # ===== SLOW：全盘或大量文件 =====
    # format_args 原误判为 fast —— 实测 >240s（tools/check_format_args.py L90-93 是全盘 os.walk）。
    # 这是本入口的第一个实际产出：分级凭猜会错，必须实测。
    ("format_args",   "tools/check_format_args.py",   [],            "slow",
     "格式化字符串参数个数（全盘 walk，>4min，勿进 pre-commit）"),
    ("dep_closure",   "tools/check_dep_closure.py",   [],            "slow",
     "已入库→未入库引用（新 clone 会不会崩）"),
    ("import_bound",  "tools/check_import_boundaries.py", [],        "slow",
     "跨层 import 边界"),
    ("dirty",         "tools/check_dirty.py",         ["--json"],    "slow",
     "超时未提交的跟踪文件"),
    ("deliverables_dual", "tools/check_deliverables_dual.py", [],    "slow",
     "deliverables 双写一致性"),
    ("ports",         "tools/check_ports.py",         [],            "slow",
     "端口占用与冲突"),
    ("public_surface","tools/check_public_surface.py",[],            "slow",
     "对外暴露面"),
    ("task_paths",    "tools/check_task_paths.py",    [],            "slow",
     "计划任务引用的路径是否存在"),
    ("crossplatform", "tools/check_crossplatform.py", [],            "slow",
     "跨平台兼容"),
    ("auth_surfaces", "tools/check_auth_surfaces.py", [],            "slow",
     "认证暴露面"),
    ("portal_split",  "tools/check_portal_split.py",  [],            "slow",
     "portal 拆分约束"),
    ("task_artifact", "tools/check_task_artifact.py", [],            "slow",
     "任务产物完整性"),
    ("dw_prototype",  "tools/check_dw_prototype.py",  [],            "slow",
     "仪表盘原型一致性"),
    ("deliverables_parity", "tools/check_deliverables_parity.py", [], "slow",
     "deliverables 双仓对齐"),
]

GREEN, RED, YELLOW, GREY = "\033[92m", "\033[91m", "\033[93m", "\033[90m"
RESET = "\033[0m"


def _color(s: str, c: str, enable: bool) -> str:
    return "%s%s%s" % (c, s, RESET) if enable else s


def run_one(cid: str, script: str, args: list[str], timeout: int) -> dict:
    p = ROOT / script
    if not p.is_file():
        return {"id": cid, "script": script, "rc": None, "elapsed": 0.0,
                "status": "missing", "tail": "脚本不存在"}
    t0 = time.time()
    try:
        r = subprocess.run(
            [PY, "-X", "utf8", str(p)] + list(args),
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
        )
        rc, out, err = r.returncode, (r.stdout or ""), (r.stderr or "")
    except subprocess.TimeoutExpired:
        return {"id": cid, "script": script, "rc": None,
                "elapsed": time.time() - t0, "status": "timeout",
                "tail": "超过 %ds" % timeout}
    except Exception as e:  # noqa: BLE001
        return {"id": cid, "script": script, "rc": None,
                "elapsed": time.time() - t0, "status": "error", "tail": str(e)[:200]}
    tail = "\n".join([ln for ln in (out + err).strip().split("\n") if ln.strip()][-3:])
    return {"id": cid, "script": script, "rc": rc, "elapsed": time.time() - t0,
            "status": "pass" if rc == 0 else "fail", "tail": tail[:400]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--list", action="store_true", help="列出全部检查与分级")
    g.add_argument("--fast", action="store_true", help="只跑 fast 级")
    g.add_argument("--full", action="store_true", help="跑全部")
    g.add_argument("--only", metavar="NAME", help="只跑指定 id（逗号分隔）")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--no-color", action="store_true")
    a = ap.parse_args(argv)

    color = (not a.no_color) and sys.stdout.isatty()

    if a.list:
        print("治理检查（共 %d 项）」" % len(CHECKS))
        for lvl in ("fast", "slow"):
            print("\n[%s]" % lvl.upper())
            for cid, script, args, l, desc in CHECKS:
                if l != lvl:
                    continue
                exists = " " if (ROOT / script).is_file() else "!"
                print("  %s %-18s %-46s %s" % (exists, cid, script, desc))
        print("\n  ! = 脚本不存在；fast 级可进 pre-commit，slow 级给每日任务")
        return 0

    if a.only:
        want = {s.strip() for s in a.only.split(",") if s.strip()}
        todo = [c for c in CHECKS if c[0] in want]
        unknown = want - {c[0] for c in todo}
        if unknown:
            print("[governance] 未知检查 id: %s（用 --list 查看）" % ", ".join(sorted(unknown)))
            return 2
    else:
        want_lvl = "fast" if a.fast else None
        todo = [c for c in CHECKS if want_lvl is None or c[3] == want_lvl]

    if not todo:
        print("[governance] 没有要跑的检查")
        return 0

    results = []
    for cid, script, args, lvl, desc in todo:
        print("%s %-18s %s" % (_color("▶", GREY, color), cid, desc))
        r = run_one(cid, script, args, a.timeout)
        r["level"] = lvl
        r["desc"] = desc
        results.append(r)
        if r["status"] == "pass":
            print("  %s %.1fs" % (_color("PASS", GREEN, color), r["elapsed"]))
        else:
            print("  %s %.1fs  rc=%s" % (_color(r["status"].upper(), RED, color),
                                          r["elapsed"], r["rc"]))
            if r["tail"]:
                for ln in r["tail"].split("\n"):
                    print("    " + ln[:160])

    fails = [r for r in results if r["status"] != "pass"]
    if a.json:
        print(json.dumps({"total": len(results),
                          "pass": len(results) - len(fails),
                          "fail": len(fails), "results": results},
                         ensure_ascii=False, indent=2))
    else:
        print("\n%s 共 %d 项：通过 %d / 失败 %d（%s）" % (
            _color("汇总", GREY, color), len(results),
            len(results) - len(fails), len(fails),
            "fast" if a.fast else "full"))
        for r in fails:
            print("  %s %-18s %s" % (_color("FAIL", RED, color), r["id"], r["status"]))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
