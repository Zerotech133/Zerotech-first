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
    # t24：卡片现在还要过动词判据，所以补一个带修改动词的 act（断言本身没改）
    p = {"act": "修 tools/a.py 与 tools/b.py",
         "files": ["tools/a.py", "tools/b.py"], "files_notes": [],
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


# ============ t24：动词判据（改 vs 查）============
# 只看「有没有文件」不够：查/核实/评估 也会抽出文件，直接落代码单就会自动改错代码。

@pytest.mark.parametrize("act,verdict,reason", [
    ("修 `flow_upsert.py` 身份默认值", "code", "modify_verb"),
    ("查 `flow_upsert.py` 为什么慢", "report", "inspect_only"),
    ("核实 `devtask.py` 的 cap 逻辑", "report", "inspect_only"),
    ("评估 `paper_book.py` 要不要拆分", "report", "inspect_only"),
    ("查并修 `flow_upsert.py`", "code", "mixed_verbs"),
    ("排查 `x.py` 的问题并修复", "code", "mixed_verbs"),
    ("补 `x.py` 的 DOD 判据", "code", "modify_verb"),
    ("删除 `legacy.py`", "code", "modify_verb"),
    ("跑一遍全链路 dry-run，rc=0", "report", "no_modify_verb"),
])
def test_classify_intent(act, verdict, reason):
    got_verdict, got_reason, _ev = M.classify_intent(act)
    assert (got_verdict, got_reason) == (verdict, reason), (act, got_verdict, got_reason)


def test_inspect_only_falls_back_to_report():
    p = {"act": "查 `flow_upsert.py` 为什么慢", "files": ["agent_platform/tools/flow_upsert.py"],
         "files_notes": [], "acceptance": ""}
    extra, note = M.code_card_args(p, True)
    assert extra == [], "调查类动作不许落代码单"
    assert "inspect_only" in note and "退 report" in note and "文件范围=" in note


def test_no_modify_verb_falls_back_to_report():
    p = {"act": "跑一遍 dry-run 看结果", "files": ["tools/a.py"], "files_notes": [],
         "acceptance": ""}
    extra, note = M.code_card_args(p, True)
    assert extra == [] and "no_modify_verb" in note


def test_mixed_verbs_still_code():
    p = {"act": "查并修 `flow_upsert.py`", "files": ["agent_platform/tools/flow_upsert.py"],
         "files_notes": [], "acceptance": ""}
    extra, note = M.code_card_args(p, True)
    assert extra[:4] == ["--kind", "code", "--allowed-paths",
                         "agent_platform/tools/flow_upsert.py"]
    assert "mixed_verbs" in note


def test_modify_verb_without_files_still_report():
    p = {"act": "修 `nope.py` 的默认值", "files": [], "files_notes": ["nope.py → 找不到（unresolved）"]}
    extra, note = M.code_card_args(p, True)
    assert extra == [] and "unresolved=1" in note


# ---- 真实复盘回归（不许因为加判据把 #1 降级）----
_REVIEW = M.ROOT / "work" / "council" / "review_20261129.md"
pytestmark_review = pytest.mark.skipif(not _REVIEW.is_file(), reason="复盘文件不在")


@pytestmark_review
def test_real_review_row1_still_code():
    seg = M._read_section(_REVIEW, r'## 四、建议动作')
    rows = M.parse_action_table(seg)
    p = {"act": rows[0]["act"], "files": rows[0]["files"],
         "files_notes": rows[0]["files_notes"], "acceptance": rows[0]["acceptance"]}
    extra, note = M.code_card_args(p, True)
    assert rows[0]["files"] == ["agent_platform/tools/flow_upsert.py"]
    assert extra[:4] == ["--kind", "code", "--allowed-paths",
                         "agent_platform/tools/flow_upsert.py"], note


@pytestmark_review
def test_real_review_rows_2_3_4_stay_report():
    seg = M._read_section(_REVIEW, r'## 四、建议动作')
    rows = M.parse_action_table(seg)
    for r in rows[1:4]:
        p = {"act": r["act"], "files": r["files"], "files_notes": r["files_notes"],
             "acceptance": r["acceptance"]}
        extra, note = M.code_card_args(p, True)
        assert extra == [], (r["act"][:30], note)
        assert "退 report" in note
