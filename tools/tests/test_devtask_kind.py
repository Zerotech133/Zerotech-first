# -*- coding: utf-8 -*-
"""devtask 交付物类型判定单测（2026-11-30 t21）。

锁住三件事：
  ① `--kind` 缺省 = report（→ legion_worker=true，不置 code_worker）
  ② `--kind code` 带 --allowed-paths → code_worker=true，不置 legion_worker
  ③ `--kind code` 不带白名单 → **建单阶段** SystemExit，且不建 worktree
"""
from __future__ import annotations

import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import devtask as D  # noqa: E402


# ---------------------------------------------------------------- 纯函数
def test_kind_default_is_report():
    kind, paths = D.resolve_deliverable(None)
    assert kind == "report" and paths == []


def test_kind_report_explicit():
    assert D.resolve_deliverable("REPORT")[0] == "report"


def test_kind_code_with_paths():
    kind, paths = D.resolve_deliverable("code", "tools/x.py, tools/y/")
    assert kind == "code" and paths == ["tools/x.py", "tools/y/"]


def test_kind_code_falls_back_to_write_scope():
    kind, paths = D.resolve_deliverable("code", None, "runs/R1/")
    assert kind == "code" and paths == ["runs/R1/"]


def test_kind_code_without_paths_is_rejected():
    with pytest.raises(SystemExit) as ei:
        D.resolve_deliverable("code", None)
    assert "--allowed-paths" in str(ei.value)


def test_kind_unknown_is_rejected():
    with pytest.raises(SystemExit) as ei:
        D.resolve_deliverable("patch")
    assert "只接受 code / report" in str(ei.value)


def test_kind_report_does_not_need_paths():
    assert D.resolve_deliverable("report", None) == ("report", [])


# ---------------------------------------------------------------- 建单端到端
class FakeGit:
    def __init__(self):
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append(args)
        return None


@pytest.fixture()
def stub_new(monkeypatch, tmp_path):
    """把 cmd_new 的副作用全部截断：不建 worktree、不写账本、不发事件。"""
    git = FakeGit()
    monkeypatch.setattr(D, "_git", git)
    monkeypatch.setattr(D, "_tasks", lambda: {})
    saved = {}
    monkeypatch.setattr(D, "_save", lambda tasks, **kw: saved.update(tasks))
    monkeypatch.setattr(D, "_ckpt", lambda *a, **k: None)
    monkeypatch.setattr(D, "_seed_worktree_data", lambda *a, **k: None)
    monkeypatch.setattr(D, "_enforce_worktree_cap", lambda *a, **k: None)
    monkeypatch.setattr(D, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(D, "_ev_precheck", lambda *a, **k: [])
    monkeypatch.setattr(D, "_ears_lint", lambda *a, **k: [])
    monkeypatch.setattr(D, "_owner_check", lambda owner: (True, {}, 1))
    monkeypatch.setattr(D, "WT_DIR", str(tmp_path / ".worktrees"))
    monkeypatch.setattr(D, "_role_gate_check", lambda *a, **k: ([], False, []), raising=False)
    return git, saved


def _new(*argv):
    return D.cmd_new(*argv)


def test_cmd_new_default_kind_is_report(stub_new):
    git, saved = stub_new
    _new("T21-REPORT-001", "写一份周报", "--project", "quant")
    rec = saved["T21-REPORT-001"]
    assert rec["deliverable_kind"] == "report"
    assert rec.get("legion_worker") is True
    assert "code_worker" not in rec
    assert "allowed_paths" not in rec


def test_cmd_new_kind_code_sets_code_worker(stub_new):
    git, saved = stub_new
    _new("T21-CODE-001", "改一行", "--project", "quant",
         "--kind", "code", "--allowed-paths", "tools/x.py")
    rec = saved["T21-CODE-001"]
    assert rec["deliverable_kind"] == "code"
    assert rec.get("code_worker") is True
    assert "legion_worker" not in rec
    assert rec["allowed_paths"] == ["tools/x.py"]
    assert any(c[:2] == ("worktree", "add") for c in git.calls), "正常路径应建 worktree"


def test_cmd_new_kind_code_without_paths_creates_no_worktree(stub_new):
    git, saved = stub_new
    with pytest.raises(SystemExit) as ei:
        _new("T21-CODE-002", "改一行", "--project", "quant", "--kind", "code")
    assert "--allowed-paths" in str(ei.value)
    assert not any(c[:2] == ("worktree", "add") for c in git.calls), "被拒时不许建 worktree"
    assert "T21-CODE-002" not in saved, "被拒时不许落账"

# ---------- 2026-12-13 t56：开单人(owner) 与承接人(assignee) 两个独立字段 ----------
@pytest.fixture()
def real_ledger(monkeypatch, tmp_path):
    """把账本指到 tmp 真文件（真写、真回读），其余副作用照旧截断。

    与 stub_new 的区别：`_save` 不替换 —— 走真实 `_save_locked` 落盘，
    因此断言的是「盘上那份 JSON」而不是内存 dict。
    """
    wt = tmp_path / ".worktrees"
    wt.mkdir(parents=True)
    monkeypatch.setattr(D, "WT_DIR", str(wt))
    monkeypatch.setattr(D, "TASKS", str(wt / "tasks.json"))
    monkeypatch.setattr(D, "_git", lambda *a, **k: None)
    monkeypatch.setattr(D, "_seed_worktree_data", lambda *a, **k: None)
    monkeypatch.setattr(D, "_enforce_worktree_cap", lambda *a, **k: None)
    monkeypatch.setattr(D, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(D, "_ckpt", lambda *a, **k: None)
    monkeypatch.setattr(D, "_ev_precheck", lambda *a, **k: [])
    monkeypatch.setattr(D, "_ears_lint", lambda *a, **k: [])
    monkeypatch.setattr(D, "_owner_check", lambda owner: (True, {}, 1))
    monkeypatch.setattr(D, "_role_gate_check", lambda *a, **k: ([], False, []), raising=False)

    def read(tid):
        import json
        return json.loads((wt / "tasks.json").read_text(encoding="utf-8")).get(tid)

    return wt, read


def test_new_card_records_opener_and_assignee_independently(real_ledger, monkeypatch):
    """正例：AGENT_NAME=AI1（开单人）+ --assignee ARCH1（承接人）→ 两字段都落、互不覆盖。"""
    _wt, read = real_ledger
    monkeypatch.setenv("AGENT_NAME", "AI1")
    monkeypatch.delenv("DEVTOOL_AGENT", raising=False)
    D.cmd_new("T56-ISO-001", "隔离新单", "--project", "quant", "--assignee", "ARCH1")
    rec = read("T56-ISO-001")
    assert rec["owner"] == "AI1", "owner 仍是开单人（语义不变）"
    assert rec["assignee"] == "ARCH1", "assignee 是承接人"
    assert rec["owner"] != rec["assignee"], "两字段必须独立，不许一处覆盖另一处"


def test_assignee_independent_of_opener_env(real_ledger, monkeypatch):
    """换开单人（AGENT_NAME）不影响 assignee；同一 assignee 可被不同开单人开单。"""
    _wt, read = real_ledger
    monkeypatch.delenv("DEVTOOL_AGENT", raising=False)
    monkeypatch.setenv("AGENT_NAME", "AI1")
    D.cmd_new("T56-ISO-002", "第一张开", "--project", "quant", "--assignee", "ARCH1")
    monkeypatch.setenv("AGENT_NAME", "A0")
    D.cmd_new("T56-ISO-003", "第二张开", "--project", "quant", "--assignee", "ARCH1")
    r2, r3 = read("T56-ISO-002"), read("T56-ISO-003")
    assert (r2["owner"], r2["assignee"]) == ("AI1", "ARCH1")
    assert (r3["owner"], r3["assignee"]) == ("A0", "ARCH1"), "assignee 不随开单人变"


def test_new_card_without_assignee_keeps_old_field_set(real_ledger, monkeypatch):
    """反向（向后兼容）：不给 --assignee → 不落 assignee 字段；owner 行为完全不变。"""
    _wt, read = real_ledger
    monkeypatch.setenv("AGENT_NAME", "AI1")
    D.cmd_new("T56-ISO-004", "旧式调用", "--project", "quant")
    rec = read("T56-ISO-004")
    assert "assignee" not in rec, "缺省不落字段（旧调用字段集不变）"
    assert rec["owner"] == "AI1"


@pytest.mark.parametrize("bad", ["ARCH 1", "A/1", "-x", "арч"])
def test_invalid_assignee_rejected_without_writing(real_ledger, monkeypatch, bad):
    """反向：非法 assignee → SystemExit，且账本一行都不写。"""
    wt, _read = real_ledger
    monkeypatch.setenv("AGENT_NAME", "AI1")
    with pytest.raises(SystemExit):
        D.cmd_new("T56-ISO-BAD", "非法承接人", "--project", "quant",
                  "--assignee", bad)
    ledger = wt / "tasks.json"
    assert not ledger.exists() or "T56-ISO-BAD" not in ledger.read_text(encoding="utf-8")


def test_empty_assignee_is_treated_as_absent(real_ledger, monkeypatch):
    """显式给空串 = 没写这个参数（与 --dept/--acceptance 的既有口径一致）：
    不报错、不落字段，**不静默塞一个空字符串进账本**。"""
    _wt, read = real_ledger
    monkeypatch.setenv("AGENT_NAME", "AI1")
    D.cmd_new("T56-ISO-EMPTY", "空承接人", "--project", "quant", "--assignee", "")
    rec = read("T56-ISO-EMPTY")
    assert "assignee" not in rec and rec["owner"] == "AI1"


def test_assignee_survives_real_ledger_roundtrip_text(real_ledger, monkeypatch):
    """落盘文本级复核：盘上 JSON 同时含 owner 与 assignee 两个键。"""
    wt, _read = real_ledger
    monkeypatch.setenv("AGENT_NAME", "AI1")
    D.cmd_new("T56-ISO-005", "文本回读", "--project", "quant", "--assignee", "ARCH1")
    raw = (wt / "tasks.json").read_text(encoding="utf-8")
    assert '"owner": "AI1"' in raw and '"assignee": "ARCH1"' in raw
