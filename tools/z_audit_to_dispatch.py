# -*- coding: utf-8 -*-
"""把审计发现变成派单（2026-11-25）。

闭环最后一环：
  审计发现脏点 → 归并成可执行的整改任务 → 入派单队列（proposed）
  → 部门主官在台面上批 → 承接方改 → 再跑 z_audit_all 看脏点是否下降

按类别归并（不逐条派 69 张单，那没人看得完）：
  R1 任务账本空字段（desc/worktree/owner）
  R2 无效建单（aborted 描述过短 / 当天建当天废）
  R3 质询卡无实质答复（乱码/过短/套话）
  R4 建议重复归并规则固化

用法：
  python -X utf8 tools\\z_audit_to_dispatch.py            # dry-run，只打印将要派的单
  python -X utf8 tools\\z_audit_to_dispatch.py --apply    # 真入队（写 work/p1/dispatch_queue.jsonl）
"""
from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

D = importlib.import_module("dispatch_task")
Q = importlib.import_module("z_audit_ledger_quality")
G = importlib.import_module("grade_approvals")


def build_tickets(stats):
    """把审计 stats 归并成「一张单说清一件事」的整改任务。"""
    t = []
    desc_empty = stats.get("done_desc_empty") or 0
    no_wt = stats.get("done_no_worktree") or 0
    no_owner = stats.get("done_owner_empty") or 0
    if desc_empty or no_wt or no_owner:
        t.append(dict(
            key="R1-任务账本空字段",
            desc=("清理任务账本空字段：done 但 desc 为空 %d 条、无 worktree 字段 %d 条、"
                  "owner 为空 %d 条。要求：逐条回填或标 retired，不得静默保留空壳完成记录；"
                  "完成后审计脚本质量段的 A 段三项应为 0。"
                  % (desc_empty, no_wt, no_owner)),
            assignee="DOC1",
            project="data-quality",
        ))
    ab_short = stats.get("aborted_short") or 0
    ab_same = stats.get("aborted_same_day") or 0
    if ab_short or ab_same:
        t.append(dict(
            key="R2-无效建单清理",
            desc=("清理无效建单：aborted 里描述 <10 字 %d 条、建单当天就废 %d 条。"
                  "要求：补齐废弃原因或合并到有效任务；完成后 D 段相应计数为 0。"
                  % (ab_short, ab_same)),
            assignee="ARCH1",
            project="data-quality",
        ))
    aq = stats.get("answer_quality") or {}
    weak = ((aq.get("乱码/解码失败") or 0) + (aq.get("过短") or 0) + (aq.get("模板套话") or 0))
    if weak:
        t.append(dict(
            key="R3-质询卡补答",
            desc=("补齐质询卡答复：%d 张卡的答复是乱码/过短/套话，不构成有效闭环"
                  "（清单见 work/p1/reply_fix/ 的催办稿）。要求：逐条书面答复 + 可核证据"
                  "（路径/命令/任务号/时间戳）+ 整改动作与责任人；不适用则写明理由作废。"
                  "完成后审计脚本质量段的 B 段「无实质」应为 0。" % weak),
            assignee="INTEL0",
            project="data-quality",
        ))
    dup = stats.get("signal_dup_groups") or 0
    if dup:
        t.append(dict(
            key="R4-建议去重规则固化",
            desc=("建议归并规则固化：当前 %d 组建议是同一件事拆成多条（如某计划任务连续失败六天报六条）。"
                  "要求：在生成侧按「任务号/锚名」去重并累计失败次数，而不是每条失败各生成一条建议；"
                  "台面保留 raw/merged 双计数。完成后 dup_groups 应显著下降。"
                  % dup),
            assignee="PM1",
            project="data-quality",
        ))
    return t


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="审计脏点 → 派单（默认 dry-run）")
    ap.add_argument("--apply", action="store_true", help="真入队（默认只打印）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    stats = Q.main()          # 会打印四段审计，返回计数
    tickets = build_tickets(stats)
    org = G.load_org()
    seats, heads = G.build_matrix(org)
    state = D.fold()

    out = []
    for tk in tickets:
        r = D.propose(tk["desc"], tk["project"], tk["assignee"], seats, heads, state,
                      dry=not args.apply)
        out.append(dict(tk, **r))
        if args.apply and "skipped" not in r:
            state = D.fold()   # 重新折叠，保证下一张单号递增

    if args.json:
        import json
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0

    print('\n' + '=' * 78)
    print('审计脏点 → 整改派单（%s）' % ('已入队' if args.apply else 'dry-run 未写盘'))
    print('=' * 78)
    for r in out:
        if "skipped" in r:
            print('  skip  %-20s 已在队列（%s，当前 %s）' % (r["key"], r.get("tid"), r.get("status")))
        else:
            print('  + %-20s %s → 审批人 %-8s 承接 %-8s %s' % (
                r["key"], r["level"], r["approver"], r["assignee"], r["tid"]))
            print('      %s' % '；'.join(r.get("reasons") or []))
    print('-' * 78)
    print('共 %d 张单；其中新入队 %d 张' % (
        len(out), sum(1 for r in out if "skipped" not in r)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
