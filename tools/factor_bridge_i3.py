#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""I3 · 评级（实例一接线 · 第三段）

## 职责

给每一次「因子撞出」落一个**可复算的评级**，并把评级所依据的事实一起钉住。

## ★评级对象换了，纪律没换

- 复核 SOP v0.1 评的是**消息源**（这条传闻值不值得信）。
- 本段评的是**这次撞出的可解释性**（这 15 只票为什么是一起撞出来的、能不能说清）。
- 换的是对象，不换的是纪律：不代签、不自执自核、不以评级改台账、缺字段显式标缺。

## 评级映射（全部可机检，无人工判断成分）

| grade | 条件 | 含义 |
|---|---|---|
| A | 有归因 且 ≥1 因子 stage=approved | 撞出原因已获批 |
| B | 有归因 但全部因子 stage=crosschecking | 撞出原因在验未获批 |
| C | 无归因 但同批共振 ≥ 阈值 | 原因说不清，但共振是真的 |
| D | 无归因 且无共振 | 孤立票，最弱 |

## 可信度（confidence 1-6，数值越大越弱）

| 值 | 条件 |
|---|---|
| 1 | 已入场(OK) 且有后验 h |
| 2 | 未入场 但有后验 h（有价格痕迹） |
| 3 | PENDING_ENTRY，无后验 |
| 5 | 状态不明（字段齐但组合未覆盖） |
| 6 | 关键字段缺失 |

## ★两条硬纪律

1. **本席（INTEL0）落字，`independent_review` 一律留 pending。**
   评级是「算得出来」的，落字人是 INTEL0；独立复核是「另一个人看过」，不由本席代做。
   字段 `independent_review.status` 永远只可能是 `pending` / `accepted` / `challenged`，
   本工具**只写 pending**，不写后两者。

2. **A 级当前不可达，必须显式记。**
   实测：台账只引用 `SENT_S03` / `SENT_S04`，两者 stage 均为 `crosschecking`；
   三个 approved 因子（`ZS_OOS_vol_ratio5` / `ZS_OOS_up_vol_down` / `NEWS_N01`）
   **从未被台账引用**。所以 A 级在当前数据下永远不可达 —— 产物必须把这句话写进
   `grade_reachability`，而不是让 A 静默为空让人以为「没撞出好的」。

## 产物

    C:/aios/data/factor_bridge/rating/rating_{batch}.jsonl
    C:/aios/data/factor_bridge/rating/report_{batch}.md

## 用法

    python tools/factor_bridge_i3.py --batch 20261208
    python tools/factor_bridge_i3.py --batch 20261208 --cluster-min 2   # 对照口径

只读台账，不写 DATA1 仓，不改 I1/I2 产物。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER = Path(r"C:\项目\zerobound-kg\factor_proto\pick_ledger\ledger.jsonl")
PROPOSALS = Path(r"C:\项目\zerobound-kg\factor_proto\factor_proposals.json")
TRIG_DIR = ROOT / "data" / "factor_bridge" / "triggers"
RELSET_DIR = ROOT / "data" / "factor_bridge" / "relset"
RATING_DIR = ROOT / "data" / "factor_bridge" / "rating"

RATED_BY = "INTEL0"
POSTERIOR_HORIZONS = ("1", "5", "20", "40")


# ---------------------------------------------------------------- 读取只读源
def load_stage_map() -> dict:
    """提案库 factor_id -> stage。找不到的因子记 'unknown'（不猜）。"""
    if not PROPOSALS.exists():
        return {}
    db = json.loads(PROPOSALS.read_text(encoding="utf-8"))
    props = db.get("proposals") if isinstance(db, dict) else db
    out = {}
    for x in props or []:
        fid = x.get("factor_id")
        if fid:
            out[str(fid)] = str(x.get("stage") or "unknown")
    return out


def load_ledger_rows(batch: str, src: str | None = None, ledger=None) -> dict:
    """读台账中该批次的所有行，按 (src, ts_code) 保留**最后一次出现**的行。

    台账是 append-only 事件日志：同一 (batch,src,ts_code) 会先写 PENDING_ENTRY
    再写 OK。只取最后一次出现，才不会让已入场的票永远停在 PENDING_ENTRY。

    ledger 可注入路径 —— 验收器必须能用同一份台账重算，否则验的就不是同一个源。
    """
    path = Path(ledger) if ledger else LEDGER
    if not path.exists():
        return {}
    latest = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if str(d.get("batch")) != str(batch):
                continue
            s = d.get("src")
            if src is not None and str(s) != str(src):
                continue
            key = (str(s), str(d.get("ts_code")))
            latest[key] = d
    return latest


def posterior_of(row: dict) -> dict:
    """从台账行里抽后验 h，返回 {档位: {abs,ind,mkt,neu}}，缺档不补。"""
    h = row.get("h") or {}
    if not isinstance(h, dict):
        return {}
    out = {}
    for k in POSTERIOR_HORIZONS:
        v = h.get(k)
        if isinstance(v, dict) and "neu" in v:
            out[k] = {kk: v.get(kk) for kk in ("abs", "ind", "mkt", "neu")}
    return out


# ---------------------------------------------------------------- 评级核心
def classify(attribution_status, factor_stages, cluster_size, theme_cluster_size, threshold):
    """返回 (grade, 依据列表)。纯函数，可测。"""
    reasons = []
    stages = list((factor_stages or {}).values())
    n_attr = len(stages)
    n_appr = sum(1 for s in stages if s == "approved")
    n_cross = sum(1 for s in stages if s == "crosschecking")
    n_unk = sum(1 for s in stages if s not in ("approved", "crosschecking"))

    if attribution_status == "attributed" and n_attr > 0:
        if n_appr > 0:
            grade = "A"
            reasons.append("有归因且 %d 个因子 approved" % n_appr)
        else:
            grade = "B"
            reasons.append("有归因但 %d 个因子均未 approved（crosschecking=%d, other=%d）"
                           % (n_attr, n_cross, n_unk))
    else:
        c = max(int(cluster_size or 0), int(theme_cluster_size or 0))
        if c >= threshold:
            grade = "C"
            reasons.append("无归因但同批共振 %d ≥ 阈值 %d" % (c, threshold))
        else:
            grade = "D"
            reasons.append("无归因且同批共振 %d < 阈值 %d" % (c, threshold))

    # 归因里的异常 stage 必须留痕，不能因为有一个 approved 就把别的异常吃掉
    if n_unk:
        reasons.append("注意：%d 个因子 stage 不可识别（unknown）" % n_unk)
    return grade, reasons


def confidence_of(exec_state, posterior, key_fields_missing):
    """返回 (confidence, 依据 dict)。数值越大越弱。"""
    has_h = bool(posterior)
    if key_fields_missing:
        return 6, {"rule": "关键字段缺失", "missing": list(key_fields_missing)}
    if exec_state == "OK" and has_h:
        return 1, {"rule": "已入场且有后验", "exec": exec_state, "has_posterior": True}
    if exec_state == "OK" and not has_h:
        return 2, {"rule": "已入场但无后验记录", "exec": exec_state, "has_posterior": False}
    if has_h:
        return 2, {"rule": "未入场但有价格痕迹", "exec": exec_state, "has_posterior": True}
    if exec_state == "PENDING_ENTRY":
        return 3, {"rule": "待入场且无后验", "exec": exec_state, "has_posterior": False}
    return 5, {"rule": "状态组合未覆盖", "exec": exec_state, "has_posterior": has_h}


def compute_digest(payload) -> str:
    """对评级输入做规范化摘要。**不含时间戳**，保证同输入两次结果一致。"""
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def build_rating(trg: dict, rel: dict, led: dict, threshold: int, stage_map: dict) -> dict:
    ts_code = str(trg.get("ts_code") or "")
    key = (str(trg.get("src")), ts_code)
    row = led.get(key) or {}

    picked_by = list(trg.get("picked_by") or [])
    factor_stages = {f: stage_map.get(f, "unknown") for f in picked_by}

    cluster = rel.get("batch_cluster") or {}
    c_ind = int(cluster.get("cluster_size") or 0)
    c_theme = int(cluster.get("theme_cluster_size") or 0)

    grade, reasons = classify(
        trg.get("attribution_status"), factor_stages, c_ind, c_theme, threshold)

    posterior = posterior_of(row)
    exec_state = str(trg.get("exec") or row.get("exec") or "")

    key_missing = []
    if not trg.get("industry") and not (rel.get("industry") or {}).get("value"):
        key_missing.append("industry")
    if not ts_code:
        key_missing.append("ts_code")
    if not exec_state:
        key_missing.append("exec")

    conf, conf_basis = confidence_of(exec_state, posterior, key_missing)

    # ★可复算：摘要只覆盖「决定评级的事实」，不含时间戳/路径
    digest_input = {
        "batch": trg.get("batch"),
        "src": trg.get("src"),
        "ts_code": ts_code,
        "picked_by": picked_by,
        "factor_stages": factor_stages,
        "attribution_status": trg.get("attribution_status"),
        "exec": exec_state,
        "cluster_ind": c_ind,
        "cluster_theme": c_theme,
        "threshold": threshold,
        "posterior": posterior,
        "missing": key_missing,
    }

    return {
        "rating_id": "rtg-%s-%s-%s" % (trg.get("batch"), trg.get("src"), ts_code.replace(".", "")),
        "batch": trg.get("batch"),
        "src": trg.get("src"),
        "ts_code": ts_code,
        "name": trg.get("name"),
        "grade": grade,
        "grade_reasons": reasons,
        "confidence": conf,
        "confidence_basis": conf_basis,
        "attribution_status": trg.get("attribution_status"),
        "picked_by": picked_by,
        "factor_stages": factor_stages,
        "cluster_threshold": threshold,
        "cluster_industry": c_ind,
        "cluster_theme": c_theme,
        "exec": exec_state,
        "posterior": posterior,
        "posterior_horizons": sorted(posterior.keys()),
        "missing": list(rel.get("missing") or []) + key_missing,
        "degraded": list(rel.get("degraded") or []),
        "relset_id": rel.get("relset_id"),
        "trigger_id": trg.get("trigger_id"),
        "inputs_digest": compute_digest(digest_input),
        "rated_by": RATED_BY,
        "rated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "independent_review": {
            "status": "pending",
            "reviewer": None,
            "note": "本席只落字评级，不代做独立复核；复核结论由他人落字后回填。",
        },
    }


# ---------------------------------------------------------------- 主流程
def find_relset(batch: str, ts_code: str):
    """定位 I2 产物。I2 的文件名带交易所后缀（relset_{batch}_300201.SZ.json），
    但历史版本也用过去后缀形式 —— 两种都试，找不到返回 None。

    ★找不到就是找不到，**不得回落到空关联集**：空关联集会让簇数变 0、
    把真实存在的共振误判成孤立票，等于把「I2 没跑」写成「没有共振」。
    """
    code = str(ts_code or "")
    # 回退候选必须取 6 位码：code.replace(".","") 得到的是 "300201SZ"（带 SZ），
    # 不是历史文件名里那种纯 6 位形态。用 split(".")[0]。
    short = code.split(".")[0]
    for fn in ("relset_%s_%s.json" % (batch, code),
               "relset_%s_%s.json" % (batch, short)):
        p = RELSET_DIR / fn
        if p.exists():
            return p
    return None


def grade_batch(batch: str, threshold: int) -> tuple:
    """返回 (ratings, skipped)。skipped 是无法评级的原因，必须显式。"""
    tpath = TRIG_DIR / ("trigger_%s.jsonl" % batch)
    if not tpath.exists():
        raise SystemExit("no trigger file: %s" % tpath)

    stage_map = load_stage_map()
    triggers = [json.loads(l) for l in tpath.read_text(encoding="utf-8").splitlines() if l.strip()]
    led = load_ledger_rows(batch)

    out = []
    skipped = []
    for trg in triggers:
        code = str(trg.get("ts_code") or "")
        rpath = find_relset(batch, code)
        if rpath is None:
            skipped.append({
                "ts_code": code,
                "name": trg.get("name"),
                "src": trg.get("src"),
                "reason": "missing_relset",
                "detail": "I2 关联集不存在，评级对象不完整 —— 不产出评级",
            })
            continue
        rel = json.loads(rpath.read_text(encoding="utf-8"))
        out.append(build_rating(trg, rel, led, threshold, stage_map))
    return out, skipped


def reachability(ratings, stage_map) -> dict:
    """算出当前 A 级是否可达 —— 这是必须显式告诉人的事实，不是可选信息。"""
    used = set()
    for r in ratings:
        used.update(r.get("picked_by") or [])
    approved = {f for f, s in stage_map.items() if s == "approved"}
    referenced_approved = sorted(approved & used)
    return {
        "grades_present": sorted({r["grade"] for r in ratings}),
        "factors_referenced": sorted(used),
        "approved_factors_in_library": sorted(approved),
        "approved_factors_actually_referenced": referenced_approved,
        "grade_a_reachable": bool(referenced_approved),
        "note": ("A 级可达：台账已引用 approved 因子 %s" % referenced_approved) if referenced_approved
                else ("A 级当前不可达：台账引用的因子 %s 全部为 crosschecking；"
                      "提案库中 approved 的 %s 从未被台账引用。"
                      % (sorted(used) or "（无）", sorted(approved) or "（无）")),
    }


def write_report(path: Path, batch: str, ratings, threshold: int, reach, alt, skipped=None):
    skipped = skipped or []
    lines = [
        "# I3 评级报告 · batch %s" % batch,
        "",
        "- 评级对象：**本次撞出的可解释性**（不是消息源）",
        "- 落字人：%s（本席只落字，不代做独立复核）" % RATED_BY,
        "- 共振阈值 cluster_min = **%d**" % threshold,
        "- 样本数：%d" % len(ratings),
        "",
        "## 评级分布",
        "",
        "| grade | 条数 | 占比 | 含义 |",
        "|---|---|---|---|",
    ]
    meaning = {
        "A": "有归因且因子已 approved",
        "B": "有归因但因子在验未获批",
        "C": "无归因但同批共振达阈值",
        "D": "无归因且孤立",
    }
    for g in ("A", "B", "C", "D"):
        n = sum(1 for r in ratings if r["grade"] == g)
        lines.append("| %s | %d | %.1f%% | %s |"
                     % (g, n, (n / len(ratings) * 100) if ratings else 0.0, meaning[g]))

    lines += [
        "",
        "## 可信度分布",
        "",
        "| confidence | 条数 | 规则 |",
        "|---|---|---|",
    ]
    for c in (1, 2, 3, 5, 6):
        sub = [r for r in ratings if r["confidence"] == c]
        if not sub:
            continue
        lines.append("| %d | %d | %s |" % (c, len(sub), sub[0]["confidence_basis"].get("rule", "")))

    lines += [
        "",
        "## ★可达性（必读）",
        "",
        "- 当前出现的 grade：%s" % (", ".join(reach["grades_present"]) or "（无）"),
        "- 台账实际引用的因子：%s" % (", ".join(reach["factors_referenced"]) or "（无）"),
        "- 提案库 approved 因子：%s" % (", ".join(reach["approved_factors_in_library"]) or "（无）"),
        "- 提案库 approved 且被台账引用：%s" % (", ".join(reach["approved_factors_actually_referenced"]) or "（无）"),
        "- **A 级当前可达：%s**" % ("是" if reach["grade_a_reachable"] else "否"),
        "",
        "> %s" % reach["note"],
        "",
        "## 阈值对照（同一批数据，不同共振阈值）",
        "",
        "| cluster_min | A | B | C | D |",
        "|---|---|---|---|---|",
    ]
    for t in sorted(alt):
        dist = {g: sum(1 for r in alt[t] if r["grade"] == g) for g in ("A", "B", "C", "D")}
        lines.append("| %d | %d | %d | %d | %d |" % (t, dist["A"], dist["B"], dist["C"], dist["D"]))

    lines += [
        "",
        "## 逐条",
        "",
        "| ts_code | 名称 | grade | conf | 共振(行业/题材) | 归因 | exec | 独立复核 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in sorted(ratings, key=lambda x: (x["grade"], str(x["ts_code"]))):
        lines.append("| %s | %s | %s | %d | %d/%d | %s | %s | %s |" % (
            r["ts_code"], r.get("name") or "", r["grade"], r["confidence"],
            r["cluster_industry"], r["cluster_theme"],
            (r.get("picked_by") and ",".join(r["picked_by"])) or "—",
            r["exec"], r["independent_review"]["status"]))

    if skipped:
        lines += [
            "",
            "## ★未产出评级（跳过）",
            "",
            "> 下列条目**没有评级**，原因是评级对象不完整。宁可不评，不可评错。",
            "",
            "| ts_code | 名称 | src | 原因 |",
            "|---|---|---|---|",
        ]
        for s in skipped:
            lines.append("| %s | %s | %s | %s |" % (
                s.get("ts_code") or "", s.get("name") or "", s.get("src") or "", s.get("reason")))
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main():
    ap = argparse.ArgumentParser(description="I3 · 因子撞出评级")
    ap.add_argument("--batch", required=True)
    ap.add_argument("--cluster-min", type=int, default=3,
                    help="同批共振阈值，默认 3（2 几乎无区分度，13/15 票簇≥2）")
    args = ap.parse_args()

    stage_map = load_stage_map()
    ratings, skipped = grade_batch(args.batch, args.cluster_min)
    reach = reachability(ratings, stage_map)

    alt = {}
    for t in (2, 3, 4):
        if t == args.cluster_min:
            alt[t] = ratings
        else:
            alt[t] = grade_batch(args.batch, t)[0]

    RATING_DIR.mkdir(parents=True, exist_ok=True)
    out = RATING_DIR / ("rating_%s.jsonl" % args.batch)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for r in ratings:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")

    rep = RATING_DIR / ("report_%s.md" % args.batch)
    write_report(rep, args.batch, ratings, args.cluster_min, reach, alt, skipped)

    dist = {}
    for r in ratings:
        dist[r["grade"]] = dist.get(r["grade"], 0) + 1
    print("[I3] batch=%s n=%d grade=%s conf=%s" % (
        args.batch, len(ratings), json.dumps(dist, ensure_ascii=False),
        json.dumps({c: sum(1 for r in ratings if r["confidence"] == c)
                    for c in (1, 2, 3, 5, 6)}, ensure_ascii=False)))
    if skipped:
        print("[I3] ★跳过 %d 条（未产出评级，原因显式记录在报告）：%s" % (
            len(skipped), ", ".join(s["ts_code"] for s in skipped)))
    print("[I3] A级可达=%s" % reach["grade_a_reachable"])
    print("[I3] 产物: %s" % out)
    print("[I3] 报告: %s" % rep)


if __name__ == "__main__":
    main()
