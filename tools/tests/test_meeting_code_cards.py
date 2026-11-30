# -*- coding: utf-8 -*-
"""会议卡带文件范围：反引号路径提取 + 唯一路径解析 + --code-cards 落卡（2026-11-30 t23）。

两头都要对：
  · 提取端：动作里写的是 basename（`flow_upsert.py`），真实位置可能是
    `agent_platform/tools/flow_upsert.py` —— 不解析就必然 file_missing；
    0 命中记 unresolved、≥2 命中记 ambiguous，一律丢弃，绝不猜。
  · 落卡端：`--code-cards` **默认关**（行为与 t23 之前完全一致）；开了才落 code 单，
    解析为空则退 report 并写清原因。
"""
from __future__ import annotations

import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import meeting_to_dispatch as M  # noqa: E402


@pytest.fixture()
def fake_index(monkeypatch):
    """把仓内文件索引换成受控字典，测试不依赖真实仓库布局。"""
    idx = {}
    monkeypatch.setattr(M, "_FILE_INDEX", idx)
    return idx


# ---------------------------------------------------------------- 解析
def test_basename_unique_hit(fake_index):
    fake_index["flow_upsert.py"] = ["agent_platform/tools/flow_upsert.py"]
    rel, note, status = M.resolve_repo_path("flow_upsert.py")
    assert (rel, status) == ("agent_platform/tools/flow_upsert.py", "ok")


def test_basename_unresolved(fake_index):
    rel, note, status = M.resolve_repo_path("不存在的文件.py")
    assert rel is None and status == "unresolved"


def test_basename_ambiguous(fake_index):
    fake_index["dup.py"] = ["tools/dup.py", "agent_platform/dup.py"]
    rel, note, status = M.resolve_repo_path("dup.py")
    assert rel is None and status == "ambiguous" and "不猜" in note


def test_explicit_path_kept(fake_index):
    rel, note, status = M.resolve_repo_path("tools/xxx.py")
    assert (rel, status) == ("tools/xxx.py", "ok")
    rel2, _, status2 = M.resolve_repo_path("tools\\win\\y.py")
    assert (rel2, status2) == ("tools/win/y.py", "ok")


def test_not_a_path_rejected(fake_index):
    for raw in ("a b.py", "x<y>.py", "*.py", "k=v.py"):
        rel, note, status = M.resolve_repo_path(raw)
        assert rel is None and status == "not_a_path"


# ---------------------------------------------------------------- 提取
def test_extract_file_scope_mixed(fake_index):
    fake_index["flow_upsert.py"] = ["agent_platform/tools/flow_upsert.py"]
    act = "修 `flow_upsert.py`：L56 改默认值；顺带看 `tools/a.py`、`dup.py`、`nope.py`"
    fake_index["dup.py"] = ["x/dup.py", "y/dup.py"]
    paths, notes = M.extract_file_scope(act)
    assert paths == ["agent_platform/tools/flow_upsert.py", "tools/a.py"]
    assert any("dup.py" in n and "ambiguous" in n for n in notes)
    assert any("nope.py" in n and "unresolved" in n for n in notes)


def test_extract_no_backtick_files(fake_index):
    paths, notes = M.extract_file_scope("跑一遍全链路 dry-run，rc=0")
    assert paths == [] and notes == []


def test_extract_dedup_keeps_order(fake_index):
    fake_index["a.py"] = ["tools/a.py"]
    up, _ = M.extract_file_scope("`a.py` 与 `tools/a.py` 与 `a.py`")
    assert up == ["tools/a.py"], up


def test_extract_acceptance_unique():
    assert M.extract_acceptance("`python -X utf8 tools/x.py --check` 且 rc=0") == \
        "python -X utf8 tools/x.py --check"


def test_extract_acceptance_ignores_prose_and_multi():
    assert M.extract_acceptance("不带 `--as` dry-run rc=0") == ""
    two = "`pytest -q` 与 `python -m pytest -q`"
    assert M.extract_acceptance(two) == ""


def test_parse_action_table_carries_files(fake_index):
    fake_index["flow_upsert.py"] = ["agent_platform/tools/flow_upsert.py"]
    seg = ("| # | 动作 | 负责席位 | 验收判据 |\n"
           "|---|---|---|---|\n"
           "| 1 | 修 `flow_upsert.py` 默认值 | 关羽（GUANYU） | `python -m pytest -q` |\n")
    rows = M.parse_action_table(seg)
    assert rows[0]["files"] == ["agent_platform/tools/flow_upsert.py"]
    assert rows[0]["acceptance"] == "python -m pytest -q"


# ---------------------------------------------------------------- 落卡
def test_code_card_args_off_by_default():
    p = {"files": ["tools/a.py"], "files_notes": [], "acceptance": ""}
    extra, note = M.code_card_args(p, False)
    assert extra == [] and note == "", "默认关时不许改变任何行为"


def test_code_card_args_on_nonempty():
    p = {"files": ["tools/a.py", "tools/b.py"], "files_notes": [],
         "acceptance": "python -m pytest -q"}
    extra, note = M.code_card_args(p, True)
    assert extra == ["--kind", "code", "--allowed-paths", "tools/a.py,tools/b.py",
                     "--acceptance", "python -m pytest -q"]
    assert "allowed_paths=tools/a.py,tools/b.py" in note


def test_code_card_args_on_empty_scope_falls_back_to_report():
    p = {"files": [], "files_notes": ["x.py → 仓里找不到同名文件（unresolved）",
                                      "dup.py → 仓里有 2 个同名文件（ambiguous）"]}
    extra, note = M.code_card_args(p, True)
    assert extra == []
    assert "退 report" in note and "unresolved=1" in note and "ambiguous=1" in note


def test_code_card_args_on_no_backticks():
    extra, note = M.code_card_args({"files": [], "files_notes": []}, True)
    assert extra == [] and "没有反引号文件" in note
