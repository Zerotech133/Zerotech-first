"""O3 hard gate: refuse any quant training config until the eval-set granularity is frozen.

Stage 0 isolated deliverable. Read-only: never writes, never launches anything.
Two modes:
  DRAFT  - top-level _stage present (field-change checklist). All data/eval
           fields must stay PENDING / P0_BLOCKED; no real values allowed.
  REAL   - a renderable config (project/remote/data/train/eval). Always BLOCK
           unless --frozen-ticket matches cfg["eval_freeze_ticket"], and no
           placeholder values remain in the three guarded fields.

Exit codes: 0 = PASS, 2 = BLOCK, 1 = usage/IO error.
Run `--selftest` for the built-in falsifier suite (in-memory, no file writes).
"""

import argparse
import copy
import json
import os
import sys

PASS = "PASS"
BLOCK = "BLOCK"

GUARDED_FIELDS = ("data.datasets", "data.normalize_files", "eval.tasks")
PLACEHOLDER_HINTS = ("PENDING", "TBD", "TODO", "PLACEHOLDER", "FIXME")
DEFAULT_DRAFT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "config.quant-v1.json")


def _mode(cfg):
    if "_stage" in cfg:
        return "DRAFT"
    if all(k in cfg for k in ("project", "remote", "data", "train", "eval")):
        return "REAL"
    return "UNKNOWN"


def _placeholder(value):
    if isinstance(value, str):
        upper = value.upper()
        return any(h in upper for h in PLACEHOLDER_HINTS)
    if isinstance(value, (list, tuple)):
        return any(_placeholder(v) for v in value)
    if isinstance(value, dict):
        return any(_placeholder(v) for v in value.values())
    return False


def evaluate(cfg, frozen_ticket=None):
    """Return (status, mode, violations list)."""
    mode = _mode(cfg)
    bad = []

    if mode == "UNKNOWN":
        return BLOCK, mode, ["config is neither a stage0 draft nor a renderable config"]

    if mode == "DRAFT":
        if cfg.get("_deployable") is not False:
            bad.append("_deployable must be false on a stage0 draft")
        if cfg.get("_renderable") is not False:
            bad.append("_renderable must be false on a stage0 draft")

        changes = {c.get("field"): c for c in cfg.get("field_changes", [])}
        for field in GUARDED_FIELDS:
            entry = changes.get(field)
            if entry is None:
                bad.append("missing guarded field: " + field)
                continue
            if entry.get("status") != "P0_BLOCKED":
                bad.append(field + " status must be P0_BLOCKED, got " +
                           repr(entry.get("status")))
            target = entry.get("quant_target")
            if not isinstance(target, str) or not target.startswith("PENDING"):
                bad.append(field + " quant_target must be a PENDING_* string, got " +
                           repr(target))
            if isinstance(target, (list, dict, int, float)):
                bad.append(field + " quant_target has a concrete value")

        pre = {p.get("id"): p for p in cfg.get("batch2_preconditions", [])}
        b22 = pre.get("B2-2")
        if b22 is None or b22.get("status") != "PENDING":
            bad.append("B2-2 (eval-set frozen) must stay PENDING")

    else:  # REAL
        ticket = cfg.get("eval_freeze_ticket")
        if not frozen_ticket or not ticket or ticket != frozen_ticket:
            bad.append("no matching freeze ticket: --frozen-ticket is required "
                       "and must equal cfg.eval_freeze_ticket")
        data = cfg.get("data", {})
        ev = cfg.get("eval", {})
        for name, value in (("data.datasets", data.get("datasets")),
                            ("data.normalize_files", data.get("normalize_files")),
                            ("eval.tasks", ev.get("tasks"))):
            if value is None:
                bad.append("missing real value: " + name)
            elif _placeholder(value):
                bad.append("placeholder still present: " + name)
        if not cfg.get("frozen_eval_set"):
            bad.append("frozen_eval_set manifest path is required for a real config")

    return (PASS if not bad else BLOCK), mode, bad


def selftest():
    with open(DEFAULT_DRAFT, "r", encoding="utf-8") as fh:
        base = json.load(fh)

    cases = []

    def add(name, cfg, expect, ticket=None):
        cases.append((name, cfg, expect, ticket))

    add("S1 real stage0 draft stays PASS", base, PASS)

    c = copy.deepcopy(base)
    for x in c["field_changes"]:
        if x["field"] == "data.datasets":
            x["quant_target"] = ["quant_t1_train.jsonl"]
    add("S2 concrete datasets value -> BLOCK", c, BLOCK)

    c = copy.deepcopy(base)
    for x in c["field_changes"]:
        if x["field"] == "eval.tasks":
            x["quant_target"] = "27B baseline 0.7921"
    add("S3 concrete eval baseline -> BLOCK", c, BLOCK)

    c = copy.deepcopy(base)
    c["_renderable"] = True
    add("S4 draft marked renderable -> BLOCK", c, BLOCK)

    c = copy.deepcopy(base)
    for p in c["batch2_preconditions"]:
        if p["id"] == "B2-2":
            p["status"] = "READY"
    add("S5 eval-set precondition flipped -> BLOCK", c, BLOCK)

    real = {
        "project": "quant-v1",
        "remote": {"output_dir": "D:/outputs/quant-v1-sft"},
        "data": {"datasets": ["t1_canon"], "normalize_files": ["t1_train.jsonl"]},
        "train": {"cutoff_len": 512},
        "eval": {"tasks": [{"name": "T2", "kind": "classify"}]},
    }
    add("S6 real config without ticket -> BLOCK", real, BLOCK)

    c = copy.deepcopy(real)
    c["eval_freeze_ticket"] = "FREEZE_QUANT_V1"
    c["frozen_eval_set"] = "deliverables/quant_gpu_reuse_stage0/frozen_eval_set.json"
    add("S7 real config with matching ticket -> PASS", c, PASS, "FREEZE_QUANT_V1")

    c = copy.deepcopy(real)
    c["eval_freeze_ticket"] = "FREEZE_QUANT_V1"
    c["frozen_eval_set"] = "deliverables/quant_gpu_reuse_stage0/frozen_eval_set.json"
    c["data"]["datasets"] = ["PENDING_TBD"]
    add("S8 real config with placeholder -> BLOCK", c, BLOCK, "FREEZE_QUANT_V1")

    ok = 0
    for name, cfg, expect, ticket in cases:
        status, mode, bad = evaluate(cfg, ticket)
        hit = status == expect
        ok += int(hit)
        print(("OK  " if hit else "FAIL") + " " + name +
              " | got=" + status + "/" + mode + " expect=" + expect +
              (" | " + "; ".join(bad) if bad else ""))
    print("SELFTEST " + str(ok) + "/" + str(len(cases)))
    return 0 if ok == len(cases) else 2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path", nargs="?", default=DEFAULT_DRAFT)
    ap.add_argument("--frozen-ticket", default=None)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    try:
        with open(args.path, "r", encoding="utf-8") as fh:
            cfg = json.load(fh)
    except Exception as exc:
        print("O3_GATE ERROR " + type(exc).__name__ + ": " + str(exc))
        return 1

    status, mode, bad = evaluate(cfg, args.frozen_ticket)
    print("O3_GATE " + status + " mode=" + mode + " path=" + args.path)
    for line in bad:
        print("  VIOLATION " + line)
    return 0 if status == PASS else 2


if __name__ == "__main__":
    sys.exit(main())
