# -*- coding: utf-8 -*-
"""tools/dispatch_task.py `--regrade` 单测（2026-11-30 t15）。

要解的病灶：`level`/`approver` 是 propose() 时写死的；规则改对（t3 收窄 ledger）之后
存量卡仍存旧值，而 `--approve` 只读 `cur["approver"]` → 原审批人以外的人永远签不了
（实测原文 `审批人不符：该单定级 L3，审批人应为 老田；实际 --by A0`）。

锁住：
  ① 正向：--regrade --apply 追加 regraded，fold 后 level/approver 变新值，随后新审批人能批
  ② 负向1：定级本来就对 → 「无需变更」、零事件
  ③ 负向2：fold 只对 level/approver/reasons 放行「后者覆盖」，desc/assignee/project 仍先到先得
  ④ 负向3：只改一张，其它卡前后快照不变
  ⑤ 可追溯：事件带 from/to、规则指纹、by、at
  ⑥ 默认 dry-run 不写盘
"""
from __future__ import annotations

import json
import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import dispatch_task as D  # noqa: E402
import grade_approvals as G  # noqa: E402

# 这句 desc 不含任何 L3/L2 触发词，按现行规则会判成 L1（研发部主官 ARCH1 自批）
PLAIN_DESC = "补一个内部小工具的函数注释"


def make_queue(tmp_path, cards):
    """cards: [{tid, level, approver, assignee, desc, project, then:[...]}]"""
    q = tmp_path / "q.jsonl"
    rows = []
    for c in cards:
        rows.append({"event": "proposed", "tid": c["tid"],
                     "desc": c.get("desc", PLAIN_DESC), "desc_key": c["tid"],
                     "project": c.get("project", "general"),
                     "assignee": c.get("assignee", "ARCH1"), "dept": "",
                     "level": c.get("level", "L3"),
                     "approver": c.get("approver", "老田"),
                     "reasons": c.get("reasons", ["L3·资金/交易"]),
                     "meeting_id": c.get("meeting_id", "REVIEW-20261129"),
                     "ref_task": "", "created_at": "2026-11-30T04:43:44+08:00"})
        for ev in c.get("then", []):
            rows.append(dict(ev, tid=c["tid"], at="2026-11-30T05:00:00+08:00"))
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    return q


def events(q):
    return [json.loads(l) for l in q.read_text(encoding="utf-8").splitlines() if l.strip()]


def current_level(desc, assignee="ARCH1", project="general"):
    seats, heads = G.build_matrix(G.load_org())
    return G.grade(desc, project, seats, heads, assignee)


# ------------------------------------------------------------------ ① 正向
def test_regrade_then_approve_by_new_approver(tmp_path, capsys):
    q = make_queue(tmp_path, [{"tid": "D-R-001", "level": "L3", "approver": "老田"}])
    lv, who, _ = current_level(PLAIN_DESC)
    assert (lv, who) == ("L1", "ARCH1"), "测试前提变了：这句 desc 现在判成 %s/%s" % (lv, who)

    rc = D.main(["--regrade", "D-R-001", "--apply", "--by", "gate-engineer",
                 "--queue", str(q)])
    capsys.readouterr()
    assert rc == 0

    st = D.fold(q)["D-R-001"]
    assert (st["level"], st["approver"]) == ("L1", "ARCH1")
    ev = events(q)[-1]
    assert ev["event"] == "regraded"
    assert (ev["from_level"], ev["from_approver"]) == ("L3", "老田")
    assert (ev["to_level"], ev["to_approver"]) == ("L1", "ARCH1")
    assert ev["rules"] == D.rules_fingerprint()
    assert ev["by"] == "gate-engineer" and ev["at"]
    assert st["status"] == "proposed", "regrade 不许改状态"

    # 新审批人签得动了（旧审批人之外的人以前会被 rc=3 挡）
    rc2 = D.main(["--approve", "D-R-001", "--by", "ARCH1", "--queue", str(q)])
    capsys.readouterr()
    assert rc2 == 0
    assert D.fold(q)["D-R-001"]["status"] == "approved"


def test_old_approver_would_have_been_refused(tmp_path, capsys):
    """对照：没 regrade 之前，ARCH1 签不了（锁住修复的必要性）。"""
    q = make_queue(tmp_path, [{"tid": "D-R-002", "level": "L3", "approver": "老田"}])
    rc = D.main(["--approve", "D-R-002", "--by", "ARCH1", "--queue", str(q)])
    out = capsys.readouterr().out
    assert rc == 3
    assert "审批人不符" in out and "老田" in out


# ------------------------------------------------------------------ ② 无需变更
def test_regrade_noop_when_level_already_right(tmp_path, capsys):
    lv, who, why = current_level(PLAIN_DESC)
    q = make_queue(tmp_path, [{"tid": "D-R-003", "level": lv, "approver": who,
                               "reasons": why}])
    before = events(q)

    rc = D.main(["--regrade", "D-R-003", "--apply", "--queue", str(q)])
    out = capsys.readouterr().out

    assert rc == 0
    assert "无需变更" in out
    assert events(q) == before, "定级没变就不许写事件"


# ------------------------------------------------------------------ ③ 只放行三个键
def test_fold_only_overrides_three_keys(tmp_path):
    q = tmp_path / "q.jsonl"
    rows = [
        {"event": "proposed", "tid": "D-F-1", "desc": "原描述", "desc_key": "k",
         "project": "general", "assignee": "ARCH1", "dept": "", "level": "L3",
         "approver": "老田", "reasons": ["L3·资金/交易"], "ref_task": "",
         "created_at": "2026-11-30T04:43:44+08:00"},
        # regrade 之外的普通事件：即使带了这些字段，也不许覆盖
        {"event": "urged", "tid": "D-F-1", "desc": "后到描述", "assignee": "DEV1",
         "project": "quant", "level": "L1", "approver": "A0", "at": "2026-11-30T05:00:00+08:00"},
        # regrade 事件：只该改 level/approver/reasons
        {"event": "regraded", "tid": "D-F-1", "level": "L2", "approver": "A0",
         "reasons": ["L2·跨部门依赖"], "from_level": "L3", "from_approver": "老田",
         "to_level": "L2", "to_approver": "A0", "desc": "regrade 里塞的描述",
         "assignee": "DEV2", "project": "watchbot", "at": "2026-11-30T06:00:00+08:00"},
    ]
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    cur = D.fold(q)["D-F-1"]

    assert (cur["level"], cur["approver"]) == ("L2", "A0"), "regraded 必须能改这三键"
    assert cur["reasons"] == ["L2·跨部门依赖"]
    # 负向 2：其它键仍先到先得
    assert cur["desc"] == "原描述"
    assert cur["assignee"] == "ARCH1"
    assert cur["project"] == "general"


# ------------------------------------------------------------------ ④ 只改一张
def test_only_target_card_changes(tmp_path, capsys):
    q = make_queue(tmp_path, [
        {"tid": "D-R-010", "level": "L3", "approver": "老田"},
        {"tid": "D-R-011", "level": "L3", "approver": "老田"},
    ])
    before = {t: (v["level"], v["approver"]) for t, v in D.fold(q).items()}

    D.main(["--regrade", "D-R-010", "--apply", "--queue", str(q)])
    capsys.readouterr()

    after = {t: (v["level"], v["approver"]) for t, v in D.fold(q).items()}
    assert after["D-R-010"] != before["D-R-010"]
    assert after["D-R-011"] == before["D-R-011"], "不许波及别的卡"
    assert len(events(q)) == 3, "只该多一条事件"


# ------------------------------------------------------------------ ⑤ 默认 dry-run
def test_default_is_dry_run(tmp_path, capsys):
    q = make_queue(tmp_path, [{"tid": "D-R-020", "level": "L3", "approver": "老田"}])
    before = events(q)

    rc = D.main(["--regrade", "D-R-020", "--queue", str(q)])
    out = capsys.readouterr().out

    assert rc == 0
    assert "[dry] 未写盘" in out
    assert "重判：L3/老田 →" in out
    assert events(q) == before


def test_unknown_tid(tmp_path, capsys):
    q = make_queue(tmp_path, [{"tid": "D-R-030", "level": "L3"}])
    rc = D.main(["--regrade", "D-NOPE", "--queue", str(q)])
    assert rc == 2 and "队列里没有" in capsys.readouterr().out


def test_terminal_cards_not_regraded(tmp_path, capsys):
    """已终结（done/rejected）的单不许追改历史。"""
    q = make_queue(tmp_path, [{"tid": "D-R-040", "level": "L3",
                               "then": [{"event": "rejected", "by": "老田", "why": ""}]}])
    before = events(q)
    rc = D.main(["--regrade", "D-R-040", "--apply", "--queue", str(q)])
    assert rc == 3
    assert "已终结" in capsys.readouterr().out
    assert events(q) == before


# ------------------------------------------------------------------ ⑥ 规则指纹
def test_rules_fingerprint_tracks_rule_changes(monkeypatch):
    fp = D.rules_fingerprint()
    assert len(fp) == 12
    assert D.rules_fingerprint() == fp, "同一套规则必须稳定"
    monkeypatch.setattr(G, "L3_RULES", list(G.L3_RULES) + [("新增规则", r"随便")])
    assert D.rules_fingerprint() != fp, "规则一变，指纹必须跟着变"
