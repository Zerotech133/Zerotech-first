# -*- coding: utf-8 -*-
"""tools/sign_gate_cli.py —— L2/黑天鹅动作审批登记入口（SIGN-GATE-ORDER-v1 G3）。

两个子命令（均幂等，复用 engine/approvals.ApprovalStore）：
  submit  —— 席位申报一条待批动作（decision=pending 登记，等 A0 批）
  adopt   —— A0 批准/否决（写 approvals.db 终态，产生 approval_id 凭据）
  check   —— 查凭据（serve enforce 模式同款查询，供人核）

纪律：审批 ≠ 执行；本 CLI 只登记与查询，不代执行任何动作。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

_PLATFORM = Path(__file__).resolve().parents[1]
_AP = _PLATFORM / "agent_platform"
for p in (str(_PLATFORM), str(_AP)):
    if p not in sys.path:
        sys.path.insert(0, p)

from contracts.objects import Approval  # noqa: E402
from engine.approvals import ApprovalStore  # noqa: E402

DB = _AP / "data" / "approvals" / "approvals.db"


def _store() -> ApprovalStore:
    return ApprovalStore(DB)


def _content_hash(seat: str, action: str) -> str:
    return hashlib.sha256(
        ("%s|%s" % (seat, action)).encode("utf-8")).hexdigest()[:16]


def cmd_submit(args) -> int:
    store = _store()
    key = "sign-gate:%s:%s" % (args.seat, _content_hash(args.seat, args.action))
    approval, replayed = store.record(Approval(
        target_type="sign_gate_action",
        target_id="%s:%s" % (args.seat, args.action[:80]),
        from_status="pending",
        to_status="pending_review",
        decision="approved",   # 记录申报事实；to_status 表明待审
        decided_by=args.seat,
        reason="submit: " + (args.reason or ""),
        idempotency_key=key,
        content_hash=_content_hash(args.seat, args.action),
    ))
    print(json.dumps({
        "ok": True, "approval_id": approval.approval_id,
        "replayed": replayed, "status": "pending_review",
        "note": "已登记待批；enforce 模式下凭 approval_id 过闸",
    }, ensure_ascii=False, indent=1))
    return 0


def cmd_adopt(args) -> int:
    store = _store()
    key = "sign-gate-adopt:%s:%s" % (args.approval_id, args.decision)
    approval, replayed = store.record(Approval(
        target_type="sign_gate_action",
        target_id=args.approval_id,
        from_status="pending_review",
        to_status=("adopted" if args.decision == "approved" else "rejected"),
        decision=args.decision,
        decided_by=args.signed_by,
        reason=args.reason or "",
        idempotency_key=key,
    ))
    print(json.dumps({
        "ok": True, "approval_id": approval.approval_id,
        "decision": args.decision, "replayed": replayed,
        "signed_by": args.signed_by,
    }, ensure_ascii=False, indent=1))
    return 0


def cmd_check(args) -> int:
    store = _store()
    hits = store.list(target_type="sign_gate_action",
                      target_id=args.approval_id)
    rows = [h.to_dict() if hasattr(h, "to_dict") else dict(h) for h in hits]
    adopted = any(
        r.get("decision") == "approved"
        and str(r.get("to_status")) == "adopted" for r in rows)
    print(json.dumps({
        "ok": True, "approval_id": args.approval_id,
        "records": rows, "adopted": adopted,
        "gate_pass": adopted,
    }, ensure_ascii=False, indent=1))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="签字闸审批登记入口")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("submit", help="席位申报待批动作")
    sp.add_argument("--seat", required=True)
    sp.add_argument("--action", required=True)
    sp.add_argument("--reason", default="")
    sp.set_defaults(fn=cmd_submit)
    ap2 = sub.add_parser("adopt", help="A0 批准/否决")
    ap2.add_argument("--approval-id", required=True)
    ap2.add_argument("--decision", choices=["approved", "rejected"], required=True)
    ap2.add_argument("--signed-by", required=True)
    ap2.add_argument("--reason", default="")
    ap2.set_defaults(fn=cmd_adopt)
    cp = sub.add_parser("check", help="查凭据")
    cp.add_argument("--approval-id", required=True)
    cp.set_defaults(fn=cmd_check)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
