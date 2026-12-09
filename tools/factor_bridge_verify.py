#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""I1/I2 验收校验器（实例一接线 · 验收段）

按接线设计 §五 的五条判据里，**当前段能验的三条**做机检：
V1 触发不漏 / V2 关联集不缺项不静默 / V4 归因缺口显式化。

V3（评级可复算）与 V5（回灌可独立复算）分别属于 I3、I4 段，**此处不冒充**——
没有产出就没有可验的东西，这是 fail-visible，不是遗漏。

## 判据原文

- **V1 触发不漏**：当日台账新增 `(batch,src,ts_code)` 数 = 触发数；差额必须为 0 且可解释。
- **V2 关联集不缺项不静默**：每条 relset 的 missing 数组存在；非空必须列出**具体槽位名**。
- **V4 归因缺口显式化**：`picked_by` 为空的样本 100% 带 `attribution_status=missing`，
  无一例被推测填充。

## 用法

    python tools/factor_bridge_verify.py --batch 20261208
"""
from __future__ import annotations

import argparse
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)
if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import factor_bridge_i1 as i1  # noqa: E402

TRIG_DIR = os.path.join(REPO, "data", "factor_bridge", "triggers")
RELSET_DIR = os.path.join(REPO, "data", "factor_bridge", "relset")

KNOWN_SLOTS = {"industry", "theme_snapshot", "kg_snapshot", "batch_cluster"}

# 产物里的槽位键 → missing 数组里记的槽位名。
# 这两个命名空间必须对齐，否则会把"已上报缺失"误判成"静默未报"（真实踩过：
# 产物 missing=['kg_snapshot'] 正确，但校验拿 'kg_relations' 去查 → 误报 7 条静默）。
SLOT_OF = {
    "industry": "industry",
    "themes": "theme_snapshot",
    "kg_relations": "kg_snapshot",
}


def _read_jsonl(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def check(batch: str, ledger: str = i1.LEDGER) -> dict:
    res = {"batch": batch, "checks": [], "ok": True}

    def add(cid, name, passed, detail):
        res["checks"].append({"id": cid, "name": name, "pass": bool(passed), "detail": detail})
        if not passed:
            res["ok"] = False

    tpath = os.path.join(TRIG_DIR, "trigger_%s.jsonl" % batch)
    if not os.path.exists(tpath):
        add("V0", "触发文件存在", False, "缺 %s（先跑 I1）" % tpath)
        return res
    triggers = _read_jsonl(tpath)

    # ── V1 触发不漏 ─────────────────────────────────────────
    final, stats = i1.load_ledger_final_states(ledger)
    expect = {}
    for (b, src, code), d in final.items():
        if b != batch:
            continue
        if str(d.get("exec")) not in i1.TRIGGERED_EXEC:
            continue
        expect[(b, src, code)] = d
    got = {(t.get("batch"), t.get("src"), t.get("ts_code")) for t in triggers}
    missing = sorted(set(expect) - got)
    extra = sorted(got - set(expect))
    add("V1", "触发不漏",
        not missing and not extra,
        "台账应触发 %d / 实触发 %d / 漏 %d / 多 %d（台账该批原始行 %d，含状态更新）"
        % (len(expect), len(got), len(missing), len(extra), stats.get(batch, {}).get("rows", 0)))
    if missing:
        res.setdefault("detail", {})["missing_triggers"] = missing[:20]
    if extra:
        res.setdefault("detail", {})["extra_triggers"] = extra[:20]

    # ── V2 关联集不缺项不静默 ───────────────────────────────
    rpaths = [os.path.join(RELSET_DIR, f) for f in os.listdir(RELSET_DIR)
              if f.startswith("relset_%s_" % batch) and f.endswith(".json")] \
        if os.path.isdir(RELSET_DIR) else []
    rels = []
    for p in sorted(rpaths):
        with open(p, encoding="utf-8") as fh:
            rels.append(json.load(fh))
    no_field, bad_slot, silent = [], [], []
    for r in rels:
        if "missing" not in r or "degraded" not in r:
            no_field.append(r.get("ts_code"))
            continue
        for m in r["missing"]:
            if m not in KNOWN_SLOTS:
                bad_slot.append((r.get("ts_code"), m))
        # 有槽位没数据却没有进 missing → 静默
        for key, slot_name in SLOT_OF.items():
            v = r.get(key) or {}
            st = v.get("status")
            if st in ("missing", None) and slot_name not in r["missing"]:
                silent.append((r.get("ts_code"), slot_name, st))
    add("V2", "关联集不缺项不静默",
        not no_field and not bad_slot and not silent,
        "关联集 %d 份 / 缺字段 %d / 非法槽位名 %d / 静默未报 %d"
        % (len(rels), len(no_field), len(bad_slot), len(silent)))
    if bad_slot:
        res.setdefault("detail", {})["bad_slot_names"] = bad_slot[:10]
    if silent:
        res.setdefault("detail", {})["silent_slots"] = silent[:10]

    # ── V4 归因缺口显式化 ─────────────────────────────────
    bad_attr = []
    for t in triggers:
        has_by = bool(t.get("picked_by"))
        st = t.get("attribution_status")
        if has_by and st != "attributed":
            bad_attr.append((t.get("ts_code"), "有归因却未标 attributed", st))
        if (not has_by) and st != "missing":
            bad_attr.append((t.get("ts_code"), "无归因却未标 missing", st))
        if (not has_by) and t.get("factor_stages"):
            bad_attr.append((t.get("ts_code"), "无归因却有 factor_stages（疑似推测填充）",
                             t.get("factor_stages")))
    n_miss = sum(1 for t in triggers if t.get("attribution_status") == "missing")
    add("V4", "归因缺口显式化",
        not bad_attr,
        "触发 %d 条，其中归因缺失 %d 条（%.1f%%）；违规 %d"
        % (len(triggers), n_miss,
           (n_miss / len(triggers) * 100) if triggers else 0.0, len(bad_attr)))
    if bad_attr:
        res.setdefault("detail", {})["attr_violations"] = bad_attr[:10]

    # ── 附加：触发与关联集条数一致 ─────────────────────────
    add("V2b", "触发与关联集一一对应",
        len(triggers) == len(rels),
        "触发 %d 条 / 关联集 %d 份" % (len(triggers), len(rels)))

    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="I1/I2 验收校验")
    ap.add_argument("--batch", action="append", default=[], required=True)
    ap.add_argument("--ledger", default=i1.LEDGER)
    args = ap.parse_args(argv)

    allok = True
    for batch in args.batch:
        res = check(batch, args.ledger)
        print("=" * 68)
        print("批次 %s  结论：%s" % (batch, "PASS" if res["ok"] else "FAIL"))
        for c in res["checks"]:
            print("  [%s] %-12s %-16s %s"
                  % ("PASS" if c["pass"] else "FAIL", c["id"], c["name"], c["detail"]))
        if res.get("detail"):
            print("  明细：%s" % json.dumps(res["detail"], ensure_ascii=False)[:600])
        allok = allok and res["ok"]
    print("=" * 68)
    print("总判定：%s" % ("PASS" if allok else "FAIL"))
    return 0 if allok else 1


if __name__ == "__main__":
    raise SystemExit(main())
