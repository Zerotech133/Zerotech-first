# -*- coding: utf-8 -*-
"""legion_worker 代码执行路径（patch 落地）单测（2026-11-30 t16）。

全部在 tmp 自建 git 仓里跑：只 monkeypatch 模块级 WORKTREES/OUT 与模型调用接缝
`_model_call`，**绝不碰生产 .worktrees / tasks.json**。

锁住六条硬闸：
  正向  模型出 patch → 白名单校验 → 落地 → commit → validate（diff 非空）通过
  负1   patch 指向白名单外（.git/config）→ 整单拒绝，工作区无改动
  负2   old 出现 0 次 → 失败并复原（git status 干净）
  负3   old 出现 2 次 → 失败（不许猜改哪一处）
  负4   acceptance rc≠0 → validate 不通过
  负5   allowed_paths 为空 → 拒绝执行
  负6   report 类单仍走原文本路径（回归）
另加：worktree 不存在不创建、git 危险操作被硬拦、代码单不走文本四词判据。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import legion_worker as L  # noqa: E402

TID = "T-CODE-1"


def git(repo, *args):
    # stdin=DEVNULL 必须显式给：Windows 上 pytest 捕获期子进程继承已关闭 stdin 会
    # OSError [WinError 6]，git init 直接失败（本仓反复踩过，test-gate 里也会触发）。
    # 另外把 git 的全局配置/终端交互全部隔离到临时环境：pre-commit 钩子里跑时
    # 家目录、GIT_CONFIG_* 与交互式凭据提示都可能让 git 卡住或直接报错。
    env = L._git_env()          # 清掉 GIT_DIR/GIT_WORK_TREE 等继承变量（pre-commit 里会被污染）
    env.update({
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "echo",
        "GIT_AUTHOR_NAME": "t16-sandbox", "GIT_AUTHOR_EMAIL": "t16@example.invalid",
        "GIT_COMMITTER_NAME": "t16-sandbox", "GIT_COMMITTER_EMAIL": "t16@example.invalid",
    })
    r = subprocess.run(["git"] + list(args), cwd=str(repo), capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, env=env, timeout=120)
    if r.returncode != 0:
        raise AssertionError("git %s 失败 rc=%d：%s" % (" ".join(args), r.returncode,
                                                      (r.stderr or r.stdout or "")[:300]))
    return r


def make_repo(tmp_path, tid=TID, body="def add(a, b):\n    return a + b\n"):
    """建一个 tmp 沙箱仓：<tmp>/.worktrees/<tid> 是独立 git 仓。"""
    wt = tmp_path / ".worktrees" / tid
    wt.mkdir(parents=True)
    git(wt, "init", "-q")
    git(wt, "config", "user.email", "t16@example.invalid")
    git(wt, "config", "user.name", "t16-sandbox")
    (wt / "calc.py").write_text(body, encoding="utf-8")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "init")
    return wt


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "WORKTREES", tmp_path / ".worktrees")
    monkeypatch.setattr(L, "OUT", tmp_path / "worker_outputs")
    monkeypatch.setattr(L, "heartbeat", lambda *a, **k: None)
    return tmp_path


def patch_json(*pairs, summary="test"):
    return json.dumps({"patches": [{"file": f, "old": o, "new": n} for f, o, n in pairs],
                       "summary": summary}, ensure_ascii=False)


def set_model(monkeypatch, text):
    monkeypatch.setattr(L, "_model_call", lambda agent, label, prompt: (text, "fake"))


def status(wt):
    return git(wt, "status", "--porcelain").stdout.strip()


def task(**kw):
    base = {"desc": "给 calc.py 加一行注释", "owner": "DEV1",
            "deliverable_kind": "code", "code_worker": True,
            "allowed_paths": ["calc.py"]}
    base.update(kw)
    return base


# ------------------------------------------------------------------ 正向
def test_positive_patch_applied_and_committed(sandbox, monkeypatch):
    wt = make_repo(sandbox)
    head0 = git(wt, "rev-parse", "HEAD").stdout.strip()
    set_model(monkeypatch, patch_json(
        ("calc.py", "def add(a, b):\n", "# 由 legion 生成\ndef add(a, b):\n"),
        summary="加一行注释"))

    res = L.execute_code_one(TID, task())

    assert res["ok"] and res["kind"] == "code"
    assert res["commit"], "必须产生 commit"
    assert res["patches"] == [{"file": "calc.py", "old_chars": len("def add(a, b):\n"), "new_chars": len("# 由 legion 生成\ndef add(a, b):\n")}]
    assert "# 由 legion 生成" in (wt / "calc.py").read_text(encoding="utf-8")
    assert git(wt, "rev-parse", "HEAD").stdout.strip() != head0
    assert status(wt) == "", "提交后工作区应干净"

    passed, findings = L.validate_output(task(), res)
    assert passed, findings
    assert "calc.py" in res["diff_stat"]


def test_positive_commit_message_has_tid_and_agent(sandbox, monkeypatch):
    wt = make_repo(sandbox)
    set_model(monkeypatch, patch_json(("calc.py", "return a + b", "return (a + b)")))
    res = L.execute_code_one(TID, task(owner="DATA3"))
    msg = git(wt, "log", "-1", "--format=%B").stdout
    assert TID in msg and "DATA3" in msg and res["commit"] in git(wt, "log", "-1", "--format=%h").stdout


# ------------------------------------------------------------------ 负向 1
def test_negative_deny_path_rejected_whole(tmp_path, sandbox, monkeypatch):
    wt = make_repo(sandbox)
    set_model(monkeypatch, patch_json((".git/config", "bare = false", "bare = true")))
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allowed_paths=["calc.py", ".git/config"]))
    assert ei.value.code in ("deny_path", "out_of_scope")
    assert status(wt) == "", "整单拒绝后工作区不许有改动"


def test_negative_out_of_whitelist(sandbox, monkeypatch):
    wt = make_repo(sandbox)
    (wt / "other.py").write_text("x = 1\n", encoding="utf-8")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "add other")
    set_model(monkeypatch, patch_json(("other.py", "x = 1", "x = 2")))
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allowed_paths=["calc.py"]))
    assert ei.value.code == "out_of_scope"
    assert "other.py" in ei.value.detail
    assert status(wt) == ""


def test_negative_path_escape(sandbox, monkeypatch):
    make_repo(sandbox)
    set_model(monkeypatch, patch_json(("../escape.py", "a", "b")))
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allowed_paths=[".."]))
    assert ei.value.code == "path_escape"


# ------------------------------------------------------------------ 负向 2/3
def test_negative_old_not_found_rolls_back(sandbox, monkeypatch):
    wt = make_repo(sandbox)
    before = (wt / "calc.py").read_text(encoding="utf-8")
    set_model(monkeypatch, patch_json(("calc.py", "这行不存在", "替换")))
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task())
    assert ei.value.code == "old_not_unique" and "0 次" in ei.value.detail
    assert status(wt) == "", "失败必须复原工作区"
    assert (wt / "calc.py").read_text(encoding="utf-8") == before


def test_negative_old_ambiguous_rolls_back(sandbox, monkeypatch):
    wt = make_repo(sandbox, body="x = 1\nx = 1\n")
    set_model(monkeypatch, patch_json(("calc.py", "x = 1", "x = 2")))
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task())
    assert ei.value.code == "old_not_unique" and "2 次" in ei.value.detail
    assert status(wt) == ""
    assert (wt / "calc.py").read_text(encoding="utf-8") == "x = 1\nx = 1\n"


def test_partial_failure_rolls_back_earlier_patch(sandbox, monkeypatch):
    """第一条改了、第二条失败 → 连第一条也要复原（整单原子）。"""
    wt = make_repo(sandbox)
    before = (wt / "calc.py").read_text(encoding="utf-8")
    set_model(monkeypatch, patch_json(("calc.py", "return a + b", "return a + b  # 改过"),
                                      ("calc.py", "不存在", "x")))
    with pytest.raises(L.CodeExecError):
        L.execute_code_one(TID, task())
    assert (wt / "calc.py").read_text(encoding="utf-8") == before


# ------------------------------------------------------------------ 负向 4
def test_negative_acceptance_nonzero_fails_validation(sandbox, monkeypatch):
    make_repo(sandbox)
    py = sys.executable
    set_model(monkeypatch, patch_json(("calc.py", "return a + b", "return (a + b)")))
    res = L.execute_code_one(TID, task())
    passed, findings = L.validate_output(task(acceptance='"%s" -c "raise SystemExit(1)"' % py), res)
    assert passed is False
    assert any("acceptance rc=" in f for f in findings)


def test_positive_acceptance_zero_passes(sandbox, monkeypatch):
    make_repo(sandbox)
    acc = '"%s" -c "import calc; assert calc.add(1,2)==3"' % sys.executable
    set_model(monkeypatch, patch_json(("calc.py", "return a + b", "return (a + b)")))
    res = L.execute_code_one(TID, task(acceptance=acc))
    passed, findings = L.validate_output(task(acceptance=acc), res)
    assert passed, findings


# ------------------------------------------------------------------ 负向 5
def test_negative_no_allowed_paths(sandbox, monkeypatch):
    make_repo(sandbox)
    set_model(monkeypatch, patch_json(("calc.py", "a", "b")))
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one(TID, task(allowed_paths=[]))
    assert ei.value.code == "no_allowed_paths"


def test_negative_missing_worktree_not_created(sandbox, monkeypatch):
    set_model(monkeypatch, patch_json(("calc.py", "a", "b")))
    with pytest.raises(L.CodeExecError) as ei:
        L.execute_code_one("T-NO-SUCH", task())
    assert ei.value.code == "worktree_missing"
    assert not (sandbox / ".worktrees" / "T-NO-SUCH").exists(), "不许自己创建 worktree"


# ------------------------------------------------------------------ 负向 6 回归
def test_report_task_unchanged(sandbox, monkeypatch, tmp_path):
    set_model(monkeypatch, "执行结论：略。证据：略。风险：略。后续：略。" + "细节" * 80)
    t = {"desc": "写份周报", "owner": "DOC1", "legion_worker": True,
         "deliverable_kind": "report"}
    res = L.execute_one("T-REPORT-1", t)
    assert res["kind"] == "report"
    assert Path(res["output"]).is_file()
    passed, findings = L.validate_output(t, res)
    assert passed, findings


def test_code_task_does_not_use_text_criteria(sandbox, monkeypatch):
    """代码单哪怕产出里写满四个词也不算通过 —— 只认 diff+acceptance。"""
    make_repo(sandbox)
    res = {"ok": True, "kind": "code", "worktree": str(sandbox / ".worktrees" / TID),
           "output": str(sandbox / "fake.md")}
    (sandbox / "fake.md").write_text("执行结论 证据 风险 后续" * 20, encoding="utf-8")
    passed, findings = L.validate_output(task(), res)   # 没有任何 commit
    assert passed is False
    assert any("没有任何文件改动" in f for f in findings)


# ------------------------------------------------------------------ 其它硬闸
@pytest.mark.parametrize("args", [("push",), ("push", "origin", "main"),
                                  ("reset", "--hard", "HEAD~1"),
                                  ("branch", "-D", "task/x")])
def test_forbidden_git_ops_blocked(sandbox, args):
    wt = make_repo(sandbox)
    with pytest.raises(L.CodeExecError) as ei:
        L._git(wt, *args)
    assert ei.value.code == "git_forbidden"


def test_clean_fd_allowed(sandbox):
    wt = make_repo(sandbox)
    (wt / "junk.txt").write_text("x", encoding="utf-8")
    L._git(wt, "clean", "-fd")     # 允许的复原手段，不该抛
    assert not (wt / "junk.txt").exists()


def test_worktree_path_must_be_exact(sandbox):
    wt = make_repo(sandbox)
    with pytest.raises(L.CodeExecError) as ei:
        L._assert_worktree(wt, "SOME-OTHER-TID")
    assert ei.value.code == "worktree_path_invalid"


def test_parse_rejects_non_json(sandbox):
    with pytest.raises(L.CodeExecError) as ei:
        L.parse_patch_json("我觉得应该改一下 calc.py")
    assert ei.value.code == "bad_patch"


def test_parse_strips_code_fence():
    patches, summary = L.parse_patch_json('```json\n{"patches":[{"file":"a.py","old":"1","new":"2"}],'
                                          '"summary":"s"}\n```')
    assert patches == [{"file": "a.py", "old": "1", "new": "2"}] and summary == "s"
