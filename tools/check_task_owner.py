# -*- coding: utf-8 -*-
"""check_task_owner.py — 任务账本 owner 字段校验闸门（2026-11-24）。

背景：账本 owner 字段没有校验，导致中文名 / 工具名 / 任务类别名 / 整句描述
都被塞进 owner。2026-11-24 实测 40 个执行主体里 13 个不在编制、其中 12 个是"填错"
而不是"漏填"（如 `田丰` 应为 `A0`、`ST1 席位（缠论分析师）` 应为 `ST1`）。

做法：白名单 = 编制真源全部 agent_id + 明确允许的占位值。
      逐条扫账本，不在白名单就报红，并列相似候选（difflib）。

用法：
  python -X utf8 tools/check_task_owner.py            # 人读报告
  python -X utf8 tools/check_task_owner.py --json     # 机读
  python -X utf8 tools/check_task_owner.py --strict   # 有违规时 rc=1（供巡检判断）

退出码：0 = 全部合规；1 = 有违规（仅 --strict）；2 = 读不到输入
只读，不改任何文件。
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import sys
from collections import Counter

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORG = os.path.join(REPO, "agent_platform", "registry", "org.json")
TASKS_CANDIDATES = [
    os.path.join(REPO, ".worktrees", "tasks.json"),
    os.path.join(REPO, "work", "tasks.json"),
]

# 允许出现在 owner 里的非席位值。每一个都要说清为什么允许。
ALLOWED_NON_SEAT = {
    "UNOWNED": "任务单确实缺 owner 的占位值",
    "unknown-agent": "历史遗留：2026-10 那批派单漏填字段，已停止新增（11 月 0 条）",
    "DSH-Lead": "会话执行身份：不是人事席位，是任务账本上的署名",
    "Codex·主控": "外部工具（Codex 线）遗留署名",
    "Codex": "外部工具遗留署名",
    "CodexWeb": "外部工具遗留署名",
    "Codex·Web": "外部工具遗留署名",
    "Codex·A": "外部工具遗留署名",
    "Codex-RAG后端": "外部工具遗留署名",
    "Trae·Worker": "外部工具（Trae IDE）遗留署名",
    "trae-main": "外部工具（Trae IDE）遗留署名",
    "TraeWork·GLM": "外部工具（Trae IDE）遗留署名",
}


def load_whitelist():
    """返回 (agent_ids:set, agent_info:dict)。读不到编制真源返回空集。"""
    try:
        d = json.load(open(ORG, encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print("读不到编制真源 %s: %s" % (ORG, exc), file=sys.stderr)
        return set(), {}
    ids, info = set(), {}
    for dep in d.get("departments") or []:
        dept = str(dep.get("cn_name") or dep.get("name") or "")
        for p in (dep.get("agent_profiles") or []):
            aid = str(p.get("agent_id") or "").strip()
            if aid:
                ids.add(aid)
                info[aid] = {"cn": p.get("cn_name") or p.get("name") or "",
                             "dept": dept, "grade": p.get("grade") or ""}
    # 指挥部成员可能只在 command_hq.members 里
    for m in (d.get("command_hq") or {}).get("members") or []:
        if isinstance(m, str) and m.strip():
            ids.add(m.strip())
    return ids, info


def load_tasks():
    for p in TASKS_CANDIDATES:
        if os.path.isfile(p):
            try:
                return json.load(open(p, encoding="utf-8")), p
            except (OSError, json.JSONDecodeError) as exc:
                print("账本解析失败 %s: %s" % (p, exc), file=sys.stderr)
    return None, None


def kind_of(owner, ids):
    """四态判定，顺序不可颠倒：先编制，再会话身份，再未认领，其余为未填。"""
    if owner in ids:
        return "seat"
    low = (owner or "").lower()
    for aid in ids:
        if aid.lower() == low:
            return "seat"
    if owner == "UNOWNED":
        return "unclaimed"
    if owner in ALLOWED_NON_SEAT:
        return "session" if owner.startswith(("DSH", "Codex")) else "unfilled"
    return "unfilled"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true", help="机读输出")
    ap.add_argument("--strict", action="store_true", help="有违规时 rc=1")
    ap.add_argument("--top", type=int, default=30, help="违规明细最多显示几条")
    args = ap.parse_args(argv)

    ids, info = load_whitelist()
    if not ids:
        print("白名单为空，无法校验", file=sys.stderr)
        return 2
    tasks, tpath = load_tasks()
    if tasks is None:
        print("找不到任务账本", file=sys.stderr)
        return 2

    rows = [(k, v) for k, v in tasks.items() if isinstance(v, dict)]
    kind_cnt = Counter()
    violations = []        # 不在白名单也不在 ALLOWED_NON_SEAT
    per_owner = Counter()

    for tid, v in rows:
        owner = (v.get("owner") or "").strip()
        per_owner[owner] += 1
        kind_cnt[kind_of(owner, ids)] += 1
        if owner in ids or owner in ALLOWED_NON_SEAT:
            continue
        if not owner:
            violations.append({"task_id": tid, "owner": "", "reason": "空值",
                               "hint": "", "desc": (v.get("desc") or "")[:40]})
            continue
        hint = ""
        # 中文名 → agent_id
        for aid, meta in info.items():
            if meta["cn"] and meta["cn"] == owner:
                hint = "应为 agent_id: %s（%s）" % (aid, meta["cn"])
                break
        if not hint:
            # 前缀 / 相似
            close = difflib.get_close_matches(owner, list(ids), n=2, cutoff=0.6)
            if close:
                hint = "相似席位: " + ", ".join(
                    "%s(%s)" % (c, info.get(c, {}).get("cn", "")) for c in close)
            else:
                head = owner.split("·")[0].split(" ")[0].upper()
                pref = [a for a in ids if a.upper().startswith(head) and len(head) >= 2]
                if pref:
                    hint = "前缀匹配: " + ", ".join(pref[:3])
        violations.append({"task_id": tid, "owner": owner, "reason": "不在白名单",
                           "hint": hint, "desc": (v.get("desc") or "")[:40]})

    result = {
        "ok": len(violations) == 0,
        "ledger": tpath,
        "whitelist_size": len(ids),
        "allowed_non_seat": len(ALLOWED_NON_SEAT),
        "tasks": len(rows),
        "kind_counts": dict(kind_cnt),
        "distinct_owners": len(per_owner),
        "violations": len(violations),
        "details": violations,
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print("账本: %s" % tpath)
        print("白名单: %d 个 agent_id + %d 个允许的非席位值" % (len(ids), len(ALLOWED_NON_SEAT)))
        print("任务: %d 条 / 不同 owner: %d 个" % (len(rows), len(per_owner)))
        print("\n四态分布（按任务条数）:")
        for k in ("seat", "session", "unfilled", "unclaimed"):
            print("  %-10s %d" % (k, kind_cnt.get(k, 0)))
        print("\n不在白名单的 owner: %d 个值" % len({v["owner"] for v in violations}))
        if violations:
            grouped = {}
            for v in violations:
                grouped.setdefault(v["owner"], []).append(v)
            for owner, items in sorted(grouped.items(), key=lambda kv: -len(kv[1]))[:args.top]:
                print("  %-28s %3d 条   %s" % (owner or "(空)", len(items), items[0]["hint"]))
        else:
            print("  （无）")

    if args.strict and violations:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
