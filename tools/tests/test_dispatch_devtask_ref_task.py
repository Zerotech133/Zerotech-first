# -*- coding: utf-8 -*-
"""dispatch_task 两处硬缺陷的回归网（2026-11-30，P1-c）。

背景（t1 实测）：
  a) tools/dispatch_task.py 的 devtask 分支把卡上的 project 原样拼成
     `devtask.py new --project general`，而 devtask.py 的 _resolve_project
     只认 projects.json 注册线 → 「项目线 general 未注册——拒收」，会议卡全撞墙。
  b) dispatched 事件两处 append 都不写 ref_task；又因 fold() 的「k not in cur」
     先到先得语义，proposed 里恒定的 ref_task:"" 使后续非空值永不生效。

本文件锁住五条判据：
  1) project 为空 / "general" → 不再拼 --project（devtask 缺省即 general）
  2) project = quant → 仍拼 --project quant（不把正常路径改坏）
  3) dispatched 后 ref_task 变非空（devtask / kanban 两个分支各一条）
  4) fold：proposed(ref_task="") + dispatched(ref_task="D-x") → 终态 D-x
  5) fold 的「非空覆盖空」只对 ref_task 生效，其它键仍先到先得

全部用 tmp_path 队列 + monkeypatch 子进程入口，不碰真队列、不真建单。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

# pytest.ini 里 addopts = --import-mode=importlib，Path(__file__).parents 不可靠，
# 与既有 test_dispatch_task.py 一致：读环境变量 + 固定默认值拼绝对路径。
_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import dispatch_task as D  # noqa: E402

BEIJING = timezone(timedelta(hours=8))
TID = "D-20261130-901"


def _now() -> str:
    return datetime.now(BEIJING).isoformat(timespec="seconds")


def _seed(path: Path, project: str | None, tid: str = TID) -> None:
    """写一张 proposed(+approved) 的卡到临时队列。project=None 表示事件里不带该键。"""
    ev = {"event": "proposed", "tid": tid, "desc": "补全判据：x", "desc_key": "k-" + tid,
          "assignee": "DEV1", "dept": "dev", "level": "L1", "approver": "A0",
          "reasons": [], "ref_task": "", "created_at": _now()}
    if project is not None:
        ev["project"] = project
    D.append(ev, path)
    D.append({"event": "approved", "tid": tid, "by": "A0", "why": "ok", "at": _now()}, path)


class _FakeProc:
    def __init__(self, rc=0, out="[ok] 建单成功"):
        self.returncode = rc
        self.stdout = out
        self.stderr = "" if rc == 0 else "项目线 general 未注册——拒收"


def _patch_run(monkeypatch, rc=0):
    """替掉 D.subprocess.run，捕获真实拼出来的 argv。"""
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = list(cmd)
        seen["kw"] = kw
        return _FakeProc(rc)

    monkeypatch.setattr(D.subprocess, "run", fake_run)
    return seen


def _dispatched_event(path: Path, tid: str = TID) -> dict:
    import json
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        ev = json.loads(line)
        if ev.get("tid") == tid and ev.get("event") in ("dispatched", "rejected"):
            return ev
    raise AssertionError("队列里没有 dispatched/rejected 事件：%s" % path)


# ------------------------------------------------ 1) general / 空 → 不拼 --project
@pytest.mark.parametrize("project", ["general", "General", "", "  ", None])
def test_devtask_general_or_empty_omits_project_arg(tmp_path, monkeypatch, project):
    """缺陷 a 回归：general / 空 / 缺键 都不许拼 --project。

    devtask.py:1542-1554：缺省即归 general 线；显式 --project general 会被
    _resolve_project 判「未注册——拒收」。
    """
    q = tmp_path / "q.jsonl"
    _seed(q, project)
    seen = _patch_run(monkeypatch)

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])

    assert rc == 0
    cmd = seen["cmd"]
    assert "--project" not in cmd, "general/空 时不允许拼 --project：%r" % (cmd,)
    assert cmd[1:3] == ["-X", "utf8"]
    assert cmd[3].endswith("devtask.py") and cmd[4] == "new" and cmd[5] == TID
    # Windows 句柄坑的既有保护不许被改坏
    assert seen["kw"].get("stdin") is D.subprocess.DEVNULL


# ------------------------------------------------- 2) 正常路径回归：quant 仍拼
def test_devtask_registered_project_still_passes_project_arg(tmp_path, monkeypatch):
    """回归对照：quant 是注册线，必须照旧拼 --project quant。"""
    q = tmp_path / "q.jsonl"
    _seed(q, "quant")
    seen = _patch_run(monkeypatch)

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])

    assert rc == 0
    cmd = seen["cmd"]
    assert "--project" in cmd
    assert cmd[cmd.index("--project") + 1] == "quant"


def test_devtask_dry_print_shows_no_project_when_general(tmp_path, monkeypatch, capsys):
    """dry 预览也要说实话：不再打印 `--project general`，且绝不真跑 devtask。"""
    q = tmp_path / "q.jsonl"
    _seed(q, "general")

    def boom(*a, **kw):  # dry 一旦调子进程就是缺陷
        raise AssertionError("--dry-run 不许真跑 devtask：%r" % (a,))

    monkeypatch.setattr(D.subprocess, "run", boom)
    rc = D.main(["--dispatch", TID, "--devtask", "--queue", str(q)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "--project general" not in out
    assert "不拼 --project" in out


@pytest.mark.parametrize("extra", [["--dry-run"], ["--dry-run", "--apply"]])
def test_devtask_dry_run_never_executes(tmp_path, monkeypatch, capsys, extra):
    """缺陷 c 回归：--dry-run（哪怕同时给了 --apply）必须走预览分支，不建单。

    原条件 `not dry_run and not apply` 让 --dry-run 反而**穿过**闸门去真跑 devtask，
    dry 与真执行的语义正好反了。
    """
    q = tmp_path / "q.jsonl"
    _seed(q, "quant")

    def boom(*a, **kw):
        raise AssertionError("--dry-run 不许真跑 devtask：%r" % (a,))

    monkeypatch.setattr(D.subprocess, "run", boom)
    rc = D.main(["--dispatch", TID, "--devtask", "--queue", str(q)] + extra)
    assert rc == 0
    assert "将执行" in capsys.readouterr().out


# ------------------------------------ 3a) devtask 分支：dispatched 带 ref_task
def test_devtask_dispatched_writes_ref_task(tmp_path, monkeypatch):
    q = tmp_path / "q.jsonl"
    _seed(q, "general")
    _patch_run(monkeypatch)

    assert D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)]) == 0

    ev = _dispatched_event(q)
    assert ev["event"] == "dispatched"
    assert ev["ref_task"] == TID          # devtask 的任务 id 就是传入的 tid
    assert D.fold(q)[TID]["ref_task"] == TID


def test_devtask_failure_records_rejected_without_ref_task(tmp_path, monkeypatch):
    """对照分支：建单失败 → rejected，ref_task 必须仍为空（不许谎报关联）。"""
    q = tmp_path / "q.jsonl"
    _seed(q, "quant")
    _patch_run(monkeypatch, rc=1)

    assert D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)]) == 1

    ev = _dispatched_event(q)
    assert ev["event"] == "rejected"
    assert not ev.get("ref_task")
    assert D.fold(q)[TID]["ref_task"] == ""


# ------------------------------------- 3b) kanban 分支：dispatched 带 ref_task
def test_kanban_dispatched_writes_ref_task(tmp_path, monkeypatch):
    q = tmp_path / "q.jsonl"
    _seed(q, "general")

    def fake_kanban(tid, cur, dry=False, max_runtime=3600):
        return "K-20261130-777", "将建卡：assignee=dev1"

    monkeypatch.setattr(D, "dispatch_to_kanban", fake_kanban)
    rc = D.main(["--dispatch", TID, "--apply", "--queue", str(q)])

    assert rc == 0
    ev = _dispatched_event(q)
    assert ev["event"] == "dispatched"
    assert ev["kanban_id"] == "K-20261130-777"
    assert ev["ref_task"] == "K-20261130-777"
    assert D.fold(q)[TID]["ref_task"] == "K-20261130-777"


# ------------------------------------------------- 4) fold：空 → 非空可覆盖
def test_fold_ref_task_filled_by_later_dispatched(tmp_path):
    """缺陷 b 回归：proposed(ref_task="") + dispatched(ref_task="D-xxx") → D-xxx。"""
    q = tmp_path / "q.jsonl"
    for ev in ({"event": "proposed", "tid": "D-a", "desc": "x", "ref_task": "", "at": _now()},
               {"event": "approved", "tid": "D-a", "by": "A0", "at": _now()},
               {"event": "dispatched", "tid": "D-a", "ref_task": "D-xxx", "at": _now()}):
        D.append(ev, q)
    st = D.fold(q)["D-a"]
    assert st["ref_task"] == "D-xxx"
    assert st["status"] == "dispatched"


def test_fold_ref_task_first_nonempty_wins(tmp_path):
    """非空之后不许被另一个非空改写（先到先得仍生效），也不许被空串清掉。"""
    q = tmp_path / "q.jsonl"
    for ev in ({"event": "proposed", "tid": "D-b", "desc": "x", "ref_task": "D-1", "at": _now()},
               {"event": "dispatched", "tid": "D-b", "ref_task": "K-2", "at": _now()},
               {"event": "accepted", "tid": "D-b", "ref_task": "", "at": _now()}):
        D.append(ev, q)
    assert D.fold(q)["D-b"]["ref_task"] == "D-1"


# ------------------------- 5) 反例：其它键仍「先到先得」，不放宽
@pytest.mark.parametrize("key,first,later", [
    ("desc", "原始描述", "后来改的描述"),
    ("assignee", "DEV1", "DEV9"),
    ("project", "quant", "portal"),
    ("level", "L1", "L3"),
])
def test_fold_other_keys_stay_first_wins(tmp_path, key, first, later):
    """只对 ref_task 放行「非空覆盖空」；其它键的既有语义必须原样。"""
    q = tmp_path / "q.jsonl"
    for ev in ({"event": "proposed", "tid": "D-c", key: first, "at": _now()},
               {"event": "dispatched", "tid": "D-c", key: later, "at": _now()}):
        D.append(ev, q)
    assert D.fold(q)["D-c"][key] == first


# ---------------------------------------------------------------------------
# 2026-12-13 t53：owner（开单人）与 assignee（承接人）语义收口
#   devtask 账本 owner = 开单人；队列 assignee = 承接人。二者不是同一件事，
#   质询（zhuge_challenge）与日报（daily_review）都不得把 owner 当承接人用。
# ---------------------------------------------------------------------------

import json as _json  # noqa: E402

import daily_review as DR  # noqa: E402
import zhuge_challenge as ZC  # noqa: E402


def _card(tid=TID):
    return {"card_id": "ZQ-T53-001", "severity": "P2", "status": "open",
            "created_at": "2026-12-08T10:00:00+08:00",
            "ref_questions": [{"target_task": tid}]}


def test_card_sla_separates_opener_and_assignee():
    """owner=开单人 / assignee=承接人：两列都在，催办跟承接人走。"""
    parties = {TID: {"owner": "AI1", "assignee": "ARCH1"}}
    sla = ZC.card_sla(_card(), now=datetime(2026, 12, 13, 12, tzinfo=BEIJING), parties=parties)
    assert sla["owner"] == "AI1", "owner 仍必须是开单人"
    assert sla["opener"] == "AI1"
    assert sla["assignee"] == "ARCH1", "承接人必须是 assignee"
    assert sla["escalate_to"] == "ARCH1", "催办/升级对象必须是承接人，不是开单人"


def test_card_sla_missing_assignee_is_unassigned_never_opener():
    """旧卡缺 assignee → 标 UNASSIGNED 并升级到 A0；绝不把开单人猜成承接人。"""
    parties = {TID: {"owner": "AI1", "assignee": ""}}
    sla = ZC.card_sla(_card(), now=datetime(2026, 12, 13, 12, tzinfo=BEIJING), parties=parties)
    assert sla["assignee"] == ZC.UNASSIGNED
    assert sla["assignee"] != "AI1"
    assert sla["escalate_to"] == ZC.ESCALATE_TO
    assert sla["opener"] == "AI1", "开单人信息仍可追溯"


def test_substituted_answers_uses_assignee_not_opener():
    """承接人本人答复不算代答；开单人替答必须算代答。"""
    since = "2026-01-01T00:00:00+08:00"
    ok = ZC.substituted_answers(
        {"c1": {"card_id": "c1", "owner": "AI1", "assignee": "ARCH1",
                "responded_by": "ARCH1", "answered_at": "2026-12-13T10:00:00+08:00"}},
        since=since)
    assert ok["count"] == 0, "承接人本人答复不应计代答"

    sub = ZC.substituted_answers(
        {"c1": {"card_id": "c1", "owner": "AI1", "assignee": "ARCH1",
                "responded_by": "AI1", "answered_at": "2026-12-13T10:00:00+08:00"}},
        since=since)
    assert sub["count"] == 1
    assert sub["items"][0]["assignee"] == "ARCH1"
    assert sub["items"][0]["owner"] == "AI1"
    assert "承接人" in sub["items"][0]["reason"]


def test_substituted_answers_legacy_card_without_assignee():
    """卡里根本没有 assignee 字段 → 可追溯降级（用开单人判据但显式标 fallback），不静默当承接人。"""
    res = ZC.substituted_answers(
        {"c1": {"card_id": "c1", "owner": "AI1", "responded_by": "ARCH1",
                "answered_at": "2026-12-13T10:00:00+08:00"}},
        since="2026-01-01T00:00:00+08:00")
    assert res["count"] == 1, "降级判据下仍应识别出代答"
    assert res["items"][0]["assignee_basis"] == "fallback_owner", "必须显式标出这是降级值"
    assert res["assignee_fallback_used"] == 1, "降级次数要可追溯"
    assert "无 assignee 字段" in res["items"][0]["reason"]


def test_substituted_answers_known_empty_assignee_counts_as_substituted():
    """assignee 字段存在但为空/UNASSIGNED（已确认无承接人）→ 任何署名都计代答。"""
    for asg in ("", ZC.UNASSIGNED):
        res = ZC.substituted_answers(
            {"c1": {"card_id": "c1", "owner": "AI1", "assignee": asg, "responded_by": "AI1",
                    "answered_at": "2026-12-13T10:00:00+08:00"}},
            since="2026-01-01T00:00:00+08:00")
        assert res["count"] == 1, "无承接人时开单人自签必须计代答（assignee=%r）" % asg
        assert res["items"][0]["assignee"] == ZC.UNASSIGNED
        assert "无承接人" in res["items"][0]["reason"]


def _seed_ledger(tmp_path, rows):
    wt = tmp_path / ".worktrees"
    wt.mkdir(parents=True, exist_ok=True)
    (wt / "tasks.json").write_text(_json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return wt


def test_daily_review_my_tasks_matches_assignee_only(tmp_path, monkeypatch):
    """日报「我的任务」只认承接人：ARCH1 看得到、AI1 看不到；两条字段都可追溯。"""
    wt = _seed_ledger(tmp_path, {TID: {"desc": "端口判据修复", "status": "doing",
                                       "owner": "AI1", "assignee": "ARCH1"}})
    monkeypatch.setattr(DR, "WORKTREES", wt)
    mine_arch, _ = DR.my_tasks("ARCH1")
    mine_ai1, _ = DR.my_tasks("AI1")
    assert [t["tid"] for t in mine_arch] == [TID]
    assert mine_arch[0]["assignee"] == "ARCH1"
    assert mine_arch[0]["opener"] == "AI1"
    assert mine_ai1 == [], "开单人不等于承接人，不该出现在开单人的「我的任务」里"


def test_daily_review_my_tasks_legacy_without_assignee(tmp_path, monkeypatch):
    """旧卡缺 assignee：按显式 [aid] 标记归人，承接人显示「未指派」，不猜成开单人。"""
    wt = _seed_ledger(tmp_path, {"D-old": {"desc": "[AI1] 老卡无 assignee", "status": "doing",
                                           "owner": "AI1"}})
    monkeypatch.setattr(DR, "WORKTREES", wt)
    mine, _ = DR.my_tasks("AI1")
    assert [t["tid"] for t in mine] == ["D-old"]
    assert mine[0]["assignee"] == "未指派"
    assert mine[0]["opener"] == "AI1"


# ---------------------------------------------------------------------------
# 2026-12-13 t66：队列 → devtask 透传承接席（--assignee）
#   · 承接席来自卡片 assignee，走 devtask 的 --assignee（t56 落 rec["assignee"]）；
#   · 开单人归因仍走 AGENT_NAME/DEVTOOL_AGENT；两者是不同字段。
#     注意：resolve_attribution 在 AGENT_NAME 缺失时会按承接席**兜底推导**，
#     所以「开单人与承接人总是独立」不成立 —— 只有显式设了 AGENT_NAME 才是真独立。
#   · 承接席形状非法 → 建单前 fail-closed（不调 devtask、不建 worktree、不写事件）。
# ---------------------------------------------------------------------------

GOOD_ASSIGNEE = "ARCH1"


def _seed_with_assignee(path: Path, assignee, tid: str = TID) -> None:
    ev = {"event": "proposed", "tid": tid, "desc": "补全判据：x", "desc_key": "k-" + tid,
          "assignee": assignee, "dept": "dev", "level": "L1", "approver": "A0",
          "reasons": [], "ref_task": "", "created_at": _now()}
    D.append(ev, path)
    D.append({"event": "approved", "tid": tid, "by": "A0", "why": "ok", "at": _now()}, path)


def _events(path: Path) -> list:
    import json
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def test_devtask_passes_assignee_and_keeps_explicit_opener(tmp_path, monkeypatch):
    """正例：显式 AGENT_NAME=AI1 + 卡 assignee=ARCH1 → cmd 带 --assignee ARCH1，开单人仍是 AI1。"""
    monkeypatch.setenv("AGENT_NAME", "AI1")
    monkeypatch.delenv("DEVTOOL_AGENT", raising=False)
    q = tmp_path / "q.jsonl"
    _seed_with_assignee(q, GOOD_ASSIGNEE)
    seen = _patch_run(monkeypatch)

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])

    assert rc == 0
    cmd = seen["cmd"]
    assert "--assignee" in cmd, "承接席必须透传给 devtask：%r" % (cmd,)
    assert cmd[cmd.index("--assignee") + 1] == GOOD_ASSIGNEE
    # 开单人归因：环境已显式设 AGENT_NAME → 不覆盖、不改子进程 env
    assert seen["kw"].get("env") is None, "显式 AGENT_NAME 时不得改写子进程环境"


def test_devtask_assignee_empty_omits_flag(tmp_path, monkeypatch):
    """反例：卡上没有承接席 → 不拼 --assignee（交给 devtask 缺省，不臆造）。"""
    monkeypatch.setenv("AGENT_NAME", "AI1")
    q = tmp_path / "q.jsonl"
    _seed_with_assignee(q, "")
    seen = _patch_run(monkeypatch)

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])

    assert rc == 0
    assert "--assignee" not in seen["cmd"], "空承接席不得拼 --assignee：%r" % (seen["cmd"],)


def test_devtask_invalid_assignee_fails_closed_before_devtask(tmp_path, monkeypatch, capsys):
    """非法承接席：建单前 fail-closed —— 不调 devtask、不写事件、返回 4。"""
    monkeypatch.setenv("AGENT_NAME", "AI1")
    q = tmp_path / "q.jsonl"
    _seed_with_assignee(q, "BAD NAME!")
    before = len(_events(q))
    seen = _patch_run(monkeypatch)

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])

    assert rc == 4, "非法承接席必须 fail-closed（rc=4），实际 %r" % rc
    assert "cmd" not in seen, "fail-closed 时不得调用 devtask（否则会先建 worktree）"
    assert len(_events(q)) == before, "fail-closed 时不得追加任何事件（含 rejected）"
    out = capsys.readouterr().out
    assert "拒绝建单" in out and "承接席" in out


def test_devtask_missing_opener_is_labelled_fallback(tmp_path, monkeypatch, capsys):
    """缺开单人：保持旧行为（按承接席兜底推导 AGENT_NAME），但必须在输出里标明是兜底。"""
    monkeypatch.delenv("AGENT_NAME", raising=False)
    monkeypatch.delenv("DEVTOOL_AGENT", raising=False)
    # 兜底推导会读 owner_domain；这里只读，包一层避免依赖真实 org
    monkeypatch.setattr(D, "_owner_known", lambda code: True)
    q = tmp_path / "q.jsonl"
    _seed_with_assignee(q, GOOD_ASSIGNEE)
    seen = _patch_run(monkeypatch)

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])

    assert rc == 0
    cmd, kw = seen["cmd"], seen["kw"]
    assert cmd[cmd.index("--assignee") + 1] == GOOD_ASSIGNEE
    env = kw.get("env") or {}
    assert env.get("AGENT_NAME") == GOOD_ASSIGNEE, "缺开单人时按承接席兜底（旧行为）"
    out = capsys.readouterr().out
    assert "兜底" in out, "兜底归因必须在输出里标明来源，不能当成独立的开单人：%r" % out[:200]


def test_already_dispatched_card_is_idempotent(tmp_path, monkeypatch, capsys):
    """已派卡幂等：ref_task 非空 → rc=3 且不再调 devtask（不重复建单）。"""
    monkeypatch.setenv("AGENT_NAME", "AI1")
    q = tmp_path / "q.jsonl"
    _seed_with_assignee(q, GOOD_ASSIGNEE)
    D.append({"event": "dispatched", "tid": TID, "by": "dispatch_task/devtask",
              "ref_task": TID, "why": "ok", "at": _now()}, q)
    seen = _patch_run(monkeypatch)

    rc = D.main(["--dispatch", TID, "--devtask", "--apply", "--queue", str(q)])

    assert rc == 3, "已派卡应拒绝重复派单（rc=3），实际 %r" % rc
    assert "cmd" not in seen, "已派卡不得再调 devtask"
