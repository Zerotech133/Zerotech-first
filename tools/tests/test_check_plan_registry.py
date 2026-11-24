# -*- coding: utf-8 -*-
"""check_plan_registry.py 的回归用例。

设计原则（同 code-defect-audit-fix 技能）：
  · 一律 tmp_path + git init，绝不碰生产仓
  · 每个用例复刻出事配置（中文文件名、authority.json 有无、归档目录）
  · 修前能复现、修后绿

为什么这些用例必要（都是 2026-11-24 实际踩到的）：
  · 中文文件名曾被 git 的 core.quotepath 转义成八进制 -> 所有中文计划绕过闸门
  · R4 的第一人称限制若放宽，会在 707 处噪音里被淹没
  · authority.json 缺失时必须 fail-open（否则任何提交都断）
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REAL_SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "check_plan_registry.py"

SECTION6 = """
## 六 文档登记表

| 文档 | 日期 | 作用 | 是否长期真源 |
|---|---|---|---|
| `已登记计划_20261101.md` | 2026-11-01 | 测试用 | ✅ 现行，**不取代任何计划** |
| `有取代计划_20261102.md` | 2026-11-02 | 测试用 | ✅ 现行，取代 `旧计划.md` |
| `无取代声明的计划_20261103.md` | 2026-11-03 | 测试用 | ✅ 现行 |

## 七、其它
"""


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git"] + list(args), cwd=str(cwd), capture_output=True, text=True,
        encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
    )


@pytest.fixture()
def sandbox(tmp_path: Path) -> Path:
    """造一个最小可跑的仓：tmp/tools/check_plan_registry.py + tmp/docs/plans/ + PLAN_STATE.md"""
    (tmp_path / "tools").mkdir()
    shutil.copy2(REAL_SCRIPT, tmp_path / "tools" / "check_plan_registry.py")
    (tmp_path / "docs" / "plans").mkdir(parents=True)
    (tmp_path / "PLAN_STATE.md").write_text(
        "# PLAN_STATE\n\n## 一、状态\n\n" + SECTION6, encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@t")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def _run(sandbox: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(sandbox / "tools" / "check_plan_registry.py"), *args],
        cwd=str(sandbox), capture_output=True, text=True, encoding="utf-8",
        errors="replace", stdin=subprocess.DEVNULL,
    )


def _add_plan(sandbox: Path, name: str, body: str = "# 测试计划\n") -> Path:
    p = sandbox / "docs" / "plans" / name
    p.write_text(body, encoding="utf-8")
    _git(sandbox, "add", "--", "docs/plans/" + name)
    return p


# ── R1 登记 ──────────────────────────────────────────────────────────
def test_r1_unregistered_plan_fails(sandbox):
    """未登记的计划 -> rc=1，报 R1-未登记。"""
    _add_plan(sandbox, "未登记计划_20261104.md")
    r = _run(sandbox)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "R1-未登记" in r.stdout
    assert "未登记计划_20261104.md" in r.stdout


def test_r1_registered_plan_passes(sandbox):
    """已登记 + 有取代声明 -> rc=0。"""
    _add_plan(sandbox, "已登记计划_20261101.md")
    r = _run(sandbox)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "全部合规" in r.stdout


def test_r1_chinese_filename_is_recognised(sandbox):
    """回归：中文文件名必须能被识别。

    2026-11-24 真 bug —— git 默认 core.quotepath=true 把中文路径输出成八进制转义
    （"docs/plans/_TEST_\\346\\234\\252..."），脚本用 (ROOT/n).is_file() 判断恒为 False，
    于是**所有中文名计划被静默过滤、绕过闸门**。修法是给 git 命令加 -c core.quotepath=false。
    本用例用纯中文名（无 ASCII 前缀），能复现当时的场景。
    """
    _add_plan(sandbox, "纯中文计划名_20261105.md")
    r = _run(sandbox)
    assert r.returncode == 1, "中文名未登记计划必须被拦住；实际 rc=%d\n%s" % (r.returncode, r.stdout)
    assert "R1-未登记" in r.stdout
    assert "纯中文计划名_20261105.md" in r.stdout


def test_r1_archive_dir_is_excluded(sandbox):
    """_archive 下的计划不参与校验。"""
    arch = sandbox / "docs" / "plans" / "_archive_20260101"
    arch.mkdir()
    (arch / "归档计划_20250101.md").write_text("# 归档\n", encoding="utf-8")
    _git(sandbox, "add", "-A")
    r = _run(sandbox)
    assert r.returncode == 0, r.stdout + r.stderr


# ── R2 取代声明 ──────────────────────────────────────────────────────
def test_r2_missing_takeover_declaration_fails(sandbox):
    """已登记但没写「取代 X」/「不取代任何计划」-> rc=1，报 R2。"""
    _add_plan(sandbox, "无取代声明的计划_20261103.md")
    r = _run(sandbox)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "R2" in r.stdout


# ── R4 自称唯一 ──────────────────────────────────────────────────────
def test_r4_first_person_claim_fails(sandbox):
    """第一人称自称唯一 -> rc=1，报 R4。"""
    _add_plan(sandbox, "自称唯一_20261106.md",
              "# 计划\n\n> **本文 = 唯一执行真相源**。\n")
    r = _run(sandbox)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "R4" in r.stdout


def test_r4_whitelisted_claim_only_warns(sandbox):
    """在 authority.json 的 pending_decisions 里 -> WARN 不阻断。"""
    (sandbox / "governance").mkdir()
    (sandbox / "governance" / "authority.json").write_text(json.dumps({
        "schema": "authority/v1",
        "pending_decisions": [{
            "file": "docs/plans/待裁定_20261107.md",
            "status": "A0 待裁定",
            "interim_policy": "裁定前不采信其自称",
        }],
    }, ensure_ascii=False), encoding="utf-8")
    _add_plan(sandbox, "待裁定_20261107.md",
              "# 计划\n\n> **本文件是唯一数据源**。\n")
    # 需要在 PLAN_STATE 里登记，否则会先被 R1 拦
    ps = sandbox / "PLAN_STATE.md"
    ps.write_text(ps.read_text(encoding="utf-8").replace(
        "## 七、其它",
        "| `待裁定_20261107.md` | 2026-11-07 | 测试 | 待裁定，不取代任何计划 |\n\n## 七、其它"),
        encoding="utf-8")
    r = _run(sandbox)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "已知待裁定" in r.stdout


def test_r4_third_person_claim_is_not_flagged(sandbox):
    """第三人称/技术原则不算自称 —— 这条防止 R4 退化成噪音闸门。

    全量扫「唯一|单一」在本仓 9500 个 .md 里命中 707 处，绝大多数是合理用法
    （「唯h5_pack 是唯一构建入口」「单一数据源：一个业务事实一个权威端点」）。
    R4 必须只抓第一人称。
    """
    body = ("# 计划\n\n"
            "- `h5_pack` 是唯一构建入口\n"
            "- 单一数据源：一个业务事实一个权威端点\n"
            "- `_p51_matcher` 是唯一取值来源\n")
    _add_plan(sandbox, "已登记计划_20261101.md", body)  # 复用已登记名
    r = _run(sandbox)
    assert r.returncode == 0, "第三人称不应被 R4 命中；实际：\n" + r.stdout


# ── 环境与降级 ────────────────────────────────────────────────────────
def test_no_plan_files_passes(sandbox):
    """没有任何计划文件 -> rc=0。"""
    r = _run(sandbox)
    assert r.returncode == 0, r.stdout + r.stderr


def test_missing_authority_json_falls_back(sandbox):
    """authority.json 不存在时必须 fail-open（用内置兜底），不能崩。"""
    assert not (sandbox / "governance" / "authority.json").exists()
    _add_plan(sandbox, "已登记计划_20261101.md")
    r = _run(sandbox)
    assert r.returncode == 0, r.stdout + r.stderr


def test_missing_plan_state_exits_2(tmp_path):
    """PLAN_STATE.md 不存在 -> rc=2（依赖缺失，区别于「有违规」）。"""
    (tmp_path / "tools").mkdir()
    shutil.copy2(REAL_SCRIPT, tmp_path / "tools" / "check_plan_registry.py")
    (tmp_path / "docs" / "plans").mkdir(parents=True)
    (tmp_path / "docs" / "plans" / "x_20261101.md").write_text("# x\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@t")
    _git(tmp_path, "config", "user.name", "t")
    r = subprocess.run(
        [sys.executable, "-X", "utf8", str(tmp_path / "tools" / "check_plan_registry.py")],
        cwd=str(tmp_path), capture_output=True, text=True, encoding="utf-8",
        errors="replace", stdin=subprocess.DEVNULL)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "PLAN_STATE" in (r.stdout + r.stderr)


# ── 分级/接口 ─────────────────────────────────────────────────────────
def test_changed_mode_only_checks_staged(sandbox):
    """--changed 只校验本次暂存的计划。"""
    _add_plan(sandbox, "未登记计划_20261104.md")
    _git(sandbox, "reset", "-q", "--", "docs/plans/未登记计划_20261104.md")
    r = _run(sandbox, "--changed")
    assert r.returncode == 0, "未暂存的不该被 --changed 校验；实际：\n" + r.stdout
