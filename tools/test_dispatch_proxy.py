# -*- coding: utf-8 -*-
"""L1 代批的用例（2026-11-25，老田授权）。全走临时队列。"""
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
    return G.build_matrix(G.load_org())


def _push(desc, level="L1", approver="ARCH1", status="proposed", key=None):
    tid = "D-TEST-" + (key or level)
    D.append({"event": "proposed", "tid": tid, "desc": desc,
              "desc_key": D.desc_key(desc), "project": "t", "assignee": "DOC1",
              "dept": "研发部", "level": level, "approver": approver,
              "reasons": ["test"], "created_at": "2026-11-25T18:00:00+08:00"})
    return tid


def test_eligible_requires_machine_checkable_criteria(q):
    """没有「完成后审计…应为 0」这类可机检判据的单，不具备代批资格。"""
    t1 = _push("清理某表", key="a")
    ok, why = D.proxy_eligible(D.fold()[t1])
    assert ok is False and "可机检验收判据" in why


def test_eligible_l1_with_criteria(q):
    t = _push("清理空字段；完成后审计 A 段应为 0", key="b")
    ok, why = D.proxy_eligible(D.fold()[t])
    assert ok is True and "自带可机检验收判据" in why


@pytest.mark.parametrize("level", ["L2", "L3"])
def test_l2_l3_never_proxy(q, level):
    """L2/L3 永不代批——不管判据多完整。"""
    t = _push("清理空字段；完成后审计 A 段应为 0", level=level, approver="A0", key=level)
    ok, why = D.proxy_eligible(D.fold()[t])
    assert ok is False and level in why


def test_proxy_must_be_same_approver(q):
    t = _push("清理空字段；完成后审计 A 段应为 0", approver="ARCH1", key="c")
    rc, msg = D.proxy_approve(t, "INTEL0", D.fold())
    assert rc == 3 and "必须是该单审批人" in msg


def test_proxy_writes_audit_trail(q):
    t = _push("清理空字段；完成后审计 A 段应为 0", approver="ARCH1", key="d")
    rc, msg = D.proxy_approve(t, "ARCH1", D.fold())
    assert rc == 0
    st = D.fold()[t]
    assert st["status"] == "approved"
    ev = st["events"][-1]
    assert ev["proxy"] is True
    assert ev["rule"] == D.PROXY_RULE
    assert ev["basis"] and ev["why"]


def test_proxy_dry_run_does_not_write(q):
    t = _push("清理空字段；完成后审计 A 段应为 0", approver="ARCH1", key="e")
    D.proxy_approve(t, "ARCH1", D.fold(), dry=True)
    assert D.fold()[t]["status"] == "proposed"


def test_proxy_all_only_touches_own_and_eligible(q, capsys):
    _push("清理空字段；完成后审计 A 段应为 0", approver="ARCH1", key="f1")
    _push("清理空字段；完成后审计 A 段应为 0", approver="PM1", key="f2")
    _push("另一件没有判据的事", approver="ARCH1", key="f3")
    rc = D.main(["--proxy-approve", "all", "--by", "ARCH1", "--apply"])
    out = capsys.readouterr().out
    assert rc == 0 and "代批 1 张" in out
    st = D.fold()
    assert st["D-TEST-f1"]["status"] == "approved"
    assert st["D-TEST-f2"]["status"] == "proposed"
    assert st["D-TEST-f3"]["status"] == "proposed"


# ---------------- 代批护栏（2026-11-25 补） ----------------
def test_proxy_default_is_dry_run(q, capsys):
    """不带 --apply 一律 dry-run：审批权下放不能靠"忘了加参数"就批了。"""
    t = _push("清理空字段；完成后审计 A 段应为 0", approver="ARCH1", key="g1")
    rc = D.main(["--proxy-approve", t, "--by", "ARCH1"])
    out = capsys.readouterr().out
    assert rc == 0
    assert D.fold()[t]["status"] == "proposed", "默认不该写盘"
    assert "加 --apply 才写盘" in out


def test_proxy_apply_writes(q, capsys):
    t = _push("清理空字段；完成后审计 A 段应为 0", approver="ARCH1", key="g2")
    rc = D.main(["--proxy-approve", t, "--by", "ARCH1", "--apply"])
    assert rc == 0 and D.fold()[t]["status"] == "approved"


def test_proxy_batch_cap(q, capsys, monkeypatch):
    """单次代批超上限直接拒绝（一次批一大片等于没卡）。"""
    monkeypatch.setattr(D, "PROXY_MAX_PER_RUN", 2)
    for i in range(3):
        _push("清理空字段；完成后审计 A 段应为 0", approver="ARCH1", key="cap%d" % i)
    rc = D.main(["--proxy-approve", "all", "--by", "ARCH1", "--apply"])
    out = capsys.readouterr().out
    assert rc == 4, out
    assert "超过单次上限" in out
    # 一张都不该被批
    assert all(c["status"] == "proposed" for c in D.fold().values())


def test_proxy_eligible_flag_lists_only_qualified(q, capsys):
    _push("清理空字段；完成后审计 A 段应为 0", approver="ARCH1", key="h1")
    _push("没有判据的活", approver="ARCH1", key="h2")
    rc = D.main(["--eligible"])
    out = capsys.readouterr().out
    assert rc == 0 and "有代批资格 1 张" in out
    assert "D-TEST-h1" in out and "D-TEST-h2" not in out
