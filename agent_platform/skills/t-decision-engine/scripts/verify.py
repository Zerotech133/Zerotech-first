#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""verify: t-decision-engine —— 只读核验做T决策引擎的运行态。

## 核验什么（四项）

1. **数据新鲜度** — `C:\\项目\\t-engine\\data\\bars.db` 的 5F / 30F / 1d / 1min 最新日期
2. **观察台账** — `var/observe/ledger.jsonl` 的累计天数与最近一天
3. **工具链完整** — 10 个关键脚本是否存在
4. **能力卡一致性** — `CAPABILITIES.json` 里本条目的 status

## 判定

- `ok=true` 需要：四频数据都在最近 2 个交易日内 + 台账 ≥1 天 + 关键工具齐全
- 任一不满足 → `ok=false` 并列出原因

## 跑法

    python agent_platform/skills/t-decision-engine/scripts/verify.py
    python agent_platform/skills/t-decision-engine/scripts/verify.py --json

只读，不修改任何文件。
"""

from __future__ import annotations

import argparse
import io
import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List

T_ENGINE = Path(r"C:\项目\t-engine")
DB = T_ENGINE / "data" / "bars.db"
LEDGER = T_ENGINE / "var" / "observe" / "ledger.jsonl"
CAPS = Path(r"C:\Users\t\.hermes\profiles\zhaoyun\skills\CAPABILITIES.json")

# 关键工具（缺任何一个都说明工具链不完整）
TOOLS = [
    "tools/chan_plan.py",          # 盘前计划
    "tools/t_fit.py",              # 做T适配判断
    "tools/t_strategies.py",       # 六策略对比
    "tools/intraday_snapshot.py",  # 盘中快照（含 VWAP + MACD）
    "tools/observe_ledger.py",     # 观察台账
    "tools/verify_plan.py",        # 次日验证
    "tools/top_divergence_daily.py",  # 顶背离（正确口径）
    "tools/sync_tdx_1min.py",      # 1min 同步
    "tools/buy_point_dist.py",     # 买点分布
    "tools/sell_point_dist.py",    # 卖点分布
]

# 数据表 → (显示名, 允许滞后天数)
FREQS = [("5", "5F", 2), ("30", "30F", 2), ("1d", "日线", 2), ("1min", "1分钟", 5)]


def _trading_gap(d_from, d_to):
    """(d_from, d_to] 的交易日数；不可用时返回 None（调用方退回自然日）。

    2026-11-30 加：原来 gap=(today-dd).days 是【自然日】口径，周五数据到周一
    隔 3 个自然日但只隔 1 个交易日，阈值 2 会让本项【每周一必红】。
    实测 2026-11-30：11-27(周五) 的数据被判「落后 3 天(阈值 2)」→ FAIL →
    capability_self_audit 记 drift=1 → QualityGate 的 capabilities/evals 失败
    → HermesCapsRefresh audit ok=False。一条口径错误污染三个巡检。

    标杆实现：quant_backtest/cn_trading_days.py::trading_days_between
    （该模块 L351 注释已记录 freshness_report 犯过同一个错，4/4 周一全红）
    该函数首次调用会触发快照加载并往 stdout 打噪音，用 redirect_stdout 隔离。
    任何一步不可用都返回 None，由调用方降级为原自然日行为（fail-open）。
    """
    try:
        import contextlib
        import sys as _sys

        qb = Path(r"C:\项目\老田的AI助手\quant_backtest")
        if not (qb / "cn_trading_days.py").is_file():
            return None
        if str(qb) not in _sys.path:
            _sys.path.insert(0, str(qb))
        from cn_trading_days import trading_days_between

        with contextlib.redirect_stdout(io.StringIO()):
            return trading_days_between(d_from, d_to)
    except Exception:
        return None


def _latest_dates() -> Dict[str, str]:
    """从 bars.db 取四频最新日期。"""
    out: Dict[str, str] = {}
    if not DB.exists():
        return out
    try:
        conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    except Exception:  # noqa: BLE001
        return out
    try:
        for freq, label, _ in FREQS:
            if freq == "1min":
                row = conn.execute(
                    "select max(dt) from bars_1min").fetchone()
            else:
                row = conn.execute(
                    "select max(dt) from bars where freq=?", (freq,)).fetchone()
            out[label] = (row[0] or "")[:10] if row else ""
    except Exception:  # noqa: BLE001
        pass
    finally:
        conn.close()
    return out


def _ledger_info() -> Dict[str, Any]:
    if not LEDGER.exists():
        return {"days": 0, "latest": ""}
    days: List[str] = []
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            days.append(json.loads(line).get("date") or "")
        except Exception:  # noqa: BLE001
            continue
    days = [d for d in days if d]
    return {"days": len(days), "latest": max(days) if days else ""}


def _tools_state() -> Dict[str, bool]:
    return {t: (T_ENGINE / t).exists() for t in TOOLS}


def _cap_state() -> str:
    if not CAPS.exists():
        return ""
    try:
        data = json.loads(CAPS.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return ""
    for c in data.get("capabilities") or []:
        if c.get("name") == "t-decision-engine":
            return c.get("status") or ""
    return ""


def verify() -> Dict[str, Any]:
    problems: List[str] = []

    # ① 数据新鲜度
    dates = _latest_dates()
    today = datetime.now().date()
    for _, label, lag in FREQS:
        d = dates.get(label) or ""
        if not d:
            problems.append(f"{label} 无数据")
            continue
        try:
            dd = datetime.strptime(d, "%Y-%m-%d").date()
        except ValueError:
            problems.append(f"{label} 日期格式异常：{d}")
            continue
        gap = _trading_gap(dd, today)
        if gap is None:
            gap = (today - dd).days   # 兜底：退化成原自然日行为
            unit = "天"
        else:
            unit = "个交易日"
        if gap > lag:
            problems.append(f"{label} 落后 {gap} {unit}（阈值 {lag}）：{d}")

    # ② 台账
    led = _ledger_info()
    if led["days"] < 1:
        problems.append("观察台账为空（需要至少 1 天记录）")

    # ③ 工具链
    tools = _tools_state()
    missing = [t for t, ok in tools.items() if not ok]
    if missing:
        problems.append(f"工具缺失 {len(missing)} 个：{', '.join(missing[:3])}")

    # ④ 能力卡
    cap_status = _cap_state()
    if cap_status != "paper":
        problems.append(f"能力卡 status={cap_status or '缺失'}（期望 paper）")

    return {
        "ok": not problems,
        "verified_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data_dates": dates,
        "ledger": led,
        "tools": {"total": len(tools), "ok": sum(1 for v in tools.values() if v)},
        "cap_status": cap_status,
        "problems": problems,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="核验 t-decision-engine 运行态（只读）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    r = verify()

    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r["ok"] else 1

    print(f"=== t-decision-engine 运行态核验 · {r['verified_at']} ===")
    print()
    print("【数据新鲜度】")
    for _, label, lag in FREQS:
        d = r["data_dates"].get(label) or "-"
        mark = "OK " if d and d != "-" else "FAIL"
        print(f"  [{mark}] {label:6s} {d}")
    print()
    print("【观察台账】")
    print(f"  天数 {r['ledger']['days']} · 最近 {r['ledger']['latest'] or '-'}")
    print()
    print("【工具链】")
    print(f"  {r['tools']['ok']}/{r['tools']['total']} 个关键脚本就位")
    print()
    print("【能力卡】")
    print(f"  status = {r['cap_status'] or '（缺失）'}")
    print()
    if r["problems"]:
        print("【问题】")
        for p in r["problems"]:
            print(f"  - {p}")
    else:
        print("[OK] 全部通过")
    print()
    print(f"结论：{'ok' if r['ok'] else 'FAIL'}")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
