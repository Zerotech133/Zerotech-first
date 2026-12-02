# -*- coding: utf-8 -*-
"""M3 台账闭环：debates.jsonl → 结论回写 → 裁决派单 → 统计（蓝图 §8.3 M3，CMP-171）。

台账（plan §4.4 逐字字段）：
    debate_id / topic / red / blue / rounds / scores / verdict /
    writeback_status / 派单引用(dispatch_ref)
    + reversed（翻案标注，由回写方显式判定，None=未判定）+ recorded_at

纪律：
    - debates.jsonl append-only：只追加不修改不删除；幂等键=debate_id。
    - 回写直接更新问题台账条目本身的状态字段（不造第二本账）。
    - 派单走 ZeroBound 原生任务主通道（CMP-129→154 实证：create_task 落账即真
      任务）；默认 dry_run=True 只构造 payload，真实派单必须显式注入 transport。
    - 翻案率 = reversed==True 占已判定条目比例；采纳率 = 结论已回写/已派单占比。
    - 全部产物 not_a_verdict=true，不触发交易/上线；终裁权归 D1 主席/议会厅/人。
"""

import json
import time
from pathlib import Path

LEDGER_SCHEMA = "debates_ledger/v1"
WRITEBACK_STATUSES = ("pending", "written_back", "dispatched", "rejected")
ADOPTED_STATUSES = ("written_back", "dispatched")


# ---------------------------------------------------------------- 台账行


def debate_to_entry(record, writeback_status="pending", dispatch_ref=None,
                    reversed_=None):
    """orchestrator 辩论 record → 台账行（字段按 plan §4.4）。"""
    return {
        "schema": LEDGER_SCHEMA,
        "debate_id": record["debate_id"],
        "topic_id": record.get("topic_id") or "",
        "source_entry_id": record.get("source_entry_id") or "",
        "topic": record.get("topic") or "",
        "red": {"seat": record["red"]["seat"], "binding": record["red"]["binding"]},
        "blue": {"seat": record["blue"]["seat"], "binding": record["blue"]["binding"]},
        "rounds": record.get("rounds"),
        "scores": {
            "score": record["score"]["score"],
            "grade": record["score"]["grade"],
            "dimensions": record["score"]["dimensions"],
            "schema": record["score"]["schema"],
        },
        "verdict": record.get("verdict") or "",
        "writeback_status": writeback_status,
        "dispatch_ref": dispatch_ref,
        "reversed": reversed_,
        "similarity": record.get("similarity"),
        "collapsed": record.get("collapsed"),
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "not_a_verdict": True,
        "advisory": True,
        "replaces_d1": False,
    }


# ---------------------------------------------------------------- append-only


def append_debate(path, entry):
    """追加一行到 debates.jsonl（append-only + debate_id 幂等键）。

    返回 {"ok": bool, "reason": str}；重复 debate_id → duplicate_debate_id
    （不重写不报错中断，调用方幂等重试安全）。
    """
    path = Path(path)
    for field in ("debate_id", "topic", "verdict"):
        if not entry.get(field):
            return {"ok": False, "reason": "missing_%s" % field}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("debate_id") == entry["debate_id"]:
                return {"ok": False, "reason": "duplicate_debate_id"}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return {"ok": True, "reason": "appended"}


def load_ledger(path):
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


# ---------------------------------------------------------------- 结论回写


def writeback_issue(entries, entry, status="written_back", reversed_=None,
                    note=""):
    """辩论结论回写问题台账（更新问题条目本身，不造第二本账）。

    entries: 问题台账 list[dict]（可含中文/英文字段名，按 id 匹配）。
    entry:   台账行（debate_to_entry 产物），按 source_entry_id 关联。
    status:  written_back / rejected（进 WRITEBACK_STATUSES）。
    reversed_: True=翻案（结论与原建议相悖）/ False=维持 / None=未判定。
    返回 {"ok", "reason", "entry_id", "entries"}（entries 为回写后的新列表，
    原列表不动——由调用方决定持久化方式）。
    """
    if status not in WRITEBACK_STATUSES:
        return {"ok": False, "reason": "bad_status", "entry_id": None,
                "entries": entries}
    target_id = entry.get("source_entry_id") or ""
    if not target_id:
        return {"ok": False, "reason": "no_source_entry_id", "entry_id": None,
                "entries": entries}
    out = []
    hit = False
    for item in entries:
        if not isinstance(item, dict):
            out.append(item)
            continue
        item_id = item.get("id") or item.get("entry_id") or item.get("issue_id")
        if item_id == target_id:
            hit = True
            updated = dict(item)
            updated["status"] = status
            updated["debate_writeback"] = {
                "debate_id": entry.get("debate_id"),
                "topic_id": entry.get("topic_id"),
                "verdict": entry.get("verdict"),
                "score": (entry.get("scores") or {}).get("score"),
                "reversed": reversed_,
                "note": note,
                "not_a_verdict": True,
                "written_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            }
            out.append(updated)
        else:
            out.append(item)
    if not hit:
        return {"ok": False, "reason": "entry_not_found", "entry_id": target_id,
                "entries": entries}
    return {"ok": True, "reason": "written_back", "entry_id": target_id,
            "entries": out}


# ---------------------------------------------------------------- 裁决派单


def dispatch_verdict(record, entry=None, create_task=None, dry_run=True,
                     assignee=None):
    """裁决 → ZeroBound 原生任务派单封装（默认 dry_run）。

    create_task: callable(payload: dict) -> task dict —— ZeroBound 原生
    create_task 的传输层注入点（CMP-129→154 主通道）。
    dry_run=True 时只构造 payload 不调用；create_task 为空且 dry_run=False
    → 拒绝（不提供裸网络实现，防误触真实派单）。
    """
    topic = record.get("topic") or ""
    payload = {
        "title": "[演练][not_a_verdict] 博弈裁决派单：%s" % topic[:80],
        "body": json.dumps({
            "kind": "debate_pipeline_verdict",
            "debate_id": record.get("debate_id"),
            "topic_id": record.get("topic_id"),
            "topic": topic,
            "verdict": record.get("verdict"),
            "score": (record.get("score") or {}).get("score"),
            "collapsed": record.get("collapsed"),
            "writeback_status": (entry or {}).get("writeback_status"),
            "not_a_verdict": True,
            "boundary": "博弈结论是议题输入不是执行指令；终裁权归 D1 主席/议会厅/人",
        }, ensure_ascii=False),
        "assignee": assignee or record["blue"]["seat"],
        "source": "agent_platform/debate_pipeline (CMP-171)",
    }
    if dry_run:
        return {"ok": True, "dry_run": True, "payload": payload,
                "task_ref": None}
    if create_task is None:
        return {"ok": False, "dry_run": False, "reason": "no_create_task_transport",
                "payload": payload, "task_ref": None}
    try:
        task = create_task(payload)
    except Exception as exc:  # noqa: BLE001 传输层失败不中断流水线
        return {"ok": False, "dry_run": False, "reason": "create_task_failed: %s" % exc,
                "payload": payload, "task_ref": None}
    return {"ok": True, "dry_run": False, "payload": payload,
            "task_ref": task}


# ---------------------------------------------------------------- 统计


def ledger_stats(path):
    """翻案率/采纳率（plan §4.4）。

    翻案率 = reversed==True / reversed 已判定（True+False）条目；
    采纳率 = writeback_status ∈ {written_back, dispatched} / 总条数。
    """
    rows = load_ledger(path)
    total = len(rows)
    judged = [r for r in rows if r.get("reversed") in (True, False)]
    reversed_count = len([r for r in judged if r["reversed"] is True])
    adopted = len([r for r in rows if r.get("writeback_status") in ADOPTED_STATUSES])
    by_verdict = {}
    for r in rows:
        v = r.get("verdict") or "unknown"
        by_verdict[v] = by_verdict.get(v, 0) + 1
    return {
        "schema": LEDGER_SCHEMA + "/stats",
        "total": total,
        "reversal_rate": round(reversed_count / len(judged), 4) if judged else None,
        "reversal_judged": len(judged),
        "reversed_count": reversed_count,
        "adoption_rate": round(adopted / total, 4) if total else None,
        "adopted_count": adopted,
        "by_verdict": by_verdict,
        "not_a_verdict": True,
    }
