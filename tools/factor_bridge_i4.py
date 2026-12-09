#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""I4 · 回灌（实例一接线 · 第四段）

## 职责

把「因子级 track record」算出来 —— 这是整条链唯一价值沉淀的地方，也是今天最明确的空白。

台账已经有票级后验（`h` 的 abs/ind/mkt/neu 四档 × 1/5/20/40 四期），
但**全仓没有任何一处按 `factor_id` 聚合过**。也就是说：

> 系统知道「SENT_S03 选出的票平均涨了多少」—— 这个数今天不存在。

## 两个产物，来源必须分清（不可混淆）

| 产物 | 数据来源 | 范围 |
|---|---|---|
| `outcome/rating_outcome_{batch}.jsonl` | I3 评级 + 台账后验 | **仅本批有评级的票** |
| `outcome/factor_rollup.json` | 台账历史（有归因的样本） | **全台账跨批次** |

前者是「这一批的评级，后验观察到什么」，后者是「这个因子历史上表现如何」。
两者不是一回事：前者要等后验成熟，后者现在就能算（但要标够不够）。

## 聚合口径（写死，避免以后各算各的）

| 指标 | 定义 | 门槛 |
|---|---|---|
| `n_batches` | 该 factor_id 出现过的批次数 | **≥5 才出结论，否则标 `insufficient`** |
| `neu_mean_k` | `h[k].neu` 均值，k ∈ {1,5,20,40} | 只算 `mature[k]=true` **且** `h[k]` 存在的样本 |
| `win_rate_k` | `h[k].neu > 0` 的比例 | 同上 |
| `ind_mean_k` | 行业超额 `h[k].ind` 均值 | 同上 |
| `coverage` | 该因子样本数 / 全台账样本数 | **必须显式声明** |

### 为什么 coverage 必须写死

`picked_by` 只有 6.66% 有值，所以因子级 track record 天然只覆盖 REAL 源那 2,626 条。
不写死分母，三个月后一定有人拿它当全样本结论用。

### 为什么 n_batches 门槛是 5

批次少的时候，胜率是几次抛硬币决定的。标 `insufficient` 不是否定结果，
是**防止一个 4 批次的均值被当成因子的长期属性**。

## ★回灌到哪：不写 DATA1 的库

选方案 C（情报部侧独立 outcome 表，按 `(src,batch,ts_code)` 对齐）：
零侵入、可立即落地；产出的 `factor_rollup.json` 是 DATA1 现在没有的东西 ——
不是去改他的账，是给他一份他没算过的账，他要不要用是他的决定。

## 产物

    C:/aios/data/factor_bridge/outcome/rating_outcome_{batch}.jsonl
    C:/aios/data/factor_bridge/outcome/factor_rollup.json
    C:/aios/data/factor_bridge/outcome/report_{batch}.md

## 用法

    python tools/factor_bridge_i4.py --batch 20261208

只读台账与 I3 产物，不写 DATA1 仓，不改台账。
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER = Path(r"C:\项目\zerobound-kg\factor_proto\pick_ledger\ledger.jsonl")
RATING_DIR = ROOT / "data" / "factor_bridge" / "rating"
OUT_DIR = ROOT / "data" / "factor_bridge" / "outcome"

HORIZONS = ("1", "5", "20", "40")
MIN_BATCHES = 5


def _mean(vals):
    return round(sum(vals) / len(vals), 6) if vals else None


def read_ledger_all(ledger=None):
    """全台账读入内存（实测 39,446 行 0.44s，不再做增量优化）。

    ledger 参数可注入路径 —— 验收器要能用同一份台账重算，不能各自指向不同源。
    """
    path = Path(ledger) if ledger else LEDGER
    rows = []
    if not path.exists():
        return rows
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:  # noqa: BLE001
                continue
    return rows


def build_outcome(rating: dict, ledger_by_key: dict) -> dict:
    """一条评级 → 一条 outcome（票级后验观察）。"""
    key = (str(rating.get("src")), str(rating.get("ts_code")))
    row = ledger_by_key.get(key) or {}

    h = row.get("h") or {}
    mature = row.get("mature") or {}
    posterior = {}
    for k in HORIZONS:
        v = h.get(k)
        if isinstance(v, dict) and "neu" in v:
            posterior[k] = {kk: v.get(kk) for kk in ("abs", "ind", "mkt", "neu")}

    observed = {}
    for k in HORIZONS:
        if posterior.get(k) and mature.get(k):
            observed[k] = {
                "neu": posterior[k]["neu"],
                "ind": posterior[k]["ind"],
                "hit": bool(posterior[k]["neu"] > 0),
            }

    if observed:
        status = "observed"
    elif rating.get("exec") == "PENDING_ENTRY":
        status = "pending_entry"
    elif rating.get("exec") == "OK":
        status = "no_posterior"
    else:
        status = "unknown"

    return {
        "outcome_id": "out-%s-%s-%s" % (rating.get("batch"), rating.get("src"),
                                       str(rating.get("ts_code")).replace(".", "")),
        "batch": rating.get("batch"),
        "src": rating.get("src"),
        "ts_code": rating.get("ts_code"),
        "name": rating.get("name"),
        "grade": rating.get("grade"),
        "confidence": rating.get("confidence"),
        "inputs_digest": rating.get("inputs_digest"),
        "attribution_status": rating.get("attribution_status"),
        "picked_by": rating.get("picked_by"),
        "exec": rating.get("exec"),
        "entry_date": row.get("entry_date"),
        "entry_px": row.get("entry_px"),
        "posterior": posterior,
        "mature": {k: mature.get(k) for k in HORIZONS if k in mature},
        "observed": observed,
        "outcome_status": status,
        "note": ("后验未成熟或未产生，观察继续" if status == "pending_entry"
                 else ("已入场但台账无后验记录" if status == "no_posterior" else "")),
        "built_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


def build_rollup(ledger_rows) -> dict:
    """按 factor_id 聚合 track record。口径写死，见文件头表格。"""
    total = len(ledger_rows)
    by_factor = defaultdict(list)
    for d in ledger_rows:
        for f in (d.get("picked_by") or []):
            by_factor[str(f)].append(d)

    out = {}
    for fid, ds in sorted(by_factor.items()):
        batches = sorted({str(x.get("batch")) for x in ds})
        per_k = {}
        for k in HORIZONS:
            vals = []
            hits = []
            inds = []
            for x in ds:
                h = x.get("h") or {}
                m = x.get("mature") or {}
                v = h.get(k)
                if not (isinstance(v, dict) and "neu" in v):
                    continue
                if not m.get(k):
                    continue
                vals.append(float(v["neu"]))
                if v.get("ind") is not None:
                    inds.append(float(v["ind"]))
                hits.append(1 if float(v["neu"]) > 0 else 0)
            per_k[k] = {
                "n": len(vals),
                "neu_mean": _mean(vals),
                "ind_mean": _mean(inds),
                "win_rate": (round(sum(hits) / len(hits), 4) if hits else None),
            }

        sufficient = len(batches) >= MIN_BATCHES
        out[fid] = {
            "factor_id": fid,
            "n_samples": len(ds),
            "n_batches": len(batches),
            "batches": batches,
            "coverage": round(len(ds) / total, 6) if total else None,
            "coverage_base": "全台账行数 %d（不是全市场样本）" % total,
            "status": "ok" if sufficient else "insufficient",
            "status_reason": ("批次 %d ≥ 门槛 %d" % (len(batches), MIN_BATCHES)) if sufficient
                            else ("批次仅 %d < 门槛 %d，不得当作因子的长期属性"
                                  % (len(batches), MIN_BATCHES)),
            "per_horizon": per_k,
        }

    # 因子共现矩阵：两因子总是同时出现时，无法区分各自贡献，必须显式说
    cooccur = {}
    fids = sorted(out)
    for i, a in enumerate(fids):
        for b in fids[i + 1:]:
            sa = {str(x.get("batch")) + "|" + str(x.get("src")) + "|" + str(x.get("ts_code"))
                  for x in by_factor[a]}
            sb = {str(x.get("batch")) + "|" + str(x.get("src")) + "|" + str(x.get("ts_code"))
                  for x in by_factor[b]}
            inter = len(sa & sb)
            uni = len(sa | sb)
            if uni:
                cooccur["%s|%s" % (a, b)] = {
                    "jaccard": round(inter / uni, 6),
                    "identical_sample_set": inter == uni,
                    "n_a": len(sa), "n_b": len(sb), "n_both": inter,
                }

    return {
        "schema": "factor_rollup/v1",
        "built_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": "zerobound-kg/factor_proto/pick_ledger/ledger.jsonl",
        "ledger_rows_total": total,
        "min_batches_rule": MIN_BATCHES,
        "horizons": list(HORIZONS),
        "horizon_rule": "只统计 mature[k]=true 且 h[k] 存在的样本",
        "coverage_note": ("coverage 分母为全台账行数，非全市场样本；"
                          "因子级结论天然只覆盖有 picked_by 的样本"),
        "factors": out,
        "cooccurrence": cooccur,
        "cooccurrence_note": ("identical_sample_set=true 表示两个因子的样本集完全相同，"
                              "此时各自贡献不可区分，不得单独归因"),
    }


def write_report(path: Path, batch: str, outcomes, rollup, skipped_n):
    lines = [
        "# I4 回灌报告 · batch %s" % batch,
        "",
        "## 一、票级 outcome（本批）",
        "",
        "- 条数：%d" % len(outcomes),
        "- 对齐键：`(src, batch, ts_code)`",
        "- 来源：I3 评级 + 台账后验（只读）",
        "",
        "| ts_code | 名称 | grade | conf | exec | 后验状态 | 已成熟档 |",
        "|---|---|---|---|---|---|---|",
    ]
    for o in outcomes:
        mature = ",".join(k for k, v in (o.get("mature") or {}).items() if v) or "—"
        lines.append("| %s | %s | %s | %d | %s | %s | %s |" % (
            o["ts_code"], o.get("name") or "", o["grade"], o["confidence"],
            o["exec"], o["outcome_status"], mature))
    if skipped_n:
        lines += ["", "> 注：本批另有 %d 条因关联集缺失未产出评级（详见 I3 报告），不进入 outcome 表。" % skipped_n]

    lines += [
        "",
        "## 二、因子级 track record（全台账跨批次）",
        "",
        "- 台账总行数（coverage 分母）：**%d**" % rollup["ledger_rows_total"],
        "- 批次门槛：≥ %d，否则标 `insufficient`" % MIN_BATCHES,
        "- 档位规则：%s" % rollup["horizon_rule"],
        "",
        "| factor_id | 样本 | 批次 | coverage | 状态 | 1日 neu均值 / 胜率 | 5日 neu均值 / 胜率 | 20日 neu均值 / 胜率 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for fid, f in rollup["factors"].items():
        cells = []
        for k in ("1", "5", "20"):
            p = f["per_horizon"].get(k) or {}
            if p.get("n"):
                cells.append("%.4f / %.0f%% (n=%d)" % (p["neu_mean"], (p["win_rate"] or 0) * 100, p["n"]))
            else:
                cells.append("—")
        lines.append("| %s | %d | %d | %.2f%% | %s | %s | %s | %s |" % (
            fid, f["n_samples"], f["n_batches"], (f["coverage"] or 0) * 100,
            f["status"], cells[0], cells[1], cells[2]))

    lines += ["", "### 状态说明", ""]
    for fid, f in rollup["factors"].items():
        lines.append("- **%s**：%s" % (fid, f["status_reason"]))

    if rollup.get("cooccurrence"):
        lines += [
            "",
            "### 因子共现",
            "",
            "| 因子对 | Jaccard | 样本集完全相同 |",
            "|---|---|---|",
        ]
        for pair, c in rollup["cooccurrence"].items():
            lines.append("| %s | %.4f | %s |" % (pair, c["jaccard"],
                                                "是" if c["identical_sample_set"] else "否"))
        lines += ["", "> %s" % rollup["cooccurrence_note"]]

    lines += [
        "",
        "## 三、边界",
        "",
        "- **零写 DATA1 仓**：本次全部产物落在 `data/factor_bridge/outcome/`。",
        "- 本产出是「一份他没算过的账」，不是对他账本的修改；他要不要用是他的裁量。",
        "",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main():
    ap = argparse.ArgumentParser(description="I4 · 因子级 track record 回灌")
    ap.add_argument("--batch", required=True)
    args = ap.parse_args()

    rpath = RATING_DIR / ("rating_%s.jsonl" % args.batch)
    if not rpath.exists():
        raise SystemExit("no rating file: %s (先跑 I3)" % rpath)

    ratings = [json.loads(l) for l in rpath.read_text(encoding="utf-8").splitlines() if l.strip()]

    ledger_rows = read_ledger_all()
    # 只对本批（batch+src+ts_code）建索引，避免全量字典
    ledger_by_key = {}
    for d in ledger_rows:
        if str(d.get("batch")) != str(args.batch):
            continue
        ledger_by_key[(str(d.get("src")), str(d.get("ts_code")))] = d

    outcomes = [build_outcome(r, ledger_by_key) for r in ratings]
    rollup = build_rollup(ledger_rows)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    opath = OUT_DIR / ("rating_outcome_%s.jsonl" % args.batch)
    with opath.open("w", encoding="utf-8", newline="\n") as f:
        for o in outcomes:
            f.write(json.dumps(o, ensure_ascii=False, sort_keys=True) + "\n")

    rj = OUT_DIR / "factor_rollup.json"
    rj.write_text(json.dumps(rollup, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                  encoding="utf-8", newline="\n")

    rep = OUT_DIR / ("report_%s.md" % args.batch)
    write_report(rep, args.batch, outcomes, rollup, len(ratings) - len(outcomes))

    print("[I4] batch=%s outcome=%d rollup_factors=%d" % (
        args.batch, len(outcomes), len(rollup["factors"])))
    for fid, f in rollup["factors"].items():
        print("[I4]   %s: n=%d batches=%d coverage=%.4f%% status=%s" % (
            fid, f["n_samples"], f["n_batches"], (f["coverage"] or 0) * 100, f["status"]))
    print("[I4] 产物: %s" % opath)
    print("[I4] 产物: %s" % rj)
    print("[I4] 报告: %s" % rep)


if __name__ == "__main__":
    main()
