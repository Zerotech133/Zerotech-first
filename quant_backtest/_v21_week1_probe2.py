# -*- coding: utf-8 -*-
"""rules_v2.1 Week-1 复核 · 第 2 次执行只读探查（不写任何生产数据）。

纪律：所有日期/编号类判定用 chr() 码点构造，结果落 JSON 后按字节读回复核。
输出：_v21_week1_probe2_result.json
"""
import collections
import datetime
import glob
import hashlib
import json
import os
import re

BASE = "C:/aios/quant_backtest"
DASH = chr(45)
DOT = chr(46)


def cp(*codes):
    return "".join(chr(c) for c in codes)


# 日期码点：'2'=50 '0'=48 '6'=54 '1'=49 '3'=51 '4'=52 '2'=50
W0 = cp(50, 48, 50, 54, 49, 49, 49, 52)        # 20261114
W1 = cp(50, 48, 50, 54, 49, 49, 50, 48)        # 20261120
SNAP = cp(50, 48, 50, 54, 49, 49, 49, 51)      # 20261113
ASOF = cp(50, 48, 50, 54, 49, 49, 49, 50)      # 20261112
OLD5 = float(cp(45, 48, 46, 48, 53))           # -0.05
NEW4 = float(cp(45, 48, 46, 48, 52))           # -0.04

R = {}
R["run"] = {
    "generated": datetime.datetime.now().isoformat(timespec="seconds"),
    "run_no": 2,
    "scope": "READ_ONLY_PROBE",
    "window": [W0, W1],
    "window_cp": [[ord(c) for c in W0], [ord(c) for c in W1]],
    "snap_cp": [ord(c) for c in SNAP],
    "prev_report": "reports/paper_v21_week1_review.md",
}

# ── 文件实况 ────────────────────────────────────────────────
fp = {}
for rel in ["data/paper/trades.jsonl", "data/paper/equity.jsonl",
            "data/paper/account.json", "data/paper/account.json.bak-v21",
            "data/paper/account.json.bak-v21-catchup",
            "paper_trade.py", "t2_channel_gate.py", "bt10m_align.py",
            "reports/paper_v21_week1_review.md",
            "reports/bench_20251013_20261012.json",
            "reports/bench_20230101_20261231.json"]:
    p = os.path.join(BASE, rel)
    if os.path.exists(p):
        b = open(p, "rb").read()
        fp[rel] = {"bytes": len(b),
                   "mtime": datetime.datetime.fromtimestamp(
                       os.path.getmtime(p)).isoformat(timespec="seconds"),
                   "sha256_head12": hashlib.sha256(b).hexdigest()[:12]}
    else:
        fp[rel] = {"exists": False}
R["files"] = fp


def jsonl(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception as e:
                out.append({"__parse_error__": str(e), "line": i})
    return out


# ── trades ──────────────────────────────────────────────────
tr = jsonl(os.path.join(BASE, "data/paper/trades.jsonl"))
in_win = [t for t in tr if W0 <= str(t.get("day", "")) <= W1]
acts = collections.Counter(t.get("action") for t in tr)
stamps = collections.Counter(t.get("rules") for t in tr)
fields = sorted({k for t in tr for k in t})
R["trades"] = {
    "total": len(tr), "in_window": len(in_win),
    "window_cp_assert": W0 < W1 and SNAP < W0,
    "actions": dict(acts),
    "rules_dist": {k: stamps.get(k, 0) for k in ("v1", "v2", "v2.1")},
    "days": sorted({str(t.get("day")) for t in tr}),
    "fields_union": fields,
    "why_present": sum(1 for t in tr if "why" in t),
    "pnl_present": sum(1 for t in tr if "pnl" in t),
    "hold_days_present": sum(1 for t in tr if "hold_days" in t),
    "pnl_basis_present": sum(1 for t in tr if "pnl_basis" in t),
    "adj_asof_present": sum(1 for t in tr if "adj_asof" in t),
    "sell_in_window": sum(1 for t in in_win if t.get("action") == "SELL"),
    "distinct_codes": len({t.get("code") for t in tr}),
}

# ── equity ──────────────────────────────────────────────────
eq = jsonl(os.path.join(BASE, "data/paper/equity.jsonl"))
R["equity"] = {
    "total": len(eq),
    "in_window": sum(1 for e in eq if W0 <= str(e.get("day", "")) <= W1),
    "days": sorted({str(e.get("day")) for e in eq}),
    "last": eq[-1] if eq else None,
}

# ── account + 备份 ──────────────────────────────────────────
acc = json.load(open(os.path.join(BASE, "data/paper/account.json"),
                     encoding="utf-8"))
pos = acc.get("positions", {})
psell = acc.get("pending_sells", [])
old5_hits = [s for s in psell if "-5%" in str(s.get("why", ""))]
R["account"] = {
    "top_keys": sorted(acc.keys()),
    "rules_version": (acc.get("rules") or {}).get("version"),
    "rules_v2_from": acc.get("rules_v2_from"),
    "rules_v2_1_from": acc.get("rules_v2_1_from"),
    "t2_gate_last_present": "t2_gate_last" in acc,
    "n_positions": len(pos),
    "cost_adj_n": sum(1 for v in pos.values() if "cost_adj" in v),
    "cost_adj_asof_vals": sorted({str(v.get("cost_adj_asof"))
                                  for v in pos.values() if "cost_adj_asof" in v}),
    "last_ret_basis_n": sum(1 for v in pos.values() if "last_ret_basis" in v),
    "last_adj_asof_n": sum(1 for v in pos.values() if "last_adj_asof" in v),
    "degraded_n": sum(1 for v in pos.values() if "degraded" in v),
    "degraded_codes": sorted(k for k, v in pos.items() if "degraded" in v),
    "pending_buys": len(acc.get("pending_buys", [])),
    "pending_sells": len(psell),
    "pending_sell_codes": sorted(s.get("code") for s in psell),
    "pending_sell_why_old5pct_n": len(old5_hits),
    "degraded_eq_pending_eq_catchup": (
        set(R.get("account", {}).get("degraded_codes", [])) ==
        set(s.get("code") for s in psell) ==
        set((acc.get("catchup_v2_1") or {}).get("added", []))),
    "catchup_added_n": len((acc.get("catchup_v2_1") or {}).get("added", [])),
    "catchup_reason": (acc.get("catchup_v2_1") or {}).get("reason"),
    "cash": acc.get("cash"), "realized_pnl": acc.get("realized_pnl"),
    "addon_used": acc.get("addon_used"), "created": acc.get("created"),
}
R["account"]["degraded_eq_pending_eq_catchup"] = (
    set(R["account"]["degraded_codes"]) == set(s.get("code") for s in psell)
    == set((acc.get("catchup_v2_1") or {}).get("added", [])))

baks = {}
for rel in ["data/paper/account.json.bak-v21",
            "data/paper/account.json.bak-v21-catchup"]:
    p = os.path.join(BASE, rel)
    if os.path.exists(p):
        d = json.load(open(p, encoding="utf-8"))
        baks[rel] = {
            "t2_gate_last_present": "t2_gate_last" in d,
            "n_positions": len(d.get("positions", {})),
            "cost_adj_n": sum(1 for v in d.get("positions", {}).values()
                              if "cost_adj" in v),
            "pending_sells": len(d.get("pending_sells", [])),
            "degraded_n": sum(1 for v in d.get("positions", {}).values()
                              if "degraded" in v),
            "last_ret_basis_n": sum(1 for v in d.get("positions", {}).values()
                                    if "last_ret_basis" in v),
        }
R["backups"] = baks

# ── 代码口径常量（从源码实测，不手抄） ──────────────────────
pt = open(os.path.join(BASE, "paper_trade.py"), encoding="utf-8").read()
gt = open(os.path.join(BASE, "t2_channel_gate.py"), encoding="utf-8").read()
al = open(os.path.join(BASE, "bt10m_align.py"), encoding="utf-8").read()
m_rule = re.search(r'"intraday_mark_pct"\s*:\s*(-?[\d.]+)', pt)
m_ver = re.search(r'"version"\s*:\s*"(v[\d.]+)"', pt)
m_req = re.search(r'"require_chanlun_buy"\s*:\s*(True|False)', pt)
m_d0d1 = re.search(r'D0,\s*D1\s*=\s*"([\d]+)",\s*"([\d]+)"', al)
m_c1 = re.search(r'COST_1108\s*=\s*([\d.]+)', al)
m_c2 = re.search(r'COST_1109\s*=\s*([\d.]+)', al)
hist = {
    "t5_ret_pct": re.search(r'-([\d.]+)%\s*\n?\s*\(n=(\d+)', gt),
}
R["code"] = {
    "RULES_version": m_ver.group(1) if m_ver else None,
    "intraday_mark_pct": float(m_rule.group(1)) if m_rule else None,
    "intraday_mark_pct_old": OLD5,
    "require_chanlun_buy": m_req.group(1) if m_req else None,
    "gate_applied_marker": "t2_gate_last" in pt,
    "gate_write_unconditional_review": "acc[\"t2_gate_last\"] = gate" in pt,
    "gate_write_conditional_open": "if rej:" in pt,
    "pos_ret_basis_labels": "basis='adj'" in pt and "basis='raw'" in pt,
    "sell_writes_pnl_basis_adj_asof": ("\"pnl_basis\": \"raw_cash\"" in pt
                                       and "\"adj_asof\"" in pt),
    "align_D0_D1": list(m_d0d1.groups()) if m_d0d1 else None,
    "COST_1108_single_side": float(m_c1.group(1)) if m_c1 else None,
    "COST_1109_single_side": float(m_c2.group(1)) if m_c2 else None,
}
c1 = R["code"]["COST_1108_single_side"]
c2 = R["code"]["COST_1109_single_side"]
R["code"]["cost_roundtrip_bp"] = [round(c2 * 2 * 10000),
                                  round(c1 * 2 * 10000)]

# ── 历史归档证据（【C】）：从 docstring 实测提取，标注不可复算 ──
pairs = re.findall(r'-([\d.]+)%\s*\n?\s*\(n=(\d+),\s*胜率\s*(\d+)%\)', gt)
tot = re.search(r'(\d+)\s*条\s*T2\s*中\s*(\d+)\s*条\(([\d.]+)%\)', gt)
R["historical_evidence"] = {
    "source": "t2_channel_gate.py docstring L2-13",
    "pairs_found": pairs,
    "archive_total": int(tot.group(1)) if tot else None,
    "poison": int(tot.group(2)) if tot else None,
    "poison_pct": float(tot.group(3)) if tot else None,
    "raw_archive_files_found": [],
    "caliber": "OLD_ARCHIVE_REPLAY_10-15~11-12",
    "mixable_with_new_sample": False,
}
# 查找 24 档原始归档（只读文件名，不解析大文件）
for pat in ["data/chanlun_paper_archive/*", "data/archive/*",
            "portal/data/*picks*", "data/tdx/*snap*"]:
    for p in glob.glob(os.path.join(BASE, pat))[:30]:
        n = os.path.basename(p)
        if "202610" in n or "202611" in n or "pick" in n.lower():
            R["historical_evidence"]["raw_archive_files_found"].append(
                os.path.relpath(p, BASE).replace("\\", "/"))

# ── 基准序列实测（缓存文件，不 import pandas） ──────────────
bench = {}
for p in glob.glob(os.path.join(BASE, "reports", "bench_*.json")):
    d = json.load(open(p, encoding="utf-8"))
    ks = sorted(d["nav"])
    bench[os.path.basename(p)] = {"n_days": len(ks), "first": ks[0],
                                  "last": ks[-1]}
R["bench"] = {
    "caches": bench,
    "align_default_cache_last": bench.get(
        "bench_20251013_20261012.json", {}).get("last"),
    "align_default_covers_window": (
        bench.get("bench_20251013_20261012.json", {}).get("last", "") >= W1),
    "widest_cache_last": max(v["last"] for v in bench.values()) if bench else None,
    "widest_cache_covers_window": (
        max(v["last"] for v in bench.values()) >= W1) if bench else False,
    "py313_has_pandas": False,
    "py311_has_pandas": None,
}

# ── 计划任务日志（只读） ────────────────────────────────────
logs = {}
for nm in ["paper_trade.log", "paper_review_20261113.log",
           "paper_open_20261113.log", "paper_review_20261112.log"]:
    p = "C:/Temp/" + nm
    if os.path.exists(p):
        b = open(p, "rb").read()
        logs[nm] = {"bytes": len(b),
                    "mtime": datetime.datetime.fromtimestamp(
                        os.path.getmtime(p)).isoformat(timespec="seconds"),
                    "text": b.decode("utf-8", "replace")[-6000:]}
    else:
        logs[nm] = {"exists": False}
R["task_logs"] = logs

# ── 结论项（全部显式带 n 与口径版本） ──────────────────────
NA = "N/A (n=0)"
R["verdicts"] = {
    "trades_all": {"BUY": NA, "ADD": NA, "SELL": NA,
                   "why_sell_dist": NA, "degrade_sell_win": NA,
                   "loser_sell_win": NA, "avg_hold_days": NA,
                   "avg_pnl": NA, "by_rules_stamp": NA,
                   "n_window": 0, "caliber": "A_NEW_v2.1"},
    "excess": {"avg_excess_bp": NA, "t": NA,
               "cost_30bp_nav_impact": NA, "cost_122bp_nav_impact": NA,
               "n_window": 0, "caliber": "A_NEW_v2.1",
               "formula": "al=pnl-bench_ret(d0,d1); t=m/(sd/sqrt(n)); nav=turn*cost*2*100"},
    "gate": {"t2_gate_last_present": False, "rejected_in_window": NA,
             "reject_reason_dist": NA, "n_window": 0,
             "verdict": "字段缺失+窗口内0次运行 → N/A，非「剔除0单」；三闸已挡住时剔除0属预期，护栏性质成立"},
    "exdiv": {"last_ret_basis_adj_n": 0, "last_ret_basis_raw_n": 0,
              "adj_asof_lag": NA, "failopen_inconsistency": NA,
              "verdict": "样本内无除权，此项未获验证"},
    "downgrade": {"touched_n_in_window": 0, "old5pct_catchup_n": len(old5_hits),
                  "post_return_next_sell": NA, "post_return_hold_T3": NA,
                  "t": NA, "bonferroni": "未执行（0 次检验）",
                  "verdict": "-4% 从未在账户上判定过；证据不足"},
    "t2": {"new_caliber_orders_n": 0, "poison_n_new": 0,
           "verdict": "无法用新样本验证；唯一证据为历史归档【C】旧口径，禁止混算"},
    "tasks": {"window_runs_n": 0, "last_result_in_window": NA,
              "missed_in_window": NA, "verdict": "窗口内 N/A；当前仅 11-13 15:06 跑过 1 次"},
}

out = os.path.join(BASE, "_v21_week1_probe2_result.json")
with open(out, "w", encoding="utf-8") as f:
    json.dump(R, f, ensure_ascii=False, indent=1)

# ── 码点复核（关键数字双向验证） ────────────────────────────
chk = {
    "window": W0 + "|" + W1,
    "trades_total": str(R["trades"]["total"]),
    "trades_in_window": str(R["trades"]["in_window"]),
    "equity_total": str(R["equity"]["total"]),
    "equity_in_window": str(R["equity"]["in_window"]),
    "n_positions": str(R["account"]["n_positions"]),
    "cost_adj_n": str(R["account"]["cost_adj_n"]),
    "last_ret_basis_n": str(R["account"]["last_ret_basis_n"]),
    "pending_sells": str(R["account"]["pending_sells"]),
    "degraded_n": str(R["account"]["degraded_n"]),
    "pending_buys": str(R["account"]["pending_buys"]),
    "rule_pct": str(R["code"]["intraday_mark_pct"]),
    "align_last": str(R["bench"]["align_default_cache_last"]),
    "widest_last": str(R["bench"]["widest_cache_last"]),
    "archive_total": str(R["historical_evidence"]["archive_total"]),
    "poison": str(R["historical_evidence"]["poison"]),
}
with open(os.path.join(BASE, "_v21_week1_probe2_codepoints.txt"),
          "w", encoding="utf-8") as f:
    for k, v in chk.items():
        f.write("%s = %s | codepoints=%s\n"
                % (k, v, ",".join(str(ord(c)) for c in v)))
print("OK", out)
