# -*- coding: utf-8 -*-
"""tools/ui_gate_checks.py 回归测试（工单 UI-GATECHECK-20261104）。

覆盖：
1) JSON 契约（5 门固定顺序 / 字段集合 / 状态枚举 / skip 语义）；
2) 5 门各自：pass、硬违规、执行异常 fail-closed（FakeRunner + 临时树）；
3) changed-files 过滤：page_shell 只带 changed portal HTML，**绝无 --all**；
4) 工具缺失 = 显式 SKIP（owner + 翻转期限，可见 fail-open）；
5) ui_ux_audit 预算 param/env 覆盖、仅 warn 不阻断；
6) ui_visual_gate changed-only（改 UI Kit 才阻断，否则仅 WARN）；
7) CLI：--check 必选、--json 契约、--quiet、退出码 0/1/2、changed-files 归一；
8) 真实树一次 --check 证据：本 worktree 无执行异常；batch worktree 全绿（存在时）。

约束：全部临时树 / 伪造子进程；不启服务、不碰网络、不改真实页面/主题/基线。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import ui_gate_checks as ugc  # noqa: E402

SCRIPT = TOOLS_DIR / "ui_gate_checks.py"
BATCH_TREE = REPO_ROOT.parent / "UI-UNIFY-BATCH-20261103"
ALL_KEYS = ("tokens_drift", "page_manifest", "page_shell_gen", "ui_ux_audit", "ui_visual_gate")


# ---------------------------------------------------------------------------
# 夹具 / 工具函数
# ---------------------------------------------------------------------------
def _touch_tools(root: Path, keys=ALL_KEYS) -> None:
    """在临时树放置占位工具文件（FakeRunner 场景只需要"存在"）。"""
    for key in keys:
        path = root / ugc.TOOLS[key]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# fake gate tool for tests\n", encoding="utf-8")


def _res(rc, payload=None, error=None, stderr=""):
    stdout = "" if payload is None else json.dumps(payload, ensure_ascii=False)
    return ugc.ToolResult(rc=rc, stdout=stdout, stderr=stderr, error=error)


class FakeRunner:
    """按工具相对路径返回预置结果，并记录调用参数。"""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, root, tool_rel, args, timeout=None):
        self.calls.append((tool_rel, list(args)))
        if tool_rel not in self.responses:
            raise AssertionError("未预期的门禁工具调用：%s %s" % (tool_rel, args))
        return self.responses[tool_rel]

    def args_for(self, key):
        return [args for rel, args in self.calls if rel == ugc.TOOLS[key]]


def _pass_responses():
    return {
        ugc.TOOLS["tokens_drift"]: _res(0, {
            "ok": True,
            "canonical": "portal/static/tokens.css",
            "drift": [], "missing": [], "unexpected": [], "warnings": [],
            "summary": {"scanned": 1, "drift": 0, "missing": 0, "unexpected": 0},
        }),
        ugc.TOOLS["page_manifest"]: _res(0, {
            "ok": True, "violations": [], "pages_total": 129,
            "counts": {"total": 129,
                       "by_status": {"active": 83, "legacy": 16, "review": 30}},
        }),
        ugc.TOOLS["ui_visual_gate"]: _res(0, {"ok": True, "warnings": [], "changed": []}),
    }


def _shell_pass(pages=("portal/a.html",)):
    return _res(0, {
        "ok": True, "targets": len(pages), "missing": 0, "changed": 0,
        "duplicates": 0, "errors": [], "missing_files": [],
        "changed_files": [], "duplicate_items": [],
    })


def _audit_pass(warns=None):
    warns = warns or {}
    return _res(0, [
        {"metrics": {"path": path}, "findings": [], "warn": warn_n, "info": 0}
        for path, warn_n in warns.items()
    ])


def _tree(tmp_path, tools=ALL_KEYS):
    root = tmp_path / "repo"
    root.mkdir(parents=True, exist_ok=True)
    _touch_tools(root, tools)
    return root


def _write(root: Path, rel: str, text: str = "<html></html>\n") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _checks_by_name(payload):
    return {check["name"]: check for check in payload["checks"]}


def _run_cli(args, root=None, env_extra=None):
    cmd = [sys.executable, "-X", "utf8", str(SCRIPT), *[str(a) for a in args]]
    if root is not None:
        cmd.extend(["--root", str(root)])
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env.update(env_extra or {})
    return subprocess.run(
        cmd, cwd=str(REPO_ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120, env=env,
    )


# ---------------------------------------------------------------------------
# 1) JSON 契约 / 全量模式
# ---------------------------------------------------------------------------
def test_full_mode_five_gates_contract(tmp_path):
    root = _tree(tmp_path)
    runner = FakeRunner(_pass_responses())
    payload = ugc.run_checks(root, [], runner=runner)

    assert set(payload) == {"ok", "changed_files", "checks", "warnings", "errors"}
    assert payload["ok"] is True
    assert payload["changed_files"] == []
    assert payload["errors"] == []
    assert [c["name"] for c in payload["checks"]] == list(ALL_KEYS)
    for check in payload["checks"]:
        assert set(check) == {"name", "status", "rc", "detail", "skipped_reason"}
        assert check["status"] in ugc.VALID_STATUSES
        assert isinstance(check["detail"], str) and check["detail"]
        assert "\n" not in check["detail"]
        if check["status"] == ugc.STATUS_SKIP:
            assert check["rc"] is None
            assert check["skipped_reason"]
        else:
            assert check["skipped_reason"] is None

    statuses = {c["name"]: c["status"] for c in payload["checks"]}
    assert statuses["tokens_drift"] == ugc.STATUS_PASS
    assert statuses["page_manifest"] == ugc.STATUS_PASS
    assert statuses["ui_visual_gate"] == ugc.STATUS_PASS
    # 无 changed 页：shell/audit 显式 SKIP，且不得调用子进程
    assert statuses["page_shell_gen"] == ugc.STATUS_SKIP
    assert statuses["ui_ux_audit"] == ugc.STATUS_SKIP
    assert "changed-pages" in _checks_by_name(payload)["page_shell_gen"]["skipped_reason"]
    assert len(runner.calls) == 3  # tokens / manifest / visual 各一次

    # tokens/manifest 必须带 --root（校验的是被检查树，而非工具自身所在树）
    tokens_args = runner.args_for("tokens_drift")[0]
    assert tokens_args[0] == "--json" and "--root" in tokens_args
    manifest_args = runner.args_for("page_manifest")[0]
    assert "--check" in manifest_args and "--json" in manifest_args
    assert manifest_args[manifest_args.index("--root") + 1] == str(root.resolve())


def test_render_human_contains_result(tmp_path):
    root = _tree(tmp_path)
    payload = ugc.run_checks(root, [], runner=FakeRunner(_pass_responses()))
    text = ugc.render_human(payload)
    assert "[ui-gate] RESULT: PASS" in text
    assert "tokens_drift" in text and "page_manifest" in text
    assert "SKIP" in text  # shell/audit 的 SKIP 必须在人类摘要可见


# ---------------------------------------------------------------------------
# 2) 门① tokens：硬违规 / fail-closed
# ---------------------------------------------------------------------------
def test_tokens_drift_is_hard_violation(tmp_path):
    root = _tree(tmp_path)
    responses = _pass_responses()
    responses[ugc.TOOLS["tokens_drift"]] = _res(1, {
        "ok": False, "canonical": "portal/static/tokens.css",
        "drift": ["portal/picks_public/static/tokens.css"], "missing": [],
        "unexpected": [], "warnings": [],
        "summary": {"scanned": 2, "drift": 1, "missing": 0, "unexpected": 0},
    })
    payload = ugc.run_checks(root, [], runner=FakeRunner(responses))
    check = _checks_by_name(payload)["tokens_drift"]
    assert check["status"] == ugc.STATUS_FAIL
    assert check["rc"] == 1
    assert "漂移" in check["detail"]
    assert payload["ok"] is False
    # 硬违规不是执行异常：errors[] 必须为空（error 专指 fail-closed 执行异常）
    assert payload["errors"] == []


def test_tokens_rc0_but_json_not_ok_is_fail_closed(tmp_path):
    root = _tree(tmp_path)
    responses = _pass_responses()
    responses[ugc.TOOLS["tokens_drift"]] = _res(0, {
        "ok": False, "drift": [], "missing": [], "unexpected": [],
        "warnings": [], "summary": {"scanned": 1},
    })
    payload = ugc.run_checks(root, [], runner=FakeRunner(responses))
    check = _checks_by_name(payload)["tokens_drift"]
    assert check["status"] == ugc.STATUS_FAIL
    assert "矛盾" in check["detail"]
    assert payload["errors"] and any("tokens_drift" in e for e in payload["errors"])


def test_tool_timeout_is_fail_closed_error(tmp_path):
    root = _tree(tmp_path)
    responses = _pass_responses()
    responses[ugc.TOOLS["tokens_drift"]] = ugc.ToolResult(None, error="执行超时（>1s）")
    payload = ugc.run_checks(root, [], runner=FakeRunner(responses))
    check = _checks_by_name(payload)["tokens_drift"]
    assert check["status"] == ugc.STATUS_FAIL
    assert "fail-closed" in check["detail"]
    assert payload["errors"]
    assert payload["ok"] is False


def test_invalid_json_is_fail_closed_error(tmp_path):
    root = _tree(tmp_path)
    responses = _pass_responses()
    responses[ugc.TOOLS["tokens_drift"]] = ugc.ToolResult(0, stdout="not-json-at-all")
    payload = ugc.run_checks(root, [], runner=FakeRunner(responses))
    check = _checks_by_name(payload)["tokens_drift"]
    assert check["status"] == ugc.STATUS_FAIL
    assert "JSON" in check["detail"]
    assert payload["errors"]


# ---------------------------------------------------------------------------
# 3) 门② page_manifest
# ---------------------------------------------------------------------------
def test_manifest_violations_are_hard_fail(tmp_path):
    root = _tree(tmp_path)
    responses = _pass_responses()
    responses[ugc.TOOLS["page_manifest"]] = _res(1, {
        "ok": False, "pages_total": 129,
        "counts": {"total": 129, "by_status": {"active": 83, "legacy": 16, "review": 30}},
        "violations": [{"code": "missing_page", "ref": "portal/new.html",
                        "message": "页面缺 manifest"}],
    })
    payload = ugc.run_checks(root, [], runner=FakeRunner(responses))
    check = _checks_by_name(payload)["page_manifest"]
    assert check["status"] == ugc.STATUS_FAIL
    assert check["rc"] == 1
    assert "missing_page" in check["detail"] and "portal/new.html" in check["detail"]
    assert payload["errors"] == []


def test_manifest_rc2_is_fail_closed(tmp_path):
    root = _tree(tmp_path)
    responses = _pass_responses()
    responses[ugc.TOOLS["page_manifest"]] = _res(
        2, payload=None, stderr="manifest 不存在：portal/config/page_manifest.json（先运行 --generate）"
    )
    payload = ugc.run_checks(root, [], runner=FakeRunner(responses))
    check = _checks_by_name(payload)["page_manifest"]
    assert check["status"] == ugc.STATUS_FAIL
    assert check["rc"] == 2
    assert "rc=2" in check["detail"] and "fail-closed" in check["detail"]


# ---------------------------------------------------------------------------
# 4) 门③ page_shell_gen：changed-pages only，禁止 --all
# ---------------------------------------------------------------------------
def test_shell_only_changed_portal_pages(tmp_path):
    root = _tree(tmp_path)
    _write(root, "portal/a.html")
    _write(root, "portal/sub/b.html")
    responses = _pass_responses()
    responses[ugc.TOOLS["page_shell_gen"]] = _shell_pass()
    responses[ugc.TOOLS["ui_ux_audit"]] = _audit_pass()
    changed = [
        "portal/a.html",
        "portal/static/nav.js",
        "portal/sub/b.html",
        "docs/design/x.html",
        "portal/deleted.html",  # 已删除页不得要求补壳
    ]
    runner = FakeRunner(responses)
    payload = ugc.run_checks(root, changed, runner=runner)
    shell_args = runner.args_for("page_shell_gen")[0]
    assert "--check" in shell_args
    assert "--all" not in shell_args
    assert shell_args[:3] == ["--check", "--json", "--pages"]
    assert shell_args[3:] == ["portal/a.html", "portal/sub/b.html"]
    assert _checks_by_name(payload)["page_shell_gen"]["status"] == ugc.STATUS_PASS


def test_shell_shell_skips_without_changed_pages(tmp_path):
    root = _tree(tmp_path)
    responses = _pass_responses()
    runner = FakeRunner(responses)
    payload = ugc.run_checks(root, ["portal/static/nav.js", "portal/a.css"], runner=runner)
    check = _checks_by_name(payload)["page_shell_gen"]
    assert check["status"] == ugc.STATUS_SKIP
    assert check["skipped_reason"] and "changed-pages" in check["skipped_reason"]
    assert runner.args_for("page_shell_gen") == []
    assert runner.args_for("ui_ux_audit") == []


def test_shell_missing_assets_hard_fail(tmp_path):
    root = _tree(tmp_path)
    _write(root, "portal/a.html")
    responses = _pass_responses()
    responses[ugc.TOOLS["page_shell_gen"]] = _res(1, {
        "ok": False, "targets": 1, "missing": 1, "changed": 0, "duplicates": 0,
        "errors": [], "missing_files": ["portal/a.html"],
        "changed_files": [], "duplicate_items": [],
    })
    responses[ugc.TOOLS["ui_ux_audit"]] = _audit_pass()
    payload = ugc.run_checks(root, ["portal/a.html"], runner=FakeRunner(responses))
    check = _checks_by_name(payload)["page_shell_gen"]
    assert check["status"] == ugc.STATUS_FAIL
    assert "缺资产" in check["detail"] and "portal/a.html" in check["detail"]
    assert payload["errors"] == []


# ---------------------------------------------------------------------------
# 5) 门④ ui_ux_audit：预算仅 warn / 不阻断 / 覆盖
# ---------------------------------------------------------------------------
def test_audit_over_budget_is_warn_only(tmp_path):
    root = _tree(tmp_path)
    _write(root, "portal/a.html")
    responses = _pass_responses()
    responses[ugc.TOOLS["page_shell_gen"]] = _shell_pass()
    responses[ugc.TOOLS["ui_ux_audit"]] = _audit_pass({"portal/a.html": 5})
    payload = ugc.run_checks(root, ["portal/a.html"], runner=FakeRunner(responses))
    check = _checks_by_name(payload)["ui_ux_audit"]
    assert check["status"] == ugc.STATUS_WARN
    assert check["rc"] == 0
    assert "预算" in check["detail"]
    assert payload["ok"] is True  # warn 不阻断
    assert any("超预算" in w for w in payload["warnings"])


def test_audit_budget_override_by_param(tmp_path):
    root = _tree(tmp_path)
    _write(root, "portal/a.html")
    responses = _pass_responses()
    responses[ugc.TOOLS["page_shell_gen"]] = _shell_pass()
    responses[ugc.TOOLS["ui_ux_audit"]] = _audit_pass({"portal/a.html": 5})
    payload = ugc.run_checks(
        root, ["portal/a.html"], runner=FakeRunner(responses), warn_budget=10
    )
    check = _checks_by_name(payload)["ui_ux_audit"]
    assert check["status"] == ugc.STATUS_PASS
    assert "预算 10/页" in check["detail"]


def test_audit_budget_override_by_env(monkeypatch, capsys):
    monkeypatch.setenv(ugc.AUDIT_WARN_BUDGET_ENV, "7")
    assert ugc.resolve_warn_budget() == 7
    monkeypatch.setenv(ugc.AUDIT_WARN_BUDGET_ENV, "not-an-int")
    assert ugc.resolve_warn_budget() == ugc.DEFAULT_AUDIT_WARN_BUDGET
    assert "回退默认" in capsys.readouterr().err
    monkeypatch.delenv(ugc.AUDIT_WARN_BUDGET_ENV)
    assert ugc.resolve_warn_budget() == ugc.DEFAULT_AUDIT_WARN_BUDGET
    assert ugc.resolve_warn_budget(4) == 4


# ---------------------------------------------------------------------------
# 6) 门⑤ ui_visual_gate：changed-only
# ---------------------------------------------------------------------------
def test_visual_changed_ui_kit_is_hard_fail(tmp_path):
    root = _tree(tmp_path)
    responses = _pass_responses()
    responses[ugc.TOOLS["ui_visual_gate"]] = _res(1, {
        "ok": False,
        "warnings": ["基线与文件不一致：portal/static/ui/ui.css"],
        "errors": [], "changed": [],
    })
    payload = ugc.run_checks(
        root, ["portal/static/ui/ui.css"], runner=FakeRunner(responses)
    )
    check = _checks_by_name(payload)["ui_visual_gate"]
    assert check["status"] == ugc.STATUS_FAIL
    assert "硬违规" in check["detail"] and "--update" in check["detail"]
    assert payload["ok"] is False
    assert payload["errors"] == []


def test_visual_not_changed_is_warn_only(tmp_path):
    root = _tree(tmp_path)
    responses = _pass_responses()
    responses[ugc.TOOLS["ui_visual_gate"]] = _res(1, {
        "ok": False,
        "warnings": ["基线与文件不一致：portal/static/ui/ui.css"],
        "errors": [], "changed": [],
    })
    payload = ugc.run_checks(root, ["portal/index.html"], runner=FakeRunner(responses))
    check = _checks_by_name(payload)["ui_visual_gate"]
    assert check["status"] == ugc.STATUS_WARN
    assert check["rc"] == 0
    assert payload["ok"] is True  # changed-only：未改 UI Kit 不阻断
    assert payload["warnings"]


# ---------------------------------------------------------------------------
# 7) 工具缺失 = 显式 SKIP（owner + 翻转期限）/ 根目录异常
# ---------------------------------------------------------------------------
def test_missing_tools_skip_visible_with_owner_and_deadline(tmp_path):
    root = tmp_path / "empty-tree"
    root.mkdir()
    payload = ugc.run_checks(root, [], runner=FakeRunner({}))
    assert payload["ok"] is True  # 工具缺失为过渡态 fail-open，但必须可见
    assert payload["errors"] == []
    for check in payload["checks"]:
        assert check["status"] == ugc.STATUS_SKIP
        reason = check["skipped_reason"]
        assert "owner=" in reason
        assert ugc.FLIP_DEADLINE in reason
        assert check["detail"].startswith("SKIP")
    human = ugc.render_human(payload)
    assert "owner=" in human and "翻转期限" in human and "SKIP" in human


def test_invalid_root_is_fail_closed(tmp_path):
    payload = ugc.run_checks(tmp_path / "no-such-dir", [], runner=FakeRunner({}))
    assert payload["ok"] is False
    assert len(payload["errors"]) == len(ALL_KEYS)
    assert all(c["status"] == ugc.STATUS_FAIL for c in payload["checks"])


# ---------------------------------------------------------------------------
# 8) changed-files 归一化
# ---------------------------------------------------------------------------
def test_normalize_changed_files():
    raw = [
        "portal/a.html, portal/sub/b.html",
        "portal\\static\\ui\\ui.css",
        "./portal/a.html",
        "",
        "docs/x.md",
    ]
    assert ugc.normalize_changed(raw) == [
        "portal/a.html",
        "portal/sub/b.html",
        "portal/static/ui/ui.css",
        "docs/x.md",
    ]
    assert ugc.normalize_changed(()) == []
    assert ugc.normalize_changed(None) == []
    # API 调用方直接传字符串也按单条目处理
    assert ugc.normalize_changed("portal/a.html") == ["portal/a.html"]


# ---------------------------------------------------------------------------
# 9) CLI（E2E：临时树 + 伪造工具脚本）
# ---------------------------------------------------------------------------
def _e2e_root(tmp_path, tokens_fail=False):
    """构造带 5 个伪造门禁工具的临时树（E2E 子进程用）。"""
    root = tmp_path / "e2e"
    root.mkdir(parents=True, exist_ok=True)
    _write(root, "portal/a.html")
    _write(root, "portal/b.html")

    def fake(key, body):
        path = root / ugc.TOOLS[key]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")

    if tokens_fail:
        fake("tokens_drift", (
            "import json, sys\n"
            "print(json.dumps({'ok': False, 'canonical': 'portal/static/tokens.css',\n"
            "                  'drift': ['portal/other/static/tokens.css'], 'missing': [],\n"
            "                  'unexpected': [], 'warnings': [],\n"
            "                  'summary': {'scanned': 2, 'drift': 1}},\n"
            "                 ensure_ascii=False))\n"
            "sys.exit(1)\n"
        ))
    else:
        fake("tokens_drift", (
            "import json, sys\n"
            "print(json.dumps({'ok': True, 'canonical': 'portal/static/tokens.css',\n"
            "                  'drift': [], 'missing': [], 'unexpected': [], 'warnings': [],\n"
            "                  'summary': {'scanned': 1}}))\n"
            "sys.exit(0)\n"
        ))
    fake("page_manifest", (
        "import json, sys\n"
        "print(json.dumps({'ok': True, 'violations': [], 'pages_total': 129,\n"
        "                  'counts': {'total': 129, 'by_status': {'active': 1}}}, ensure_ascii=False))\n"
        "sys.exit(0)\n"
    ))
    fake("page_shell_gen", (
        "import json, sys\n"
        "with open('record_shell.json', 'w', encoding='utf-8') as fh:\n"
        "    json.dump(sys.argv[1:], fh, ensure_ascii=False)\n"
        "print(json.dumps({'ok': True, 'targets': 1, 'missing': 0, 'duplicates': 0,\n"
        "                  'errors': [], 'missing_files': [], 'duplicate_items': []}, ensure_ascii=False))\n"
        "sys.exit(0)\n"
    ))
    fake("ui_ux_audit", (
        "import json, sys\n"
        "with open('record_audit.json', 'w', encoding='utf-8') as fh:\n"
        "    json.dump(sys.argv[1:], fh, ensure_ascii=False)\n"
        "files = [a for a in sys.argv[1:] if not a.startswith('--')]\n"
        "print(json.dumps([{'metrics': {'path': f}, 'findings': [], 'warn': 1, 'info': 0}\n"
        "                  for f in files], ensure_ascii=False))\n"
        "sys.exit(0)\n"
    ))
    fake("ui_visual_gate", (
        "import json, sys\n"
        "print(json.dumps({'ok': True, 'warnings': [], 'errors': [], 'changed': []}))\n"
        "sys.exit(0)\n"
    ))
    return root


def test_cli_json_schema_and_changed_filter(tmp_path):
    root = _e2e_root(tmp_path)
    changed = "portal/a.html,portal/b.html,portal/static/ui/ui.css,portal/static/nav.js"
    proc = _run_cli(["--check", "--json", "--changed-files", changed], root=root)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert set(payload) == {"ok", "changed_files", "checks", "warnings", "errors"}
    assert payload["ok"] is True
    assert payload["changed_files"] == [
        "portal/a.html", "portal/b.html", "portal/static/ui/ui.css", "portal/static/nav.js",
    ]
    assert len(payload["checks"]) == 5
    assert {c["name"] for c in payload["checks"]} == set(ALL_KEYS)

    shell_args = json.loads((root / "record_shell.json").read_text(encoding="utf-8"))
    assert "--all" not in shell_args
    assert shell_args[:3] == ["--check", "--json", "--pages"]
    assert shell_args[3:] == ["portal/a.html", "portal/b.html"]

    audit_args = json.loads((root / "record_audit.json").read_text(encoding="utf-8"))
    assert "--json" in audit_args
    assert [a for a in audit_args if not a.startswith("--")] == ["portal/a.html", "portal/b.html"]


def test_cli_rc1_on_hard_violation_and_quiet(tmp_path):
    root = _e2e_root(tmp_path, tokens_fail=True)
    proc = _run_cli(["--check", "--json"], root=root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    check = _checks_by_name(payload)["tokens_drift"]
    assert check["status"] == ugc.STATUS_FAIL
    assert payload["errors"] == []

    quiet = _run_cli(["--check", "--quiet"], root=root)
    assert quiet.returncode == 1
    assert quiet.stdout.strip() == ""

    human = _run_cli(["--check"], root=root)
    assert human.returncode == 1
    assert "RESULT: FAIL" in human.stdout and "FAIL tokens_drift" in human.stdout


def test_cli_human_prints_skip_owner(tmp_path):
    root = tmp_path / "only-tokens"
    root.mkdir()
    tool = root / ugc.TOOLS["tokens_drift"]
    tool.parent.mkdir(parents=True, exist_ok=True)
    tool.write_text(
        "import json, sys\n"
        "print(json.dumps({'ok': True, 'canonical': 'portal/static/tokens.css',\n"
        "                  'drift': [], 'missing': [], 'unexpected': [], 'warnings': [],\n"
        "                  'summary': {'scanned': 1}}))\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    proc = _run_cli(["--check"], root=root)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "SKIP page_manifest" in proc.stdout
    assert "owner=" in proc.stdout
    assert "翻转期限" in proc.stdout


def test_cli_requires_check_flag(tmp_path):
    proc = _run_cli([], root=tmp_path)
    assert proc.returncode == 2
    assert "--check" in proc.stderr


# ---------------------------------------------------------------------------
# 10) 真实树证据（不 mock）
# ---------------------------------------------------------------------------
def test_real_worktree_check_runs_without_exec_errors():
    """本 worktree 真实执行：5 门齐全、无 fail-closed 执行异常（允许 pass/warn/skip/fail）。"""
    proc = _run_cli(["--check", "--json"])
    assert proc.returncode in (0, 1), proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert len(payload["checks"]) == 5
    assert [c["name"] for c in payload["checks"]] == list(ALL_KEYS)
    assert payload["errors"] == []
    for check in payload["checks"]:
        assert check["status"] != ugc.STATUS_FAIL or "执行异常" not in check["detail"]
        assert check["detail"]


def test_real_batch_tree_check_evidence():
    """batch worktree（task/UI-UNIFY-BATCH-20261103）真实一次 --check 应全绿。

    该 worktree 可能在合并后回收；不存在时跳过（证据另见 docs 使用说明）。
    """
    if not BATCH_TREE.is_dir():
        import pytest

        pytest.skip("batch worktree 不存在（已合并回收）：%s" % BATCH_TREE)
    proc = _run_cli(["--check", "--json"], root=BATCH_TREE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["errors"] == []
    statuses = _checks_by_name(payload)
    assert statuses["tokens_drift"]["status"] == ugc.STATUS_PASS
    assert statuses["page_manifest"]["status"] == ugc.STATUS_PASS
    assert statuses["ui_visual_gate"]["status"] == ugc.STATUS_PASS
    assert statuses["page_shell_gen"]["status"] == ugc.STATUS_SKIP
    assert statuses["ui_ux_audit"]["status"] == ugc.STATUS_SKIP
