# -*- coding: utf-8 -*-
"""dispatch_task --devtask 透传 --kind / --allowed-paths / --acceptance（2026-11-30 t23）。

t23 之前所有卡都是 report 类，B（自动改码）永远不会被触发。这里锁住：
  · 卡上 deliverable_kind=code 且 allowed_paths 非空 → devtask 收到
    `--kind code --allowed-paths a.py,b.py`（有 acceptance 再带 --acceptance）
  · report 卡 → **不**收到 --kind（devtask 默认就是 report，保持现状）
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

TID = "D-T23-001"


def make_queue(tmp_path, **card):
    q = tmp_path / "q.jsonl"
    rows = [
        {"event": "proposed", "tid": TID, "desc": "改一行", "desc_key": "k",
         "project": "general", "assignee": "GUANYU", "dept": "", "level": "L1",
         "approver": "A0", "reasons": [], "ref_task": "",
         "created_at": "2026-11-30T00:00:00+08:00"},
        {"event": "approved", "tid": TID, "by": "A0", "why": "",
         "at": "2026-11-30T00:00:01+08:00"},
    ]
    for k, v in card.items():
        rows[0][k] = v
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    return q


class _Rec:
    returncode = 0
    stdout = "工单 D-T23-001 已开"
    stderr = ""


@pytest.fixture()
def captured(monkeypatch):
    calls = []

    def fake(cmd, **kw):
        calls.append(list(cmd))
        return _Rec()

    monkeypatch.setattr(D.subprocess, "run", fake)
    monkeypatch.setenv("AGENT_NAME", "GUANYU")
    return calls


def test_code_card_passes_kind_and_paths(tmp_path, captured, capsys):
    q = make_queue(tmp_path, deliverable_kind="code",
                   allowed_paths=["tools/a.py", "tools/b.py"],
                   acceptance="python -m pytest -q")
    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    capsys.readouterr()
    assert rc == 0 and len(captured) == 1
    cmd = captured[0]
    i = cmd.index("--kind")
    assert cmd[i + 1] == "code"
    j = cmd.index("--allowed-paths")
    assert cmd[j + 1] == "tools/a.py,tools/b.py"
    k = cmd.index("--acceptance")
    assert cmd[k + 1] == "python -m pytest -q"


def test_report_card_gets_no_kind(tmp_path, captured, capsys):
    q = make_queue(tmp_path, deliverable_kind="report")
    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    capsys.readouterr()
    assert rc == 0
    cmd = captured[0]
    assert "--kind" not in cmd and "--allowed-paths" not in cmd and "--acceptance" not in cmd


def test_code_card_without_paths_gets_no_kind(tmp_path, captured, capsys):
    """kind=code 但没有 allowed_paths（历史误标形态）→ 不传 --kind，避免建出跑不动的单。"""
    q = make_queue(tmp_path, deliverable_kind="code", allowed_paths=[])
    D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])
    capsys.readouterr()
    assert "--kind" not in captured[0]


def test_dry_preview_shows_kind_args(tmp_path, captured, capsys):
    q = make_queue(tmp_path, deliverable_kind="code", allowed_paths=["tools/a.py"])
    rc = D.main(["--dispatch", TID, "--devtask", "--queue", str(q)])   # 不加 --apply
    out = capsys.readouterr().out
    assert rc == 0 and captured == []
    assert "--kind code --allowed-paths tools/a.py" in out
