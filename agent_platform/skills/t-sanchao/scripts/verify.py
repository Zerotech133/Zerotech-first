#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""verify: t-sanchao（长坂阵 · 独立手法）—— 只读核验，不写任何文件、不联网、不起服务。

## 这条能力是什么

长坂阵是赵云做T业务线里**独立于日内做T**的一套手法：靠「仓位管理压成本 + 大跌抄底」，
参数化策略插件挂在 terminal 仓（`C:\\项目\\terminal`），复现页在 gateway/watch/sanchao_page.py。

## 核验什么（五项 fail 级 + 两项 warn 级）

fail 级（任一不过 → ok=false，退出码 1）：
  1. terminal 仓存在（默认 C:\\项目\\terminal，可用环境变量 SANCHAO_TERMINAL_ROOT 覆盖）
  2. 三个业务实体在位：gateway/watch/sanchao.py、gateway/watch/sanchao_page.py、
     gateway/watch/strategies/sanchao.py
  3. 策略已注册进 strategies/__init__.py（import Sanchao + STRATEGIES["sanchao"]）
  4. 三个 .py 语法可编译（compile，不执行）
  5. 能力卡里 t-sanchao 仍在且 status=paper（本能力是 paper，不是 ready）

warn 级（只提示，不影响 ok）：
  6. 卡片文案与代码参数对不上（例：卡里写「跌超3%加仓」，代码 drop_trigger 已是 2.0 —— 2026-11-25 968a95b）
  7. 卡片回测口径存在（boundary 里写了样本票数与区间），便于人工复核上界声明

## 为什么 status=paper

回测只有 600337 单票 22 个交易日（10-23→11-23）的「按规则完美执行」结果，真实成交有滑点折扣；
三条底线（3.10/2.90/2.70）是按该票历史支撑位定的，换标的必须重设 —— 所以是 paper 而非 ready。

## 跑法

    python agent_platform/skills/t-sanchao/scripts/verify.py
    python agent_platform/skills/t-sanchao/scripts/verify.py --json
"""

from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime
from pathlib import Path

TERMINAL = Path(os.environ.get("SANCHAO_TERMINAL_ROOT") or r"C:\项目\terminal")
CAPS = Path(os.path.expanduser("~")) / ".hermes" / "profiles" / "zhaoyun" / "skills" / "CAPABILITIES.json"

# 业务实体（相对 terminal 仓）
FILES = [
    "gateway/watch/sanchao.py",
    "gateway/watch/sanchao_page.py",
    "gateway/watch/strategies/sanchao.py",
]
REGISTRY_FILE = "gateway/watch/strategies/__init__.py"


def _card_entry() -> dict:
    if not CAPS.exists():
        return {}
    try:
        data = json.loads(CAPS.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    for c in data.get("capabilities") or []:
        if c.get("name") == "t-sanchao":
            return c
    return {}


def _compile_ok(path: Path) -> tuple[bool, str]:
    try:
        compile(path.read_text(encoding="utf-8", errors="replace"), str(path), "exec")
        return True, ""
    except (OSError, SyntaxError, ValueError) as exc:  # noqa: BLE001
        return False, "%s: %s" % (type(exc).__name__, str(exc)[:120])


def _drop_trigger(strategy_file: Path) -> str:
    """从 strategies/sanchao.py 里读出加仓触发跌幅（用于核对卡片文案是否滞后）。"""
    try:
        text = strategy_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    m = re.search(r'"drop_trigger"\s*:\s*\{\s*"v"\s*:\s*([0-9.]+)', text)
    return m.group(1) if m else ""


def verify() -> dict:
    checks: list[dict] = []
    warns: list[str] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    # 1) 仓存在
    add("terminal_repo", TERMINAL.is_dir(), str(TERMINAL))

    # 2) 三个实体
    for rel in FILES:
        p = TERMINAL / rel
        add("exists:" + rel, p.is_file(),
            str(p) if p.is_file() else "缺失：%s" % p)

    # 3) 策略注册
    reg = TERMINAL / REGISTRY_FILE
    if reg.is_file():
        text = reg.read_text(encoding="utf-8", errors="replace")
        add("registered:import", "from .sanchao import Sanchao" in text, REGISTRY_FILE)
        add("registered:STRATEGIES", '"sanchao"' in text and "Sanchao" in text, REGISTRY_FILE)
    else:
        add("registered:import", False, "缺失：%s" % reg)
        add("registered:STRATEGIES", False, "缺失：%s" % reg)

    # 4) 语法编译
    for rel in FILES:
        p = TERMINAL / rel
        if p.is_file():
            ok, detail = _compile_ok(p)
            add("compile:" + rel, ok, detail)
        else:
            add("compile:" + rel, False, "missing")

    # 5) 能力卡条目与状态
    cap = _card_entry()
    add("card:entry", bool(cap), str(CAPS))
    add("card:status_paper", str(cap.get("status") or "") == "paper",
        "status=%s（本能力应为 paper）" % (cap.get("status") or "缺失"))

    # 6) 卡片文案 vs 代码参数（warn）：文案在 what/boundary 两处都要看
    dt = _drop_trigger(TERMINAL / "gateway/watch/strategies/sanchao.py")
    boundary = str(cap.get("boundary") or "")
    claim = "%s %s" % (str(cap.get("what") or ""), boundary)
    if dt and re.search(r"跌超\s*3\s*%|跌超3%", claim) and float(dt) != 3.0:
        warns.append("卡片仍写「跌超 3%% 加仓」，代码 drop_trigger=%s（2026-11-25 968a95b 改 3%%→2%%）：卡片文案滞后，建议单独更新卡片" % dt)

    # 7) 回测口径存在（warn）
    if cap and not re.search(r"\d+\s*个交易日|\d+\s*天", boundary):
        warns.append("卡片 boundary 未写回测样本长度，人工复核时无法判断上界声明的适用范围")

    failed = [c["check"] for c in checks if not c["ok"]]
    return {
        "ok": not failed,
        "skill": "t-sanchao",
        "verified_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "terminal": str(TERMINAL),
        "checks": checks,
        "failed": failed,
        "warnings": warns,
        "drop_trigger": dt,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="核验 t-sanchao（长坂阵）装置在位情况（只读）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    r = verify()
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["ok"] else 1

    print("=== t-sanchao 核验 · %s ===" % r["verified_at"])
    print("terminal=%s" % r["terminal"])
    print()
    for c in r["checks"]:
        print("  [%s] %-42s %s" % ("OK  " if c["ok"] else "FAIL", c["check"], c["detail"]))
    print()
    if r["warnings"]:
        print("【提示】")
        for w in r["warnings"]:
            print("  - " + w)
        print()
    print("结论：%s" % ("PASS" if r["ok"] else "FAIL"))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
