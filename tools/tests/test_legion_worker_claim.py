# -*- coding: utf-8 -*-
"""Legion Worker 认领判据单测（2026-11-30 t21）。

背景：t16 让代码单带 `code_worker=true` 但不置 `legion_worker`，而 `_claim_one` 只认
`legion_worker` → 代码单永远不会被领；同时 `--kind` 缺省是 code，把报告任务误标成代码单。
本文件锁住修好后的判据：

  ① 报告单（legion_worker / kind=report）→ 可领
  ② 代码单（kind=code + code_worker + allowed_paths）→ 可领
  ③ code_worker 但无 allowed_paths → 不可领（防白跑 3 次尝试）
  ④ 同时带两个标记但 kind=code 且无 allowed_paths（账本里真实存在的 3 张误标单）→ 不可领
  ⑤ audit_kinds 能只读列出 ③④ 两类
  ⑥ run_once 对两类分别走 execute_code_one / 文本路径，且误标单会产生 warn 行
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import legion_worker as L  # noqa: E402

NOW = datetime(2026, 11, 30, 12, 0, 0)


def T(**kw):
    base = {"desc": "x", "status": "doing", "execution_status": "queued"}
    base.update(kw)
    return base


# ---------------------------------------------------------------- 判据
def test_report_task_claimable():
    assert L.is_claimable(T(legion_worker=True, deliverable_kind="report")) is True
    assert L.is_claimable(T(legion_worker=True)) is True          # 历史无 kind 字段


def test_code_task_with_paths_claimable():
    assert L.is_claimable(T(code_worker=True, deliverable_kind="code",
                            allowed_paths=["tools/x.py"])) is True


def test_code_worker_without_paths_not_claimable():
    assert L.is_claimable(T(code_worker=True, deliverable_kind="code")) is False
    assert L.is_claimable(T(code_worker=True, deliverable_kind="code",
                            allowed_paths=[])) is False


def test_mislabelled_both_flags_no_paths_not_claimable():
    """账本真实形态：legion_worker+code_worker+kind=code+allowed_paths=None。"""
    t = T(legion_worker=True, code_worker=True, deliverable_kind="code")
    assert L.is_claimable(t) is False


def test_claim_one_picks_report_then_code():
    tasks = {
        "A-REPORT": T(legion_worker=True, deliverable_kind="report"),
        "B-CODE": T(code_worker=True, deliverable_kind="code", allowed_paths=["x.py"]),
        "C-BAD": T(code_worker=True, deliverable_kind="code"),
        "D-BOTH": T(legion_worker=True, code_worker=True, deliverable_kind="code"),
    }
    tid, task = L._claim_one(tasks, now=NOW)
    # t32：领取改为 code 卡优先 —— 所以先领到的是 B-CODE（不是字母序最小的 A-REPORT）
    assert tid == "B-CODE" and task["execution_status"] == "claimed"
    # 再领一次：代码单已被 claimed，应轮到报告单
    tid2, _ = L._claim_one(tasks, now=NOW)
    assert tid2 == "A-REPORT"


def test_claim_one_skips_only_bad_cards():
    tasks = {"C-BAD": T(code_worker=True, deliverable_kind="code"),
             "D-BOTH": T(legion_worker=True, code_worker=True, deliverable_kind="code")}
    assert L._claim_one(tasks, now=NOW) == (None, None)


# ---------------------------------------------------------------- 体检
def test_audit_kinds_lists_mislabelled():
    tasks = {
        "OK-REPORT": T(legion_worker=True, deliverable_kind="report"),
        "OK-CODE": T(code_worker=True, deliverable_kind="code", allowed_paths=["a.py"]),
        "BAD-1": T(code_worker=True, deliverable_kind="code"),
        "BAD-2": T(legion_worker=True, code_worker=True, deliverable_kind="code"),
    }
    a = L.audit_kinds(tasks)
    assert a["code_worker_without_allowed_paths"] == ["BAD-1", "BAD-2"]
    assert a["code_worker_and_legion_worker"] == ["BAD-2"]
    assert a["total"] == 4


# ---------------------------------------------------------------- run_once 分流
def _patch_run(monkeypatch, tasks, tmp_path):
    calls = {"code": [], "report": [], "saved": None}

    monkeypatch.setattr(L, "load_tasks", lambda: dict(tasks))
    monkeypatch.setattr(L, "save_tasks", lambda t: calls.update(saved=t))
    monkeypatch.setattr(L, "heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(L, "validate_output", lambda task, result: (True, []))
    monkeypatch.setattr(L, "OUT", tmp_path / "out")
    monkeypatch.setattr(L, "_model_call",
                        lambda agent, label, prompt: ("执行结论 证据 风险 后续" + "详" * 200, "fake"))

    def fake_code(tid, task, dry_run=False):
        calls["code"].append(tid)
        return {"ok": True, "kind": "code", "worktree": str(tmp_path / "wt")}

    monkeypatch.setattr(L, "execute_code_one", fake_code)
    return calls


def test_run_once_routes_code_task(monkeypatch, tmp_path, capsys):
    tasks = {"T-CODE": T(code_worker=True, deliverable_kind="code", allowed_paths=["x.py"])}
    calls = _patch_run(monkeypatch, tasks, tmp_path)
    res = L.run_once()
    assert calls["code"] == ["T-CODE"], "代码单必须走 execute_code_one"
    assert res["tid"] == "T-CODE"


def test_run_once_routes_report_task(monkeypatch, tmp_path):
    tasks = {"T-REPORT": T(legion_worker=True, deliverable_kind="report")}
    calls = _patch_run(monkeypatch, tasks, tmp_path)
    res = L.run_once()
    assert calls["code"] == [], "报告单不该走代码路径"
    assert res["tid"] == "T-REPORT"
    assert (tmp_path / "out").is_dir() and list((tmp_path / "out").glob("*.md"))


def test_run_once_warns_about_mislabelled(monkeypatch, tmp_path, capsys):
    tasks = {"BAD": T(code_worker=True, deliverable_kind="code"),
             "T-REPORT": T(legion_worker=True, deliverable_kind="report")}
    _patch_run(monkeypatch, tasks, tmp_path)
    L.run_once()
    out = capsys.readouterr().out
    assert "[warn]" in out and "allowed_paths" in out and "BAD" in out


# ============ t22：终态单不可领（僵尸单饿死真实单）+ failure_code 归类 ============

@pytest.mark.parametrize("status", ["aborted", "done", "merged", "rejected", "failed",
                                    "blocked", "cancelled", "parked"])
def test_terminal_status_not_claimable(status):
    """aborted 是 devtask drop 落的（实测 151 条），原来会被反复领走。"""
    t = T(status=status, code_worker=True, deliverable_kind="code", allowed_paths=["x.py"])
    assert L.is_claimable(t) is False


def test_terminal_execution_status_not_claimable():
    assert L.is_claimable(T(status="doing", execution_status="failed",
                            code_worker=True, deliverable_kind="code",
                            allowed_paths=["x.py"])) is False
    assert L.is_claimable(T(status="doing", execution_status="done",
                            legion_worker=True)) is False


def test_doing_code_task_still_claimable():
    t = T(status="doing", code_worker=True, deliverable_kind="code", allowed_paths=["x.py"])
    assert L.is_claimable(t) is True


def test_review_report_card_waits_for_human():
    """2026-12-13 t52 契约变更：report 审核卡不再算「可领」。

    旧实现里 `is_claimable()` 对它是 True，而 `_collect_candidates()` 又按
    「review 桶 + 非 code → 跳过」把它排除 —— 同一规则两份实现、结论相反
    （t48 实测：粗筛 True 但候选 0）。现在两边共用 `claim_blocker()`，
    结论统一为「等人工判」，原因码可查。
    """
    t2 = T(status="review", legion_worker=True, deliverable_kind="report")
    assert L.is_claimable(t2) is False
    assert L.claim_blocker(t2) == "review_report_waiting_human"


def test_claim_skips_zombie_and_picks_real_card():
    """僵尸单 tid 字母序更靠前，也不许抢在真实单前面。"""
    tasks = {
        "GRAYSCALE-20261130-01-aborted-100240": T(
            status="aborted", code_worker=True, deliverable_kind="code",
            allowed_paths=["probe.py"]),
        "GRAYSCALE-20261130-03": T(
            status="doing", code_worker=True, deliverable_kind="code",
            allowed_paths=["probe.py"]),
    }
    tid, _ = L._claim_one(tasks, now=NOW)
    assert tid == "GRAYSCALE-20261130-03", "僵尸单把真实单饿死了"


def test_claim_returns_none_when_only_zombies():
    tasks = {
        "A-aborted": T(status="aborted", code_worker=True, deliverable_kind="code",
                       allowed_paths=["x.py"]),
        "B-done": T(status="done", legion_worker=True, deliverable_kind="report"),
    }
    assert L._claim_one(tasks, now=NOW) == (None, None)


@pytest.mark.parametrize("exc_code,expect", [
    ("worktree_missing", "env_error"),
    ("commit_failed", "env_error"),
    ("git_add_failed", "env_error"),
    ("deny_path", "policy_error"),
    ("out_of_scope", "policy_error"),
    ("no_allowed_paths", "policy_error"),
    ("git_forbidden", "policy_error"),
    ("bad_patch", "model_error"),
    ("old_not_unique", "model_error"),
    ("empty_output", "empty_output"),
])
def test_failure_classification(exc_code, expect):
    code, detail = L._failure(L.CodeExecError(exc_code, "细节"))
    assert code == expect, detail


def test_env_and_policy_errors_not_retried():
    for exc_code in ("worktree_missing", "commit_failed", "deny_path", "out_of_scope"):
        code, _ = L._failure(L.CodeExecError(exc_code, "x"))
        assert code not in L.RETRYABLE_FAILURE_CODES, exc_code
        # max_attempts 放大也不该重试
        assert L._retry_status({"execution_attempts": 0, "max_attempts": 9}, code) == "failed"


def test_model_error_is_retryable():
    code, _ = L._failure(L.CodeExecError("bad_patch", "x"))
    assert code in L.RETRYABLE_FAILURE_CODES
    assert L._retry_status({"execution_attempts": 0, "max_attempts": 3}, code) == "retry"

# ===================== 2026-12-13 t64（修 t54 F1，阻断级）=====================
# 病灶：额度闸只在 `execution_status ∈ TERMINAL_EXEC` 时检查 review_retries，
# 于是 review + code + exec=review/queued/retry + rr=2 一路放行 → 每轮都领、rr 一直加，
# 但没有任何闸拦住它（真卡 D-20261208-002/003 会被无限重试）。
@pytest.mark.parametrize("exec_status", ["failed", "review", "queued", "retry"])
def test_review_code_with_exhausted_retries_has_zero_candidates(exec_status):
    """rr=2 时，无论 exec 是哪种取值，review+code 卡都必须候选 0。"""
    task = _code_task(status="review", execution_status=exec_status, review_retries=2)
    assert L.is_claimable(task) is False
    assert L.claim_blocker(task) == "review_retries_exhausted"
    assert L._collect_candidates({"D-RR-2": task}, _now()) == []


@pytest.mark.parametrize("exec_status", ["failed", "review", "queued", "retry"])
def test_review_code_below_limit_still_claimable(exec_status):
    """边界反向：rr=1（未用尽）仍要能领 —— 别把闸修成「永远不领」。"""
    task = _code_task(status="review", execution_status=exec_status, review_retries=1)
    assert L.claim_blocker(task) is None
    assert [c[0] for c in L._collect_candidates({"D-RR-1": task}, _now())] == ["D-RR-1"]


def test_retry_exhaustion_survives_reopen_reset():
    """reopen 把 rr 清零后可以领；再领两次用尽后再次归零候选（有限次）。"""
    import devtask as D

    task = _code_task(status="review", execution_status="review", review_retries=2)
    assert L._collect_candidates({"D-RR-3": task}, _now()) == []

    D.reopen_reset_fields(task, "review", "2026-12-13 19:00:00", "AI1")
    assert task["review_retries"] == 0 and task["status"] == "doing"
    assert [c[0] for c in L._collect_candidates({"D-RR-3": task}, _now())] == ["D-RR-3"]

    # 再回到 review 桶且额度耗尽 → 又不可领（不是无限循环）
    task["status"] = "review"
    task["execution_status"] = "queued"
    task["review_retries"] = 2
    assert L._collect_candidates({"D-RR-3": task}, _now()) == []


# ===================== 2026-12-13 t52：两个死状态与 reopen 合同 =====================
# 隔离夹具：全部在内存 dict 上跑（不读生产 .worktrees/tasks.json、不写盘）。
# 病灶（t48 只读审计）：reopen 只写 status=doing，执行侧状态不复位 →
#   ① status=doing + execution_status=failed → 永不进候选；
#   ② status=review + review_retries=2 → 额度已尽 → 永不进候选。

FAILED_BEFORE = {"status": "doing", "execution_status": "failed"}
RR_EXHAUSTED_BEFORE = {"status": "review", "execution_status": "failed",
                       "review_retries": 2}


def _now():
    return datetime(2026, 12, 13, 18, 0, 0)


def _code_task(**kw):
    base = T(code_worker=True, deliverable_kind="code", allowed_paths=["x.py"],
             legion_worker=True)
    base.update(kw)
    return base


def test_dead_state_1_doing_failed_has_zero_candidates():
    """复现死状态①：status=doing + exec=failed → 粗筛与候选**双方**都为空。"""
    tasks = {"D-DEAD-1": _code_task(**FAILED_BEFORE)}
    assert L.is_claimable(tasks["D-DEAD-1"]) is False
    assert L.claim_blocker(tasks["D-DEAD-1"]) == "exec_terminal_without_lease"
    assert L._collect_candidates(tasks, _now()) == []


def test_dead_state_2_review_retries_exhausted_has_zero_candidates():
    """复现死状态②：review + rr=2 → 额度已尽，双方都为空（且不许无限重试）。"""
    tasks = {"D-DEAD-2": _code_task(**RR_EXHAUSTED_BEFORE)}
    assert L.is_claimable(tasks["D-DEAD-2"]) is False
    # t64 后原因码更精确：review+code 一律先判额度（不再以 exec 终态为前提）
    assert L.claim_blocker(tasks["D-DEAD-2"]) == "review_retries_exhausted"
    assert L._collect_candidates(tasks, _now()) == []


def test_reopen_contract_makes_dead_card_claimable_once():
    """修后：显式 reopen 一次 → 候选出现且只出现一次，领取计数正确。"""
    import devtask as D

    for tid, before in (("D-FIX-1", FAILED_BEFORE), ("D-FIX-2", RR_EXHAUSTED_BEFORE)):
        task = _code_task(tid=tid, **before)
        tasks = {tid: task}
        assert L._collect_candidates(tasks, _now()) == [], "修前必须是 0 候选"

        # 只以单卡显式 reopen 一次（状态合同；git/worktree 部分不在夹具内）
        D.reopen_reset_fields(task, before["status"], "2026-12-13 18:00:00", "AI1",
                              reason="t52 fixture")
        assert task["execution_status"] == "queued"
        assert task["review_retries"] == 0
        assert task["reopen_count"] == 1

        cands = L._collect_candidates(tasks, _now())
        assert [c[0] for c in cands] == [tid], "reopen 后必须进候选（且只有它）"

        claimed_tid, claimed = L._claim_one(tasks, now=_now())
        assert claimed_tid == tid
        assert claimed["execution_status"] == "claimed"
        assert claimed["execution_attempts"] == 1
        # reopen 后卡级 status=doing → 不再累加 review_retries（额度由 reopen 上限兜底）
        assert claimed["review_retries"] == 0


def test_second_failure_stops_until_next_explicit_reopen():
    """有限次数：再失败一次就停住，不会自己无限重领；再 reopen 才有下一张租约。"""
    import devtask as D

    task = _code_task(**FAILED_BEFORE)
    tasks = {"D-LOOP-1": task}
    D.reopen_reset_fields(task, "doing", "2026-12-13 18:00:00", "AI1")

    tid, claimed = L._claim_one(tasks, now=_now())
    assert tid == "D-LOOP-1"

    # 这一轮失败了
    claimed["execution_status"] = "failed"
    assert L._collect_candidates(tasks, _now()) == [], "失败后不得自动再领"

    # 第二次显式 reopen 才恢复
    D.reopen_reset_fields(task, "doing", "2026-12-13 18:10:00", "AI1")
    assert task["reopen_count"] == 2
    assert [c[0] for c in L._collect_candidates(tasks, _now())] == ["D-LOOP-1"]

    # 达到上限后拒绝再 reopen（停住）
    task["reopen_count"] = D.REOPEN_MAX_PER_CARD
    with pytest.raises(SystemExit) as ei:
        D.reopen_reset_fields(task, "doing", "2026-12-13 18:20:00", "AI1")
    assert "上限" in str(ei.value)


@pytest.mark.parametrize("status", ["done", "rejected", "cancelled", "blocked", "aborted"])
def test_terminal_cards_never_claimable_even_with_fresh_lease(status):
    """终态卡：即便有人手工把 execution_status 改成 queued，也绝不进候选。"""
    t = _code_task(status=status, execution_status="queued")
    assert L.is_claimable(t) is False
    assert L.claim_blocker(t) == "terminal_card"
    assert L._collect_candidates({t.get("tid") or "X": t}, _now()) == []

# ===================== 2026-12-13 t56：执行席身份只认 assignee =====================
# 修前反例（t48 实证）：6 张 12-08 卡 owner=AI1 / assignee=ARCH1，
# 而 worker 取 `agent or owner` → 由**开单人** AI1 的身份与 HR 档案去干活。
def test_exec_identity_prefers_assignee_over_owner():
    ident, src = L.exec_identity({"owner": "AI1", "assignee": "ARCH1"})
    assert (ident, src) == ("ARCH1", "assignee")


def test_exec_identity_keeps_legacy_agent_field():
    ident, src = L.exec_identity({"owner": "AI1", "agent": "ARCH1"})
    assert (ident, src) == ("ARCH1", "agent"), "历史显式 agent 字段仍可作为执行席"


def test_exec_identity_never_falls_back_to_owner():
    """旧卡两个字段都缺 → UNKNOWN，**不拿 owner 猜**。"""
    ident, src = L.exec_identity({"owner": "AI1"})
    assert ident == L.UNKNOWN_EXECUTOR and src == "unknown"


def test_exec_identity_note_discloses_opener_without_impersonating():
    note = L.exec_identity_note({"owner": "AI1"})
    assert "UNKNOWN" in note and "AI1" in note and "不作为承接人" in note
    assert L.exec_identity_note({"owner": "AI1", "assignee": "ARCH1"}) == ""


def test_prompt_uses_assignee_as_executor():
    task = {"tid": "T56-P1", "desc": "d", "owner": "AI1", "assignee": "ARCH1",
            "acceptance": ["判据"]}
    prompt = L._prompt("T56-P1", task)
    assert "数字军团成员 ARCH1" in prompt
    assert "数字军团成员 AI1" not in prompt, "开单人不得冒充执行席"


def test_prompt_for_legacy_card_says_unknown_and_notes_opener():
    task = {"tid": "T56-P2", "desc": "d", "owner": "AI1", "acceptance": ["判据"]}
    prompt = L._prompt("T56-P2", task)
    assert "数字军团成员 UNKNOWN" in prompt
    assert "承接人未落账" in prompt and "开单人=AI1" in prompt


def test_code_prompt_uses_assignee(tmp_path):
    wt = tmp_path
    (wt / "x.py").write_text("print(1)\n", encoding="utf-8")
    task = {"tid": "T56-P3", "desc": "d", "owner": "AI1", "assignee": "ARCH1",
            "deliverable_kind": "code", "allowed_paths": ["x.py"]}
    prompt = L.code_prompt("T56-P3", task, wt, ["x.py"])
    assert "ARCH1" in prompt
    assert "数字军团成员 AI1" not in prompt
