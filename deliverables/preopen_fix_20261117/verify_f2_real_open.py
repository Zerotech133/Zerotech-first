"""F2 real-write acceptance: run actual cmd_open() against an isolated PAPER_DIR.

Project rule: "when a patch changes field construction inside main(), acceptance
MUST include one real on-disk round trip; pytest/green tests are not enough."

A/B:
  OLD = backup/paper_trade.py.bak_20261117  -> expect 0 retained orders (bug)
  NEW = live C:/aios/quant_backtest/paper_trade.py -> expect 6 retained

All module-level paths are redirected into the sandbox before cmd_open runs.
No production file is written by this script.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys

QB = "C:/aios/quant_backtest"
FIX = "C:/aios/deliverables/preopen_fix_20261117"
SANDBOX = FIX + "/sandbox"
OLD_SRC = FIX + "/backup/paper_trade.py.bak_20261117"
NEW_SRC = QB + "/paper_trade.py"

sys.path.insert(0, QB)


def _s(*codes):
    return "".join(chr(c) for c in codes)


DAY = _s(50, 48, 50, 54, 49, 49, 49, 55)          # 20261117
DT = _s(48, 57, 58, 51, 53)                        # 09:35
BASIS = _s(50, 48, 50, 54, 49, 49, 49, 54)        # 20261116
CODES = [
    _s(48, 48, 48, 48, 49, 49, 46, 83, 90),       # 000011.SZ
    _s(48, 48, 50, 51, 52, 51, 46, 83, 90),       # 002343.SZ
    _s(48, 48, 48, 53, 54, 48, 46, 83, 90),       # 000560.SZ
    _s(48, 48, 48, 55, 54, 56, 46, 83, 90),       # 000768.SZ
    _s(48, 48, 50, 50, 50, 56, 46, 83, 90),       # 002228.SZ
    _s(48, 48, 50, 52, 52, 51, 46, 83, 90),       # 002443.SZ
]


def load_module(tag, path):
    # Backup file has a .bak_YYYYMMDD suffix, so spec_from_file_location
    # cannot infer a loader. Use an explicit SourceFileLoader instead.
    from importlib.machinery import SourceFileLoader
    name = "pt_" + tag
    spec = importlib.util.spec_from_loader(name, SourceFileLoader(name, path))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def make_account():
    return {
        "created": DAY,
        "rules": {"version": "v2.3"},
        "cash": 7000000.0,
        "positions": {},
        "realized_pnl": 0.0,
        "addon_used": 0.0,
        "pending_buys": [
            {"code": c, "name": "n" + c, "tier": "T2",
             "sources": [{"s": "chanlun", "tag": "3", "dt": None}],
             "list_generated_at": "2026-11-16 18:20:09",
             "list_basis_date": BASIS,
             "list_basis_source": "trade_basis"}
            for c in CODES
        ],
        "pending_sells": [],
        "pending_buys_meta": {"generated_at": "2026-11-16 18:20:09",
                             "basis_date": BASIS,
                             "basis_source": "trade_basis",
                             "trade_basis": "2026-11-16",
                             "risk_gate": {"weak_day": True},
                             "built_for_day": BASIS,
                             "n_orders": 6},
    }


def run_case(tag, module):
    d = os.path.join(SANDBOX, tag)
    # No rmtree: the sandbox guard blocks bulk deletion, and overwriting
    # the two fixture files below is enough for a clean A/B.
    os.makedirs(d, exist_ok=True)
    acc_path = os.path.join(d, "account.json")
    trades_path = os.path.join(d, "trades.jsonl")
    with open(acc_path, "w", encoding="utf-8") as f:
        json.dump(make_account(), f, ensure_ascii=False, indent=1)
    with open(trades_path, "w", encoding="utf-8") as f:
        f.write("")

    # Isolate EVERY production path before calling cmd_open.
    module.ACC = acc_path
    module.TRADES = trades_path
    module.MINUTE_ROOT = os.path.join(d, "minutes")
    module.load_suppression = lambda day: None
    module._load_live_picks = lambda: {}
    module.resolve_visible_prices = lambda codes, day, decision_time: {}
    module.adj_factors = lambda codes, day: {}
    module.gate_t2 = lambda t2: (t2, [])
    module.has_chanlun_buy = lambda b: True
    # Old module's HERE points at backup/, so its calendar parquet is missing.
    # Stub it in BOTH modules to keep the A/B strictly comparable.
    module.is_trading_day = lambda d: (True, "stub")

    buf = io.StringIO()
    err = None
    try:
        with contextlib.redirect_stdout(buf):
            rc = module.cmd_open(day=DAY, decision_time=DT)
    except Exception as e:
        rc = None
        err = repr(e)

    with open(acc_path, encoding="utf-8") as f:
        acc = json.load(f)
    trades = []
    with open(trades_path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                trades.append(json.loads(line))
    out = buf.getvalue()
    return {
        "tag": tag,
        "rc": rc,
        "error": err,
        "pending_buys_after": len(acc.get("pending_buys") or []),
        "pending_codes": [b.get("code") for b in (acc.get("pending_buys") or [])],
        "trade_rows": len(trades),
        "buy_rows": sum(1 for t in trades if t.get("action") == "BUY"),
        "fail_loud_printed": "FAIL-LOUD" in out,
        "stdout_tail": out.strip().splitlines()[-3:],
        "account_path": acc_path,
    }


def main():
    os.makedirs(SANDBOX, exist_ok=True)
    old = load_module("old", OLD_SRC)
    new = load_module("new", NEW_SRC)
    a = run_case("old", old)
    b = run_case("new", new)

    checks = {
        "old_drops_all_six": a["pending_buys_after"] == 0,
        "new_keeps_all_six": b["pending_buys_after"] == 6,
        "new_pending_codes_intact": b["pending_codes"] == CODES,
        "no_trade_written": a["buy_rows"] == 0 and b["buy_rows"] == 0,
        "new_fail_loud_printed": b["fail_loud_printed"] is True,
        "old_no_fail_loud": a["fail_loud_printed"] is False,
        # cmd_open() has no explicit return on the normal path; the ps1
        # wrapper uses $LASTEXITCODE (process code), not this return value.
        "both_rc_ok": a["rc"] in (None, 0) and b["rc"] in (None, 0),
        "no_exception": a["error"] is None and b["error"] is None,
    }
    result = {"all_ok": all(checks.values()), "checks": checks,
              "old": a, "new": b}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
