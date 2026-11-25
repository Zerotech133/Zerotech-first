# -*- coding: utf-8 -*-
"""check_dw_prototype 的 target 解析回归用例（2026-11-25 审计 D1）。

缺陷 D1：`build_dw_prototype.py --check` 报 PASS，但它校验的是
`portal/static/dw_v2.html`（人工维护版），而构建器实际输出到
`portal/static/proto/dw_v2.generated.html` → **校验对象与生成物脱钩**，
PASS 只说明人工版合法，对生成物零覆盖。

修法：新增 `resolve_html_target(argv)`，优先级
  --html 显式 > proto/dw_v2.generated.html > dw_v2.html(人工版)
且校验对象始终打印（`check target: ...`），不会暗换。

本文件守住：
  1. 显式 --html（两种写法）优先
  2. 生成物存在时选生成物
  3. 生成物缺失时回落人工版，且说明文字里写明「已回落」
  4. 三种情况下返回路径都非空、都 is_file() 或至少是已知常量
"""
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import check_dw_prototype as C  # noqa: E402


def test_explicit_html_space_form(tmp_path):
    """`--html <path>` 空格形式优先于一切。"""
    target = tmp_path / "custom.html"
    target.write_text("<html></html>", encoding="utf-8")
    p, src = C.resolve_html_target(["--html", str(target)])
    assert str(p) == str(target)
    assert "explicit" in src


def test_explicit_html_equal_form(tmp_path):
    """`--html=<path>` 等号形式同样生效（这是 argparse 也会接受的写法）。"""
    target = tmp_path / "custom2.html"
    target.write_text("<html></html>", encoding="utf-8")
    p, src = C.resolve_html_target(["--html=%s" % target])
    assert str(p) == str(target)
    assert "explicit" in src


def test_generated_preferred_when_present():
    """生成物在 proto/ 下存在时，默认选它（不再校验人工版）。"""
    gen = C.REPO / "portal" / "static" / "proto" / "dw_v2.generated.html"
    if not gen.is_file():
        pytest.skip("生成物不存在（先跑 build_dw_prototype.py）")
    p, src = C.resolve_html_target([])
    assert p == gen
    assert "generated" in src


def test_fallback_to_human_curated_is_stated():
    """生成物缺失时回落人工版，且说明里必须写明「已回落」——否则又会暗换对象。"""
    gen = C.REPO / "portal" / "static" / "proto" / "dw_v2.generated.html"
    if gen.is_file():
        pytest.skip("生成物存在，测不到回落分支")
    p, src = C.resolve_html_target([])
    assert p == C.HTML
    assert "回落" in src or "fallback" in src.lower()


def test_returns_path_object():
    """返回值第 1 项必须是 Path（后续 .read_text 依赖它）。"""
    from pathlib import Path
    p, _ = C.resolve_html_target([])
    assert isinstance(p, Path)


def test_source_string_never_empty(tmp_path):
    """说明字符串永不为空 —— 它是「校验了哪个对象」的唯一可见证据。"""
    p, src = C.resolve_html_target([])
    assert src and src.strip()


def test_check_accepts_explicit_path(tmp_path):
    """`check(html_path)` 支持传参（修 D1 的前提）。"""
    # 传一个不存在的路径 -> issues 里应有说明，而不是崩
    r = C.check(tmp_path / "nope.html")
    assert isinstance(r, dict)
    assert r["ok"] is False
    assert r["issues"]
