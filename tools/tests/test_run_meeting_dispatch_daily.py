# -*- coding: utf-8 -*-
"""tools/run_meeting_dispatch_daily.py 单测（2026-11-30；t11 改造后重写）。

锁住五类判据（都是会静默把生产线弄坏的地方）：

  1. 当天复盘缺失 → **exit 3（红）**，日志写「当天复盘缺失，可能是复盘生产者未跑」
     —— 21:10 之后文件本该存在，再静默 exit 0 就是把故障伪装成成功
  2. `--allow-missing` 显式放行 → exit 0（非工作日手动跑），日志留痕
  3. 补跑：当天缺失但 7 天内存在「未处理过」的复盘 → 用那份跑；已处理过的不再重跑
  4. 自检：general 卡「已批未建单」= 异常 → exit 1；非 general 停在 approved 是
     上游项目线闸的预期行为 → 不算异常（包装器不再自己补建单，避免与上游双写）
  5. 归因闸兜底：AGENT_NAME/DEVTOOL_AGENT 都空 → 包装器补 A0（devtask 缺它 rc=2，
     而 dispatch_task 收到 rc≠0 会把卡写成 rejected，append-only 拉不回）

全部 monkeypatch 掉子进程入口与复盘路径，不写生产队列、不建真单。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import run_meeting_dispatch_daily as R  # noqa: E402


class _CP:
    def __init__(self, rc=0, out="", err=""):
        self.returncode = rc
        self.stdout = out
        self.stderr = err


def _mt_payload(rows):
    return json.dumps({"meeting_id": "REVIEW-20261130", "apply": True,
                       "made": rows, "skipped": []}, ensure_ascii=False, indent=1)


def _wire(monkeypatch, made_rows, card_rows=None, mt_rc=0):
    """替掉 _run：meeting_to_dispatch 返回 JSON，--list 返回卡片信息。"""
    calls = []

    def fake_run(cmd, env_extra=None, timeout=900):
        calls.append({"cmd": list(cmd), "env": dict(env_extra or {})})
        if any("meeting_to_dispatch.py" in str(c) for c in cmd):
            return _CP(mt_rc, "完成 N 条\n" + _mt_payload(made_rows))
        if "--list" in cmd:
            return _CP(0, json.dumps(card_rows or [], ensure_ascii=False))
        return _CP(0, "")

    monkeypatch.setattr(R, "_run", fake_run)
    return calls


@pytest.fixture
def council(tmp_path, monkeypatch):
    """把 work/council 指到临时目录，杜绝读写生产复盘目录。"""
    d = tmp_path / "council"
    d.mkdir()
    monkeypatch.setattr(R, "review_path_for", lambda ds: d / ("review_%s.md" % ds))
    return d


def _mk(council: Path, date_str: str, text="# 复盘\n"):
    f = council / ("review_%s.md" % date_str)
    f.write_text(text, encoding="utf-8")
    return f


# ---------------------------------------------------------------- 1) 缺失 = 红
def test_missing_review_returns_3(tmp_path, council):
    log = tmp_path / "run.log"
    rc = R.main(["--date", "20261130", "--state", str(tmp_path / "st.json"), "--log", str(log)])
    assert rc == 3
    text = log.read_text(encoding="utf-8")
    assert "当天复盘缺失，可能是复盘生产者未跑" in text
    assert "--allow-missing" in text


def test_bad_date_rejected(tmp_path):
    log = tmp_path / "run.log"
    assert R.main(["--date", "2026-11-30", "--log", str(log),
                   "--state", str(tmp_path / "st.json")]) == 2
    assert R.main(["--date", "20260231", "--log", str(log),
                   "--state", str(tmp_path / "st.json")]) == 2
    assert "参数错误" in log.read_text(encoding="utf-8")


# ------------------------------------------------------ 2) --allow-missing 放行
def test_allow_missing_returns_0(tmp_path, council):
    log = tmp_path / "run.log"
    rc = R.main(["--date", "20261130", "--allow-missing", "--log", str(log),
                 "--state", str(tmp_path / "st.json")])
    assert rc == 0
    text = log.read_text(encoding="utf-8")
    assert "当天复盘缺失" in text and "--allow-missing" in text
    assert "放行" in text


# ------------------------------------------------------------------- 3) 补跑
def test_catchup_uses_newest_unprocessed(tmp_path, council, monkeypatch):
    """当天缺失 → 用最近一份未处理的复盘补跑，并把处理日期记进 state。"""
    _mk(council, "20261127")
    _mk(council, "20261129")
    st = tmp_path / "st.json"
    st.write_text(json.dumps({"last_processed": "20261127"}), encoding="utf-8")
    calls = _wire(monkeypatch, [{"idx": 1, "tid": "D-X", "level": "L1", "approver": "A0",
                                 "approve": True, "dispatch": True}])
    log = tmp_path / "run.log"

    rc = R.main(["--date", "20261130", "--state", str(st), "--log", str(log)])

    assert rc == 0
    text = log.read_text(encoding="utf-8")
    assert "补跑最近未处理复盘（20261129" in text
    mt = [c for c in calls if any("meeting_to_dispatch.py" in str(x) for x in c["cmd"])]
    assert "review_20261129.md" in " ".join(mt[0]["cmd"])
    assert json.loads(st.read_text(encoding="utf-8"))["last_processed"] == "20261129"


def test_no_catchup_when_already_processed(tmp_path, council):
    """最新那份已经处理过 → 不许重跑；当天又缺 → 红。"""
    _mk(council, "20261129")
    st = tmp_path / "st.json"
    st.write_text(json.dumps({"last_processed": "20261129"}), encoding="utf-8")
    log = tmp_path / "run.log"
    assert R.main(["--date", "20261130", "--state", str(st), "--log", str(log)]) == 3
    assert "当天复盘缺失" in log.read_text(encoding="utf-8")


def test_catchup_window_is_bounded(tmp_path, council):
    """超过 7 天的旧复盘不算补跑候选。"""
    _mk(council, "20261120")
    log = tmp_path / "run.log"
    assert R.main(["--date", "20261130", "--state", str(tmp_path / "st.json"),
                   "--log", str(log)]) == 3


# ------------------------------------------------------------- 4) 自检（不补单）
def test_selftest_flags_general_approved_not_dispatched(tmp_path, council, monkeypatch):
    _mk(council, "20261130")
    _wire(monkeypatch,
          [{"idx": 1, "tid": "D-T-001", "level": "L1", "approver": "A0",
            "approve": True, "dispatch": False}],
          [{"tid": "D-T-001", "assignee": "guanyu", "project": "general"}])
    log = tmp_path / "run.log"
    rc = R.main(["--date", "20261130", "--state", str(tmp_path / "st.json"), "--log", str(log)])
    assert rc == 1
    text = log.read_text(encoding="utf-8")
    assert "已批但未建单" in text and "自检失败" in text


def test_selftest_ignores_non_general(tmp_path, council, monkeypatch):
    """非 general 卡停在 approved 是上游项目线闸的预期行为，不算异常。"""
    _mk(council, "20261130")
    _wire(monkeypatch,
          [{"idx": 1, "tid": "D-T-002", "level": "L1", "approver": "A0",
            "approve": True, "dispatch": False}],
          [{"tid": "D-T-002", "assignee": "A0", "project": "portal"}])
    log = tmp_path / "run.log"
    rc = R.main(["--date", "20261130", "--state", str(tmp_path / "st.json"), "--log", str(log)])
    assert rc == 0
    assert "预期行为" in log.read_text(encoding="utf-8")


def test_selftest_ok_when_all_dispatched(tmp_path, council, monkeypatch):
    _mk(council, "20261130")
    _wire(monkeypatch,
          [{"idx": 1, "tid": "D-T-003", "level": "L1", "approver": "A0",
            "approve": True, "dispatch": True}])
    log = tmp_path / "run.log"
    rc = R.main(["--date", "20261130", "--state", str(tmp_path / "st.json"), "--log", str(log)])
    assert rc == 0
    assert "自检通过" in log.read_text(encoding="utf-8")


def test_state_not_recorded_on_failure(tmp_path, council, monkeypatch):
    """自检失败 → 不许记「已处理」，否则明天的补跑永远不会再试这份复盘。"""
    _mk(council, "20261130")
    _wire(monkeypatch,
          [{"idx": 1, "tid": "D-T-004", "level": "L1", "approver": "A0",
            "approve": True, "dispatch": False}],
          [{"tid": "D-T-004", "assignee": "A0", "project": "general"}])
    st = tmp_path / "st.json"
    assert R.main(["--date", "20261130", "--state", str(st),
                   "--log", str(tmp_path / "run.log")]) == 1
    assert not st.exists() or "last_processed" not in json.loads(st.read_text(encoding="utf-8"))


def test_upstream_rc_propagates(tmp_path, council, monkeypatch):
    _mk(council, "20261130")
    _wire(monkeypatch, [], mt_rc=4)
    log = tmp_path / "run.log"
    assert R.main(["--date", "20261130", "--state", str(tmp_path / "st.json"),
                   "--log", str(log)]) == 4
    assert "meeting_to_dispatch rc=4" in log.read_text(encoding="utf-8")


# ------------------------------------------------------------- 5) 归因闸兜底
def test_ensure_agent_env_fills_A0(monkeypatch):
    monkeypatch.delenv("AGENT_NAME", raising=False)
    monkeypatch.delenv("DEVTOOL_AGENT", raising=False)
    note = R.ensure_agent_env()
    assert os.environ["AGENT_NAME"] == "A0"
    assert "补" in note


def test_ensure_agent_env_inherits(monkeypatch):
    monkeypatch.setenv("AGENT_NAME", "GUANYU")
    assert "继承" in R.ensure_agent_env()
    assert os.environ["AGENT_NAME"] == "GUANYU"


def test_ensure_agent_env_uses_devtool_alias(monkeypatch):
    """DEVTOOL_AGENT 也算已给（devtask 两者取其一即可）。"""
    monkeypatch.delenv("AGENT_NAME", raising=False)
    monkeypatch.setenv("DEVTOOL_AGENT", "A0")
    assert "继承" in R.ensure_agent_env()
    assert "AGENT_NAME" not in os.environ


# ------------------------------------------------------------------- 6) dry-run
def test_dry_run_never_applies(tmp_path, council, monkeypatch):
    _mk(council, "20261130")
    calls = _wire(monkeypatch, [])
    log = tmp_path / "run.log"
    assert R.main(["--date", "20261130", "--dry", "--state", str(tmp_path / "st.json"),
                   "--log", str(log)]) == 0
    mt = [c for c in calls if any("meeting_to_dispatch.py" in str(x) for x in c["cmd"])]
    assert mt and "--apply" not in mt[0]["cmd"]
    assert "DRY-RUN 结束" in log.read_text(encoding="utf-8")


def test_review_path_naming():
    p = R.review_path_for("20261130")
    assert p.name == "review_20261130.md"
    assert p.parent.name == "council"
