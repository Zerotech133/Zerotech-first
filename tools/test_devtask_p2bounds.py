# -*- coding: utf-8 -*-
"""CMP-1037 P2 参数边界加固回归（沙箱 p2bounds，基线 = 生产 v2 fa77307d）。

覆盖 close/archive 三参数边界（fail-closed，审计留痕字段不静默丢/吞/空）：
  ① 重复 --reason：明确拒绝，不静默后值覆盖前值；
  ② --reason 的值以 -- 开头：明确拒绝，不把下一个选项当说明吞进台账；
  ③ --reason 显式空串/纯空白：明确拒绝，留痕字段不允许空；
  ④ 合法路径不回退：正常 reason 落库、不传 reason 仍可收口、未知参数/缺值仍报错。
"""
import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import devtask  # noqa: E402


def _setup(tmp_path, monkeypatch, tasks=None):
    wt = tmp_path / ".worktrees"
    wt.mkdir()
    tasks_path = wt / "tasks.json"
    tasks_path.write_text(json.dumps(tasks or {"D-1": {"status": "doing", "owner": "x"}},
                                     ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(devtask, "WT_DIR", str(wt))
    monkeypatch.setattr(devtask, "TASKS", str(tasks_path))
    monkeypatch.setattr(devtask, "REPO", str(tmp_path))
    monkeypatch.setenv("AGENT_NAME", "ZHAOYUN")
    return tasks_path


def _read(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- ① 重复 --reason

def test_duplicate_reason_rejected(tmp_path, monkeypatch):
    """同一命令出现两次 --reason：拒收，且报错明确指向重复，而非含糊的未知参数。"""
    _setup(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as ei:
        devtask.cmd_close("D-1", "--reason", "A", "--reason", "B")
    msg = str(ei.value)
    assert "重复" in msg and "--reason" in msg, msg


def test_duplicate_reason_does_not_mutate_ledger(tmp_path, monkeypatch):
    """重复 --reason 被拒后，登记状态不得被改写（不静默丢弃 A 也不落 B）。"""
    tp = _setup(tmp_path, monkeypatch)
    with pytest.raises(SystemExit):
        devtask.cmd_close("D-1", "--reason", "A", "--reason", "B")
    rec = _read(tp)["D-1"]
    assert rec["status"] == "doing"
    assert "close_reason" not in rec


def test_duplicate_reason_disguised_as_value(tmp_path, monkeypatch):
    """`--reason --reason`：第二个 --reason 不是合法值，按重复拒收。"""
    _setup(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as ei:
        devtask.cmd_close("D-1", "--reason", "--reason")
    assert "重复" in str(ei.value)


# ---------------------------------------------------------------- ② -- 前缀值

@pytest.mark.parametrize("badval", ["--dry-run", "--force", "--reason-looking", "--x"])
def test_reason_value_starting_with_dashes_rejected(tmp_path, monkeypatch, badval):
    """--reason 的值以 -- 开头：拒收，报错点名「以 -- 开头」，不吞进台账。"""
    _setup(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as ei:
        devtask.cmd_close("D-1", "--reason", badval)
    msg = str(ei.value)
    assert "开头" in msg and badval in msg, msg


def test_dash_prefix_value_not_written_to_ledger(tmp_path, monkeypatch):
    """选项样值被拒后，登记不得写入 close_reason（旧行为会把 --dry-run 当说明落库）。"""
    tp = _setup(tmp_path, monkeypatch)
    with pytest.raises(SystemExit):
        devtask.cmd_close("D-1", "--reason", "--dry-run")
    rec = _read(tp)["D-1"]
    assert rec["status"] == "doing"
    assert "close_reason" not in rec


def test_single_dash_value_allowed(tmp_path, monkeypatch):
    """只有 `--` 前缀被拒；普通单横线短文本仍可作说明。"""
    tp = _setup(tmp_path, monkeypatch)
    assert devtask.cmd_close("D-1", "--reason", "-ok-") == 0
    assert _read(tp)["D-1"]["close_reason"] == "-ok-"


# ---------------------------------------------------------------- ③ 空 / 空白 reason

@pytest.mark.parametrize("empty", ["", " ", "   ", "\t", "\n  "])
def test_empty_or_blank_reason_rejected(tmp_path, monkeypatch, empty):
    """--reason 显式给空串/纯空白：拒收，报错点名「不能为空」。"""
    _setup(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as ei:
        devtask.cmd_close("D-1", "--reason", empty)
    assert "不能为空" in str(ei.value)


def test_empty_reason_does_not_mutate_ledger(tmp_path, monkeypatch):
    """空 reason 被拒后登记状态不变（旧行为是 rc=0 且静默不写 close_reason）。"""
    tp = _setup(tmp_path, monkeypatch)
    with pytest.raises(SystemExit):
        devtask.cmd_close("D-1", "--reason", "")
    rec = _read(tp)["D-1"]
    assert rec["status"] == "doing"
    assert "close_reason" not in rec


# ---------------------------------------------------------------- ④ 合法路径不回退

def test_valid_reason_still_closes_and_records(tmp_path, monkeypatch):
    """正常 --reason 仍收口并写入 close_reason。"""
    tp = _setup(tmp_path, monkeypatch)
    assert devtask.cmd_close("D-1", "--reason", "正常说明") == 0
    rec = _read(tp)["D-1"]
    assert rec["status"] == "closed"
    assert rec["close_reason"] == "正常说明"


def test_no_reason_still_allowed(tmp_path, monkeypatch):
    """不传 --reason 仍可收口（本次加固只约束“显式给出的 reason”）。"""
    tp = _setup(tmp_path, monkeypatch)
    assert devtask.cmd_close("D-1") == 0
    rec = _read(tp)["D-1"]
    assert rec["status"] == "closed"
    assert "close_reason" not in rec


def test_reason_before_tid_still_works(tmp_path, monkeypatch):
    """--reason 在 TID 前仍能解析（保持既有参数顺序灵活性）。"""
    tp = _setup(tmp_path, monkeypatch)
    assert devtask.cmd_close("--reason", "前置说明", "D-1") == 0
    assert _read(tp)["D-1"]["close_reason"] == "前置说明"


def test_archive_uses_same_bounds(tmp_path, monkeypatch):
    """archive 复用同一解析器：重复/选项样值/空值同样拒收；正常照常归档。"""
    tp = _setup(tmp_path, monkeypatch, {"A-1": {"status": "review"}})
    with pytest.raises(SystemExit):
        devtask.cmd_archive("A-1", "--reason", "--x")
    rec = _read(tp)["A-1"]
    assert rec["status"] == "review"
    assert devtask.cmd_archive("A-1", "--reason", "归档说明") == 0
    assert _read(tp)["A-1"]["status"] == "archived"
    assert _read(tp)["A-1"]["close_reason"] == "归档说明"


def test_unknown_flag_still_rejected(tmp_path, monkeypatch):
    """未知 -- 参数仍报「未知参数」。"""
    _setup(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as ei:
        devtask.cmd_close("D-1", "--force")
    assert "未知参数" in str(ei.value)


def test_missing_reason_value_still_rejected(tmp_path, monkeypatch):
    """--reason 后无值仍报「需要跟说明文字」。"""
    _setup(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as ei:
        devtask.cmd_close("D-1", "--reason")
    assert "需要跟说明文字" in str(ei.value)


def test_extra_positional_still_rejected(tmp_path, monkeypatch):
    """多余位置参数仍明确报错。"""
    _setup(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as ei:
        devtask.cmd_close("D-1", "D-2")
    assert "只接受一个工单号" in str(ei.value)
