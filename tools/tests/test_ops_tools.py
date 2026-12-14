# -*- coding: utf-8 -*-
"""四个运维工具的 pytest 契约测试（只新增测试，不改被测代码）。

被测对象（一律用 subprocess 调用，禁止 import —— 它们都有
``if __name__ == "__main__"`` 与模块级副作用）::

    tools/verify_backups.py     备份校验：MANIFEST/字节数/sha256/孤儿/新鲜度，退出码 0/1/2
    tools/gen_health_card.py    健康卡：task_audit + backup + data + repo + docs 五块、17 项检查
    tools/gen_docs_index.py     DOCS_INDEX 生成与 --check
    tools/daily_ops.ps1         PowerShell 编排：只测退出码与 JSON 契约

隔离原则
--------
* 夹具全部落在 ``tmp_path``，不读不写真实 ``_vault``，不碰真实仓库状态；
* 需要“仓库”的测试只建空目录：git 探测失败走 ``available:false`` 分支，
  这正是被测工具“读不到 → 红”的契约路径，且不依赖宿主 git 状态；
* 不启服务、不连数据库、不访问网络。

运行（在仓库根）::

    "C:\\Program Files\\Python311\\python.exe" -B -m pytest \
        tools/tests/test_ops_tools.py -q -p no:cacheprovider
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent
REPO = TOOLS.parent
PYTHON = sys.executable

VERIFY = TOOLS / "verify_backups.py"
HEALTH = TOOLS / "gen_health_card.py"
DOCS = TOOLS / "gen_docs_index.py"
DAILY = TOOLS / "daily_ops.ps1"

PROJECT_DIRNAME = "老田的AI助手"


# ---------------------------------------------------------------------------
# 通用执行与断言辅助
# ---------------------------------------------------------------------------
def _run_py(script: Path, *args: str, timeout: float = 120.0) -> subprocess.CompletedProcess:
    """以当前解释器 + -B 跑一个工具；PYTHONUTF8 保证子进程 stdout 是 UTF-8。"""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [PYTHON, "-B", str(script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        cwd=str(REPO),
        env=env,
        check=False,
    stdin=subprocess.DEVNULL,
    )


def _json_stdout(proc: subprocess.CompletedProcess, label: str) -> dict:
    """解析 stdout 的单一 JSON；失败时把 stdout/stderr 片段带进断言信息。"""
    text = (proc.stdout or "").lstrip("\ufeff")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        pytest.fail(
            "%s: stdout 不是合法 JSON: %s\n"
            "--- exit=%s ---\nstdout[:2000]=%r\nstderr[:2000]=%r"
            % (label, exc, proc.returncode, text[:2000], (proc.stderr or "")[:2000])
        )
    assert isinstance(payload, dict), f"{label}: JSON 顶层应为对象，实际 {type(payload)!r}"
    return payload


def _sha256_upper(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def _manifest_line(name: str, data: bytes) -> str:
    """与 tools/backup_bundles.ps1 的 Add-ManifestEntry 完全同格式。"""
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return "%s  %s  %d bytes  sha256=%s" % (name, stamp, len(data), _sha256_upper(data))


def _today_name() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d")


# 与 tools/backup_bundles.ps1 的 $repos / $expectedArtifacts 对齐：一次完整备份
# 当天必须留下 4 个 <label>-<yyyymmdd>.bundle + workspace-docs-<yyyymmdd>.zip
# + data_manifest.json，共 6 个产物（verify_backups.py 的 F6 覆盖断言）。
BUNDLE_LABELS = ("aios", "zerobound-kg", "digital-legion", "res-downloader")


def _complete_artifacts() -> dict[str, bytes]:
    """一份「完整备份」应有的 6 个产物（文件名用今天的 stamp）。"""
    stamp = dt.datetime.now().strftime("%Y%m%d")
    files = {
        "%s-%s.bundle" % (label, stamp): ("bundle-%s" % label).encode("utf-8") * 3
        for label in BUNDLE_LABELS
    }
    files["workspace-docs-%s.zip" % stamp] = b"zip-payload" * 4
    files["data_manifest.json"] = b'{"schema": "data-manifest/1"}'
    return files


def _hermetic_git_env() -> dict[str, str]:
    """测试内 git 必须与宿主 git 环境隔离。

    pre-commit 钩子环境会带上 GIT_DIR（git 对钩子固定导出），部分提交模式
    （``git commit -- <paths>``）还会导出 GIT_INDEX_FILE 指向临时索引——两者
    被 pytest 子进程继承后，fixture 仓里的 ``git -C <tmp>`` 会误操作主仓索引/
    工作树（2026-12-14 t_0bee6278 实锤：闸门里 truncated 测试的 fixture commit
    因此 RC=1）。这里把全部 GIT_* 环境变量剥掉，让 fixture 仓纯本地操作。
    """
    env = os.environ.copy()
    for key in (
        "GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_COMMON_DIR",
        "GIT_PREFIX", "GIT_CEILING_DIRECTORIES", "GIT_SHALLOW_FILE",
        "GIT_CONFIG_COUNT", "GIT_OPTIONAL_LOCKS",
    ):
        env.pop(key, None)
    return env


def _init_git_repo(path: Path) -> None:
    """建一个只有 1 个提交的真 git 仓（catchup 要读 HEAD）。"""
    path.mkdir(parents=True, exist_ok=True)
    (path / "readme.txt").write_text("fixture\n", encoding="utf-8")
    for args in (
        ("init", "-q"),
        ("add", "readme.txt"),
        (
            "-c",
            "user.name=t16",
            "-c",
            "user.email=t16@example.invalid",
            "commit",
            "-q",
            "-m",
            "fixture",
        ),
    ):
        subprocess.run(
            ["git", "-C", str(path), *args],
            check=True,
            capture_output=True,
            text=True,
            env=_hermetic_git_env(),
        stdin=subprocess.DEVNULL,
        )


def _make_vault(
    root: Path,
    files: dict[str, bytes],
    *,
    comments: bool = False,
) -> Path:
    """造一个 <root>/<today>/ 备份目录：实体文件 + MANIFEST.txt。

    comments=True 时按 backup_bundles.ps1 的真实产物追加
    ``# vault backup`` / ``# vault`` / ``# summary`` 三类注释行。
    """
    day = root / _today_name()
    day.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    if comments:
        lines.append("# vault backup %s 03:15:00" % _today_name())
        lines.append("# vault %s" % day)
    for name, data in files.items():
        (day / name).write_bytes(data)
        lines.append(_manifest_line(name, data))
    if comments:
        lines.append(
            "# summary ok=%d failed=0 bytes=%d"
            % (len(files), sum(len(data) for data in files.values()))
        )
    (day / "MANIFEST.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return day


def _run_verify(vault: Path, *args: str) -> subprocess.CompletedProcess:
    return _run_py(VERIFY, "--root", str(vault), "--json", "--no-progress", *args)


def _run_health(repo: Path, vault: Path, *args: str) -> subprocess.CompletedProcess:
    return _run_py(
        HEALTH,
        "--repo",
        str(repo),
        "--vault-root",
        str(vault),
        "--task-audit-root",
        str(repo / "portal" / "data" / "task_exit_audit"),
        *args,
    )


def _make_health_repo(tmp_path: Path, name: str = "hc") -> tuple[Path, Path]:
    """健康卡用的“仓库 + 备份仓”骨架；仓库故意不是 git，走 repo 不可用分支。"""
    workspace = tmp_path / name
    repo = workspace / "repo"
    repo.mkdir(parents=True)
    return repo, workspace / "_vault"


# ---------------------------------------------------------------------------
# 1) verify_backups.py
# ---------------------------------------------------------------------------
def test_verify_backups_ok_complete_artifacts(tmp_path: Path) -> None:
    """6 个应有产物齐全、sha256 全对 → exit 0，problems 为空。"""
    vault = tmp_path / "vault"
    files = _complete_artifacts()
    _make_vault(vault, files)

    proc = _run_verify(vault)
    assert proc.returncode == 0, proc.stderr
    report = _json_stdout(proc, "verify_backups/ok")

    assert report["schema"] == "vault-verify/1"
    assert report["result"] == "ok"
    assert report["exit_code"] == 0
    assert report["mode"] == "latest"
    assert report["problems"] == []
    assert report["sample"] is None
    assert report["summary"]["complete"] is True

    summary = report["summary"]
    assert summary["files"] == len(files) == 6
    assert summary["ok"] == 6
    assert summary["mismatch"] == 0
    assert summary["missing"] == 0
    assert summary["unreadable"] == 0
    assert summary["unverified"] == 0
    assert summary["orphans"] == 0
    assert summary["parse_errors"] == 0

    entries = report["dirs"][0]["entries"]
    assert {entry["status"] for entry in entries} == {"ok"}
    assert all(entry["size_ok"] and entry["hash_ok"] for entry in entries)
    assert report["dirs"][0]["expected"]["missing"] == []
    assert report["freshness"]["status"] == "ok"


def test_verify_backups_size_mismatch_exit1(tmp_path: Path) -> None:
    """清单字节数与实体不符 → exit 1，counts.mismatch=1，problems 点名 mismatch。"""
    vault = tmp_path / "vault"
    day = _make_vault(vault, {"a.bundle": b"A" * 10, "b.bundle": b"B" * 20})
    (day / "b.bundle").write_bytes(b"B" * 21)  # 大小变了（sha 也必然变）

    proc = _run_verify(vault)
    assert proc.returncode == 1, proc.stderr
    report = _json_stdout(proc, "verify_backups/mismatch")

    assert report["result"] == "failed"
    assert report["exit_code"] == 1
    assert report["summary"]["mismatch"] == 1
    assert report["summary"]["ok"] == 1
    bad = [entry for entry in report["dirs"][0]["entries"] if entry["name"] == "b.bundle"][0]
    assert bad["status"] == "mismatch"
    assert bad["size_ok"] is False
    assert bad["actual_size"] == 21 and bad["expected_size"] == 20
    assert any("mismatch" in problem for problem in report["problems"])


def test_verify_backups_missing_file_exit1(tmp_path: Path) -> None:
    """清单列了但磁盘没有 → exit 1，counts.missing=1，problems 点名 missing。"""
    vault = tmp_path / "vault"
    day = _make_vault(vault, {"a.bundle": b"A" * 10, "c.bundle": b"C" * 30})
    (day / "c.bundle").unlink()

    proc = _run_verify(vault)
    assert proc.returncode == 1, proc.stderr
    report = _json_stdout(proc, "verify_backups/missing")

    assert report["summary"]["missing"] == 1
    assert report["summary"]["ok"] == 1
    assert report["summary"]["orphans"] == 0
    bad = [entry for entry in report["dirs"][0]["entries"] if entry["name"] == "c.bundle"][0]
    assert bad["status"] == "missing"
    assert bad["actual_size"] is None
    assert any("missing" in problem for problem in report["problems"])


def test_verify_backups_orphan_file_exit1(tmp_path: Path) -> None:
    """磁盘上有、清单未列 → exit 1，counts.orphans=1，problems 点名 orphan。"""
    vault = tmp_path / "vault"
    day = _make_vault(vault, {"a.bundle": b"A" * 10})
    (day / "stray.bundle").write_bytes(b"not-in-manifest")

    proc = _run_verify(vault)
    assert proc.returncode == 1, proc.stderr
    report = _json_stdout(proc, "verify_backups/orphan")

    assert report["summary"]["orphans"] == 1
    assert report["summary"]["ok"] == 1
    orphans = report["dirs"][0]["orphans"]
    assert [item["name"] for item in orphans] == ["stray.bundle"]
    assert any("orphan" in problem for problem in report["problems"])


def test_verify_backups_comment_lines_are_not_parse_errors(tmp_path: Path) -> None:
    """MANIFEST 里的 # 注释行必须跳过（刚修的口径），不能算 parse error。"""
    vault = tmp_path / "vault"
    files = _complete_artifacts()
    _make_vault(vault, files, comments=True)

    proc = _run_verify(vault)
    assert proc.returncode == 0, proc.stderr
    report = _json_stdout(proc, "verify_backups/comments")

    manifest = report["dirs"][0]["manifest"]
    assert manifest["parse_errors"] == []
    assert manifest["entries"] == 6
    assert report["summary"]["parse_errors"] == 0
    assert report["summary"]["files"] == 6
    assert report["summary"]["ok"] == 6
    assert report["problems"] == []
    assert report["result"] == "ok"
    assert report["exit_code"] == 0


def test_verify_backups_missing_expected_artifacts_exit1(tmp_path: Path) -> None:
    """F6 回归：MANIFEST 只登记 2 个、缺 4 个应有产物 → exit 1 并点名缺失项。"""
    vault = tmp_path / "vault"
    files = _complete_artifacts()
    keep = sorted(files)[:2]
    _make_vault(vault, {name: files[name] for name in keep})

    proc = _run_verify(vault)
    assert proc.returncode == 1, proc.stderr
    report = _json_stdout(proc, "verify_backups/missing_expected")

    expected = report["dirs"][0]["expected"]
    assert len(expected["required"]) == 6
    assert sorted(expected["missing"]) == sorted(set(files) - set(keep))
    assert report["result"] == "failed"
    blob = "\n".join(report["problems"])
    for name in expected["missing"]:
        assert name in blob, "problems 必须点名缺失产物 %s，实际:\n%s" % (name, blob)
    # 文件级校验本身全过，只有覆盖断言红 —— 这正是旧版漏掉的场景。
    assert report["summary"]["ok"] == 2
    assert report["summary"]["missing"] == 0


def test_verify_backups_empty_manifest_exit1(tmp_path: Path) -> None:
    """F6 回归：MANIFEST 存在但 0 条登记 → exit 1（存在 ≠ 备成了）。"""
    vault = tmp_path / "vault"
    _make_vault(vault, {}, comments=True)

    proc = _run_verify(vault)
    assert proc.returncode == 1, proc.stderr
    report = _json_stdout(proc, "verify_backups/empty_manifest")

    assert report["dirs"][0]["manifest"]["entries"] == 0
    assert any(
        "registers 0 entries" in problem for problem in report["problems"]
    ), report["problems"]


@pytest.mark.skipif(shutil.which("git") is None, reason="git 不可用，跳过 catchup 契约")
def test_verify_backups_truncated_bundle_is_hard_fail(tmp_path: Path) -> None:
    """F7 回归：bundle 被截断 → catchup unknown；默认 exit 1，--lenient-catchup exit 0。"""
    vault = tmp_path / "vault"
    files = _complete_artifacts()
    stamp = dt.datetime.now().strftime("%Y%m%d")
    trunc_name = "res-downloader-%s.bundle" % stamp
    files[trunc_name] = b"TRUNCATED-NOT-A-BUNDLE\n"
    _make_vault(vault, files)
    _init_git_repo(tmp_path / "res-downloader-py")

    proc = _run_verify(vault)
    assert proc.returncode == 1, proc.stderr
    report = _json_stdout(proc, "verify_backups/truncated_bundle")
    assert report["catchup"]["status"] == "unknown", report["catchup"]
    assert len(report["catchup"]["unknown"]) == 1
    assert report["catchup"]["unknown"][0]["bundle_name"] == trunc_name
    assert any(
        "cannot be verified" in problem and "res-downloader" in problem
        for problem in report["problems"]
    ), report["problems"]

    proc2 = _run_verify(vault, "--lenient-catchup")
    assert proc2.returncode == 0, proc2.stderr
    report2 = _json_stdout(proc2, "verify_backups/truncated_bundle_lenient")
    assert report2["problems"] == []
    assert report2["catchup"]["status"] == "unknown"
    assert "WARN: catchup" in (proc2.stderr or "")


@pytest.mark.parametrize("bad_date", ["1999-01-01", "2026-13-01", "not-a-date"])
def test_verify_backups_bad_date_exit2(tmp_path: Path, bad_date: str) -> None:
    """坏 --date（格式非法或目录不存在）→ exit 2（脚本自身错误）。"""
    vault = tmp_path / "vault"
    _make_vault(vault, {"a.bundle": b"A" * 10})

    proc = _run_verify(vault, "--date", bad_date)
    assert proc.returncode == 2, "stdout=%r stderr=%r" % (proc.stdout, proc.stderr)
    assert "ERROR" in proc.stderr


def test_verify_backups_missing_root_exit2(tmp_path: Path) -> None:
    """--root 指向不存在的目录 → exit 2。"""
    proc = _run_verify(tmp_path / "no_such_vault")
    assert proc.returncode == 2
    assert "ERROR" in proc.stderr
    assert "不存在" in proc.stderr or "not" in proc.stderr.lower()


# ---------------------------------------------------------------------------
# 2) gen_health_card.py
# ---------------------------------------------------------------------------
def _checks_by_id(card: dict) -> dict[str, dict]:
    return {check["id"]: check for check in card["checks"]}


def test_health_card_manifest_comments_not_malformed(tmp_path: Path) -> None:
    """回归：MANIFEST 含 # 注释行时 backup.manifest_malformed 必须为 0。

    旧口径把 backup_bundles.ps1 写的 ``# vault backup`` / ``# summary`` 当格式异常，
    会把完整备份误判成黄。本测试锁死“注释不是条目、不算 malformed”。
    """
    repo, vault = _make_health_repo(tmp_path)
    _make_vault(
        vault,
        {
            "aios-20261022.bundle": b"A" * 64,
            "workspace-docs-20261022.zip": b"Z" * 128,
            "zerobound-kg-20261022.bundle": b"K" * 256,
        },
        comments=True,
    )

    proc = _run_health(repo, vault)
    card = _json_stdout(proc, "health_card/comments")

    backup = card["backup"]
    assert backup["available"] is True
    assert backup["manifest_malformed"] == 0
    assert backup["manifest_malformed_samples"] == []
    assert backup["manifest_entries"] == 3
    assert backup["manifest_missing"] == 0
    assert backup["size_mismatch"] == 0

    integrity = _checks_by_id(card)["backup.integrity"]
    assert integrity["level"] == "green", integrity
    assert "格式异常" not in integrity["detail"]
    assert "manifest_malformed" in backup


def test_health_card_missing_vault_unavailable_red(tmp_path: Path) -> None:
    """--vault-root 指向不存在目录 → backup.available=false、计数字段 null、overall 红。"""
    repo, vault = _make_health_repo(tmp_path, "hc_missing")
    assert not vault.exists()

    proc = _run_health(repo, vault)
    assert proc.returncode == 1, proc.stderr
    card = _json_stdout(proc, "health_card/missing_vault")

    assert card["status"] == "red"
    assert card["exit_code"] == 1
    backup = card["backup"]
    assert backup["available"] is False
    assert backup["reason"]
    for key in (
        "latest_date",
        "age_hours",
        "manifest_entries",
        "manifest_malformed",
        "manifest_missing",
        "size_mismatch",
        "manifest_bytes",
        "total_bytes",
        "total_human",
        "files_count",
    ):
        assert backup[key] is None, "%s 应为 null，实际 %r" % (key, backup[key])
    assert _checks_by_id(card)["backup.readable"]["level"] == "red"


def test_health_card_normal_fixture_json_contract(tmp_path: Path) -> None:
    """正常备份夹具 → 合法 JSON，含 schema/generated_at/status/checks 且三块齐全。"""
    repo, vault = _make_health_repo(tmp_path, "hc_ok")
    day = _make_vault(
        vault,
        {"a.bundle": b"A" * 100, "workspace-docs.zip": b"Z" * 50},
    )
    manifest_size = (day / "MANIFEST.txt").stat().st_size

    proc = _run_health(repo, vault)
    assert proc.returncode in (0, 1), proc.stderr
    card = _json_stdout(proc, "health_card/normal")

    assert card["schema"] == "governance_health_card/v1"
    dt.datetime.fromisoformat(card["generated_at"])
    assert card["status"] in {"green", "yellow", "red"}
    assert card["exit_code"] == (1 if card["status"] == "red" else 0)

    # 三块都在，且各自是 dict
    for block in ("task_audit", "backup", "repo"):
        assert isinstance(card[block], dict), block
        assert "available" in card[block]

    # 17 项检查是扁平列表，字段固定（新增 worktree TTL / 文档索引 / 数据根漂移后）
    assert isinstance(card["checks"], list) and card["checks"]
    for check in card["checks"]:
        assert set(check) == {"id", "level", "detail"}
        assert check["level"] in {"green", "yellow", "red"}
        assert isinstance(check["detail"], str) and check["detail"]
    assert "backup.readable" in _checks_by_id(card)
    assert "repo.readable" in _checks_by_id(card)
    assert "task_audit.readable" in _checks_by_id(card)

    backup = card["backup"]
    assert backup["available"] is True
    assert backup["latest_date"] == day.name
    assert backup["manifest_entries"] == 2
    assert backup["manifest_malformed"] == 0
    assert backup["manifest_missing"] == 0
    assert backup["size_mismatch"] == 0
    assert backup["files_count"] == 3  # 2 个实体 + MANIFEST.txt
    assert backup["manifest_bytes"] == 150
    assert backup["total_bytes"] == 150 + manifest_size


def test_health_card_task_audit_block_contract(tmp_path: Path) -> None:
    """造一份账本 + 摘要 + EXIT_SEMANTICS → task_audit 可读，7 项审计检查按契约出齐。"""
    repo, vault = _make_health_repo(tmp_path, "hc_audit")
    _make_vault(vault, {"a.bundle": b"A" * 16})

    module = repo / "agent_platform" / "tools" / "task_exit_audit.py"
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_text(
        'EXIT_SEMANTICS = {0: "正常", 267011: "从未运行"}\n',
        encoding="utf-8",
    )

    audit = repo / "portal" / "data" / "task_exit_audit"
    audit.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    records = [
        {
            "at": stamp,
            "name": "task_ok",
            "state": "Ready",
            "last_result": 0,
            "exit_semantics": "正常",
            "last_run": stamp,
        },
        {
            "at": stamp,
            "name": "task_never",
            "state": "Ready",
            "last_result": 267011,
            "exit_semantics": "从未运行",
            "last_run": "",
        },
    ]
    (audit / "task_exit_ledger.jsonl").write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in records) + "\n",
        encoding="utf-8",
    )
    summary = {
        "generated_at": stamp,
        "total_scanned": 2,
        "ok": 1,
        "failed": 0,
        "disabled": 0,
        "never_run": 1,
        "failures": [],
    }
    (audit / "task_exit_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False), encoding="utf-8"
    )

    proc = _run_health(repo, vault)
    assert proc.returncode == 1, proc.stderr  # repo 仍不可读 → 整体红
    card = _json_stdout(proc, "health_card/audit")
    task_audit = card["task_audit"]

    assert task_audit["available"] is True
    assert task_audit["total_scanned"] == 2
    assert task_audit["ok"] == 1
    assert task_audit["never_run"] == 1
    assert task_audit["failed"] == 0
    assert task_audit["running"] == 0
    assert task_audit["counts_source"] == "ledger_latest_batch"
    assert task_audit["summary_available"] is True
    assert task_audit["summary_matches_ledger"] is True
    assert task_audit["summary_count_drift"] == {}

    checks = _checks_by_id(card)
    for check_id in (
        "task_audit.readable",
        "task_audit.failures",
        "task_audit.unknown",
        "task_audit.freshness",
        "task_audit.ledger_integrity",
        "task_audit.summary_sync",
        "task_audit.semantics",
        "backup.readable",
    ):
        assert checks[check_id]["level"] == "green", checks[check_id]
    assert checks["repo.readable"]["level"] == "red"
    assert card["status"] == "red"
    assert card["exit_code"] == 1


def test_health_card_out_not_directory_exit2(tmp_path: Path) -> None:
    """--out 指向一个已存在的文件 → 写盘失败，exit 2，且 stdout 不冒充成功卡片。"""
    repo, vault = _make_health_repo(tmp_path, "hc_out")
    _make_vault(vault, {"a.bundle": b"A" * 8})
    blocker = tmp_path / "hc_out_blocker"
    blocker.write_text("not a directory", encoding="utf-8")

    proc = _run_health(repo, vault, "--out", str(blocker))
    assert proc.returncode == 2, "stdout=%r\nstderr=%r" % (proc.stdout, proc.stderr)
    assert proc.stdout.strip() == ""


# ---------------------------------------------------------------------------
# 2a) gen_health_card.py · 判级函数（2026-10-26 统一测量）
# ---------------------------------------------------------------------------
# 判级是纯函数，但被测脚本按判例「一律 subprocess 调用」——这里仍然起子进程，
# 只是在子进程里用 importlib 加载模块（不污染 pytest 进程的模块态）。
_LEVEL_PROBE = r"""
import datetime as dt
import importlib.util
import json
import sys

spec = importlib.util.spec_from_file_location("gen_health_card", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

rc3 = {"age_hours": 55.1, "last_write": "2026-10-23T17:00:00+08:00",
       "state_date": "2026-10-23", "state_routes": 5,
       "heartbeat": {"available": True, "age_min": 3.0, "rc": 3,
                     "upstream_ok": False}}
healthy = {"age_hours": 0.5, "state_date": "2026-10-26", "state_routes": 5,
           "heartbeat": {"available": True, "age_min": 2.0, "rc": 0,
                         "upstream_ok": True}}
nontrading_skip = {"age_hours": 0.5, "state_date": "2026-10-25",
                   "state_routes": 5,
                   "heartbeat": {"available": True, "age_min": 2.0, "rc": 0,
                                 "upstream_ok": None,
                                 "note": "non_trading_day 按设计跳过"}}
monday = dt.datetime(2026, 10, 26, 0, 20)
saturday = dt.datetime(2026, 10, 24, 12, 0)
print(json.dumps({
    "alert_rc3": list(mod._alert_watch_level(rc3, now=monday)),
    "alert_rc3_weekend": list(mod._alert_watch_level(rc3, now=saturday)),
    "alert_ok": list(mod._alert_watch_level(healthy, now=monday)),
    "alert_skip": list(mod._alert_watch_level(nontrading_skip, now=saturday)),
    "launch_missing": list(mod._task_launch_level({})),
    "launch_na": list(mod._task_launch_level(
        {"available": False, "reason": "schtasks 调用失败"})),
    "launch_fail": list(mod._task_launch_level(
        {"available": True, "events_scanned": 9,
         "launch_failures": [{"task": "Q", "code": -196608,
                              "status": "Ready"}],
         "unknown_codes": [], "other_nonzero": []})),
}, ensure_ascii=False))
"""


def _health_level_probe() -> dict:
    """子进程里加载 gen_health_card，返回判级函数的结果（不 import 进 pytest）。"""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [PYTHON, "-B", "-c", _LEVEL_PROBE, str(HEALTH)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, cwd=str(REPO), env=env, check=False,
    stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0, "判级探针失败: %r" % (proc.stderr or "")
    return _json_stdout(proc, "health_card/levels")


def test_health_card_task_launch_unavailable_is_yellow_na() -> None:
    """N/A 口径：schtasks 不可采集 → 黄 N/A 不判红；ops 块缺失/真启动失败才红。"""
    levels = _health_level_probe()
    level, detail = levels["launch_na"]
    assert level == "yellow", detail
    assert detail.startswith("N/A（不可采集：schtasks 不可用"), detail
    assert "不计红" in detail and "需管理员会话复核" in detail
    assert levels["launch_missing"][0] == "red"
    assert levels["launch_fail"][0] == "red"


def test_health_card_alert_watch_rc3_is_yellow_not_green() -> None:
    """心跳新鲜 + rc=3（上游不可信按设计拒跑）→ 黄；rc=0 且 upstream_ok=True 才绿。"""
    levels = _health_level_probe()
    level, detail = levels["alert_rc3"]
    assert level == "yellow", detail
    for needle in ("按设计", "上游不可信", "告警内容不可用"):
        assert needle in detail, (needle, detail)
    # 周末/非交易日追加"可能属预期"，但不得因此改判绿
    weekend_level, weekend_detail = levels["alert_rc3_weekend"]
    assert weekend_level == "yellow"
    assert "非交易日" in weekend_detail, weekend_detail
    assert levels["alert_ok"][0] == "green"


def test_health_card_alert_watch_non_trading_skip_is_green() -> None:
    """心跳新鲜 + rc=0 + upstream_ok=None（非交易日按设计跳过）→ 绿 + 明确文案。

    2026-10-26 OS-FIX-MEASURE2：它与 alert_watch 非交易日跳过路径写出的
    _write_heartbeat(0, None, 0, "non_trading_day…") 联动；不得再显示
    "未记录上游校验结果"的泛化文案，也不得因 upstream_ok 为 None 误判黄/红。
    """
    levels = _health_level_probe()
    level, detail = levels["alert_skip"]
    assert level == "green", detail
    for needle in ("非交易日", "静默", "按设计跳过", "交易日恢复校验"):
        assert needle in detail, (needle, detail)


# ---------------------------------------------------------------------------
# 2a-2) gen_health_card.py · 交易日历（2026-10-26 OS-FIX-MEASURE2）
# ---------------------------------------------------------------------------
_TRADE_CAL_PROBE = r"""
import datetime as dt
import importlib.util
import json
import sys

spec = importlib.util.spec_from_file_location("gen_health_card", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

nows = {
    "2026-10-23": dt.datetime(2026, 10, 23, 15, 0),   # 周五开市
    "2026-10-24": dt.datetime(2026, 10, 24, 12, 0),   # 周六休市
    "2026-10-25": dt.datetime(2026, 10, 25, 12, 0),   # 周日休市
    "2026-10-26": dt.datetime(2026, 10, 26, 9, 0),    # 周一开市
    "2026-10-01": dt.datetime(2026, 10, 1, 9, 0),     # 国庆休市（工作日）
}
print(json.dumps({day: mod._is_non_trading_day(now)
                  for day, now in nows.items()}, ensure_ascii=False))
"""


def _run_trade_cal_probe(cal_path: Path) -> dict:
    """子进程加载 gen_health_card，用 ZB_TRADE_CAL 指向合成日历后判非交易日。"""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["ZB_TRADE_CAL"] = str(cal_path)
    proc = subprocess.run(
        [PYTHON, "-B", "-c", _TRADE_CAL_PROBE, str(HEALTH)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, cwd=str(REPO), env=env, check=False,
    stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0, "交易日历探针失败: %r" % (proc.stderr or "")
    return _json_stdout(proc, "health_card/trade_cal")


def test_health_card_trade_cal_covers_weekend_and_holiday(tmp_path: Path) -> None:
    """读日历：周末/国庆休市、10-26 开市——节假日不能只靠 weekday 猜。"""
    cal = tmp_path / "trade_cal_open_days.json"
    cal.write_text(json.dumps({
        "schema": "trade_cal_open_days/v1",
        "exchange": "SSE",
        "range": ["2020-01-02", "2027-12-31"],
        "count": 2,
        "open_days": ["2026-10-23", "2026-10-26"],
    }, ensure_ascii=False), encoding="utf-8")
    result = _run_trade_cal_probe(cal)
    assert result["2026-10-23"] is False, result
    assert result["2026-10-26"] is False, result
    assert result["2026-10-24"] is True, result
    assert result["2026-10-25"] is True, result
    assert result["2026-10-01"] is True, result  # 工作日节假日：只有日历能判


def test_health_card_trade_cal_bad_json_falls_back_to_weekend(
        tmp_path: Path) -> None:
    """日历坏 JSON / 文件缺失 → 回退 weekday>=5（周一=开市、周六=休市），不抛异常。"""
    bad = tmp_path / "broken.json"
    bad.write_text("{not-json", encoding="utf-8")
    result = _run_trade_cal_probe(bad)
    assert result["2026-10-26"] is False, result   # 周一 → weekday 口径=开市
    assert result["2026-10-24"] is True, result    # 周六 → 休市
    missing = _run_trade_cal_probe(tmp_path / "nope.json")  # 缺失文件同样回退
    assert missing["2026-10-26"] is False, missing
    assert missing["2026-10-24"] is True, missing


# ---------------------------------------------------------------------------
# 2a-3) gen_health_card.py · 数据底座健康（2026-10-26 OS-FIX-DATAHEALTH）
# ---------------------------------------------------------------------------
# 三个静默缺口：shibor_lpr 断供 / tdx vendor 未纳管 / trade_cal 重复。
# 探针在子进程里加载 gen_health_card，用临时小 parquet 与临时目录跑采集/判级，
# 不碰真实数据根（真实读数见报告）。
_DATA_HEALTH_PROBE = r"""
import datetime as dt
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location("gen_health_card", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

import pyarrow as pa
import pyarrow.parquet as pq

tmp = Path(tempfile.mkdtemp(prefix="dh_"))
now = dt.datetime(2026, 10, 26, 7, 0)
out = {}


def folder(name):
    path = tmp / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_table(path, data):
    pq.write_table(pa.table(data), str(path))


# ---- shibor_lpr：绿/黄/红边界 + cal_date 变体 + 缺失/坏文件 ----
def shibor_case(name, dates, column="date"):
    cur = folder("shibor_" + name)
    write_table(cur / "shibor_lpr.parquet", {column: dates, "1y": [2.0] * len(dates)})
    block = mod.collect_shibor_lpr_freshness(cur, now)
    return {"level": block["level"], "status": block["status"],
            "max_date": block["max_date"], "lag": block["lag_days"],
            "available": block["available"], "reason": block["reason"],
            "detail": mod._shibor_lpr_detail(block)}


out["shibor_green"] = shibor_case("green", [20261020, 20261021, 20261022])
out["shibor_yellow"] = shibor_case("yellow", [20261001, 20261002])
out["shibor_red"] = shibor_case("red", [20260819, 20260820])
out["shibor_caldate"] = shibor_case("caldate", ["2026-10-24"], column="cal_date")
missing = folder("shibor_missing")
block = mod.collect_shibor_lpr_freshness(missing, now)
out["shibor_missing"] = {"level": block["level"], "reason": block["reason"]}
bad = folder("shibor_bad")
(bad / "shibor_lpr.parquet").write_text("not a parquet", encoding="utf-8")
block = mod.collect_shibor_lpr_freshness(bad, now)
out["shibor_bad"] = {"level": block["level"], "reason": block["reason"]}

# ---- trade_cal：绿/黄/缺失/坏 ----
def tcal_case(name, dates):
    cur = folder("tcal_" + name)
    write_table(cur / "trade_cal.parquet",
                {"exchange": ["SSE"] * len(dates), "cal_date": dates})
    block = mod.collect_trade_cal_dedup(cur)
    return {"level": block["level"], "status": block["status"],
            "rows": block["rows"], "distinct": block["distinct"],
            "ratio": block["ratio"], "detail": mod._trade_cal_dedup_detail(block)}


out["tcal_green"] = tcal_case("green", [20261020, 20261021, 20261022])
out["tcal_yellow"] = tcal_case("yellow", [20261023] * 3 + [20261022] * 3)
missing = folder("tcal_missing")
out["tcal_missing"] = {"level": mod.collect_trade_cal_dedup(missing)["level"]}
bad = folder("tcal_bad")
(bad / "trade_cal.parquet").write_bytes(b"broken")
out["tcal_bad"] = {"level": mod.collect_trade_cal_dedup(bad)["level"]}

# ---- tdx：未纳管黄 / 已纳管绿（dirs 与 tables 两形态）/ manifest 不可读黄 /
#      小目录绿 / 目录缺失绿 / 遍历超限黄 ----
mod.TDX_UNMANAGED_MIN_BYTES = 10
mod.TDX_WALK_MAX_FILES = 50000


def tdx_repo(name, nfiles=4):
    repo = tmp / ("repo_" + name)
    tdx = repo / "quant_backtest" / "data" / "tdx"
    tdx.mkdir(parents=True)
    for index in range(nfiles):
        (tdx / ("f%d.parquet" % index)).write_bytes(b"x" * 5)
    return repo


def vault_with_manifest(name, manifest):
    vault = tmp / ("vault_" + name)
    day = vault / "2026-10-25"
    day.mkdir(parents=True)
    (day / "data_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return vault


repo = tdx_repo("unmanaged")
vault = vault_with_manifest("unmanaged", {"dirs": [{"name": "tushare", "files": 1, "bytes": 1}]})
block = mod.collect_tdx_manifest(repo, vault)
out["tdx_unmanaged"] = {"level": block["level"], "status": block["status"],
                        "files": block["files"], "bytes": block["bytes"],
                        "detail": mod._tdx_manifest_detail(block)}

repo = tdx_repo("managed")
vault = vault_with_manifest("managed", {"dirs": [
    {"name": "tushare", "files": 1, "bytes": 1},
    {"name": "tdx", "files": 4, "bytes": 20}]})
block = mod.collect_tdx_manifest(repo, vault)
out["tdx_managed"] = {"level": block["level"], "status": block["status"],
                      "managed_by": block["managed_by"]}

repo = tdx_repo("tables")
vault = vault_with_manifest("tables", {"tables": {"tdx": {"n": 4}}})
out["tdx_tables"] = {"level": mod.collect_tdx_manifest(repo, vault)["level"]}

repo = tdx_repo("nomanifest")
empty_vault = tmp / "vault_empty"
empty_vault.mkdir()
block = mod.collect_tdx_manifest(repo, empty_vault)
out["tdx_no_manifest"] = {"level": block["level"], "status": block["status"]}

repo = tdx_repo("small")
mod.TDX_UNMANAGED_MIN_BYTES = 10 ** 9
block = mod.collect_tdx_manifest(repo, vault)
out["tdx_small"] = {"level": block["level"], "status": block["status"]}
mod.TDX_UNMANAGED_MIN_BYTES = 10

repo = tmp / "repo_missing_tdx"
repo.mkdir()
out["tdx_missing_dir"] = {"level": mod.collect_tdx_manifest(repo, empty_vault)["level"]}

repo = tdx_repo("truncated", nfiles=6)
mod.TDX_WALK_MAX_FILES = 2
block = mod.collect_tdx_manifest(repo, vault)
out["tdx_truncated"] = {"level": block["level"], "status": block["status"],
                        "truncated": block["truncated"]}

print(json.dumps(out, ensure_ascii=False, default=str))
"""


def _data_health_probe() -> dict:
    """子进程加载 gen_health_card，用临时小 parquet/目录跑三项数据底座检查。"""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [PYTHON, "-B", "-c", _DATA_HEALTH_PROBE, str(HEALTH)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180, cwd=str(REPO), env=env, check=False,
    stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0, "数据底座探针失败:\n%s\n%s" % (
        proc.stdout, proc.stderr)
    return _json_stdout(proc, "health_card/data_health")


def test_data_health_shibor_lpr_freshness_levels() -> None:
    """shibor_lpr：≤14 天绿、>14 黄、>60 红；缺失/坏文件黄；兼容 cal_date 列名。"""
    pytest.importorskip("pyarrow")
    result = _data_health_probe()
    assert result["shibor_green"]["level"] == "green", result["shibor_green"]
    assert result["shibor_green"]["max_date"] == "2026-10-22"
    assert result["shibor_yellow"]["level"] == "yellow"
    assert result["shibor_yellow"]["lag"] == 24
    assert result["shibor_red"]["level"] == "red"
    assert result["shibor_red"]["max_date"] == "2026-08-20"
    assert "断供" in result["shibor_red"]["detail"]
    assert result["shibor_caldate"]["level"] == "green"
    assert result["shibor_missing"]["level"] == "yellow"
    assert result["shibor_bad"]["level"] == "yellow"
    assert result["shibor_bad"]["reason"]


def test_data_health_tdx_manifest_levels() -> None:
    """tdx：>1GiB 未纳管黄；dirs/tables 命中纳管绿；manifest 不可读/遍历超限黄；小/缺失绿。"""
    pytest.importorskip("pyarrow")
    result = _data_health_probe()
    assert result["tdx_unmanaged"]["level"] == "yellow"
    assert result["tdx_unmanaged"]["status"] == "unmanaged"
    assert "未纳管" in result["tdx_unmanaged"]["detail"]
    assert result["tdx_managed"]["level"] == "green"
    assert result["tdx_managed"]["status"] == "managed"
    assert result["tdx_managed"]["managed_by"] == "dirs[].name"
    assert result["tdx_tables"]["level"] == "green"
    assert result["tdx_no_manifest"]["level"] == "yellow"
    assert result["tdx_small"]["level"] == "green"
    assert result["tdx_small"]["status"] == "not_applicable"
    assert result["tdx_missing_dir"]["level"] == "green"
    assert result["tdx_truncated"]["level"] == "yellow"
    assert result["tdx_truncated"]["truncated"] is True


def test_data_health_trade_cal_dedup_levels() -> None:
    """trade_cal：无重复绿；rows/distinct>1.01 黄（detail 写 rows/distinct/倍数）；坏/缺黄。"""
    pytest.importorskip("pyarrow")
    result = _data_health_probe()
    assert result["tcal_green"]["level"] == "green"
    assert result["tcal_green"]["rows"] == 3
    assert result["tcal_green"]["distinct"] == 3
    assert result["tcal_yellow"]["level"] == "yellow"
    assert result["tcal_yellow"]["rows"] == 6
    assert result["tcal_yellow"]["distinct"] == 2
    assert result["tcal_yellow"]["ratio"] == 3.0
    assert "去重日期" in result["tcal_yellow"]["detail"]
    assert "6 行 / 2" in result["tcal_yellow"]["detail"]
    assert result["tcal_missing"]["level"] == "yellow"
    assert result["tcal_bad"]["level"] == "yellow"


def test_data_health_checks_wired_into_card(tmp_path: Path) -> None:
    """端到端：data 块出三项、checks 出三条；小夹具 → 绿/不适用。"""
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    repo, vault = _make_health_repo(tmp_path, "hc_datahealth")
    _make_vault(vault, {"a.bundle": b"A" * 8})
    curated = repo / "quant_backtest" / "data" / "tushare_curated"
    curated.mkdir(parents=True)
    today = dt.datetime.now()
    ymd = int(today.strftime("%Y%m%d"))
    pq.write_table(pa.table({"date": [ymd]}), str(curated / "shibor_lpr.parquet"))
    pq.write_table(pa.table({"cal_date": [ymd]}),
                   str(curated / "trade_cal.parquet"))

    proc = _run_health(repo, vault)
    assert proc.returncode in (0, 1), proc.stderr
    card = _json_stdout(proc, "health_card/data_health")
    data = card["data"]
    for key in ("shibor_lpr_freshness", "tdx_manifest", "trade_cal_dedup"):
        assert key in data, data.keys()
    checks = _checks_by_id(card)
    for check_id in ("data.shibor_lpr_freshness", "data.tdx_manifest",
                     "data.trade_cal_dedup"):
        assert check_id in checks, sorted(checks)
        assert checks[check_id]["detail"]
    assert checks["data.shibor_lpr_freshness"]["level"] == "green"
    assert checks["data.tdx_manifest"]["level"] == "green"  # 目录不存在 → 不适用
    assert checks["data.trade_cal_dedup"]["level"] == "green"


# ---------------------------------------------------------------------------
# 2b) gen_health_card.py · data.root_drift（两期 data_manifest.json 对比）
# ---------------------------------------------------------------------------
DATA_ROOT = r"C:\fixture\data"
DIRS_BASE = [("tdx", 400, 400_000), ("tushare", 500, 500_000), ("ashare", 100, 100_000)]
SHA_A = "a" * 64
SHA_B = "b" * 64


def _days_ago(days: int) -> str:
    return (dt.date.today() - dt.timedelta(days=days)).isoformat()


def _data_manifest(
    *,
    day: str,
    total_files: int,
    total_bytes: int,
    dirs: list[tuple[str, int, int]],
    catalog_sha: str | None = SHA_A,
    root: str = DATA_ROOT,
    partial: bool = False,
) -> dict:
    """与 tools/gen_data_manifest.py 同形状的清单（字段名照抄真实产物）。"""
    return {
        "generated_at": "%sT07:14:45+08:00" % day,
        "root": root,
        "total_files": total_files,
        "total_bytes": total_bytes,
        "dirs": [
            {
                "name": name,
                "files": files,
                "bytes": size,
                "latest_mtime": "%sT06:00:00+08:00" % day,
                "scanned": not partial,
            }
            for name, files, size in dirs
        ],
        "catalog": {
            "path": root + r"\catalog.json",
            "present": catalog_sha is not None,
            "size": 277915,
            "mtime": "%sT06:26:43+08:00" % day,
            "sha256": catalog_sha,
        },
        "schema": "data-manifest/v1",
        "scan": {
            "elapsed_sec": 1.45,
            "max_depth": 0,
            "time_budget_sec": 120.0,
            "partial": partial,
            "top_dirs": len(dirs),
            "root_files": {"files": 0, "bytes": 0, "latest_mtime": None},
            "errors": 0,
            "skipped_symlinks": 0,
            "truncated_dirs": 0,
        },
    }


def _write_data_manifests(vault: Path, days: dict[str, dict | str]) -> None:
    """把清单写进 <vault>/<yyyy-MM-dd>/data_manifest.json；值是字符串时按原文写（造坏 JSON）。"""
    for day, payload in days.items():
        target = vault / day
        target.mkdir(parents=True, exist_ok=True)
        text = (
            payload
            if isinstance(payload, str)
            else json.dumps(payload, ensure_ascii=False, indent=2)
        )
        (target / "data_manifest.json").write_text(text, encoding="utf-8")


def _drift_card(tmp_path: Path, name: str, days: dict[str, dict | str]) -> dict:
    """造两份（或一份）清单并跑一次健康卡，返回完整 card。"""
    repo, vault = _make_health_repo(tmp_path, name)
    vault.mkdir(parents=True, exist_ok=True)
    _write_data_manifests(vault, days)
    proc = _run_health(repo, vault)
    assert proc.returncode in (0, 1), proc.stderr
    return _json_stdout(proc, "health_card/" + name)


def test_data_root_drift_identical_manifests_is_green(tmp_path: Path) -> None:
    """两期清单完全一致 → data.root_drift 绿、status=consistent、计数相等。"""
    newer, older = _days_ago(1), _days_ago(2)
    card = _drift_card(
        tmp_path,
        "hc_drift_same",
        {
            older: _data_manifest(
                day=older, total_files=1000, total_bytes=1_000_000, dirs=DIRS_BASE
            ),
            newer: _data_manifest(
                day=newer, total_files=1000, total_bytes=1_000_000, dirs=DIRS_BASE
            ),
        },
    )

    drift = card["data"]["root_drift"]
    assert drift["available"] is True
    assert drift["status"] == "consistent"
    assert drift["level"] == "green"
    assert drift["manifests_found"] == 2
    assert drift["latest_date"] == newer
    assert drift["previous_date"] == older
    assert drift["counts"]["delta"] == {"files": 0, "bytes": 0, "dirs": 0}
    assert drift["catalog"]["status"] == "same"
    assert drift["root_changed"] is False
    assert drift["dirs_added"] == [] and drift["dirs_removed"] == []

    check = _checks_by_id(card)["data.root_drift"]
    assert check["level"] == "green", check
    assert "无漂移" in check["detail"]


def test_data_root_drift_small_change_is_yellow(tmp_path: Path) -> None:
    """+1% 文件 / +100KB → 黄，detail 点名变化最大的目录，不触发 20% 阈值。"""
    newer, older = _days_ago(1), _days_ago(2)
    card = _drift_card(
        tmp_path,
        "hc_drift_small",
        {
            older: _data_manifest(
                day=older, total_files=1000, total_bytes=1_000_000, dirs=DIRS_BASE
            ),
            newer: _data_manifest(
                day=newer,
                total_files=1010,
                total_bytes=1_100_000,
                dirs=[("tdx", 400, 400_000), ("tushare", 510, 600_000), ("ashare", 100, 100_000)],
            ),
        },
    )

    drift = card["data"]["root_drift"]
    assert drift["available"] is True
    assert drift["status"] == "drift"
    assert drift["level"] == "yellow"
    assert drift["counts"]["delta"]["files"] == 10
    assert drift["triggers"] == []
    assert drift["file_delta_ratio"] == 0.01
    assert drift["dirs_changed"][0]["name"] == "tushare"

    check = _checks_by_id(card)["data.root_drift"]
    assert check["level"] == "yellow", check
    assert "tushare 500→510" in check["detail"]


def test_data_root_drift_file_drop_over_threshold_is_red(tmp_path: Path) -> None:
    """文件数 -60%（>20%）→ 红，triggers 点名 file_ratio。"""
    newer, older = _days_ago(1), _days_ago(2)
    card = _drift_card(
        tmp_path,
        "hc_drift_big",
        {
            older: _data_manifest(
                day=older, total_files=1000, total_bytes=1_000_000, dirs=DIRS_BASE
            ),
            newer: _data_manifest(
                day=newer,
                total_files=400,
                total_bytes=400_000,
                dirs=[("tdx", 400, 400_000), ("tushare", 0, 0), ("ashare", 0, 0)],
            ),
        },
    )

    drift = card["data"]["root_drift"]
    assert drift["status"] == "major_drift"
    assert drift["level"] == "red"
    assert drift["triggers"] == ["file_ratio"]
    assert drift["counts"]["delta"]["files"] == -600
    assert drift["catalog"]["status"] == "same"

    check = _checks_by_id(card)["data.root_drift"]
    assert check["level"] == "red", check
    assert "剧烈漂移" in check["detail"]
    assert "-60.00%" in check["detail"]


def test_data_root_drift_dir_count_change_is_red(tmp_path: Path) -> None:
    """总量不变、顶层目录 2 → 3 → 红，detail 点名新增目录。"""
    newer, older = _days_ago(1), _days_ago(2)
    card = _drift_card(
        tmp_path,
        "hc_drift_dirs",
        {
            older: _data_manifest(
                day=older,
                total_files=900,
                total_bytes=900_000,
                dirs=[("tdx", 400, 400_000), ("tushare", 500, 500_000)],
            ),
            newer: _data_manifest(
                day=newer,
                total_files=900,
                total_bytes=900_000,
                dirs=[("tdx", 400, 400_000), ("tushare", 500, 500_000), ("cnopendata", 0, 0)],
            ),
        },
    )

    drift = card["data"]["root_drift"]
    assert drift["level"] == "red"
    assert drift["triggers"] == ["dir_count"]
    assert drift["dirs_added"] == ["cnopendata"]
    check = _checks_by_id(card)["data.root_drift"]
    assert check["level"] == "red", check
    assert "cnopendata" in check["detail"]


def test_data_root_drift_catalog_swap_is_yellow(tmp_path: Path) -> None:
    """总量不动但 catalog.json 的 sha256 变了 → 黄（被换）。"""
    newer, older = _days_ago(1), _days_ago(2)
    card = _drift_card(
        tmp_path,
        "hc_drift_catalog",
        {
            older: _data_manifest(
                day=older, total_files=1000, total_bytes=1_000_000, dirs=DIRS_BASE
            ),
            newer: _data_manifest(
                day=newer,
                total_files=1000,
                total_bytes=1_000_000,
                dirs=DIRS_BASE,
                catalog_sha=SHA_B,
            ),
        },
    )

    drift = card["data"]["root_drift"]
    assert drift["level"] == "yellow"
    assert drift["catalog"]["status"] == "changed"
    check = _checks_by_id(card)["data.root_drift"]
    assert check["level"] == "yellow", check
    assert "已被换" in check["detail"]


def test_data_root_drift_single_manifest_unavailable_yellow(tmp_path: Path) -> None:
    """只有一份清单 → available=false、计数全 null、黄（不是绿）。"""
    newer = _days_ago(1)
    card = _drift_card(
        tmp_path,
        "hc_drift_single",
        {newer: _data_manifest(day=newer, total_files=1000, total_bytes=1_000_000, dirs=DIRS_BASE)},
    )

    drift = card["data"]["root_drift"]
    assert drift["available"] is False
    assert drift["status"] == "insufficient_history"
    assert drift["level"] == "yellow"
    assert drift["manifests_found"] == 1
    for side in drift["counts"].values():
        assert set(side.values()) == {None}, side

    check = _checks_by_id(card)["data.root_drift"]
    assert check["level"] == "yellow", check
    assert "至少要两份" in check["detail"]


def test_data_root_drift_both_unreadable_is_red(tmp_path: Path) -> None:
    """两份清单都解析失败 → available=false + 红。"""
    card = _drift_card(
        tmp_path,
        "hc_drift_broken",
        {_days_ago(1): "{broken", _days_ago(2): "{broken"},
    )

    drift = card["data"]["root_drift"]
    assert drift["available"] is False
    assert drift["status"] == "unreadable"
    assert drift["level"] == "red"
    for side in drift["counts"].values():
        assert set(side.values()) == {None}, side

    check = _checks_by_id(card)["data.root_drift"]
    assert check["level"] == "red", check
    assert "都读不到" in check["detail"]


def test_data_root_drift_no_manifest_is_red(tmp_path: Path) -> None:
    """备份根下一个 data_manifest.json 都没有 → 红（这项检查要能被发现停摆）。"""
    repo, vault = _make_health_repo(tmp_path, "hc_drift_none")
    vault.mkdir(parents=True, exist_ok=True)

    card = _json_stdout(_run_health(repo, vault), "health_card/no_manifest")
    drift = card["data"]["root_drift"]
    assert drift["available"] is False
    assert drift["status"] == "no_manifest"
    assert drift["level"] == "red"
    assert _checks_by_id(card)["data.root_drift"]["level"] == "red"


# ---------------------------------------------------------------------------
# 3) gen_docs_index.py
# ---------------------------------------------------------------------------
def _write_doc(path: Path, title: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# " + title + "\n\n正文。\n", encoding="utf-8")


def _make_docs_workspace(tmp_path: Path, name: str = "docs_ws") -> Path:
    """假工作区：老田的AI助手/docs/{plans,audit,ops} + 根 .md + 既有 DOCS_INDEX.md。

    预置一份最小索引（真实工作区本来就长期存在 DOCS_INDEX.md）。这不是为了
    掩盖问题：工具对“首次从零生成”确实不自洽（首轮产物不含自己的行，紧接着
    --check 返回 1），该缺陷在交付报告里单独说明；这里覆盖的是文档承诺的
    “既有索引 → 生成/校验/幂等”契约。
    """
    workspace = tmp_path / name
    project = workspace / PROJECT_DIRNAME
    for parts in (("docs", "plans"), ("docs", "audit"), ("docs", "ops")):
        (project.joinpath(*parts)).mkdir(parents=True, exist_ok=True)
    (project / "deliverables").mkdir(parents=True, exist_ok=True)
    (workspace / "deliverables").mkdir(parents=True, exist_ok=True)

    _write_doc(project / "docs" / "plans" / "2026-10-01_方案.md", "方案一")
    _write_doc(project / "docs" / "audit" / "2026-10-02_审计.md", "审计一")
    _write_doc(project / "docs" / "ops" / "2026-10-03_操作单.md", "操作单一")
    _write_doc(workspace / "README.md", "根 README")

    # 预置索引的标题必须与生成后一致（工具读首行 # 作为标题），只让生成时间被改写。
    (workspace / "DOCS_INDEX.md").write_text(
        "# 文档索引 DOCS_INDEX\n"
        "\n"
        "- 生成时间：2026-10-01 00:00（脚本自动生成，手工编辑请写在「人工备注」段）\n",
        encoding="utf-8",
        newline="\n",
    )
    return workspace


def _run_docs(workspace: Path, *args: str) -> subprocess.CompletedProcess:
    return _run_py(DOCS, "--workspace", str(workspace), *args)


def _generate_index(workspace: Path) -> bytes:
    proc = _run_docs(workspace)
    assert proc.returncode == 0, "生成失败: stdout=%r stderr=%r" % (proc.stdout, proc.stderr)
    index = workspace / "DOCS_INDEX.md"
    assert index.is_file()
    return index.read_bytes()


def test_docs_index_generate_then_check_is_clean(tmp_path: Path) -> None:
    """生成后立刻 --check 应一致 → exit 0。"""
    workspace = _make_docs_workspace(tmp_path)

    first = _generate_index(workspace)
    assert first.startswith("# 文档索引 DOCS_INDEX".encode("utf-8"))
    assert not first.startswith(b"\xef\xbb\xbf")  # UTF-8 无 BOM
    assert b"\r\n" not in first  # LF 换行

    proc = _run_docs(workspace, "--check")
    assert proc.returncode == 0, "stdout=%r\nstderr=%r" % (proc.stdout, proc.stderr)
    assert "一致" in proc.stdout


def test_docs_index_check_detects_new_doc(tmp_path: Path) -> None:
    """索引生成后新增一份文档 → --check exit 1，并报“新增”。"""
    workspace = _make_docs_workspace(tmp_path, "docs_ws_drift")
    _generate_index(workspace)

    new_doc = (
        workspace
        / PROJECT_DIRNAME
        / "docs"
        / "plans"
        / "2026-10-04_新方案.md"
    )
    _write_doc(new_doc, "新方案")

    proc = _run_docs(workspace, "--check")
    assert proc.returncode == 1, "stdout=%r\nstderr=%r" % (proc.stdout, proc.stderr)
    assert "新增" in proc.stdout
    assert "2026-10-04_新方案.md" in proc.stdout


def test_docs_index_generation_is_byte_idempotent(tmp_path: Path) -> None:
    """连续两次生成字节完全相同（幂等）。

    唯一的时间戳精确到分钟；若测试恰好从 :45 之后起步，先等到下一分钟再跑，
    避免两次生成跨分钟造成假红。
    """
    workspace = _make_docs_workspace(tmp_path, "docs_ws_idem")
    if dt.datetime.now().second >= 45:
        time.sleep(61 - dt.datetime.now().second)

    first = _generate_index(workspace)
    second = _generate_index(workspace)
    assert first == second


# ---------------------------------------------------------------------------
# 4) daily_ops.ps1（PowerShell 编排，只测退出码 / JSON 契约）
# ---------------------------------------------------------------------------
def _powershell_exe() -> str:
    exe = shutil.which("powershell.exe") or shutil.which("powershell")
    if not exe:
        pytest.skip("找不到 powershell.exe，跳过 daily_ops 契约测试")
    return exe


def _run_daily(repo: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            _powershell_exe(),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(DAILY),
            "-Repo",
            str(repo),
            "-Json",
            *extra,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        cwd=str(REPO),
        check=False,
    stdin=subprocess.DEVNULL,
    )


def test_daily_ops_red_contract(tmp_path: Path) -> None:
    """健康卡红（假仓库不可读）+ 备份 ok → 总判定红、exit 1、stdout 单一 JSON。

    -SkipParity：本用例只验健康卡+备份两块的契约；文档一致性块在
    test_daily_ops_parity_block 里单独验（夹具里没有 deliverables 双根，
    不跳过会让 parity 工具 exit 2 把整体抬到 2）。
    """
    workspace = tmp_path / "daily_red"
    repo = workspace / "repo"
    repo.mkdir(parents=True)
    # daily_ops 把备份仓固定推导为 <repo 的父目录>/_vault
    # 夹具必须是「完整备份」（6 个应有产物），否则 verify_backups 的 F6 覆盖断言会判红。
    _make_vault(workspace / "_vault", _complete_artifacts())

    proc = _run_daily(repo, "-SkipParity")
    assert proc.returncode == 1, "stdout=%r\nstderr=%r" % (proc.stdout[:2000], proc.stderr[:2000])
    payload = _json_stdout(proc, "daily_ops/red")

    assert payload["schema"] == "daily_ops/v1"
    assert payload["status"] == "red"
    assert payload["exit_code"] == 1
    assert payload["skip_parity"] is True
    assert payload["parity"] is None, "跳过时 parity 原始 JSON 必须为 null"
    assert payload["summary"]["parity"]["skipped"] is True
    assert payload["summary"]["health"]["status"] == "red"
    assert payload["summary"]["health"]["usable"] is True
    assert payload["summary"]["health"]["exit_code"] == 1
    assert payload["summary"]["backup"]["result"] == "ok"
    assert payload["summary"]["backup"]["usable"] is True
    assert payload["summary"]["backup"]["exit_code"] == 0
    assert payload["summary"]["unable"] == []
    # 合并后的 JSON 里带两份原始工具输出
    assert payload["health_card"]["status"] == "red"
    assert payload["backup_verify"]["summary"]["ok"] == 6


def test_daily_ops_parity_block(tmp_path: Path) -> None:
    """文档一致性块：双根同名一致 → consistent；healthy 时它不改变红判定。"""
    workspace = tmp_path / "daily_parity"
    repo = workspace / "repo"
    repo.mkdir(parents=True)
    _make_vault(workspace / "_vault", {"aios-20261022.bundle": b"B" * 96})

    a_root = workspace / "deliverables"
    b_root = repo / "deliverables"
    for root in (a_root, b_root):
        root.mkdir(parents=True, exist_ok=True)
        (root / "same-doc.md").write_text("# 同一份\n", encoding="utf-8")

    proc = _run_daily(repo, "-ParityA", str(a_root), "-ParityB", str(b_root))
    payload = _json_stdout(proc, "daily_ops/parity")
    assert payload["skip_parity"] is False
    assert payload["summary"]["parity"]["skipped"] is False
    assert payload["summary"]["parity"]["verdict"] == "consistent"
    assert payload["summary"]["parity"]["intersection"] == 1
    assert payload["summary"]["parity"]["diverged"] == 0
    assert payload["summary"]["parity"]["yellow"] is False
    assert payload["parity"]["verdict"] == "consistent"

    # 制造漂移：B 侧追加一行 → drifted 变黄，但不把整体判成 error
    (b_root / "same-doc.md").write_text("# 同一份\n\n新增一行\n", encoding="utf-8")
    proc = _run_daily(repo, "-ParityA", str(a_root), "-ParityB", str(b_root))
    payload = _json_stdout(proc, "daily_ops/parity-drift")
    assert payload["summary"]["parity"]["verdict"] == "drifted"
    assert payload["summary"]["parity"]["diverged"] == 1
    assert payload["summary"]["parity"]["yellow"] is True
    assert payload["status"] != "error", "漂移是黄，不能升级成工具错误"


def test_daily_ops_tool_error_contract(tmp_path: Path) -> None:
    """备份仓不存在 → verify_backups exit 2 → 总判定 error、exit 2（fail-closed）。"""
    workspace = tmp_path / "daily_error"
    repo = workspace / "repo"
    repo.mkdir(parents=True)
    assert not (workspace / "_vault").exists()

    proc = _run_daily(repo, "-SkipParity")
    assert proc.returncode == 2, "stdout=%r\nstderr=%r" % (proc.stdout[:2000], proc.stderr[:2000])
    payload = _json_stdout(proc, "daily_ops/error")

    assert payload["schema"] == "daily_ops/v1"
    assert payload["status"] == "error"
    assert payload["exit_code"] == 2
    assert payload["summary"]["backup"]["exit_code"] == 2
    assert payload["summary"]["backup"]["usable"] is False
    assert payload["summary"]["unable"], "应记录“无法判定”原因"
    assert any("exit 2" in item for item in payload["summary"]["unable"])


def test_daily_ops_rejects_log_outside_workspace(tmp_path: Path) -> None:
    """-Log 只允许写工作区根：指向临时目录必须 exit 2 且不落文件。"""
    workspace = tmp_path / "daily_log"
    repo = workspace / "repo"
    repo.mkdir(parents=True)
    _make_vault(workspace / "_vault", {"a.bundle": b"A" * 8})
    log_path = tmp_path / "outside.log"

    proc = _run_daily(repo, "-Log", str(log_path))
    assert proc.returncode == 2, "stdout=%r\nstderr=%r" % (proc.stdout[:2000], proc.stderr[:2000])
    assert not log_path.exists()


# ---------------------------------------------------------------------------
# 5) offsite_catchup.ps1 · Junction 入口 root 解析（2026-12-14 t_0bee6278）
# ---------------------------------------------------------------------------
# 背景：计划任务从 C:\aios（Junction → 物理主仓）入口调用本脚本；$PSScriptRoot
# 保留调用路径，旧实现两级 Split-Path 会把 workspace 错算成 C:\ 而 VaultRoot
# 错算成 C:\_vault（只有 2026-11-08 老代，静默漏 vault）。修复=在 $repoRoot
# 处解析 Junction 为物理路径。以下测试在临时夹具里造“物理仓 + Junction 别名 +
# 真/假 _vault”，用 -ProbeRoots（纯读探针，不落日志/不 ssh/不推）验证两入口一致。
OFFSITE = TOOLS / "offsite_catchup.ps1"


def _run_offsite_probe(script: Path, *args: str, timeout: float = 60.0) -> subprocess.CompletedProcess:
    """以 -ProbeRoots 跑 offsite_catchup.ps1（纯读，不写日志/不 ssh/不推）。"""
    return subprocess.run(
        [
            _powershell_exe(),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-ProbeRoots",
            *args,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        cwd=str(REPO),
        check=False,
    stdin=subprocess.DEVNULL,
    )


def _probe_roots(proc: subprocess.CompletedProcess, label: str) -> dict[str, str]:
    """从 PROBE| 行解析 key=value；失败时把完整输出带进失败信息。"""
    text = proc.stdout or ""
    line = next((l for l in text.splitlines() if l.startswith("PROBE|")), None)
    if line is None:
        pytest.fail(
            "%s: 没有 PROBE| 行 rc=%s stdout=%r stderr=%r"
            % (label, proc.returncode, text[:2000], (proc.stderr or "")[:2000])
        )
    return dict(kv.split("=", 1) for kv in line[len("PROBE|"):].split("|"))


def _make_offsite_fixture(tmp_path: Path, name: str) -> dict[str, Path]:
    """物理仓 + Junction 别名 + 真/假 _vault 的隔离夹具。

    布局（镜像生产拓扑：junction 的父级 ≠ 物理仓的父级）::

        <tmp>/<name>/realparent/repo/tools/offsite_catchup.ps1  物理仓
        <tmp>/<name>/aios -> realparent/repo                    Junction 别名
        <tmp>/<name>/realparent/_vault                          真 vault（修复后应指向它）
        <tmp>/<name>/_vault                                      假 vault（旧实现会指向它）
    """
    base = tmp_path / name
    realparent = base / "realparent"
    repo = realparent / "repo"
    tools = repo / "tools"
    tools.mkdir(parents=True)
    real_vault = realparent / "_vault"
    real_vault.mkdir(parents=True)
    decoy_vault = base / "_vault"
    decoy_vault.mkdir(parents=True)
    link = base / "aios"
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(repo)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0 or not link.exists():
        pytest.skip("无法创建 Junction（mklink /J 失败）：%r %r" % (proc.stdout, proc.stderr))
    shutil.copy2(OFFSITE, tools / "offsite_catchup.ps1")
    return {
        "base": base, "realparent": realparent, "repo": repo, "tools": tools,
        "link": link, "real_vault": real_vault, "decoy_vault": decoy_vault,
        "junction_script": link / "tools" / "offsite_catchup.ps1",
        "physical_script": tools / "offsite_catchup.ps1",
    }


def test_offsite_catchup_junction_entry_resolves_real_vault(tmp_path: Path) -> None:
    """Junction 入口（C:\aios 拓扑）-> workspace=realparent、VaultRoot=真 vault。"""
    f = _make_offsite_fixture(tmp_path, "jc")
    proc = _run_offsite_probe(f["junction_script"])
    assert proc.returncode == 0, "stdout=%r stderr=%r" % (proc.stdout, proc.stderr)
    roots = _probe_roots(proc, "junction entry")
    assert roots["workspace"] == str(f["realparent"])
    assert roots["repoRoot"] == str(f["repo"])
    assert roots["VaultRoot"] == str(f["real_vault"])
    assert roots["BackupRoot"] == str(f["repo"] / "backups")
    # 纯读：假 vault 不被写（旧实现会在这里找 vault）
    assert list(f["decoy_vault"].iterdir()) == []


def test_offsite_catchup_physical_entry_same_real_vault(tmp_path: Path) -> None:
    """物理入口与 Junction 入口得出同一个 VaultRoot（两入口一致）。"""
    f = _make_offsite_fixture(tmp_path, "pc")
    pj = _run_offsite_probe(f["junction_script"])
    pp = _run_offsite_probe(f["physical_script"])
    assert pj.returncode == 0 and pp.returncode == 0
    rj = _probe_roots(pj, "junction")
    rp = _probe_roots(pp, "physical")
    assert rp["workspace"] == str(f["realparent"])
    assert rj["VaultRoot"] == rp["VaultRoot"] == str(f["real_vault"])


def test_offsite_catchup_old_derivation_counterexample(tmp_path: Path) -> None:
    """反例：旧实现（两级 Split-Path、不解析 Junction）用同一输入得假 vault。"""
    f = _make_offsite_fixture(tmp_path, "ce")
    tools_dir = Path(f["junction_script"]).parent          # <base>\aios\tools
    old_workspace = tools_dir.parent.parent                # <base>（Junction 的父级）
    old_vault = old_workspace / "_vault"
    assert old_vault == f["decoy_vault"]                   # 旧实现会指向它
    proc = _run_offsite_probe(f["junction_script"])
    roots = _probe_roots(proc, "new junction")
    assert roots["VaultRoot"] == str(f["real_vault"])
    assert roots["VaultRoot"] != str(old_vault)            # 修后同一输入变了


def test_offsite_catchup_vault_root_override(tmp_path: Path) -> None:
    """显式 -VaultRoot 覆盖：按字面使用，不受 Junction 推导干扰。"""
    f = _make_offsite_fixture(tmp_path, "ov")
    custom = f["base"] / "custom_vault"
    custom.mkdir(parents=True)
    proc = _run_offsite_probe(f["junction_script"], "-VaultRoot", str(custom))
    assert proc.returncode == 0, "stdout=%r stderr=%r" % (proc.stdout, proc.stderr)
    roots = _probe_roots(proc, "override")
    assert roots["VaultRoot"] == str(custom)


def test_offsite_catchup_broken_junction_fails_closed(tmp_path: Path) -> None:
    """断链 Junction（目标目录不存在）-> 明确失败（非零退出），不静默回退假 root。"""
    base = tmp_path / "br"
    repo = base / "repo"
    tools = repo / "tools"
    tools.mkdir(parents=True)
    shutil.copy2(OFFSITE, tools / "offsite_catchup.ps1")
    link = base / "aios"
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(repo)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0 or not link.exists():
        pytest.skip("无法创建 Junction：%r %r" % (proc.stdout, proc.stderr))
    shutil.rmtree(str(repo))  # 删除目标，制造断链
    proc = _run_offsite_probe(link / "tools" / "offsite_catchup.ps1")
    assert proc.returncode != 0, "断链必须失败，不能 rc=0：%r %r" % (proc.stdout, proc.stderr)
    # 失败信息必须点名该脚本路径（ASCII 文件名不受控制台编码影响）
    blob = (proc.stdout or "") + (proc.stderr or "")
    assert "offsite_catchup" in blob, blob[:2000]
