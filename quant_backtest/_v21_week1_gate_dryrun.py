# -*- coding: utf-8 -*-
"""只读离线仿真（DRY-RUN）：不对任何生产文件写入。
目的：核对 11-13 v1 快照中的挂单/成交票在 t2_channel_gate 口径下的覆盖情况。
严格声明：这不是闸门的实际运行记录，不能替代 account.json 的 t2_gate_last。
"""
import os, json, sys

ROOT = "C:/aios/quant_backtest"
sys.path.insert(0, ROOT)
from t2_channel_gate import gate_t2, gate_report, has_chanlun_buy  # noqa: E402

ACC = os.path.join(ROOT, "data", "paper", "account.json")
TRD = os.path.join(ROOT, "data", "paper", "trades.jsonl")
OUT = os.path.join(ROOT, "_v21_week1_gate_dryrun_result.json")

acc = json.load(open(ACC, encoding="utf-8"))
trades = [json.loads(l) for l in open(TRD, encoding="utf-8") if l.strip()]

res = {"scope": "OFFLINE_DRYRUN_ONLY__NOT_A_RUNTIME_RECORD",
       "snapshot_day_codepoints": [50, 48, 50, 54, 49, 49, 49, 51],
       "snapshot_rules_stamp": acc.get("rules", {}).get("version")}

# 1) 待买挂单
pb = acc.get("pending_buys", [])
kept, rej = gate_t2(pb)
res["pending_buys"] = {
    "n": len(pb),
    "with_chanlun_buy": sum(1 for x in pb if has_chanlun_buy(x)),
    "gate_kept": len(kept), "gate_rejected": len(rej),
    "gate_report": gate_report(kept, rej),
}

# 2) 已成交 BUY（用 signal.sources 还原成 gate 输入）
bought = []
for t in trades:
    if t.get("action") == "BUY":
        sig = t.get("signal") or {}
        bought.append({"code": t.get("code"), "name": t.get("name"),
                       "tier": sig.get("tier"), "sources": sig.get("sources") or []})
kept2, rej2 = gate_t2(bought)
res["executed_buys"] = {
    "n": len(bought),
    "with_chanlun_buy": sum(1 for x in bought if has_chanlun_buy(x)),
    "gate_kept": len(kept2), "gate_rejected": len(rej2),
    "gate_report": gate_report(kept2, rej2),
}

# 3) 降级票与补单是否一致
deg = sorted(k for k, v in acc.get("positions", {}).items() if "degraded" in v)
ps = sorted(x.get("code") for x in acc.get("pending_sells", []))
cu = sorted((acc.get("catchup_v2_1") or {}).get("added", []))
res["degrade_consistency"] = {
    "degraded_positions": deg, "pending_sells": ps, "catchup_added": cu,
    "all_equal": deg == ps == cu,
    "pending_sell_why_old_5pct_marker": all(
        "-5%" in (x.get("why") or "") for x in acc.get("pending_sells", [])),
}

json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("DRYRUN_DONE  pending_buys n=%d kept=%d rejected=%d | executed_buys n=%d kept=%d rejected=%d"
      % (len(pb), len(kept), len(rej), len(bought), len(kept2), len(rej2)))
print("degrade/pending/catchup equal =", res["degrade_consistency"]["all_equal"])
