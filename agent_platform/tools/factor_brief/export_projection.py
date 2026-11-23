# -*- coding: utf-8 -*-
"""提案瘦身投影：把整条提案（平均 3.4KB）压成模型真正需要的 8 个字段。

用途（老田 2026-11-22 第 2 条）：以后若某个任务要回到「模型出简报」模式，
只喂本脚本的输出，不要塞整条提案 —— 实测单条 3,468B → 投影后约 180B（降 ~95%）。

用法：
  python -X utf8 export_projection.py                # 全部提案瘦身 NDJSON
  python -X utf8 export_projection.py --stage crosschecking --limit 20
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import load_proposals, oos_of


def project(p):
    """只保留判定需要的字段（不做自然语言复述，模型要写简报时够用）。"""
    oos = oos_of(p)
    cc = p.get("crosscheck") or {}
    return {
        "pid": p.get("proposal_id"),
        "fid": p.get("factor_id"),
        "stage": p.get("stage"),
        "verdict": cc.get("verdict"),
        "ic_mean": oos.get("ic_mean"),
        "ic_t": oos.get("ic_t"),
        "oos_status": oos.get("oos_status"),
        "gating": (p.get("validation") or {}).get("gating"),
        "updated": str(p.get("updated_at"))[:10],
        "recheck": bool(p.get("needs_human_recheck")),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    props = load_proposals()
    if a.stage:
        props = [p for p in props if p.get("stage") == a.stage]
    props.sort(key=lambda p: str(p.get("proposal_id")))
    if a.limit:
        props = props[:a.limit]
    for p in props:
        print(json.dumps(project(p), ensure_ascii=False))


if __name__ == "__main__":
    main()
