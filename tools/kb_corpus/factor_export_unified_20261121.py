# -*- coding: utf-8 -*-
"""因子统一出口规范化（2026-11-21 老田裁定）

裁定原文（口述转写）：把因子做成统一出口；双刀也好、盯盘也好，
都在各自角色里，目前不让 KG 出来；因子成型后换个角色承接下游。

本脚本只做「统一出口」这一半：
  - 输入：574 张可计算因子候选（本地同步目录，derived=rule）
  - 输出：统一出口档（factor export），每条带出口契约字段
  - 出口档显式声明 producer=蒋琬/FACTOR1（挖掘执行层）
  - 下游承接字段留空（handoff_role=null），待老田指定角色后回填
  - 不写任何生产库 / 人判表 / 扫描台账 / stage / 主图 / quant_engine

纪律（对齐因子治理分册 §5）：
  - AI 只产候选与证据，不裁决上线、不自证、不自上线
  - 上架终审是人类闸（张松），下游承接角色由老田拍板
  - 名号不臆造：承接角色字段留空，不填任何三国名

用法：
  python3 factor_export_unified_20261121.py            # 生成（防覆盖）
  python3 factor_export_unified_20261121.py --verify    # 只读校验
"""
import argparse
import hashlib
import json
import pathlib
import sys
from datetime import datetime, timezone

SRC = pathlib.Path(
    r"C:/项目/知识库/95_KG/_remote_sync_10.8.0.4_20261121/"
    r"factor_cards_computable_20261121.jsonl"
)
OUTDIR = pathlib.Path(r"C:/项目/知识库/95_KG/_factor_export_unified_20261121")
EXPORT = OUTDIR / "factor_export_20261121.jsonl"
MANIFEST = OUTDIR / "export_manifest_20261121.json"

CONTRACT_VERSION = "factor_export_v1"
PRODUCER_SEAT = "蒋琬"
PRODUCER_ID = "FACTOR1"
PRODUCER_CHAIN = "DATA1/张松"
SOURCE_SYSTEM = r"\\\\10.8.0.4\\C$\\card_train\\data\\card_sft_train_v6.jsonl"
DERIVED = "rule"
GATE_STATE = "G1_struct_pass__G2_dedup_pass__G3_backtest_pending"


def content_id(row):
    """内容寻址因子 ID：对 concept+claim+evidence 取 sha1，与 KG A7 同法。"""
    blob = "\x1f".join(
        str(row.get(k) or "") for k in ("concept", "claim", "evidence")
    )
    return "F_" + hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


def build_export():
    if OUTDIR.exists():
        print(
            "REFUSE: 出口目录已存在，防覆盖。rc=2\n  " + str(OUTDIR),
            file=sys.stderr,
        )
        return 2
    rows = [json.loads(l) for l in SRC.open(encoding="utf-8") if l.strip()]
    OUTDIR.mkdir(parents=True)
    n = 0
    seen = set()
    with EXPORT.open("w", encoding="utf-8") as f:
        for r in rows:
            fid = content_id(r)
            if fid in seen:  # 内容寻址去重（同 concept+claim+evidence 只出一次）
                continue
            seen.add(fid)
            themes = r.get("themes") or {}
            families = r.get("factor_family") or []
            out = {
                "contract": CONTRACT_VERSION,
                "factor_id": fid,
                "name": r.get("concept") or "",
                "claim": r.get("claim") or "",
                "conditions": r.get("conditions") or "",
                "action": r.get("action") or "",
                "evidence": r.get("evidence") or "",
                "confidence": r.get("confidence"),
                "card_type": r.get("card_type") or "",
                "themes": themes,
                "factor_family": families,
                "producer": {
                    "seat": PRODUCER_SEAT,
                    "id": PRODUCER_ID,
                    "owner_chain": PRODUCER_CHAIN,
                    "role": "挖掘执行层（只产候选与证据，不裁决、不上架、不接下游）",
                },
                "gate": GATE_STATE,
                "handoff": {
                    "downstream_role": None,
                    "status": "PENDING_ASSIGNMENT",
                    "note": "因子成型后换角色承接下游（老田 2026-11-21 裁定）；"
                            "角色名由老田指定，AI 不臆造、不代填。",
                },
                "trace": {
                    "derived": DERIVED,
                    "source_system": SOURCE_SYSTEM,
                    "source_file": SRC.name,
                    "purity": r.get("purity") or "",
                    "computable": bool(r.get("computable")),
                },
            }
            f.write(json.dumps(out, ensure_ascii=False) + "\n")
            n += 1

    manifest = {
        "contract": CONTRACT_VERSION,
        "created_at": datetime.now(timezone.utc).astimezone().isoformat(),
        "source": SRC.name,
        "source_rows": len(rows),
        "exported_rows": n,
        "dedup_dropped": len(rows) - n,
        "producer": {
            "seat": PRODUCER_SEAT,
            "id": PRODUCER_ID,
            "owner_chain": PRODUCER_CHAIN,
        },
        "gate": GATE_STATE,
        "handoff": {
            "downstream_role": None,
            "status": "PENDING_ASSIGNMENT",
            "decision_owner": "老田（主公）",
        },
        "scope_guard": {
            "writes_production_db": False,
            "writes_review_sheet": False,
            "writes_scan_ledger": False,
            "writes_stage": False,
            "writes_main_graph": False,
            "writes_quant_engine": False,
            "assigns_downstream_role": False,
        },
        "note": "统一出口=因子生产侧终点；下游承接（回测/择时/建仓/风控）"
                "由老田指定的另一角色接续，本出口不越界。",
    }
    MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("EXPORT_OK rows=%d dedup_dropped=%d" % (n, len(rows) - n))
    print("  " + str(EXPORT))
    print("  " + str(MANIFEST))
    return 0


def verify():
    errs = []
    if not EXPORT.exists() or not MANIFEST.exists():
        print("VERIFY_FAIL: 出口档缺失", file=sys.stderr)
        return 1
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    rows = [json.loads(l) for l in EXPORT.open(encoding="utf-8") if l.strip()]
    if len(rows) != m["exported_rows"]:
        errs.append("行数不符: %d != %d" % (len(rows), m["exported_rows"]))
    ids = set()
    for r in rows:
        if r.get("contract") != CONTRACT_VERSION:
            errs.append("契约版本异常: " + str(r.get("factor_id")))
            break
        if r["factor_id"] in ids:
            errs.append("因子ID重复: " + r["factor_id"])
            break
        ids.add(r["factor_id"])
        h = r.get("handoff") or {}
        mh = m.get("handoff") or {}
        mstatus = mh.get("status")
        mrole = mh.get("downstream_role")
        if mstatus == "ASSIGNED":
            # 老田已授权指定角色：每条必须等于授权角色且状态 ASSIGNED
            if h.get("downstream_role") != mrole or h.get("status") != "ASSIGNED":
                errs.append("回填与授权不一致: " + r["factor_id"])
                break
        elif mstatus == "PENDING_ASSIGNMENT":
            # 未授权态：必须留空，AI 不得代填
            if h.get("downstream_role") is not None:
                errs.append("下游角色被代填: " + r["factor_id"])
                break
        else:
            errs.append("handoff状态异常: " + str(mstatus))
            break
        if (r.get("producer") or {}).get("seat") != PRODUCER_SEAT:
            errs.append("产出席位异常: " + r["factor_id"])
            break
        if (r.get("trace") or {}).get("derived") != DERIVED:
            errs.append("derived 异常: " + r["factor_id"])
            break
    guard = m.get("scope_guard") or {}
    for k, v in guard.items():
        if v is not False:
            errs.append("越界标志: %s=%s" % (k, v))
    if errs:
        print("VERIFY_FAIL: " + " | ".join(errs[:5]), file=sys.stderr)
        return 1
    _mh = m.get("handoff") or {}
    _hdisp = ("assigned=" + str(_mh.get("downstream_role"))
              if _mh.get("status") == "ASSIGNED" else "unassigned")
    print("VERIFY_OK rows=%d unique_ids=%d handoff=%s guard=all_false"
          % (len(rows), len(ids), _hdisp))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    return verify() if a.verify else build_export()


if __name__ == "__main__":
    sys.exit(main())
