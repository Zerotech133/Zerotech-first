# -*- coding: utf-8 -*-
"""tools/run_meeting_dispatch_daily.py 的 ④ L3 待署批推送 单测（2026-11-30 t14）。

锁住的判据：
  ① L3 且仍 proposed 的卡 → 推送一次，内容含卡号/摘要(≤80字)/定级理由/会议出处/三动作
  ② 同一张卡连跑两次 → 第二次 0 条（state["notified_l3"] 去重）
  ③ 发送失败 → 只记 `[notify] 失败: <原因>`，函数不抛、不吞掉「下次可重试」
  ④ L1/L2 卡不触发推送（只推 L3）
  ⑤ 已 dispatch/approved 的 L3 不推（只推「待署批」）
  ⑥ 消息里不出现「已批准」「已执行」这类没发生过的断言

飞书一律用注入的 send_fn 替身（绝不在测试里真发）；队列/state/日志全部指向 tmp_path。
"""
from __future__ import annotations

import json
import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import run_meeting_dispatch_daily as M  # noqa: E402

LONG_DESC = ("补 FLOW-LEDGER 类修复的 DOD 判据：提交前必须跑 dry-run 全链路"
             "（读→判重→写形状），rc≠0 不许合入 —— 这段是故意写长用来验证 80 字截断的尾巴")


def make_queue(tmp_path, cards):
    """cards: [(tid, level, status, ...)] → 写一条最小事件流。"""
    q = tmp_path / "q.jsonl"
    rows = []
    for c in cards:
        tid, level = c["tid"], c["level"]
        rows.append({"event": "proposed", "tid": tid, "desc": c.get("desc", "测试卡"),
                     "desc_key": tid, "project": "general", "assignee": c.get("assignee", "ARCH1"),
                     "dept": "", "level": level, "approver": c.get("approver", "老田"),
                     "reasons": c.get("reasons", ["L3·资金/交易"]),
                     "meeting_id": c.get("meeting_id", "REVIEW-20261129"),
                     "ref_task": "", "created_at": "2026-11-30T04:43:44+08:00"})
        for ev in c.get("then", []):
            rows.append(dict(ev, tid=tid, at="2026-11-30T04:58:50+08:00"))
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    return q


def read_log(p):
    return p.read_text(encoding="utf-8") if p.exists() else ""


class Sender:
    def __init__(self, ok=True, detail="feishu_client ok｜message_id=om_test_123", boom=False):
        self.ok, self.detail, self.boom = ok, detail, boom
        self.calls = []

    def __call__(self, text):
        self.calls.append(text)
        if self.boom:
            raise RuntimeError("网络断了")
        return self.ok, self.detail


# ------------------------------------------------------------------ ① 正向
def test_l3_proposed_is_pushed_once(tmp_path):
    q = make_queue(tmp_path, [{"tid": "D-T-001", "level": "L3",
                               "desc": LONG_DESC, "reasons": ["L3·资金/交易"],
                               "meeting_id": "REVIEW-20261129"}])
    logp = tmp_path / "run.log"
    st = {}
    snd = Sender()

    res = M.notify_l3_pending(str(q), st, logp, send_fn=snd)

    assert res == {"pushed": 1, "failed": 0, "total": 1, "tids": ["D-T-001"]}
    assert len(snd.calls) == 1
    msg = snd.calls[0]
    assert "D-T-001" in msg
    assert "L3·资金/交易" in msg
    assert "REVIEW-20261129" in msg
    assert "批准" in msg and "驳回" in msg and "改派" in msg
    # 摘要截断到 80 字（含省略号共 81 字符）
    line = [l for l in msg.splitlines() if "摘要：" in l][0]
    body = line.split("摘要：", 1)[1]
    assert len(body) == M.L3_DESC_LIMIT + 1
    assert body.endswith("…")
    assert "已推送 1 条 L3 待署批" in read_log(logp)
    assert st["notified_l3"]["D-T-001"]["message_id"] == "om_test_123"


def test_message_has_no_false_assertions(tmp_path):
    q = make_queue(tmp_path, [{"tid": "D-T-002", "level": "L3"}])
    snd = Sender()
    M.notify_l3_pending(str(q), {}, tmp_path / "l.log", send_fn=snd)
    msg = snd.calls[0]
    for bad in ("已批准", "已执行", "已完成", "已建单"):
        assert bad not in msg, "通知里不许出现没发生过的断言：%s" % bad
    assert "待署批" in msg


# ------------------------------------------------------------------ ② 去重
def test_second_run_pushes_zero(tmp_path):
    q = make_queue(tmp_path, [{"tid": "D-T-003", "level": "L3"}])
    logp = tmp_path / "run.log"
    st = {}
    snd = Sender()

    first = M.notify_l3_pending(str(q), st, logp, send_fn=snd)
    second = M.notify_l3_pending(str(q), st, logp, send_fn=snd)

    assert first["pushed"] == 1
    assert second == {"pushed": 0, "failed": 0, "total": 0, "tids": []}
    assert len(snd.calls) == 1, "同一张卡不许推第二遍"
    assert "0 条新卡" in read_log(logp)


def test_dedup_survives_state_roundtrip(tmp_path):
    """state 落盘再读回（模拟跨天跑）仍然去重。"""
    q = make_queue(tmp_path, [{"tid": "D-T-004", "level": "L3"}])
    sp = tmp_path / "state.json"
    M.notify_l3_pending(str(q), {}, tmp_path / "l.log", send_fn=Sender())
    st = M.load_state(sp) if sp.exists() else {"notified_l3": {"D-T-004": {"at": "x"}}}
    M.save_state(sp, st)
    again = M.notify_l3_pending(str(q), M.load_state(sp), tmp_path / "l.log", send_fn=Sender())
    assert again["pushed"] == 0


# ------------------------------------------------------------------ ③ 失败不阻塞
def test_send_failure_is_logged_not_raised(tmp_path):
    q = make_queue(tmp_path, [{"tid": "D-T-005", "level": "L3"}])
    logp = tmp_path / "run.log"
    st = {}
    snd = Sender(ok=False, detail="feishu_client: openapi code=99991663；zb_notify: disabled")

    res = M.notify_l3_pending(str(q), st, logp, send_fn=snd)   # 不许抛

    assert (res["pushed"], res["failed"]) == (0, 1)
    logtxt = read_log(logp)
    assert "[notify] 失败:" in logtxt
    assert "99991663" in logtxt
    assert "下次会重试" in logtxt
    assert "notified_l3" not in st or "D-T-005" not in (st.get("notified_l3") or {}), \
        "失败不许记成已推过（否则永远不会重试）"


def test_send_exception_is_swallowed(tmp_path):
    q = make_queue(tmp_path, [{"tid": "D-T-006", "level": "L3"}])
    logp = tmp_path / "run.log"
    res = M.notify_l3_pending(str(q), {}, logp, send_fn=Sender(boom=True))  # 抛异常
    assert res["failed"] == 1
    assert "[notify] 失败:" in read_log(logp)
    assert "网络断了" in read_log(logp)


# ------------------------------------------------------------------ ④ 只推 L3
def test_l1_l2_not_pushed(tmp_path):
    q = make_queue(tmp_path, [
        {"tid": "D-T-101", "level": "L1", "approver": "A0", "reasons": ["L1·部门内"]},
        {"tid": "D-T-102", "level": "L2", "approver": "A0", "reasons": ["L2·owner 不在编制"]},
    ])
    snd = Sender()
    res = M.notify_l3_pending(str(q), {}, tmp_path / "l.log", send_fn=snd)
    assert res["total"] == 0 and snd.calls == []


# ------------------------------------------------------------------ ⑤ 只推「待署批」
def test_l3_already_approved_or_dispatched_not_pushed(tmp_path):
    q = make_queue(tmp_path, [
        {"tid": "D-T-201", "level": "L3", "then": [{"event": "approved", "by": "老田", "why": ""}]},
        {"tid": "D-T-202", "level": "L3",
         "then": [{"event": "approved", "by": "老田", "why": ""},
                  {"event": "dispatched", "by": "dispatch_task/devtask", "ref_task": "D-T-202"}]},
        {"tid": "D-T-203", "level": "L3"},
    ])
    snd = Sender()
    res = M.notify_l3_pending(str(q), {}, tmp_path / "l.log", send_fn=snd)
    assert res["tids"] == ["D-T-203"]
    assert "D-T-201" not in snd.calls[0] and "D-T-202" not in snd.calls[0]


# ------------------------------------------------------------------ 其它
def test_collect_skips_broken_queue_silently(tmp_path):
    """队列不存在 → 不炸，返回空（通知是旁路）。"""
    res = M.collect_l3_pending(str(tmp_path / "nope.jsonl"), {})
    assert res == []


def test_multiple_cards_one_message(tmp_path):
    q = make_queue(tmp_path, [{"tid": "D-T-301", "level": "L3"},
                              {"tid": "D-T-302", "level": "L3"}])
    snd = Sender()
    res = M.notify_l3_pending(str(q), {}, tmp_path / "l.log", send_fn=snd)
    assert res["pushed"] == 2 and len(snd.calls) == 1
    assert "2 张卡" in snd.calls[0]
    assert "D-T-301" in snd.calls[0] and "D-T-302" in snd.calls[0]
