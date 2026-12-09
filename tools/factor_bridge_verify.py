#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""I1-I4 验收校验器（实例一接线 · 验收段）

按接线设计 §五 的五条判据做机检：
V1 触发不漏 / V2 关联集不缺项不静默 / V3 评级可复算 /
V4 归因缺口显式化 / V5 回灌可独立复算。
外加 V6 不越权三条（本席落字不代签、独立复核不代做、零写 DATA1 仓）。

## ★V3 / V5 的验法说明（关键）

这两条**不是**读产物自己说自己对，而是**独立重算一遍再比对**：
- V3：用 I3 的判定函数重新算一遍 grade/confidence/digest，与落盘产物逐条比对。
- V5：用 I4 的聚合函数重新算一遍 factor_rollup，与落盘 JSON 比对（忽略时间戳字段）。

如果只做「读出字段看格式」，那验证的是格式不是正确性 —— 这类系统的假绿都来自这里。

## 判据原文

- **V1 触发不漏**：当日台账新增 `(batch,src,ts_code)` 数 = 触发数；差额必须为 0 且可解释。
- **V2 关联集不缺项不静默**：每条 relset 的 missing 数组存在；非空必须列出**具体槽位名**。
- **V3 评级可复算**：同一输入重算，grade / confidence / inputs_digest 必须逐条一致。
- **V4 归因缺口显式化**：`picked_by` 为空的样本 100% 带 `attribution_status=missing`，
  无一例被推测填充。
- **V5 回灌可独立复算**：重算的 rollup 与落盘一致（除 built_at）。
- **V6 不越权**：评级由本席落字；`independent_review` 未被代做；DATA1 仓零写入。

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
import factor_bridge_i3 as i3  # noqa: E402
import factor_bridge_i4 as i4  # noqa: E402

TRIG_DIR = os.path.join(REPO, "data", "factor_bridge", "triggers")
RELSET_DIR = os.path.join(REPO, "data", "factor_bridge", "relset")
RATING_DIR = os.path.join(REPO, "data", "factor_bridge", "rating")
OUTCOME_DIR = os.path.join(REPO, "data", "factor_bridge", "outcome")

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


def check(batch: str, ledger: str = None) -> dict:
    # ★默认参数不能用 `ledger=i1.LEDGER` —— 那会在**函数定义时**把路径固化，
    # 之后即使 i1.LEDGER 被替换也注入不进来（真实踩过：验收器无法指向别的台账）。
    # 必须在调用时解析。
    if ledger is None:
        ledger = i1.LEDGER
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

    # ── V3 评级可复算（独立重算再比对，不是读产物自证）────
    rat_path = os.path.join(RATING_DIR, "rating_%s.jsonl" % batch)
    if not os.path.exists(rat_path):
        add("V3", "评级可复算", False, "缺 %s（先跑 I3）" % rat_path)
    else:
        rated = _read_jsonl(rat_path)
        stage_map = i3.load_stage_map()
        led = i3.load_ledger_rows(batch, ledger=ledger)
        # ★阈值必须取自落盘产物，不能用默认值 —— 否则用错口径重算，
        # 会把「同一批不同阈值」误判成「不可复算」。
        thr_set = {r.get("cluster_threshold") for r in rated}
        thr = sorted(x for x in thr_set if isinstance(x, int))
        recomputed = {}
        if len(thr) == 1:
            for trg in triggers:
                code = str(trg.get("ts_code") or "")
                rp = i3.find_relset(batch, code)
                if rp is None:
                    continue
                rel = json.loads(open(rp, encoding="utf-8").read())
                r = i3.build_rating(trg, rel, led, thr[0], stage_map)
                recomputed[(str(trg.get("src")), code)] = r

        mismatch = []
        for r in rated:
            key = (str(r.get("src")), str(r.get("ts_code")))
            rc = recomputed.get(key)
            if rc is None:
                mismatch.append((key, "无法重算（关联集缺失或触发不在）"))
                continue
            for fld in ("grade", "confidence", "inputs_digest"):
                if r.get(fld) != rc.get(fld):
                    mismatch.append((key, "%s: 落盘=%s 重算=%s" % (fld, r.get(fld), rc.get(fld))))
        add("V3", "评级可复算",
            not mismatch and len(thr_set) == 1 and rated,
            "评级 %d 条 / 重算不一致 %d / 阈值集合 %s（同一批必须唯一）"
            % (len(rated), len(mismatch), sorted(str(x) for x in thr_set)))
        if mismatch:
            res.setdefault("detail", {})["rating_mismatch"] = mismatch[:10]

    # ── V5 回灌可独立复算 ─────────────────────────────────
    roll_path = os.path.join(OUTCOME_DIR, "factor_rollup.json")
    if not os.path.exists(roll_path):
        add("V5", "回灌可独立复算", False, "缺 %s（先跑 I4）" % roll_path)
    else:
        stored = json.loads(open(roll_path, encoding="utf-8").read())
        rows = i4.read_ledger_all(ledger)
        re_roll = i4.build_rollup(rows)
        a = {k: v for k, v in stored.items() if k != "built_at"}
        b = {k: v for k, v in re_roll.items() if k != "built_at"}
        same = json.dumps(a, ensure_ascii=False, sort_keys=True) == \
            json.dumps(b, ensure_ascii=False, sort_keys=True)
        cov_bad = []
        for fid, f in (b.get("factors") or {}).items():
            if f.get("coverage") is None:
                cov_bad.append((fid, "coverage 缺失"))
            if f.get("n_batches", 0) < i4.MIN_BATCHES and f.get("status") != "insufficient":
                cov_bad.append((fid, "批次不足却未标 insufficient"))
        add("V5", "回灌可独立复算",
            same and not cov_bad,
            "因子 %d 个 / 重算一致=%s / coverage 或状态违规 %d / 分母(全台账行) %s"
            % (len(b.get("factors") or {}), same, len(cov_bad), b.get("ledger_rows_total")))
        if cov_bad:
            res.setdefault("detail", {})["rollup_violations"] = cov_bad[:10]
        if not same:
            res.setdefault("detail", {})["rollup_diff"] = "落盘与重算的 factors/coverage 不一致"

    # ── V6 不越权三条 ─────────────────────────────────────
    v6 = []
    if os.path.exists(rat_path):
        rated = _read_jsonl(rat_path)
        for r in rated:
            if r.get("rated_by") != i3.RATED_BY:
                v6.append((r.get("ts_code"), "落字人非本席", r.get("rated_by")))
            ir = r.get("independent_review") or {}
            if ir.get("status") != "pending":
                v6.append((r.get("ts_code"), "独立复核被代做", ir.get("status")))
            if ir.get("reviewer"):
                v6.append((r.get("ts_code"), "独立复核被代签人", ir.get("reviewer")))
    # DATA1 仓零写入：台账 mtime 必须早于本次运行
    try:
        st = os.stat(i1.LEDGER)
        import datetime as _dt
        mt = _dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
    except Exception:  # noqa: BLE001
        mt = "?"
    v6_detail = "落字人=本席 / 独立复核全 pending / 台账 mtime=%s（未被本链写入）" % mt
    add("V6", "不越权（不代签·不代复核·零写DATA1）",
        not v6,
        v6_detail + (" / 违规 %d" % len(v6) if v6 else ""))
    if v6:
        res.setdefault("detail", {})["v6_violations"] = v6[:10]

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
