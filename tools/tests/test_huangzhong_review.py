# -*- coding: utf-8 -*-
"""tools/huangzhong_review.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 9 个文件）。

1371 行的验收官复核器（判断「复核清单是否覆盖全部 REJECT」与「误拒能否认定」）。
它只有 1 条历史注释且是 secret-scan 相关的，所以本文件的价值来自判定逻辑本身。

锁定六类判据：
  1. _match_sha —— commit 前缀匹配的 8 位门槛。**不足 8 位退化为全等**：
     短 sha 前缀匹配会把不同 commit 判成同一个，去重与覆盖判断全错。
  2. _overturned —— 复核记录的三态（True=误拒 / False=确认拒收 / None=无法判定）。
     多语言字段（英文 + 中文）都要认，认不出必须是 None 而不是 False ——
     「无法判定」和「确认拒收」在覆盖率统计里是两件事。
  3. _latest_sheets —— 同 commit sha 去重取最新；无 sha 的按文件名各自保留。
     验收单会被重复出，不去重就会把同一份验收算成多次通过。
  4. _num / _nonempty_str / _truthy —— 容错取值的边界（bool 是 int 子类，
     不能当数字；字符串真假值有明确白名单）。
  5. _review_key / _sheet_key —— 复核记录与验收单要用同一套键才能对上。
  6. _reject_targets / _is_drill —— 去重保序与演练单识别。

全部纯函数级，不读盘（_latest_sheets 的时间用 generated_at 显式给定）。
"""
from __future__ import annotations

import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import huangzhong_review as HR  # noqa: E402


# ------------------------------------------------------------------------ _num
@pytest.mark.parametrize("v,expect", [
    (0, True), (1, True), (-1, True), (3.5, True),
    (True, False), (False, False),          # bool 是 int 子类，必须排除
    ("1", False), (None, False), ([], False),
])
def test_num_rejects_bool(v, expect):
    assert HR._num(v) is expect


# ---------------------------------------------------------------- _nonempty_str
@pytest.mark.parametrize("v,expect", [
    ("a", True), (" a ", True),
    ("", False), ("   ", False), (None, False), (1, False), (True, False),
])
def test_nonempty_str(v, expect):
    assert HR._nonempty_str(v) is expect


# --------------------------------------------------------------------- _truthy
@pytest.mark.parametrize("v,expect", [
    (True, True), (False, False),
    (1, True), (0, False), (-2, True), (0.0, False),
    ("true", True), ("TRUE", True), ("1", True), ("yes", True), ("y", True),
    ("drill", True), ("演练", True), (" drill ", True),
    ("no", False), ("false", False), ("0", False), ("", False),
    (None, False), ([], False), ({}, False),
])
def test_truthy(v, expect):
    assert HR._truthy(v) is expect


# ------------------------------------------------------------------ _match_sha
def test_match_sha_full_equal():
    a = "abcdef0123456789"
    assert HR._match_sha(a, a) is True


def test_match_sha_prefix_of_8():
    assert HR._match_sha("abcdef01", "abcdef0123456789") is True


def test_match_sha_differs_at_8th_char():
    assert HR._match_sha("abcdef0a", "abcdef0b") is False


def test_match_sha_short_sha_requires_exact():
    """不足 8 位退化为全等 —— 否则 3 位前缀会把不同 commit 判成同一个。"""
    assert HR._match_sha("abc", "abcdef01") is False
    assert HR._match_sha("abc", "abc") is True
    assert HR._match_sha("abc", "abd") is False


def test_match_sha_case_insensitive():
    assert HR._match_sha("ABCDEF01", "abcdef0123") is True


@pytest.mark.parametrize("a,b", [("", "abcdef01"), ("abcdef01", ""), ("", ""), (None, "x")])
def test_match_sha_empty_is_false(a, b):
    assert HR._match_sha(a, b) is False


# ------------------------------------------------------------------- _is_drill
def test_is_drill_by_flag():
    assert HR._is_drill({"drill_flag": True}, {}) is True


def test_is_drill_by_filename():
    d = {"files_lower": {"acceptance_drill_1.json"}}
    assert HR._is_drill({"file": "Acceptance_Drill_1.JSON"}, d) is True


def test_is_drill_by_sha8():
    d = {"sha8": {"abcdef01"}}
    assert HR._is_drill({"sha": "abcdef0123456789"}, d) is True


def test_is_drill_false_case():
    d = {"files_lower": {"other.json"}, "sha8": {"11111111"}}
    assert HR._is_drill({"file": "a.json", "sha": "22222222"}, d) is False


def test_is_drill_no_sha_no_file():
    assert HR._is_drill({}, {"files_lower": set(), "sha8": set()}) is False


# ---------------------------------------------------------------- _latest_sheets
def _sh(file, sha, gen):
    return {"file": file, "sha": sha, "generated_at": gen}


def test_latest_sheets_dedups_same_sha_keeps_newest():
    """同一 commit 出过两单 → 只留新的那单（否则一次验收被算成两次通过）。"""
    a = _sh("acceptance_1.json", "abcdef0123456789", "2026-11-29T10:00:00+08:00")
    b = _sh("acceptance_2.json", "abcdef0123456789", "2026-11-29T12:00:00+08:00")
    out = HR._latest_sheets([a, b])
    assert len(out) == 1
    assert out[0]["file"] == "acceptance_2.json"


def test_latest_sheets_no_sha_keeps_each_by_filename():
    a = _sh("a.json", "", "2026-11-29T10:00:00+08:00")
    b = _sh("b.json", "", "2026-11-29T11:00:00+08:00")
    out = HR._latest_sheets([a, b])
    assert {s["file"] for s in out} == {"a.json", "b.json"}


def test_latest_sheets_sorted_newest_first():
    a = _sh("a.json", "11111111", "2026-11-29T10:00:00+08:00")
    b = _sh("b.json", "22222222", "2026-11-29T12:00:00+08:00")
    c = _sh("c.json", "33333333", "2026-11-29T11:00:00+08:00")
    assert [s["file"] for s in HR._latest_sheets([a, b, c])] == \
           ["b.json", "c.json", "a.json"]


def test_latest_sheets_empty():
    assert HR._latest_sheets([]) == []


# ------------------------------------------------------------------ _review_key
def test_review_key_from_sha():
    assert HR._review_key({"sha": "ABCDEF0123456789"}) == "sha:abcdef01"


def test_review_key_short_sha_falls_back_to_file():
    """不足 8 位的 sha 不能当键（会串），要退到文件名。"""
    assert HR._review_key({"sha": "abc", "file": "x/acceptance_1.json"}) == \
           "file:acceptance_1.json"


def test_review_key_from_commit_sha_field():
    assert HR._review_key({"commit_sha": "abcdef0123456789"}) == "sha:abcdef01"


def test_review_key_from_nested_dict_sha():
    assert HR._review_key({"sha": {"sha": "abcdef0123456789"}}) == "sha:abcdef01"


@pytest.mark.parametrize("field", ["file", "path", "acceptance_file", "report"])
def test_review_key_file_field_aliases(field):
    assert HR._review_key({field: r"C:\work\Acceptance_9.json"}) == "file:acceptance_9.json"


def test_review_key_none():
    assert HR._review_key({}) == ""


# ------------------------------------------------------------------- _sheet_key
def test_sheet_key_with_sha():
    assert HR._sheet_key({"file": "a.json", "sha": "ABCDEF01"}) == "sha:abcdef01"


def test_sheet_key_without_sha():
    assert HR._sheet_key({"file": "Acceptance_1.JSON"}) == "file:acceptance_1.json"


def test_review_and_sheet_keys_agree():
    """两种键必须同构，否则复核记录永远匹配不上验收单。"""
    sheet = {"file": "acceptance_1.json", "sha": "abcdef0123456789"}
    row = {"sha": "abcdef0123456789"}
    assert HR._sheet_key(sheet) == HR._review_key(row)


# --------------------------------------------------------------- _reject_targets
def test_reject_targets_natural_and_drill():
    natural = [_sh("acceptance_1.json", "abcdef0123456789", "2026-11-29T10:00:00+08:00")]
    drill = [{"file": "acceptance_drill_1.json", "sha": "111111112222"}]
    out = HR._reject_targets(natural, drill)
    assert [t["source"] for t in out] == ["natural", "drill"]
    assert out[0]["key"] == "sha:abcdef01"
    assert out[1]["key"] == "sha:11111111"


def test_reject_targets_dedups_keeping_order():
    natural = [_sh("a.json", "abcdef0123456789", "2026-11-29T10:00:00+08:00"),
               _sh("b.json", "abcdef0123456789", "2026-11-29T11:00:00+08:00")]
    out = HR._reject_targets(natural, [])
    assert len(out) == 1, "同 sha 去重"


def test_reject_targets_drill_short_sha_uses_file_key():
    drill = [{"file": "d.json", "sha": "abc"}]
    out = HR._reject_targets([], drill)
    assert out[0]["key"] == "file:d.json"


def test_reject_targets_empty():
    assert HR._reject_targets([], []) == []


# ------------------------------------------------------------------- _overturned
def test_overturned_bool_field_english():
    assert HR._overturned({"overturned": True}) is True
    assert HR._overturned({"overturned": False}) is False


def test_overturned_bool_field_chinese():
    assert HR._overturned({"推翻": True}) is True
    assert HR._overturned({"推翻": False}) is False


@pytest.mark.parametrize("word", ["overturned", "推翻", "误拒", "误拒绝",
                                  "false_reject", "invalid_reject", "reject_invalid"])
def test_overturned_true_keywords(word):
    assert HR._overturned({"result": word}) is True


@pytest.mark.parametrize("word", ["confirmed", "有效", "确认", "拒绝有效",
                                  "correct", "valid", "keep_reject"])
def test_overturned_false_keywords(word):
    assert HR._overturned({"result": word}) is False


@pytest.mark.parametrize("field", ["result", "conclusion", "review", "verdict"])
def test_overturned_field_aliases(field):
    assert HR._overturned({field: "误拒"}) is True


def test_overturned_bool_in_result_field():
    assert HR._overturned({"result": True}) is True
    assert HR._overturned({"verdict": False}) is False


@pytest.mark.parametrize("rec", [
    {}, {"result": "看不懂"}, {"result": None}, {"result": 1},
])
def test_overturned_unjudgeable_is_none(rec):
    """认不出必须是 None，不能当 False ——「无法判定」与「确认拒收」在覆盖率里是两件事。"""
    assert HR._overturned(rec) is None


def test_overturned_case_insensitive():
    assert HR._overturned({"result": "  OVERTURNED  "}) is True
