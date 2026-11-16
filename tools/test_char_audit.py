# -*- coding: utf-8 -*-
"""同形字符审计测试（2026-11-16 WO-CHAR-AUDIT）。

覆盖：西里尔污染识别、字符串字面量剥离、希腊字母豁免、全角字母/数字、
全角标点不报、证据目录忽略、退出码。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def _load():
    spec = importlib.util.spec_from_file_location(
        "char_audit_t", REPO / "tools" / "char_audit.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ca = _load()
CYR_A = "\u0430"      # 西里尔字母 a 的码位（U+0430）
CYR_P = "\u043f"      # 西里尔字母 p 的码位（U+043F）


def test_cyrillic_identifier_is_error(tmp_path):
    f = tmp_path / "x.py"
    f.write_text("gap_%sup = 1\n" % CYR_A, encoding="utf-8")
    hits = ca.audit_file(f, "x.py") + ca.audit_code_identifiers(f, "x.py")
    assert any(h["severity"] == "ERROR" and h["kind"] == "cyrillic" for h in hits)


def test_cyrillic_in_correct_identifier_passes(tmp_path):
    f = tmp_path / "x.py"
    f.write_text("gap_up = 1\nbrand_new = 2\n", encoding="utf-8")
    assert ca.audit_file(f, "x.py") + ca.audit_code_identifiers(f, "x.py") == []


def test_string_literal_not_treated_as_identifier(tmp_path):
    """显示用中文列名 'trainΔA' 在字符串里，不算标识符污染。"""
    f = tmp_path / "x.py"
    f.write_text('print("%-12s" % "train\u0394A")\n', encoding="utf-8")
    ident_hits = ca.audit_code_identifiers(f, "x.py")
    assert ident_hits == []


def test_greek_standalone_not_reported(tmp_path):
    """注释里的 Σ / Δ 是合法数学符号。"""
    f = tmp_path / "x.md"
    f.write_text("| 卡片 | \u0394 | 说明 |\n# 累计 = 1 \u2212 \u03a0(1\u2212x)\n", encoding="utf-8")
    assert ca.audit_file(f, "x.md") == []


def test_fullwidth_letter_warns(tmp_path):
    f = tmp_path / "x.py"
    f.write_text('L = ("\uff21", "A")\n', encoding="utf-8")
    hits = ca.audit_file(f, "x.py")
    assert any(h["kind"] == "fullwidth" and h["severity"] == "WARN" for h in hits)


def test_fullwidth_punctuation_not_reported(tmp_path):
    """全角标点（：（））是正常中文标点。"""
    f = tmp_path / "x.md"
    f.write_text("复核（第 3 项）：通过\n", encoding="utf-8")
    assert ca.audit_file(f, "x.md") == []


def test_evidence_dir_ignored(tmp_path, monkeypatch):
    (tmp_path / "docs" / "evidence").mkdir(parents=True)
    bad = tmp_path / "docs" / "evidence" / "raw.json"
    bad.write_text('{"k": "%s"}' % CYR_A, encoding="utf-8")
    monkeypatch.setattr(ca, "REPO", tmp_path)
    hits = ca.scan(["docs"], ca.DEFAULT_IGNORE)
    assert hits == []


def test_scan_returns_errors_for_exit_code(tmp_path, monkeypatch):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "bad.py").write_text("x_%s = 1\n" % CYR_P, encoding="utf-8")
    monkeypatch.setattr(ca, "REPO", tmp_path)
    rc = ca.main(["--paths", "tools"])
    assert rc == 1


def test_clean_tree_exits_zero(tmp_path, monkeypatch):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "ok.py").write_text("gap_up = 1\n", encoding="utf-8")
    monkeypatch.setattr(ca, "REPO", tmp_path)
    assert ca.main(["--paths", "tools"]) == 0
