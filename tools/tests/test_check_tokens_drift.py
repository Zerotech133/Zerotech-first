# -*- coding: utf-8 -*-
"""tools/check_tokens_drift.py 回归测试（工单 UI-UNIFY-TOKENS-20261103）。

覆盖：
1) 当前树（worktree / 主工作树）真源与副本一致 → rc=0；
2) --json 契约字段稳定、真源 sha256 与真实文件一致；
3) 副本内容漂移 → rc=1；
4) 真源缺失 / 预期副本缺失（非 linked worktree）→ rc=1；
5) 未声明第二副本（即使 hash 与真源相同）→ rc=1；
6) linked worktree（.git 为文件）中 gitignore 生成副本缺失 → 默认降级 WARN（rc=0），
   --require-expected 强制失败（rc=1）；
7) --quiet 静默但保留退出码，--quiet --json 仍输出 JSON；
8) 忽略目录（.worktrees / node_modules / __pycache__ 等）内的 tokens.css 不参与扫描。

全部用临时目录模拟，不修改真实 tokens 文件。夹具说明：临时根没有 .git 时按
"严格根"处理（缺失预期副本 = FAIL）；写一个 .git 文件即模拟 fresh linked worktree。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "tools" / "check_tokens_drift.py"

CANONICAL_REL = "portal/static/tokens.css"
COPY_RELS = (
    "portal/picks_public/static/tokens.css",
    "portal/work/publish_rollback_20261028/static/tokens.css",
)
BASE_CONTENT = "/* tokens fixture */\n:root { --bg-0: #0d1117; }\n"

# 2026-11-29（诸葛亮收尾）：check_tokens_drift.py 新增 FROZEN_COPY_PREFIXES，
# portal/work/publish_rollback_* 前缀的副本判 status=frozen —— 豁免 hash 比对
# 与缺失硬失败，不进 drift、也不进 strict 的 missing 硬失败。
# 所以「参与硬判定的副本」= COPY_RELS 里不命中该前缀的那些。
FROZEN_COPY_PREFIXES = ("portal/work/publish_rollback_",)
ACTIVE_COPY_RELS = tuple(r for r in COPY_RELS if not r.startswith(FROZEN_COPY_PREFIXES))


def _run(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(SCRIPT), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        # 2026-11-29（诸葛亮收尾）：pytest 捕获期 stdin 句柄已关闭，
        # 子进程继承会触发 OSError [WinError 6] 句柄无效 —— 表现为整套红。
        # 根治修法：显式 DEVNULL，不要靠重试。
        stdin=subprocess.DEVNULL,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )


def _json(payload_proc: subprocess.CompletedProcess) -> dict:
    return json.loads(payload_proc.stdout)


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _build_tree(
    tmp_path: Path,
    *,
    copies: tuple[str, ...] = COPY_RELS,
    content: str = BASE_CONTENT,
    git_file: bool = False,
    extra: dict[str, str] | None = None,
    with_canonical: bool = True,
) -> Path:
    """构造一个模拟仓库根：真源 + 预期副本 + 可选额外文件。"""
    root = tmp_path / "repo"
    root.mkdir(parents=True, exist_ok=True)
    if with_canonical:
        _write(root / CANONICAL_REL, content)
    for rel in copies:
        _write(root / rel, content)
    if git_file:
        # linked worktree 的 .git 是 gitdir 指针文件（非目录）
        (root / ".git").write_text("gitdir: /tmp/.git/worktrees/fixture\n", encoding="utf-8")
    for rel, data in (extra or {}).items():
        _write(root / rel, data)
    return root


# ---------------------------------------------------------------------------
# 当前树：PASS
# ---------------------------------------------------------------------------
def test_current_tree_has_no_drift():
    """当前 checkout（worktree 或主工作树）跑默认命令必须 rc=0。"""
    proc = _run()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "[tokens-drift] PASS" in proc.stdout


def test_current_tree_json_contract():
    """--json 契约稳定；真源 sha256 等于真实文件哈希。"""
    proc = _run("--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = _json(proc)

    actual_sha = hashlib.sha256((REPO_ROOT / CANONICAL_REL).read_bytes()).hexdigest()
    assert payload["ok"] is True
    assert payload["rc"] == 0
    assert payload["canonical"] == CANONICAL_REL
    assert payload["canonical_sha256"] == actual_sha
    assert payload["drift"] == []
    assert payload["missing"] == []
    assert payload["unexpected"] == []
    assert payload["linked_worktree"] == (REPO_ROOT / ".git").is_file()
    assert CANONICAL_REL in payload["scanned"]
    assert payload["summary"]["drift"] == 0
    assert payload["summary"]["unexpected"] == 0
    # 真源自身总在 copies 里且状态为 ok
    canonical_entry = [c for c in payload["copies"] if c["path"] == CANONICAL_REL]
    assert len(canonical_entry) == 1
    assert canonical_entry[0]["status"] == "ok"
    assert canonical_entry[0]["is_canonical"] is True


# ---------------------------------------------------------------------------
# 漂移 / 缺失 / 第二副本：FAIL
# ---------------------------------------------------------------------------
def test_drift_copy_fails(tmp_path):
    """副本内容与真源不一致 → rc=1，drift 列表含该副本。"""
    root = _build_tree(tmp_path)
    _write(root / COPY_RELS[0], BASE_CONTENT + "/* drift */\n")

    proc = _run("--root", str(root), "--json")
    assert proc.returncode == 1, proc.stdout
    payload = _json(proc)
    assert payload["ok"] is False
    assert payload["rc"] == 1
    assert payload["drift"] == [COPY_RELS[0]]

    human = _run("--root", str(root))
    assert human.returncode == 1
    assert "DRIFT" in human.stdout
    assert "[tokens-drift] FAIL" in human.stdout


def test_drift_canonical_change_breaks_copies(tmp_path):
    """只改真源、不同步副本：副本必须被判漂移（禁止手工单改真源后漏同步）。"""
    root = _build_tree(tmp_path)
    _write(root / CANONICAL_REL, BASE_CONTENT + "/* canonical v2 */\n")

    proc = _run("--root", str(root), "--json")
    assert proc.returncode == 1, proc.stdout
    payload = _json(proc)
    assert payload["drift"] == list(ACTIVE_COPY_RELS)  # 冻结副本豁免 hash 比对
    # 真源自身仍 ok（真源是真值），副本全部漂移
    canonical_entry = [c for c in payload["copies"] if c["is_canonical"]]
    assert canonical_entry[0]["status"] == "ok"


def test_missing_expected_copy_fails_on_strict_root(tmp_path):
    """非 linked worktree（如 live root / 临时严格根）缺预期副本 → rc=1。"""
    root = _build_tree(tmp_path, copies=(COPY_RELS[1],))  # 故意缺第一份副本

    proc = _run("--root", str(root), "--json")
    assert proc.returncode == 1, proc.stdout
    payload = _json(proc)
    assert payload["missing"] == [COPY_RELS[0]]
    assert payload["linked_worktree"] is False

    human = _run("--root", str(root))
    assert human.returncode == 1
    assert "MISSING" in human.stdout


def test_missing_canonical_fails(tmp_path):
    """真源缺失 = 最严重漂移，必须 rc=1 且 error 指向真源。"""
    root = _build_tree(tmp_path, with_canonical=False)

    proc = _run("--root", str(root), "--json")
    assert proc.returncode == 1, proc.stdout
    payload = _json(proc)
    assert payload["missing"] == [CANONICAL_REL]
    assert payload["error"] and CANONICAL_REL in payload["error"]


def test_unexpected_second_copy_fails_even_with_same_hash(tmp_path):
    """未在 EXPECTED_COPIES 声明的第二副本：即使 hash 相同也判失败。"""
    root = _build_tree(tmp_path)
    extra_rel = "portal/another_feature/static/tokens.css"
    _write(root / extra_rel, BASE_CONTENT)  # 与真源内容相同

    proc = _run("--root", str(root), "--json")
    assert proc.returncode == 1, proc.stdout
    payload = _json(proc)
    assert payload["unexpected"] == [extra_rel]
    assert payload["drift"] == []


# ---------------------------------------------------------------------------
# linked worktree 容忍语义
# ---------------------------------------------------------------------------
def test_linked_worktree_tolerates_missing_gitignored_copies(tmp_path):
    """fresh linked worktree 缺 gitignore 生成副本：默认 WARN 容忍；--require-expected 变 FAIL。"""
    root = _build_tree(tmp_path, copies=(), git_file=True)

    proc = _run("--root", str(root), "--json")
    assert proc.returncode == 0, proc.stdout
    payload = _json(proc)
    assert payload["linked_worktree"] is True
    assert payload["ok"] is True
    assert payload["missing"] == []
    assert sorted(w["path"] for w in payload["warnings"]) == sorted(COPY_RELS)

    strict = _run("--root", str(root), "--json", "--require-expected")
    assert strict.returncode == 1, strict.stdout
    assert _json(strict)["missing"] == list(ACTIVE_COPY_RELS)  # 冻结副本缺失仍容忍


# ---------------------------------------------------------------------------
# CLI 行为 + 忽略目录
# ---------------------------------------------------------------------------
def test_quiet_suppresses_output_but_keeps_rc(tmp_path):
    """--quiet 不输出人类文本；--quiet --json 仍输出 JSON。"""
    root = _build_tree(tmp_path)

    quiet = _run("--root", str(root), "--quiet")
    assert quiet.returncode == 0
    assert quiet.stdout.strip() == ""

    quiet_json = _run("--root", str(root), "--quiet", "--json")
    assert quiet_json.returncode == 0
    assert json.loads(quiet_json.stdout)["ok"] is True


def test_ignored_dirs_are_not_scanned(tmp_path):
    """隔离区/缓存目录里的 tokens.css 不参与扫描，不产生漂移/多余副本告警。"""
    root = _build_tree(
        tmp_path,
        extra={
            ".worktrees/other-task/portal/static/tokens.css": "/* other branch */\n",
            "node_modules/some-pkg/tokens.css": "/* vendored */\n",
            "__pycache__/tokens.css": "/* junk */\n",
        },
    )

    proc = _run("--root", str(root), "--json")
    assert proc.returncode == 0, proc.stdout
    payload = _json(proc)
    assert payload["unexpected"] == []
    assert payload["drift"] == []
    assert not any(p.startswith(".worktrees/") for p in payload["scanned"])
    assert not any(p.startswith("node_modules/") for p in payload["scanned"])
    assert not any(p.startswith("__pycache__/") for p in payload["scanned"])
