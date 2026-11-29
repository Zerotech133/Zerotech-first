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
