#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""I1 · 因子撞出触发器（实例一接线 · 第一段）

## 职责

只看一件事：**因子选股台账里，什么时候"撞出了一只票"**。
撞出即触发，不等任何人排班 —— 这是「异动即发起」的第一段。

## 数据源（只读，绝不写）

    C:/项目/zerobound-kg/factor_proto/pick_ledger/ledger.jsonl

台账是 **append-only 事件日志**，不是快照表：

- 同一 `(batch, src, ts_code)` 会出现**多行**，每行是一次 ingest 的状态快照
  （实测 batch 20261207 有 30 行 = 15 条 PENDING_ENTRY + 15 条 OK，指向同 15 只票）
- 所以去重口径是：**同一三元组取文件中最后一次出现的那行**（最新状态即最终状态）
- 若按"三元组是否见过"去重而不取最新行，会把已入场的票永远停在 PENDING_ENTRY

## 三个口径坑（都踩过，写在这里省下次）

1. **`exec` 有三态**：`OK`（已入场）/ `PENDING_ENTRY`（已出名单未入场）/
   `ONE_WORD_LIMIT`（一字板，无法入场）。**一字板不构成可跟踪信号**，不触发。
2. **`picked_by` 是空的不是"没有因子"**。实测全台账 39,446 行里只有 2,626 行（6.66%）
   有 `picked_by`，且**只有 REAL 源填**（2,626/2,626=100%），PRE 源 1,376 行全空。
   本工具对空值一律标 `attribution_status=missing`，**绝不推测填充**。
3. **`picked_by` 里的 factor_id 必须能在提案库里查到 stage**，
   否则评级封顶（因子自身没过审就不能算已确认）。

## 性能实测

全量解析 39,446 行（27 MB）实测 **0.44 s**。
因此**不做增量优化**——水位线的唯一作用是**幂等**（不重复触发），不是性能。
早期设计里"禁止全量重扫"的约束在实测下不成立，已作废。

## 产物

    C:/aios/data/factor_bridge/triggers/trigger_{batch}.jsonl   触发记录（每行一条）
    C:/aios/data/factor_bridge/triggers/_watermark.json         已触发 batch 账（幂等用）

## 用法

    python tools/factor_bridge_i1.py --latest            # 最新批次
    python tools/factor_bridge_i1.py --batch 20261208     # 指定批次（可多次）
    python tools/factor_bridge_i1.py --latest --force     # 重跑（覆盖已有触发文件）

只读台账，不写 DATA1 仓。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

LEDGER = r"C:\项目\zerobound-kg\factor_proto\pick_ledger\ledger.jsonl"
PROPOSALS = r"C:\项目\zerobound-kg\factor_proto\factor_proposals.json"
OUT_DIR = os.path.join(REPO, "data", "factor_bridge", "triggers")
WATERMARK = os.path.join(OUT_DIR, "_watermark.json")

TRIGGERED_EXEC = ("OK", "PENDING_ENTRY")
SOURCE_KIND = "factor_pick"


# ── 台账读取 ─────────────────────────────────────────────────
def load_ledger_final_states(path: str = None) -> tuple[dict, dict]:
    """读台账 → ((batch,src,ts_code) → 最终状态行, 批次统计)。

    最终状态 = 同一三元组在文件中**最后一次出现**的那行（append-only 语义）。

    ★path 默认值必须在**调用时**解析（原写成 `path: str = LEDGER`，定义时就把路径
    固化了，之后替换 i1.LEDGER 也注入不进来 —— 验收器因此验不到注入的台账）。
    """
    if path is None:
        path = LEDGER
    final: dict = {}
    stats: dict = {}
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception as exc:  # noqa: BLE001
                print("[i1] 跳过坏行 %d: %s" % (lineno, exc), file=sys.stderr)
                continue
            batch = str(d.get("batch") or "")
            src = str(d.get("src") or "")
            code = str(d.get("ts_code") or "")
            if not (batch and src and code):
                continue
            final[(batch, src, code)] = d
            s = stats.setdefault(batch, {"rows": 0, "src": {}, "exec": {}})
            s["rows"] += 1
            s["src"][src] = s["src"].get(src, 0) + 1
            s["exec"][str(d.get("exec"))] = s["exec"].get(str(d.get("exec")), 0) + 1
    return final, stats


def load_factor_stage(path: str = PROPOSALS) -> dict:
    """提案库 → {factor_id: stage}。读不到就返回空（评级据此封顶，不猜）。"""
    try:
        with open(path, encoding="utf-8") as fh:
            db = json.load(fh)
    except Exception as exc:  # noqa: BLE001
        print("[i1] 提案库读取失败（评级将封顶）: %s" % exc, file=sys.stderr)
        return {}
    props = db.get("proposals") if isinstance(db, dict) else db
    out = {}
    for p in props or []:
        fid = str(p.get("factor_id") or "").strip()
        if fid:
            out[fid] = str(p.get("stage") or "unknown")
    return out


# ── 判据 ─────────────────────────────────────────────────────
def pick_targets(final: dict, stats: dict, batches: list) -> dict:
    """按三判据挑出本批要触发的记录。

    J1 三元组唯一（已在 final 字典里天然成立）
    J2 exec ∈ {OK, PENDING_ENTRY}（一字板不触发）
    J3 batch 在目标集合内
    """
    chosen = {}
    skipped = {"exec_filtered": 0, "no_code": 0}
    for (batch, src, code), d in final.items():
        if batch not in batches:
            continue
        ex = str(d.get("exec") or "")
        if ex not in TRIGGERED_EXEC:
            skipped["exec_filtered"] += 1
            continue
        chosen[(batch, src, code)] = d
    return {"chosen": chosen, "skipped": skipped}


def build_trigger(batch: str, src: str, d: dict, stage_map: dict, observed_at: str) -> dict:
    """一条触发记录。source_ref 为空则不产出（无源不得触发）。"""
    code = str(d.get("ts_code") or "").strip()
    if not code:
        return {}
    picked_by = [str(x) for x in (d.get("picked_by") or []) if str(x).strip()]
    stages = {f: stage_map.get(f, "unknown") for f in picked_by}
    src_ref = ("factor_proto/pick_ledger/ledger.jsonl"
               "#batch=%s,src=%s,ts_code=%s" % (batch, src, code))
    if not src_ref:
        return {}
    trg = {
        "trigger_id": "ftrg-%s-%s-%s" % (batch, src, code),
        "source_kind": SOURCE_KIND,
        "batch": batch,
        "src": src,
        "ts_code": code,
        "name": d.get("name") or "",
        "industry": d.get("industry") or "",
        "rank": d.get("rank"),
        "score": d.get("score"),
        "picked_by": picked_by,
        "factor_stages": stages,
        "exec": str(d.get("exec") or ""),
        "entry_date": d.get("entry_date"),
        "entry_px": d.get("entry_px"),
        "observed_at": observed_at,
        "source_ref": src_ref,
        "attribution_status": "attributed" if picked_by else "missing",
    }
    return trg


# ── 产物 ─────────────────────────────────────────────────────
def read_watermark(path: str = WATERMARK) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return {"batches": {}}


def write_watermark(batches: dict, path: str = WATERMARK) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {
        "batches": batches,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "note": "幂等账：记录已触发批次。同一批次重复运行需 --force 才重出触发。",
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def write_triggers(rows: list, batch: str, out_dir: str = OUT_DIR) -> str:
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "trigger_%s.jsonl" % batch)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, path)
    return path


# ── 主流程 ───────────────────────────────────────────────────
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="I1 因子撞出触发器（只读台账）")
    ap.add_argument("--ledger", default=LEDGER)
    ap.add_argument("--batch", action="append", default=[],
                    help="目标批次，可多次指定")
    ap.add_argument("--latest", action="store_true", help="取台账中最大的 batch")
    ap.add_argument("--all", action="store_true", help="全部批次（需 --force）")
    ap.add_argument("--force", action="store_true", help="覆盖已有触发文件")
    ap.add_argument("--out-dir", default=OUT_DIR)
    args = ap.parse_args(argv)

    if not os.path.exists(args.ledger):
        print("[i1] 台账不存在: %s" % args.ledger, file=sys.stderr)
        return 2

    final, stats = load_ledger_final_states(args.ledger)
    if not final:
        print("[i1] 台账为空或格式不符", file=sys.stderr)
        return 2
    all_batches = sorted(stats.keys())
    latest = all_batches[-1]

    if args.all:
        targets = set(all_batches)
    elif args.batch:
        targets = set(args.batch)
    elif args.latest:
        targets = {latest}
    else:
        print("[i1] 必须指定 --batch / --latest / --all", file=sys.stderr)
        return 2

    unknown = sorted(t for t in targets if t not in stats)
    if unknown:
        print("[i1] 批次不存在: %s" % ", ".join(unknown), file=sys.stderr)
        return 2

    stage_map = load_factor_stage()
    observed_at = datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")

    wm = read_watermark()
    wm_batches = wm.get("batches") or {}

    emitted_total = 0
    written = []
    for batch in sorted(targets):
        out_path = os.path.join(args.out_dir, "trigger_%s.jsonl" % batch)
        if os.path.exists(out_path) and not args.force:
            print("[i1] 批次 %s 已触发，跳过（--force 可重跑）" % batch)
            continue

        picked = pick_targets(final, stats, {batch})
        rows = []
        for (b, src, code), d in sorted(picked["chosen"].items()):
            trg = build_trigger(b, src, d, stage_map, observed_at)
            if not trg:
                continue
            rows.append(trg)
        rows.sort(key=lambda r: (r["src"], r.get("rank") if isinstance(r.get("rank"), int) else 999, r["ts_code"]))

        path = write_triggers(rows, batch, args.out_dir)
        written.append(path)
        emitted_total += len(rows)
        wm_batches[batch] = {
            "count": len(rows),
            "triggered_at": observed_at,
            "file": os.path.basename(path),
            "ledger_rows": stats[batch]["rows"],
            "skipped_exec_filtered": picked["skipped"]["exec_filtered"],
        }
        print("[i1] batch=%s 台账行=%d → 触发=%d（跳过 exec 过滤 %d）→ %s"
              % (batch, stats[batch]["rows"], len(rows),
                 picked["skipped"]["exec_filtered"], path))

    if written:
        write_watermark(wm_batches)

    print("[i1] 完成：本次写出 %d 个批次的触发文件，共 %d 条触发" % (len(written), emitted_total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
