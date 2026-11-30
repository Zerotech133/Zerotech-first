# -*- coding: utf-8 -*-
"""假闭环根因：建单可指定 kind + 账本区分 md-only 与 code-diff（2026-11-30 t29）。

现场：12:27 建 D-20261130-002（desc 要改门禁代码）→ LegendWorker 写了 7161B 设计稿 md →
devtask done，worktree HEAD 未变、脏文件 0，卡上 deliverable_kind=None。
「写满四个词」就能过验收 —— 账本必须能分清「写了文档」和「改好了代码」。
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
import legion_worker as L  # noqa: E402
import reconcile_dispatch_ledgers as R  # noqa: E402

TID = "D-T29-001"


def queue_lines(q):
    return [l for l in q.read_text(encoding="utf-8").splitlines() if l.strip()]


def run_desc(tmp_path, *extra):
    q = tmp_path / "q.jsonl"
    argv = ["--desc", "补 FLOW-LEDGER 的 DOD 判据", "--assignee", "ARCH1",
            "--queue", str(q)] + list(extra)
    rc = D.main(argv)
    return rc, q


# ---------------------------------------------------------------- 1~4 建单
def test_desc_default_kind_is_report(tmp_path, capsys):
    rc, q = run_desc(tmp_path)
    capsys.readouterr()
    assert rc == 0
    ev = json.loads(queue_lines(q)[0])
    assert ev.get("deliverable_kind") == "report"
    assert not ev.get("allowed_paths")


def test_desc_code_with_paths(tmp_path, capsys):
    rc, q = run_desc(tmp_path, "--kind", "code", "--allowed-paths", "tools/a.py,tools/b/",
                     "--acceptance", "python -m pytest -q")
    capsys.readouterr()
    assert rc == 0
    ev = json.loads(queue_lines(q)[0])
    assert ev["deliverable_kind"] == "code"
    assert ev["allowed_paths"] == ["tools/a.py", "tools/b/"]
    assert ev["acceptance"] == "python -m pytest -q"


def test_desc_code_without_paths_exits_and_writes_nothing(tmp_path, capsys):
    q = tmp_path / "q.jsonl"
    with pytest.raises(SystemExit) as ei:
        D.main(["--desc", "改代码", "--assignee", "ARCH1", "--queue", str(q),
                "--kind", "code"])
    assert "--allowed-paths" in str(ei.value)
    assert not q.exists() or queue_lines(q) == [], "建单阶段被拒，队列必须零新增"


def test_desc_report_with_paths_warns(tmp_path, capsys):
    rc, q = run_desc(tmp_path, "--kind", "report", "--allowed-paths", "tools/a.py")
    cap = capsys.readouterr()
    assert rc == 0
    # t39：诊断信息改走 stderr（--json 的 stdout 只允许有 JSON），人读终端一样看得到
    assert "[warn]" in cap.err and "不使用 allowed_paths" in cap.err
    ev = json.loads(queue_lines(q)[0])
    assert ev["deliverable_kind"] == "report"
    assert ev["allowed_paths"] == ["tools/a.py"], "允许留档"


# ---------------------------------------------------------------- 5~6 派单透传
class _Rec:
    returncode = 0
    stdout = "ok"
    stderr = ""


@pytest.fixture()
def devtask_calls(monkeypatch):
    calls = []

    def fake(cmd, **kw):
        calls.append(list(cmd))
        return _Rec()

    monkeypatch.setattr(D.subprocess, "run", fake)
    monkeypatch.setenv("AGENT_NAME", "ARCH1")
    monkeypatch.setattr(D, "_ledger_has_task", lambda tid: False)
    monkeypatch.setattr(D, "_worktree_exists", lambda tid: False)
    monkeypatch.setattr(D, "_branch_exists", lambda tid: False)
    return calls


def _queue_with(tmp_path, **card):
    q = tmp_path / "dq.jsonl"
    base = {"event": "proposed", "tid": TID, "desc": "x", "desc_key": TID,
            "project": "general", "assignee": "ARCH1", "dept": "", "level": "L1",
            "approver": "A0", "reasons": [], "ref_task": "",
            "created_at": "2026-11-30T00:00:00+08:00"}
    base.update(card)
    rows = [base, {"event": "approved", "tid": TID, "by": "A0", "why": "",
                   "at": "2026-11-30T00:00:01+08:00"}]
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    return q


def test_devtask_gets_kind_for_code_card(tmp_path, devtask_calls, capsys):
    q = _queue_with(tmp_path, deliverable_kind="code", allowed_paths=["tools/a.py"],
                    acceptance="pytest -q")
    D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    capsys.readouterr()
    cmd = devtask_calls[0]
    assert cmd[cmd.index("--kind") + 1] == "code"
    assert cmd[cmd.index("--allowed-paths") + 1] == "tools/a.py"
    assert cmd[cmd.index("--acceptance") + 1] == "pytest -q"


def test_devtask_gets_no_kind_for_report_card(tmp_path, devtask_calls, capsys):
    q = _queue_with(tmp_path, deliverable_kind="report")
    D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    capsys.readouterr()
    assert "--kind" not in devtask_calls[0]


# ---------------------------------------------------------------- 7 produced=md-only
def test_report_path_marks_md_only(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "OUT", tmp_path / "out")
    monkeypatch.setattr(L, "_model_call",
                        lambda agent, label, prompt: ("执行结论 证据 风险 后续" + "详" * 200, "fake"))
    res = L.execute_one(TID, {"desc": "写份说明", "deliverable_kind": "report",
                              "legion_worker": True}, dry_run=False)
    assert res["produced"] == "md-only"


# ---------------------------------------------------------------- 9~11 --done
def _done_queue(tmp_path, ref=""):
    q = tmp_path / "q.jsonl"
    rows = [{"event": "proposed", "tid": TID, "desc": "x", "desc_key": TID,
             "project": "general", "assignee": "ARCH1", "dept": "", "level": "L1",
             "approver": "A0", "reasons": [], "ref_task": "",
             "created_at": "2026-11-30T00:00:00+08:00"},
            {"event": "approved", "tid": TID, "by": "A0", "why": "",
             "at": "2026-11-30T00:00:01+08:00"},
            {"event": "dispatched", "tid": TID, "by": "x", "ref_task": ref,
             "at": "2026-11-30T00:00:02+08:00"}]
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    return q


def last_event(q):
    return [json.loads(l) for l in q.read_text(encoding="utf-8").splitlines() if l.strip()][-1]


@pytest.mark.parametrize("record,expect,must_show", [
    ({"produced": "md-only", "deliverable_kind": "report"}, "md-only", "md-only｜report 卡只写了文档"),
    ({"produced": "code-diff", "deliverable_kind": "code"}, "code-diff", "code-diff｜代码已改并提交"),
    ({}, "unknown", "unknown｜查不到 devtask 记录"),
])
def test_done_records_deliverable(tmp_path, monkeypatch, capsys, record, expect, must_show):
    monkeypatch.setattr(D, "_devtask_record", lambda ref: record)
    monkeypatch.setattr(D, "_devtask_status", lambda ref: "done")
    q = _done_queue(tmp_path, ref="D-REF-1")
    rc = D.main(["--done", TID, "--by", "AI1", "--why", "关单", "--queue", str(q)])
    out = capsys.readouterr().out
    assert rc == 0
    assert last_event(q)["deliverable"] == expect
    assert must_show in out, out


def test_done_without_ref_is_unknown(tmp_path, monkeypatch, capsys):
    q = _done_queue(tmp_path, ref="")
    rc = D.main(["--done", TID, "--by", "AI1", "--why", "关单", "--queue", str(q)])
    capsys.readouterr()
    assert rc == 0 and last_event(q)["deliverable"] == "unknown"


# ---------------------------------------------------------------- 8 真实 code 路径
@pytest.fixture()
def sandbox_repo(tmp_path, monkeypatch):
    """最小 git 沙箱 worktree（照 test_legion_code_exec 的做法）。"""
    import subprocess
    monkeypatch.setattr(L, "WORKTREES", tmp_path / ".worktrees")
    monkeypatch.setattr(L, "OUT", tmp_path / "out")
    wt = tmp_path / ".worktrees" / TID
    wt.mkdir(parents=True)
    (wt / "calc.py").write_bytes(b"def add(a, b):\n    return a + b\n")

    def git(*a):
        return subprocess.run(["git"] + list(a), cwd=str(wt), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                              env=L._git_env())

    git("init", "-q")
    git("config", "user.email", "t@x.invalid")
    git("config", "user.name", "t")
    git("config", "core.autocrlf", "false")
    git("add", "-A")
    git("commit", "-q", "-m", "init")
    return wt


def test_code_path_marks_code_diff(sandbox_repo, monkeypatch):
    """真跑 code 路径（沙箱仓）：produced 必须是 code-diff。"""
    wt = sandbox_repo
    monkeypatch.setattr(L, "OUT", wt.parent / "out")
    monkeypatch.setattr(L, "_model_call", lambda agent, label, prompt: (
        json.dumps({"patches": [{"file": "calc.py", "old": "return a + b",
                                 "new": "return (a + b)"}], "summary": "加括号"},
                   ensure_ascii=False), "fake"))
    res = L.execute_code_one(TID, {"desc": "改 calc.py", "deliverable_kind": "code",
                                   "code_worker": True, "allowed_paths": ["calc.py"]})
    assert res["produced"] == "code-diff" and res["commit"]


# ---------------------------------------------------------------- 12 reconcile 标记
def test_reconcile_marks_md_only(tmp_path, monkeypatch, capsys):
    q = tmp_path / "q.jsonl"
    rows = [{"event": "proposed", "tid": TID, "desc": "DOD 判据", "desc_key": TID,
             "project": "general", "assignee": "ARCH1", "dept": "", "level": "L1",
             "approver": "A0", "reasons": [], "ref_task": "",
             "created_at": "2026-11-30T00:00:00+08:00"},
            {"event": "approved", "tid": TID, "by": "A0", "why": "",
             "at": "2026-11-30T00:00:01+08:00"},
            {"event": "dispatched", "tid": TID, "by": "x", "ref_task": "D-REF-1",
             "at": "2026-11-30T00:00:02+08:00"}]
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    monkeypatch.setattr(D, "_devtask_status", lambda ref: "done")
    monkeypatch.setattr(D, "deliverable_of", lambda ref: "md-only")
    sent = []
    monkeypatch.setattr(R, "send_summary", lambda text, send_fn=None: sent.append(text) or (True, "ok"))
    rc = R.main(["--queue", str(q), "--out-dir", str(tmp_path), "--log", str(tmp_path / "l.log")])
    out = capsys.readouterr().out
    assert rc == 0
    assert "[!]" in out and "produced=md-only" in out
    assert sent and "md-only" in sent[0] and "关单前请确认" in sent[0]
