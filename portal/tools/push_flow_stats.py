# -*- coding: utf-8 -*-
"""T77：push_flow 成功率统计（原始口径 / 排除重投 / 排除 selftest 三档并列）。

为什么不改 push_flow.jsonl
  它是投递证据账，改它等于篡改历史。这里只在**统计口径**上做过滤：
    · 原始口径      ：全部行
    · 排除重投      ：去掉 kind=dead_letter_redelivery
    · 排除重投+selftest：再去掉 target 命中 policy.selftest_targets / blacklist 的行

用法
  python push_flow_stats.py                 # 全量 + 最近 7 天
  python push_flow_stats.py --days 3 --json
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORTAL = HERE.parent
FLOW = PORTAL / "work" / "push_flow.jsonl"

sys.path.insert(0, str(PORTAL))
try:
    import redeliver_policy as policy  # noqa: E402
except Exception:  # noqa: BLE001
    policy = None

REDELIVERY_KIND = "dead_letter_redelivery"
# D-20261127-001：闸拦 skip 行 kind 带后缀（dead_letter_redelivery|skip:<reason>），
# 前缀匹配一并排除——CAP 拦截不是真实发送，不进成功率口径
REDELIVERY_PREFIX = REDELIVERY_KIND + "|"


def _selftest_patterns():
    if policy is None:
        return ["ou_deadpayload_selftest_w41"], "selftest"
    pol = policy.load_policy()
    pats = list(pol.get("selftest_targets") or []) + list(pol.get("blacklist") or [])
    return pats, str(pol.get("selftest_marker") or "")


def _is_excluded(target, pats, marker):
    t = str(target or "")
    for p in pats:
        if p and (t == p or t.startswith(p)):
            return True
    return bool(marker) and marker in t


def _rate(ok, total):
    return round(ok * 100.0 / total, 2) if total else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7, help="最近 N 天明细")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--flow", default=str(FLOW))
    args = ap.parse_args(argv)

    pats, marker = _selftest_patterns()
    raw = collections.Counter()
    nored = collections.Counter()
    clean = collections.Counter()
    per_day = collections.defaultdict(lambda: {"raw": [0, 0], "nored": [0, 0], "clean": [0, 0]})
    kinds = collections.Counter()
    excl_targets = collections.Counter()

    with open(args.flow, encoding="utf-8", errors="replace") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            ok = bool(r.get("ok"))
            kind = str(r.get("kind") or "")
            tgt = str(r.get("target") or "")
            day = str(r.get("ts") or "")[:10]
            kinds[kind] += 1

            raw["total"] += 1
            raw["ok"] += 1 if ok else 0
            per_day[day]["raw"][0] += 1
            per_day[day]["raw"][1] += 1 if ok else 0

            if kind == REDELIVERY_KIND or kind.startswith(REDELIVERY_PREFIX):
                continue
            nored["total"] += 1
            nored["ok"] += 1 if ok else 0
            per_day[day]["nored"][0] += 1
            per_day[day]["nored"][1] += 1 if ok else 0

            if _is_excluded(tgt, pats, marker):
                excl_targets[tgt] += 1
                continue
            clean["total"] += 1
            clean["ok"] += 1 if ok else 0
            per_day[day]["clean"][0] += 1
            per_day[day]["clean"][1] += 1 if ok else 0

    out = {
        "flow": args.flow,
        "excluded_patterns": {"targets": pats, "marker": marker},
        "raw": {"total": raw["total"], "ok": raw["ok"],
                "success_rate_pct": _rate(raw["ok"], raw["total"])},
        "exclude_redelivery": {"total": nored["total"], "ok": nored["ok"],
                               "success_rate_pct": _rate(nored["ok"], nored["total"]),
                               "redelivery_rows": raw["total"] - nored["total"],
                               "redelivery_share_pct": _rate(raw["total"] - nored["total"],
                                                             raw["total"])},
        "exclude_redelivery_and_selftest": {
            "total": clean["total"], "ok": clean["ok"],
            "success_rate_pct": _rate(clean["ok"], clean["total"]),
            "excluded_selftest_rows": sum(excl_targets.values()),
            "excluded_targets": excl_targets.most_common(5)},
        "kinds_top": kinds.most_common(10),
        "recent_days": {},
    }
    for d in sorted(per_day)[-args.days:]:
        v = per_day[d]
        out["recent_days"][d] = {
            "raw": {"n": v["raw"][0], "ok": v["raw"][1], "rate": _rate(v["raw"][1], v["raw"][0])},
            "nored": {"n": v["nored"][0], "ok": v["nored"][1],
                      "rate": _rate(v["nored"][1], v["nored"][0])},
            "clean": {"n": v["clean"][0], "ok": v["clean"][1],
                      "rate": _rate(v["clean"][1], v["clean"][0])},
        }

    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0

    print("=== push_flow 成功率三档对照（%s）===" % os.path.basename(args.flow))
    print("  ｜口径                    ｜  总行数 ｜ 成功 ｜ 成功率")
    for label, key in (("原始（全部行）", "raw"),
                       ("排除重投", "exclude_redelivery"),
                       ("排除重投+selftest", "exclude_redelivery_and_selftest")):
        d = out[key]
        print("  ｜%-24s｜%8d ｜%5d ｜ %s"
              % (label, d["total"], d["ok"],
                 ("%.2f%%" % d["success_rate_pct"]) if d["success_rate_pct"] is not None else "-"))
    print("\n  重投流水 = %d 行（占 %.1f%%）；被排除的 selftest/黑名单行 = %d"
          % (out["exclude_redelivery"]["redelivery_rows"],
             out["exclude_redelivery"]["redelivery_share_pct"] or 0,
             out["exclude_redelivery_and_selftest"]["excluded_selftest_rows"]))
    print("\n=== 最近 %d 天 ===" % args.days)
    print("  ｜日期       ｜ 原始       ｜ 排除重投   ｜ 排除重投+selftest")
    for d, v in out["recent_days"].items():
        def fmt(x):
            return "%5d/%-5s" % (x["n"], ("%.1f%%" % x["rate"]) if x["rate"] is not None else "-")
        print("  ｜%s｜ %s ｜ %s ｜ %s" % (d, fmt(v["raw"]), fmt(v["nored"]), fmt(v["clean"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
