# -*- coding: utf-8 -*-
"""grade_approvals.py — 按工作流给任务定审批级（参考情报部马超模式，2026-11-25）。

老田的口径：
  「该马超审批的才该马超审批；马超审批不了的重特大决定才到人。
    正常情况 AI 和 AI 互相讨论出最真实的答案。」

所以审批分三级，判据可机检：
  L1 部门内  —— 部门主官自己批（如情报部 = INTEL0 马超）
  L2 跨部门  —— 参谋长线 A0（跨部门依赖、契约变更、涉及两个部门）
  L3 重特大  —— 人（老田）定夺：资金/交易、不可逆删除、改编制、密钥、对外承诺、生产发布

本工具**只判级、出建议**，不改任务状态、不派单。

用法：
  python -X utf8 tools/grade_approvals.py                    # 判现有在办任务
  python -X utf8 tools/grade_approvals.py --desc "改 org.json"
  python -X utf8 tools/grade_approvals.py --json
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

AP = REPO / "agent_platform"
ORG = AP / "registry" / "org.json"
OUT = REPO / "work" / "p1"
BEIJING = timezone(__import__("datetime").timedelta(hours=8))

import build_console_data as B  # noqa: E402

# ---- L3 重特大：人定夺（判据是「后果不可逆或动用真实资源」）----
L3_RULES = [
    # 2026-11-30 P1-b：原来这条里带裸 `ledger`，把「FLOW-LEDGER」（飞书流水台账，
    # 纯技术对象）判成资金交易 → D-20261130-002/003 的技术债卡被判 L3、卡在老田署批。
    # 收窄成真正的资金台账语义：`资金台账`/`交易流水` 命中，`FLOW-LEDGER`/`ledger.json`/
    # `ledgerwrite` 不再命中；`paper_book` 与其余资金词原样保留。
    ("资金/交易", r"实盘|下单|交易执行|资金|预算|划转|出金|入金|paper_book|资金台账|交易流水|下单接口"),
    ("不可逆删除", r"删除|清空|drop\s+table|rm\s+-rf|truncate|覆盖生产|reset\s+--hard"),
    ("改编制", r"org\.json|hr/.*resume|纳编|入编|改编制|定名号|岗位调整"),
    ("密钥/凭据", r"密钥|secret|token|api[_-]?key|凭据|授权码"),
    ("对外承诺", r"对外|客户|合作方|监管|发布上线|公网|prd\s*发布|正式版"),
    ("生产变更", r"生产环境|重启生产|改端口|计划任务增删|nginx|防火墙"),
]

# ---- L2 跨部门：参谋长线 ----
L2_RULES = [
    ("跨部门依赖", r"跨部门|协同|依赖.*产出|等.*回执|对接|联调"),
    ("契约变更", r"契约|schema|接口变更|字段新增|协议"),
    ("多部门参与", r"(研发|量化|情报|数据智能|质量|产品|运行体|风控|市场|合规|通信).{0,12}(研发|量化|情报|数据智能|质量|产品|运行体|风控|市场|合规|通信)"),
]

ACTIVE = ("doing", "review", "blocked", "open")


def say(*args, **kwargs):
    """诊断/叙述输出（**必须 stderr**）。

    2026-12-01 t45：`--json` 模式下 stdout **只允许有 JSON**。这些中文叙述行原来打 stdout，
    把 `meeting_to_dispatch --json` 的输出污染成「会议来源: …\n{…}」，下游 json.loads 直接
    `Expecting value: line 1 column 1`（run_meeting_dispatch_daily 为此写了「从末段第一个 { 解析」
    的绕法，已一并改回正常解析）。人看终端时 stderr 一样可见。
    """
    kwargs.pop("file", None)
    print(*args, file=sys.stderr, **kwargs)


def load_org():
    try:
        return json.loads(ORG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"departments": []}


def build_matrix(org):
    """部门 → 主官。判据：部门内 reports_to 指向 A0/老田 的席，取 A0 优先、再按职级。"""
    seats, cands = {}, {}
    for dep in (org.get("departments") or []):
        dept = str(dep.get("cn_name") or dep.get("name") or dep.get("dept_id") or "")
        for pr in (dep.get("agent_profiles") or []):
            aid = str(pr.get("agent_id") or "").strip()
            if not aid:
                continue
            rt = str(pr.get("reports_to") or "").strip()
            seats[aid] = {"dept": dept, "cn": str(pr.get("cn_name") or ""),
                          "grade": str(pr.get("grade") or ""), "reports_to": rt}
            if rt in ("A0", "老田"):
                cands.setdefault(dept, []).append(aid)
    heads = {}
    for dept, aids in cands.items():
        # A0 自己优先（参谋长线主官就是 A0），其次 E1 先于 E2/E3，再按 id
        aids.sort(key=lambda a: (0 if a == "A0" else 1,
                                 (seats[a]["grade"] or "E9"), a))
        heads[dept] = aids[0]
    return seats, heads


def grade(desc: str, project: str, seats: dict, heads: dict, owner: str = ""):
    """→ (level, approver, reasons[])。判据顺序 L3 > L2 > L1。"""
    text = "%s %s" % (desc or "", project or "")
    reasons = []
    for name, pat in L3_RULES:
        if re.search(pat, text, re.I):
            reasons.append("L3·%s" % name)
    if reasons:
        return "L3", "老田", reasons
    for name, pat in L2_RULES:
        if re.search(pat, text, re.I):
            reasons.append("L2·%s" % name)
    if reasons:
        return "L2", "A0", reasons
    dept = (seats.get(owner) or {}).get("dept") or ""
    head = heads.get(dept)
    if not dept:
        # owner 不在编制（DSH-Lead/田丰这类会话身份）：没有部门主官可批，按参谋长线
        return "L2", "A0", ["L2·owner 不在编制，无部门主官，归参谋长线"]
    if head and owner == head:
        return "L1", head, ["L1·主官自批（%s）" % dept]
    if head:
        return "L1", head, ["L1·部门内（%s 主官）" % dept]
    return "L2", "A0", ["L2·部门无主官，归参谋长线"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="任务审批分级（只判级，不改状态）")
    ap.add_argument("--desc", default="", help="只判一条描述")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    org = load_org()
    seats, heads = build_matrix(org)
    tasks = B.load_tasks()

    if args.desc:
        lv, who, why = grade(args.desc, "", seats, heads, "INTEL0")
        # 2026-12-01 t45：诊断行走 stderr；--json 时 stdout 只吐一个 JSON 对象。
        # 原来这里只打一句中文，`--json` 的 stdout 是空的（下游 json.loads 直接失败）。
        say("%s → 审批人 %s｜%s" % (lv, who, "；".join(why)))
        if args.json:
            print(json.dumps({"desc": args.desc, "level": lv, "approver": who,
                              "reasons": why}, ensure_ascii=False))
        return 0

    rows = []
    for tid, v in tasks.items():
        if not isinstance(v, dict) or v.get("status") not in ACTIVE:
            continue
        owner = str(v.get("seat_owner") or v.get("owner") or "")
        lv, who, why = grade(str(v.get("desc") or ""), str(v.get("project") or ""),
                             seats, heads, owner)
        rows.append({"task_id": tid, "status": v.get("status"), "owner": owner,
                     "dept": (seats.get(owner) or {}).get("dept") or "（未归属）",
                     "level": lv, "approver": who, "reasons": why,
                     "desc": str(v.get("desc") or "")[:110]})
    rows.sort(key=lambda r: ({"L3": 0, "L2": 1, "L1": 2}[r["level"]], r["task_id"]))

    matrix = {
        "generated_at": datetime.now(BEIJING).isoformat(timespec="seconds"),
        "policy": {
            "L1_部门内": "部门主官自己批（情报部=INTEL0 马超）",
            "L2_跨部门": "参谋长线 A0",
            "L3_重特大": "人（老田）定夺：资金/交易、不可逆删除、改编制、密钥、对外承诺、生产变更",
        },
        "l3_rules": [{"name": n, "pattern": p} for n, p in L3_RULES],
        "l2_rules": [{"name": n, "pattern": p} for n, p in L2_RULES],
        "department_heads": heads,
        "active_tasks": rows,
        "tally": dict(collections.Counter(r["level"] for r in rows)),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "approval_matrix.json").write_text(
        json.dumps(matrix, ensure_ascii=False, indent=1), encoding="utf-8")

    if args.json:
        print(json.dumps(matrix, ensure_ascii=False, indent=1))
        return 0
    say("在办任务 %d 条 → %s" % (len(rows), json.dumps(matrix["tally"], ensure_ascii=False)))
    say("\n部门主官：", "、".join("%s=%s" % (k, v) for k, v in list(heads.items())[:12]))
    for lv in ("L3", "L2", "L1"):
        sub = [r for r in rows if r["level"] == lv]
        if not sub:
            continue
        say("\n--- %s（%d 条，审批人 %s）---" % (lv, len(sub), sub[0]["approver"]))
        for r in sub[:8]:
            say("  %-40s %-6s %-10s %s" % (r["task_id"][:40], r["owner"][:8],
                                             "/".join(r["reasons"])[:24], r["desc"][:52]))
        if len(sub) > 8:
            say("  … 另 %d 条" % (len(sub) - 8))
    say("\n产物：work/p1/approval_matrix.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
