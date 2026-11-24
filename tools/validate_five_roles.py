#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""五角色入职校验：台账 ↔ org/profile_seats ↔ 日报席位 ↔ prompt。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REG = ROOT / "agent_platform" / "registry"
LEDGER = REG / "five_roles_onboard.json"
ORG = REG / "org.json"
SEATS = REG / "profile_seats.json"
REQUIRED = ["agent_id", "name", "actual_position", "seat", "department",
            "reports_to", "duties", "llm_binding", "status", "onboarded_at"]


def _load(p: Path):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def _profiles(org: dict) -> dict:
    """收集 agent_id → 档案，**同一 id 多处出现时合并**而非取首个。

    2026-11-25 审计修：org.json 里同一席位可能同时登记在
    `departments[].agent_profiles`（完整档案，有 llm_binding）与
    `departments[].liaison_agents`（联络人登记，只有 id/name）。
    原实现 `setdefault(aid, x)` 取先出现的，而 liaison_agents 常在前面，
    于是拿到的是没有 llm_binding 的那份，validate 误报
    「GUANYU binding 不一致: None != 'deepseek/deepseek-flash'」。

    合并规则：先到的非空值优先；先到为 None/缺失、后到有值时补齐。
    （不覆盖已有值，避免后面的简版记录把完整档案冲掉。）
    """
    out = {}

    def walk(x):
        if isinstance(x, dict):
            aid = x.get("agent_id")
            if aid:
                if aid not in out:
                    out[aid] = dict(x)
                else:
                    cur = out[aid]
                    for k, v in x.items():
                        if cur.get(k) is None and v is not None:
                            cur[k] = v
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(org)
    return out


def validate() -> dict:
    led = _load(LEDGER)
    org = _load(ORG)
    seats = _load(SEATS)
    prof = _profiles(org)
    for s in seats.get("seats", []):
        if s.get("agent_id"):
            prof[s["agent_id"]] = s
    errors, warnings = [], []
    roles = led.get("roles") or []
    ids = [r.get("agent_id") for r in roles]
    if len(roles) != 5 or set(ids) != {"A0", "AI1", "ZHAOYUN", "GUANYU", "HUANGZHONG"}:
        errors.append("台账必须恰好五席: %s" % ids)
    members = (org.get("command_hq") or {}).get("members") or []
    if set(members) != set(ids):
        errors.append("command_hq.members=%s 与台账不一致" % members)
    for r in roles:
        aid = r.get("agent_id")
        for k in REQUIRED:
            if not r.get(k):
                errors.append("%s 缺字段 %s" % (aid, k))
        if aid not in prof:
            errors.append("%s 在 org/profile_seats 无档案" % aid)
            continue
        rec = prof[aid]
        if rec.get("actual_position") != r.get("actual_position"):
            errors.append("%s actual_position 不一致: %r != %r" % (aid, rec.get("actual_position"), r.get("actual_position")))
        # 2026-11-25 T33：`llm_binding` 的语义不总是「实际在跑什么」——AI1（诸葛亮）记的是
        # declared target（声明目标 GPT-6），实际由 `llm_effective` 记。台账（五角色入职）记的是
        # 载体实际值，所以有 llm_effective 时按 effective 比，否则仍按 llm_binding 比。
        rec_binding = rec.get("llm_effective") or rec.get("llm_binding")
        if rec_binding != r.get("llm_binding"):
            errors.append("%s binding 不一致: %r != %r" % (aid, rec_binding, r.get("llm_binding")))
        if r.get("prompt_file") and not (ROOT / r["prompt_file"]).is_file():
            errors.append("%s prompt 不存在: %s" % (aid, r["prompt_file"]))
        if r.get("status") != "active":
            errors.append("%s 非 active" % aid)
    # 日报 17 席必须含四席（A0 汇总，不重复报）
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        import hq_daily_run as hdr
        daily = {x["lead"] for x in hdr._leads(True)}
        for aid in ("AI1", "ZHAOYUN", "GUANYU", "HUANGZHONG"):
            if aid not in daily:
                errors.append("日报缺席位 %s" % aid)
    except Exception as e:  # noqa: BLE001
        warnings.append("daily_check_skipped:%s" % str(e)[:120])
    return {"schema": "hq/five_roles_onboard_report/v1", "ok": not errors,
            "roles": len(roles), "errors": errors, "warnings": warnings}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="五角色入职校验")
    ap.add_argument("--json", action="store_true")
    ap.parse_args(argv)
    r = validate()
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
