# -*- coding: utf-8 -*-
"""test_dispatch_task.py — 派单队列与分级审批的用例（2026-11-25）。

锁三条：
  1 派单必须带定级与审批人（该马超审批的才到马超）；
  2 越权评审被拒（arch1 不能批 pm1 的单）；
  3 同描述重复入队被挡；状态机只前进不跳级。
用例全部走临时队列，不写真实 work/p1/dispatch_queue.jsonl。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import dispatch_task as D  # noqa: E402
import grade_approvals as G  # noqa: E402


@pytest.fixture()
def q(tmp_path, monkeypatch):
    p = tmp_path / "queue.jsonl"
    monkeypatch.setattr(D, "QUEUE", p)
    return p


@pytest.fixture()
def ctx():
    org = G.load_org()
    return G.build_matrix(org)


def test_propose_sets_level_and_approver(q, ctx):
    seats, heads = ctx
    r = D.propose("补全实体消歧判据", "quant", "KGMAP1", seats, heads, D.fold())
    assert r["level"] == "L1" and r["approver"] == "INTEL0"
    assert r["dept"] == "情报部"
    rows = D.fold()
    assert len(rows) == 1 and r["tid"] in rows
    assert rows[r["tid"]]["status"] == "proposed"


def test_duplicate_desc_is_skipped(q, ctx):
    seats, heads = ctx
    D.propose("同一件事", "quant", "KGMAP1", seats, heads, D.fold())
    r2 = D.propose("同一件事", "quant", "KGMAP1", seats, heads, D.fold())
    assert "skipped" in r2
    assert len(D.fold()) == 1


def test_l3_goes_to_human(q, ctx):
    seats, heads = ctx
    r = D.propose("改 org.json 编制新增 3 席", "", "AI1", seats, heads, D.fold())
    assert r["level"] == "L3" and r["approver"] == "老田"


def test_owner_outside_roster_goes_to_a0(q, ctx):
    seats, heads = ctx
    r = D.propose("常规缺陷修复", "quant", "DSH-Lead", seats, heads, D.fold())
    assert r["level"] == "L2" and r["approver"] == "A0"


def test_approve_by_wrong_person_is_rejected(q, ctx, capsys):
    seats, heads = ctx
    r = D.propose("产品需求梳理", "", "DSGN1", seats, heads, D.fold())
    assert r["approver"] == "PM1"
    rc = D.main(["--approve", r["tid"], "--by", "ARCH1"])
    assert rc == 3
    assert "审批人不符" in capsys.readouterr().out


def test_approve_by_right_person(q, ctx, capsys):
    seats, heads = ctx
    r = D.propose("产品需求梳理", "", "DSGN1", seats, heads, D.fold())
    rc = D.main(["--approve", r["tid"], "--by", r["approver"]])
    assert rc == 0
    assert D.fold()[r["tid"]]["status"] == "approved"


def test_approve_requires_signer(q, ctx, capsys):
    seats, heads = ctx
    r = D.propose("产品需求梳理", "", "DSGN1", seats, heads, D.fold())
    rc = D.main(["--approve", r["tid"]])
    assert rc == 2
    assert "--by 必填" in capsys.readouterr().out


def test_dispatch_requires_approved(q, ctx, capsys):
    seats, heads = ctx
    r = D.propose("产品需求梳理", "", "DSGN1", seats, heads, D.fold())
    rc = D.main(["--dispatch", r["tid"]])
    assert rc == 3
    assert "只有 approved" in capsys.readouterr().out


def test_dispatch_dry_does_not_call_devtask(q, ctx, capsys):
    seats, heads = ctx
    r = D.propose("产品需求梳理", "", "DSGN1", seats, heads, D.fold())
    D.main(["--approve", r["tid"], "--by", r["approver"]])
    rc = D.main(["--dispatch", r["tid"]])
    out = capsys.readouterr().out
    # 2026-11-29 修：原断言 "--devtask in out" 是 11-27 前写的（当时默认路径是 devtask）；
    # 11-27 A 方案后默认走 kanban，dry 输出「将派到 kanban」。语义不变：dry 只打印不真建单。
    assert rc == 0 and "[dry]" in out
    assert "新建成功" not in out
    assert "将派到 kanban" in out


def test_reject_records_who_and_why(q, ctx):
    seats, heads = ctx
    r = D.propose("产品需求梳理", "", "DSGN1", seats, heads, D.fold())
    D.main(["--reject", r["tid"], "--by", r["approver"], "--why", "不属于本部门职责"])
    st = D.fold()[r["tid"]]
    assert st["status"] == "rejected"
    assert st["last"]["why"] == "不属于本部门职责"


def test_tid_is_per_day_sequence(q, ctx):
    seats, heads = ctx
    r1 = D.propose("A 事", "", "KGMAP1", seats, heads, D.fold())
    r2 = D.propose("B 事", "", "KGMAP1", seats, heads, D.fold())
    assert r1["tid"].endswith("-001") and r2["tid"].endswith("-002")
    assert r1["tid"].split("-")[1] == r2["tid"].split("-")[1]


def test_queue_is_append_only_events(q, ctx):
    seats, heads = ctx
    r = D.propose("产品需求梳理", "", "DSGN1", seats, heads, D.fold())
    D.main(["--approve", r["tid"], "--by", r["approver"]])
    lines = [json.loads(x) for x in q.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert [x["event"] for x in lines] == ["proposed", "approved"]

# ---------------- 追（trace / overdue / 接单 / 完成） ----------------
def test_trace_reports_dwell_and_sla(q, ctx):
    seats, heads = ctx
    r = D.propose("产品需求梳理", "", "DSGN1", seats, heads, D.fold())
    t = D.trace(D.fold(), r["tid"])
    assert t["tid"] == r["tid"] and t["status"] == "proposed"
    step = t["steps"][-1]
    assert step["event"] == "proposed" and step["sla_h"] == 24
    assert isinstance(step["dwell_h"], float)


def test_overdue_flags_old_proposed(q, ctx):
    """构造一条 30 小时前的 proposed：SLA 24h → 必须被判超时。"""
    seats, heads = ctx
    old = "2026-01-01T00:00:00+08:00"
    D.append({"event": "proposed", "tid": "D-20260101-001", "desc": "陈旧单",
              "desc_key": D.desc_key("陈旧单"), "project": "quant",
              "assignee": "KGMAP1", "dept": "情报部", "level": "L1",
              "approver": "INTEL0", "reasons": ["x"], "created_at": old, "at": old})
    rows = D.overdue_list(D.fold())
    assert any(x["tid"] == "D-20260101-001" for x in rows)


def test_accept_requires_correct_state(q, ctx, capsys):
    seats, heads = ctx
    r = D.propose("产品需求梳理", "", "DSGN1", seats, heads, D.fold())
    rc = D.main(["--accept", r["tid"], "--by", "DSGN1"])
    assert rc == 3
    assert "只有 dispatched 能接单" in capsys.readouterr().out


def test_accept_requires_dispatched_not_approved(q, ctx, capsys):
    """2026-11-29 裁定 A：approved 不能直跳 accepted（缺陷①根因）。"""
    seats, heads = ctx
    r = D.propose("产品需求梳理", "", "DSGN1", seats, heads, D.fold())
    D.main(["--approve", r["tid"], "--by", r["approver"]])
    rc = D.main(["--accept", r["tid"], "--by", "DSGN1"])
    assert rc == 3
    out = capsys.readouterr().out
    assert "只有 dispatched 能接单" in out and "当前 approved" in out


def test_accept_then_done(q, ctx):
    seats, heads = ctx
    r = D.propose("产品需求梳理", "", "DSGN1", seats, heads, D.fold())
    D.main(["--approve", r["tid"], "--by", r["approver"]])
    D.append({"event": "dispatched", "tid": r["tid"], "by": "dispatch_task/kanban",
              "kanban_id": "t_test", "at": "2026-11-29T10:00:00+08:00"})
    assert D.main(["--accept", r["tid"], "--by", "DSGN1"]) == 0
    assert D.fold()[r["tid"]]["status"] == "accepted"
    assert D.main(["--done", r["tid"], "--by", "DSGN1", "--why", "已出稿"]) == 0
    st = D.fold()[r["tid"]]
    assert st["status"] == "done" and st["last"]["why"] == "已出稿"


def test_done_escalates_when_ref_task_unclosed(q, ctx, capsys):
    """2026-11-29 裁定 B：done 时 ref_task 未闭环 → 升级 A0，不许静默。"""
    seats, heads = ctx
    r = D.propose("P2.7 测试隔离修复", "quant", "DEV6", seats, heads, D.fold(),
                  ref_task="K-STOCK-ANALYSIS-P2-7-20261030")
    D.append({"event": "dispatched", "tid": r["tid"], "by": "dispatch_task/kanban",
              "kanban_id": "t_test2", "at": "2026-11-29T10:00:00+08:00"})
    D.main(["--accept", r["tid"], "--by", "DEV6"])
    rc = D.main(["--done", r["tid"], "--by", "DEV6", "--why", "收口测试"])
    out = capsys.readouterr().out
    assert rc == 0
    evs = [json.loads(x) for x in q.read_text(encoding="utf-8").splitlines() if x.strip()]
    done_ev = [e for e in evs if e.get("event") == "done"][-1]
    assert done_ev.get("ref_task") == "K-STOCK-ANALYSIS-P2-7-20261030"
    esc = [e for e in evs if e.get("event") == "escalated" and e.get("by") == "dispatch_task/done"]
    # 任务账本真实存在且未闭环（review）→ 必须升级；若账本读不到（CI 无仓库）则容错
    if done_ev.get("ref_task_status") not in (None, "done", "aborted"):
        assert esc, "ref_task 未闭环必须自动升级"
        assert esc[-1]["to"] == "A0"
        assert "K-STOCK-ANALYSIS-P2-7-20261030" in esc[-1]["why"]


def test_done_requires_accepted_or_dispatched(q, ctx, capsys):
    seats, heads = ctx
    r = D.propose("产品需求梳理", "", "DSGN1", seats, heads, D.fold())
    rc = D.main(["--done", r["tid"], "--by", "DSGN1"])
    assert rc == 3
    assert "只有 accepted/dispatched" in capsys.readouterr().out

# ---------------- 队列隔离（验收脚本不许污染真队列） ----------------
def test_queue_flag_isolates_writes(tmp_path, ctx):
    """--queue 必须把读写都指向指定文件；真队列一行都不能多。

    教训（2026-11-25）：验收脚本只靠 monkeypatch 模块变量 QUEUE 不够稳，
    实测真队列曾多出一条 accepted 事件。加 --queue 显式参数后彻底隔离。
    """
    seats, heads = ctx
    real = Path(D.QUEUE)
    before = real.read_text(encoding="utf-8") if real.exists() else None
    tmpq = tmp_path / "iso.jsonl"
    rc = D.main(["--desc", "隔离测试单", "--project", "quant", "--assignee", "KGMAP1",
                 "--queue", str(tmpq)])
    after = real.read_text(encoding="utf-8") if real.exists() else None
    assert rc == 0
    assert tmpq.exists() and "隔离测试单" in tmpq.read_text(encoding="utf-8")
    assert before == after, "真队列被验收写脏了"


def test_queue_flag_reads_isolated_file(tmp_path, ctx, capsys):
    """--queue 指向空文件时，--list 必须看不到真队列里的单。"""
    seats, heads = ctx
    tmpq = tmp_path / "empty.jsonl"
    rc = D.main(["--list", "--queue", str(tmpq)])
    out = capsys.readouterr().out
    assert rc == 0 and "队列 0 条" in out

# ---------------- 验收脚本自证（生产文件 hash 不变） ----------------
def test_prod_snapshot_is_stable():
    """生产文件指纹两次取值必须一致（否则「没污染」的断言本身不可信）。"""
    import verify_dispatch as V
    a = V.prod_snapshot()
    b = V.prod_snapshot()
    assert a == b
    assert "dispatch_queue.jsonl" in a


def test_verify_reports_v0_hash_guard(monkeypatch, capsys):
    """验收脚本必须自带「生产文件 hash 不变」这一项，且该项能为 PASS。

    台面接口故意指到必然拒绝的端口，避免用例依赖 8099 是否在跑。
    """
    import json as _json
    import verify_dispatch as V
    monkeypatch.setattr(V, "CONSOLE", "http://127.0.0.1:9/api/data")
    V.main(["--json"])
    out = capsys.readouterr().out
    j = out.rindex('"results"')
    i = out.rindex("{", 0, j)
    data = _json.loads(out[i:])
    by_id = {r["id"]: r for r in data["results"]}
    assert "V0 生产文件 hash 不变" in by_id
    assert by_id["V0 生产文件 hash 不变"]["ok"] is True, by_id["V0 生产文件 hash 不变"]
