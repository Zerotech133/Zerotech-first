# -*- coding: utf-8 -*-
"""补丁应用器的回归用例（2026-11-21 t22）。

守两件：
1. `_lf_patch()`：CRLF 补丁必须转成 LF 副本再交给 git apply —— 否则干净 checkout 上
   `git apply` 会失配，`--status` 把"行尾写错"误报成"上游漂移"（2026-11-21 实际踩过）；
2. `state_of()`：判据是**目标文件内容里的标记串**，文件不存在时报 missing-target；
   不读 git status（间接信号）。
"""
import importlib.util
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("apply_hermes_patches",
                                                  TOOLS / "apply_hermes_patches.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["apply_hermes_patches"] = mod
    spec.loader.exec_module(mod)
    return mod


A = _load()


def test_lf_patch_converts_crlf(tmp_path):
    crlf = tmp_path / "demo.patch"
    crlf.write_bytes(b"--- a/x\r\n+++ b/x\r\n@@ -1 +1 @@\r\n-a\r\n+b\r\n")
    out = A._lf_patch(crlf)
    data = Path(out).read_bytes()
    assert b"\r\n" not in data, "CRLF 补丁必须被转成 LF 副本"
    assert data.strip().endswith(b"+b"), "内容不得丢行"


def test_lf_patch_passthrough_when_already_lf(tmp_path):
    lf = tmp_path / "ok.patch"
    lf.write_bytes(b"--- a/x\n+++ b/x\n")
    assert Path(A._lf_patch(lf)) == lf, "已是 LF 时应原样返回，不产生临时副本"


def test_state_of_reports_missing_target(tmp_path):
    rec = A.state_of(tmp_path, "hermes-feishu-drop-info.patch")
    assert rec["state"] == "missing-target"


def test_state_of_detects_marker_without_git(tmp_path):
    """只有文件内容含标记串就应报 applied —— 不需要 git 仓、不看 git status。"""
    rel, marker = A.PATCHES["hermes-feishu-drop-info.patch"]
    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('logger.info("' + marker + '")\n', encoding="utf-8")
    rec = A.state_of(tmp_path, "hermes-feishu-drop-info.patch")
    assert rec["state"] == "applied"
