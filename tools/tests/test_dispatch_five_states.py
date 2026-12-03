# -*- coding: utf-8 -*-
"""五态闭环 + legion_worker 写入 + --sync 调用点（2026-12-04 t2 · 断言 B）。

背景（t2 现象）：
  · tools/dispatch_task.py 全文原先没有 legion_worker 字样 —— 派出去的 report 卡到底
    会不会被领，只能靠 devtask.py 的**默认值**，派单侧看不见；
  · `--accept` 全仓没有任何调用方（grep 'dispatch_task.py.*--accept' 0 命中）→ 卡永久停在
    dispatched，历史账本里五态闭环 0 张（两张 done 卡 approved→accepted→done 同秒完成）。

本文件锁四条：
  1 proposed→approved→dispatched→accepted→done 五态齐全，accepted 必在 dispatched 之后；
  2 dispatched 事件带账本的 legion_worker 事实；账本缺 legion_worker 时**只 warn，rc 仍 0**；
  3 护栏不放松：proposed 卡直接 --accept 必被拒（rc=3 + 原文「只有 dispatched 能接单」）；
  4 --sync 默认 off：只报 would_accept=/applied=0，不写；开了开关才写，且 kanban 只读不写。

真实建单（会落 485MB worktree）的端到端用例默认跳过，见文件末尾 DISPATCH_E2E。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

_TOOLS = Path(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手")) / "tools"
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import dispatch_task as D  # noqa: E402
import grade_approvals as G  # noqa: E402

SEAT = "DOC1"          # report 卡承接席（owner_domain 实测认：devtask._owner_check('DOC1')=True）
DESC = "t2 五态闭环用例：补 legion_worker 写入与 accept/done 调用点"


# ---------------- 隔离夹具 ----------------
@pytest.fixture()
def env(tmp_path, monkeypatch):
    """临时队列 + 临时账本目录（monkeypatch D.REPO），不碰真队列 / 真 tasks.json。"""
    q = tmp_path / "queue.jsonl"
    monkeypatch.setattr(D, "QUEUE", q)
    repo = tmp_path / "repo"
    (repo / ".worktrees").mkdir(parents=True)
    monkeypatch.setattr(D, "REPO", repo)
    monkeypatch.setattr(D, "WORKTREES", repo / ".worktrees")
    monkeypatch.setenv("AGENT_NAME", SEAT)      # 跳过归因兜底，直接走 env 分支
    monkeypatch.delenv(D.AUTO_ACCEPT_ENV, raising=False)
    return {"queue": q, "repo": repo}


def ledger_write(env, tid, **fields):
    """写一条假账本记录（模拟 devtask.py new 的落盘结果）。"""
    p = Path(env["repo"]) / ".worktrees" / "tasks.json"
    data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    rec = {"desc": DESC, "status": "doing", "branch": "task/%s" % tid,
           "worktree": str(Path(env["repo"]) / ".worktrees" / tid),
           "deliverable_kind": "report", "legion_worker": True, "owner": SEAT}
    rec.update(fields)
    data[tid] = rec
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def ledger_patch(env, tid, **fields):
    p = Path(env["repo"]) / ".worktrees" / "tasks.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    data[tid].update(fields)
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def events(env):
    p = Path(env["queue"])
    if not p.is_file():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def names(env):
    return [e["event"] for e in events(env)]


def _org():
    return G.build_matrix(G.load_org())


def propose_card(env, desc=DESC):
    seats, heads = _org()
    q = env["queue"]
    monkeypatch_queue = q
    r = D.propose(desc, "general", SEAT, seats, heads, D.fold(monkeypatch_queue))
    return r


class _FakeDevtask:
    """假的 devtask.py new：返回 rc=0，并把账本记录写进临时账本（默认 legion_worker=true）。"""

    def __init__(self, env, legion=True, rc=0):
        self.env = env
        self.legion = legion
        self.rc = rc
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(list(cmd))
        assert kw.get("stdin") is not None, "subprocess.run 必须显式传 stdin（Windows 句柄坑）"
        if self.rc == 0:
            tid = list(cmd)[list(cmd).index("new") + 1]
            if self.legion:
                ledger_write(self.env, tid)
            else:
                ledger_write(self.env, tid, legion_worker=False)

        class _R:
            returncode = self.rc
            stdout = "工单 %s 已开" % (cmd[-2] if cmd else "")
            stderr = ""
        return _R()


def dispatch_devtask(env, monkeypatch, tid, legion=True, rc=0):
    fake = _FakeDevtask(env, legion=legion, rc=rc)
    monkeypatch.setattr(D.subprocess, "run", fake)
    return D.main(["--dispatch", tid, "--devtask", "--apply", "--queue", str(env["queue"])]), fake


# ---------------- 1. 五态闭环 ----------------
def test_five_states_complete_and_accepted_after_dispatched(env, monkeypatch, capsys):
    r = propose_card(env)
    tid = r["tid"]
    assert D.main(["--approve", tid, "--by", r["approver"],
                   "--queue", str(env["queue"])]) == 0
    rc, fake = dispatch_devtask(env, monkeypatch, tid)
    assert rc == 0, capsys.readouterr().out
    assert D.main(["--accept", tid, "--by", SEAT, "--queue", str(env["queue"])]) == 0
    assert D.main(["--done", tid, "--by", SEAT, "--why", "证据齐",
                   "--queue", str(env["queue"])]) == 0

    seq = names(env)
    for st in ("proposed", "approved", "dispatched", "accepted", "done"):
        assert st in seq, "%s 缺失：%s" % (st, seq)
    assert seq.index("accepted") > seq.index("dispatched"), seq
    assert seq.index("done") > seq.index("accepted"), seq
    assert D.fold(env["queue"])[tid]["status"] == "done"
    # dispatched 事件必须带账本事实（本次假 devtask 写了 legion_worker=true）
    d = [e for e in events(env) if e["event"] == "dispatched"][-1]
    assert d.get("legion_worker") is True
    assert d.get("ref_task") == tid


def test_missing_legion_worker_warns_but_rc_stays_zero(env, monkeypatch, capsys):
    """账本没 legion_worker → 只 warn（可行动提示），rc 必须仍是 0（warn ≠ fail）。"""
    r = propose_card(env)
    tid = r["tid"]
    D.main(["--approve", tid, "--by", r["approver"], "--queue", str(env["queue"])])
    rc, fake = dispatch_devtask(env, monkeypatch, tid, legion=False)
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "legion_worker" in out and "[warn]" in out
    d = [e for e in events(env) if e["event"] == "dispatched"][-1]
    assert d.get("legion_worker") is False


# ---------------- 2. 护栏不放松（负向） ----------------
def test_negative_accept_on_proposed_is_rejected(env, capsys):
    """rc=3 与文案都是**实测**出来的现网行为（2026-12-04 实测：rc=3 + 原文），不是先定后改。"""
    r = propose_card(env)
    rc = D.main(["--accept", r["tid"], "--by", SEAT, "--queue", str(env["queue"])])
    out = capsys.readouterr().out
    assert rc == 3, "实测 rc=3；若这里变了说明护栏被改松/改紧"
    assert "只有 dispatched 能接单（先 --dispatch 建单）；当前 proposed" in out
    assert names(env) == ["proposed"], "被拒的接单不许落事件"


def test_negative_accept_on_approved_is_rejected(env, capsys):
    r = propose_card(env)
    D.main(["--approve", r["tid"], "--by", r["approver"], "--queue", str(env["queue"])])
    rc = D.main(["--accept", r["tid"], "--by", SEAT, "--queue", str(env["queue"])])
    out = capsys.readouterr().out
    assert rc == 3 and "当前 approved" in out


def test_negative_done_before_accept_or_dispatch_is_rejected(env, capsys):
    r = propose_card(env)
    rc = D.main(["--done", r["tid"], "--by", SEAT, "--queue", str(env["queue"])])
    assert rc == 3
    assert "只有 accepted/dispatched 能完成" in capsys.readouterr().out


# ---------------- 3. --sync：默认 off，只报不写 ----------------
def _dispatched_card(env, monkeypatch):
    r = propose_card(env)
    tid = r["tid"]
    D.main(["--approve", tid, "--by", r["approver"], "--queue", str(env["queue"])])
    dispatch_devtask(env, monkeypatch, tid)
    return tid


def test_sync_off_by_default_reports_only(env, monkeypatch, capsys):
    tid = _dispatched_card(env, monkeypatch)
    ledger_patch(env, tid, execution_status="claimed")
    before = len(events(env))
    rc = D.main(["--sync", "--apply", "--queue", str(env["queue"])])
    out = capsys.readouterr().out
    assert rc == 0
    assert "would_accept=1" in out and "applied=0" in out, out
    assert len(events(env)) == before, "--sync 在开关 off 时不许写事件"
    assert D.fold(env["queue"])[tid]["status"] == "dispatched"


def test_sync_on_applies_accept_then_done(env, monkeypatch, capsys):
    tid = _dispatched_card(env, monkeypatch)
    ledger_patch(env, tid, execution_status="claimed")
    rc = D.main(["--sync", "--apply", "--auto-accept", "--queue", str(env["queue"])])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "would_accept=1" in out and "applied=1" in out
    acc = [e for e in events(env) if e["event"] == "accepted"][-1]
    assert acc.get("auto") is True and "claimed" in acc.get("basis", "")
    assert D.fold(env["queue"])[tid]["status"] == "accepted"

    ledger_patch(env, tid, status="done", execution_status="done")
    rc = D.main(["--sync", "--apply", "--auto-accept", "--queue", str(env["queue"])])
    assert rc == 0
    seq = names(env)
    assert seq[-1] == "done" and seq.index("accepted") > seq.index("dispatched")
    assert D.fold(env["queue"])[tid]["status"] == "done"


def test_sync_env_switch_also_works(env, monkeypatch, capsys):
    tid = _dispatched_card(env, monkeypatch)
    ledger_patch(env, tid, execution_status="claimed")
    monkeypatch.setenv(D.AUTO_ACCEPT_ENV, "1")
    D.main(["--sync", "--apply", "--queue", str(env["queue"])])
    assert "applied=1" in capsys.readouterr().out
    assert D.fold(env["queue"])[tid]["status"] == "accepted"


def test_sync_does_not_treat_queued_as_claimed(env, monkeypatch, capsys):
    """queued ≠ 接单：排队阶段 worker 可能一轮就 failed，写成 accepted 就是假闭环。"""
    tid = _dispatched_card(env, monkeypatch)
    ledger_patch(env, tid, execution_status="queued")
    D.main(["--sync", "--apply", "--auto-accept", "--queue", str(env["queue"])])
    out = capsys.readouterr().out
    assert "would_accept=0" in out and "applied=0" in out, out
    assert "accepted" not in names(env)


def test_sync_kanban_path_infers_from_started_at(env, monkeypatch, capsys):
    """kanban 卡：started_at 非空 → accepted；status=done → done。只读推断，不写 kanban。"""
    tid = _dispatched_card(env, monkeypatch)
    # 把 ref_task 换成 kanban 卡号（真实形态：dispatch 写的是 kanban id）
    D.append({"event": "dispatched", "tid": tid, "by": "dispatch_task/kanban",
              "kanban_id": "t_fake01", "ref_task": "t_fake01", "worker": "kanban",
              "legion_worker": None,
              "at": "2026-12-04T00:00:00+08:00"})
    st = D.fold(env["queue"])[tid]
    st["ref_task"] = "t_fake01"                       # 事件流后写者赢不了 ref_task，手工对齐
    monkeypatch.setattr(D, "kanban_progress",
                        lambda ref: {"status": "todo", "started": True, "done": False})
    plan = D.sync_plan({tid: dict(st, status="dispatched", ref_task="t_fake01")})
    assert plan and plan[0][1] == "accepted", plan
    monkeypatch.setattr(D, "kanban_progress",
                        lambda ref: {"status": "done", "started": True, "done": True})
    plan = D.sync_plan({tid: dict(st, status="dispatched", ref_task="t_fake01")})
    assert [p[1] for p in plan] == ["accepted", "done"], plan


def test_every_sqlite_connection_is_read_only():
    """--sync 只读：本文件所有 sqlite 连接必须带 mode=ro（不许往 kanban 写字段）。"""
    src = Path(D.__file__).read_text(encoding="utf-8")
    assert src.count("sqlite3.connect") == src.count("mode=ro"), \
        "出现非只读连接：--sync 不许写 kanban"


def test_sync_has_no_caller_of_kanban_write_api():
    """机器可检：本文件不出现任何 kanban 写 API（create/complete/claim/update）。"""
    src = Path(D.__file__).read_text(encoding="utf-8")
    for bad in ('"kanban", "claim"', '"kanban", "done"', '"kanban", "update"',
                '"kanban", "complete"'):
        assert bad not in src, bad


# ---------------- 4. 真实建单端到端（默认跳过） ----------------
E2E = pytest.mark.skipif(
    os.environ.get("DISPATCH_E2E") != "1",
    reason="真实建单会落 ~485MB worktree；需 DISPATCH_E2E=1 显式开启（t2 已手工跑过一次）")


@E2E
def test_real_devtask_dispatch_writes_legion_worker(tmp_path):
    """真 devtask.py new（report 卡）→ 真账本 legion_worker=true → 五态齐全。

    只建 1 个 worktree（tid 固定 E2E-<时间>），跑完用 devtask drop 回收。
    注意：drop 会把账本记录改名成 *-aborted-*（legion_worker 仍在），
    「队列五态 done」与「账本 aborted」是两件事，别把 aborted 读成闭环成功。
    """
    import subprocess
    import time

    repo = Path(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"))
    tid = "T2-E2E-" + time.strftime("%Y%m%d%H%M%S")
    q = tmp_path / "q.jsonl"
    env = dict(os.environ, AGENT_NAME=SEAT)

    def run(*args):
        r = subprocess.run([sys.executable, "-X", "utf8", str(repo / "tools" / "dispatch_task.py"),
                            *args, "--queue", str(q)],
                           cwd=str(repo), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=900, stdin=subprocess.DEVNULL, env=env)
        return r.returncode, (r.stdout or "") + (r.stderr or "")

    try:
        rc, out = run("--desc", "t2 真实五态端到端（E2E，报告卡）", "--project", "general",
                      "--assignee", SEAT, "--kind", "report")
        assert rc == 0, out
        rc, out = run("--approve", tid, "--by", "ARCH1")
        assert rc == 0, out
        rc, out = run("--dispatch", tid, "--devtask", "--apply")
        assert rc == 0, out
        rec = json.loads((repo / ".worktrees" / "tasks.json").read_text(encoding="utf-8"))[tid]
        assert rec.get("legion_worker") is True, rec
        assert run("--accept", tid, "--by", SEAT)[0] == 0
        assert run("--done", tid, "--by", SEAT, "--why", "E2E 取证完")[0] == 0
        assert D.fold(q)[tid]["status"] == "done"
    finally:
        subprocess.run([sys.executable, "-X", "utf8", str(repo / "tools" / "devtask.py"),
                        "drop", tid, "t2 端到端取证完，回收 worktree"],
                       cwd=str(repo), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=900, stdin=subprocess.DEVNULL)
