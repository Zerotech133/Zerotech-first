# -*- coding: utf-8 -*-
"""只读探查：rules_v2.1 一周复核的数据可用性审计。不写任何生产数据文件。"""
import os, json, collections

ROOT = "C:/aios/quant_backtest"
PAPER = os.path.join(ROOT, "data", "paper")
OUT = os.path.join(ROOT, "_v21_week1_probe_result.json")

def cps(s):
    return [ord(c) for c in s]

def d(*codes):
    return ''.join(chr(c) for c in codes)

# 目标窗口/当日：全部用码点构造，避免日期字面量在传输通道被串味
WIN_START = d(50, 48, 50, 54, 49, 49, 49, 52)   # 20261114
WIN_END = d(50, 48, 50, 54, 49, 49, 50, 48)     # 20261120
TODAY = d(50, 48, 50, 54, 49, 49, 49, 51)       # 20261113

R = {}

R["codepoint_selfcheck"] = {
    "WIN_START": cps(WIN_START), "WIN_END": cps(WIN_END), "TODAY": cps(TODAY),
}
R["window_ascii_ok"] = (len(WIN_START) == 8 and WIN_START < WIN_END)

# ---------- trades.jsonl ----------
tp = os.path.join(PAPER, "trades.jsonl")
rows = []
with open(tp, "r", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if line:
            rows.append(json.loads(line))

days = [r.get("day", "") for r in rows]
inwin = [r for r in rows if WIN_START <= r.get("day", "") <= WIN_END]
t = {
    "n_rows": len(rows),
    "day_codepoints": sorted(set(tuple(cps(x)) for x in days)),
    "day_min": min(days) if days else None,
    "day_max": max(days) if days else None,
    "rows_in_target_window": len(inwin),
    "target_window_has_data_flag": "NONZERO" if inwin else "ZERO",
    "action_dist": dict(collections.Counter(r.get("action") for r in rows)),
    "rules_stamp_dist": dict(collections.Counter(r.get("rules") for r in rows)),
    "keys_union": sorted(set().union(*[set(r.keys()) for r in rows])) if rows else [],
    "field_counts": {},
}
for k in ["why", "pnl_basis", "adj_asof", "last_ret_basis", "cost_adj",
          "signal", "tier", "sources", "pnl", "ret", "hold_days"]:
    t["field_counts"][k] = sum(1 for r in rows if k in r)
R["trades"] = t

# ---------- equity.jsonl ----------
ep = os.path.join(PAPER, "equity.jsonl")
eq = []
with open(ep, "r", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if line:
            eq.append(json.loads(line))
eqdays = [r.get("day", "") for r in eq]
R["equity"] = {
    "n_rows": len(eq),
    "day_codepoints": sorted(set(tuple(cps(x)) for x in eqdays)),
    "day_min": min(eqdays) if eqdays else None,
    "day_max": max(eqdays) if eqdays else None,
    "rows_in_target_window": sum(1 for r in eq if WIN_START <= r.get("day", "") <= WIN_END),
    "last_nav": eq[-1].get("nav") if eq else None,
    "last_realized_pnl": eq[-1].get("realized_pnl") if eq else None,
}

# ---------- account.json ----------
ap = os.path.join(PAPER, "account.json")
with open(ap, "r", encoding="utf-8") as f:
    acc = json.load(f)
pos = acc.get("positions", {})
ps = acc.get("pending_sells", [])
pb = acc.get("pending_buys", [])
a = {
    "top_level_keys": sorted(acc.keys()),
    "t2_gate_last_present": "t2_gate_last" in acc,
    "rules_version": acc.get("rules", {}).get("version"),
    "intraday_mark_pct_in_rules": acc.get("rules", {}).get("intraday_mark_pct", "__ABSENT__"),
    "rules_v2_from_codepoints": cps(acc.get("rules_v2_from", "") or ""),
    "rules_v2_1_from_codepoints": cps(acc.get("rules_v2_1_from", "") or ""),
    "n_positions": len(pos),
    "pos_with_cost_adj": sum(1 for v in pos.values() if "cost_adj" in v),
    "pos_with_cost_adj_asof": sum(1 for v in pos.values() if "cost_adj_asof" in v),
    "pos_cost_adj_asof_codepoints": {k: cps(v.get("cost_adj_asof", "")) for k, v in pos.items()},
    "pos_with_degraded": sum(1 for v in pos.values() if "degraded" in v),
    "pos_degraded_codepoints": {k: cps(str(v["degraded"])) for k, v in pos.items() if "degraded" in v},
    "pos_with_last_ret_basis": sum(1 for v in pos.values() if "last_ret_basis" in v),
    "n_pending_sells": len(ps),
    "pending_sell_whys": [x.get("why", "") for x in ps],
    "n_pending_buys": len(pb),
    "pending_buy_source_kinds": sorted(set(
        src.get("s") for x in pb for src in x.get("sources", []) if isinstance(src, dict)
    )),
    "realized_pnl": acc.get("realized_pnl"),
    "addon_used": acc.get("addon_used"),
    "catchup_v2_1": acc.get("catchup_v2_1"),
}
R["account"] = a

# ---------- 备份文件对比（只读） ----------
baks = {}
for name in ["account.json.bak-v21", "account.json.bak-v21-catchup"]:
    p = os.path.join(PAPER, name)
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            b = json.load(f)
        baks[name] = {
            "t2_gate_last_present": "t2_gate_last" in b,
            "rules_version": b.get("rules", {}).get("version"),
            "n_pending_sells": len(b.get("pending_sells", [])),
            "n_positions": len(b.get("positions", {})),
            "pos_with_cost_adj": sum(1 for v in b.get("positions", {}).values() if "cost_adj" in v),
        }
R["backups"] = baks

R["files"] = {}
for name in ["trades.jsonl", "equity.jsonl", "account.json",
             "account.json.bak-v21", "account.json.bak-v21-catchup"]:
    p = os.path.join(PAPER, name)
    if os.path.exists(p):
        st = os.stat(p)
        R["files"][name] = {"size": st.st_size, "mtime_epoch": int(st.st_mtime)}

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(R, f, ensure_ascii=False, indent=1)

print("PROBE_DONE")
print("trades n_rows =", t["n_rows"], "target_window_flag =", t["target_window_has_data_flag"])
print("equity n_rows =", len(eq))
print("t2_gate_last_present =", a["t2_gate_last_present"])
print("SELL count =", t["action_dist"].get("SELL", 0), "ADD count =", t["action_dist"].get("ADD", 0))
print("result written to", OUT)
