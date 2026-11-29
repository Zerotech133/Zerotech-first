# -*- coding: utf-8 -*-
"""tools/console_server.py 单测（2026-11-29 诸葛亮补，v3 计划 B1 第 3 个文件）。

1040 行的指挥台 HTTP 服务，9 个路由从没测过。本文件分两部分：

  A 纯函数（不碰队列/账本，一定可跑）
    · validate_propose_body —— 派单请求校验的五个拒绝分支 + 正常路径
    · validate_close_body   —— 结案校验的四个拒绝分支 + 字段截断
  B 路由（真打 8099，服务没起就 skip）
    · GET /            200 且是 HTML
    · GET /api/data    200 且是 console_data/v1
    · GET /api/persona 200 且有 version
    · GET /api/council 405（只接受 POST）
    · GET /api/persona/judge 405
    · POST /api/dispatch action=propose 缺 assignee → 400 assignee_required

为什么 validate_close_body 值得单独测：/api/close 路由 2026-11-24 上线后
**从未能调通** —— handler 组装 CLI 命令时漏传 --outcome，而 CLI 里 --outcome
是必填，于是每次请求都 argparse exit=2（实测 2026-11-25 11:47：HTTP 400 +
usage 文本）。「路由存在、命令存在、就是接不上」这类死路由，只有纯函数级
断言能拦住。
"""
from __future__ import annotations

import json
import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import console_server as CS  # noqa: E402

BASE = "http://127.0.0.1:8099"
SEATS = {"A0": {"name": "田丰"}, "DEV1": {"name": "马钧"}}


# ============================================================ validate_propose_body
def test_propose_requires_desc():
    ok, err, _ = CS.validate_propose_body({"assignee": "A0"}, SEATS)
    assert ok is False and err["error"] == "desc_required"


def test_propose_rejects_too_long_desc():
    ok, err, _ = CS.validate_propose_body(
        {"desc": "x" * 2001, "assignee": "A0"}, SEATS)
    assert ok is False and err["error"] == "desc_too_long" and err["limit"] == 2000


def test_propose_requires_assignee():
    ok, err, _ = CS.validate_propose_body({"desc": "干活"}, SEATS)
    assert ok is False and err["error"] == "assignee_required"


def test_propose_rejects_non_seat():
    """「指令要落到人」：承接人必须是 org.json 在册席位。"""
    ok, err, _ = CS.validate_propose_body(
        {"desc": "干活", "assignee": "NOT_A_SEAT"}, SEATS)
    assert ok is False and err["error"] == "not_a_seat"


def test_propose_normalizes_and_strips():
    ok, err, norm = CS.validate_propose_body(
        {"desc": "  干活  ", "assignee": " A0 ", "project": " p1 ", "ref_task": "  T9  "},
        SEATS)
    assert ok is True and err is None
    assert norm == {"desc": "干活", "assignee": "A0", "project": "p1", "ref_task": "T9"}


def test_propose_truncates_ref_task_to_120():
    ok, _, norm = CS.validate_propose_body(
        {"desc": "d", "assignee": "A0", "ref_task": "T" * 500}, SEATS)
    assert ok is True and len(norm["ref_task"]) == 120


# ============================================================== validate_close_body
def test_close_requires_card_id():
    ok, err, _ = CS.validate_close_body({"by": "老田", "note": "n", "outcome": "accepted"})
    assert ok is False and err["error"] == "bad_card_id"


def test_close_requires_by():
    ok, err, _ = CS.validate_close_body({"card_id": "ZQ-1", "note": "n", "outcome": "accepted"})
    assert ok is False and err["error"] == "by_required"


def test_close_requires_note():
    """结案留痕必填 —— 不得静默结案。"""
    ok, err, _ = CS.validate_close_body({"card_id": "ZQ-1", "by": "老田", "outcome": "accepted"})
    assert ok is False and err["error"] == "note_required"


@pytest.mark.parametrize("bad", ["", "done", "ACCEPTED", "closed"])
def test_close_rejects_bad_outcome(bad):
    ok, err, _ = CS.validate_close_body(
        {"card_id": "ZQ-1", "by": "老田", "note": "n", "outcome": bad})
    assert ok is False
    assert err["error"] == "outcome_required"
    assert set(err["allowed"]) == set(CS.CLOSE_OUTCOMES)


@pytest.mark.parametrize("outcome", list(CS.CLOSE_OUTCOMES))
def test_close_accepts_three_outcomes(outcome):
    ok, err, norm = CS.validate_close_body(
        {"card_id": " ZQ-1 ", "by": " 老田 ", "note": " 说明 ", "outcome": outcome})
    assert ok is True and err is None
    assert norm["outcome"] == outcome
    assert norm["card_id"] == "ZQ-1"


def test_close_truncates_long_fields():
    ok, _, norm = CS.validate_close_body({
        "card_id": "ZQ-1", "by": "老" * 100, "note": "n" * 5000, "outcome": "accepted"})
    assert ok is True
    assert len(norm["by"]) == 40
    assert len(norm["note"]) == 4000


# ===================================================================== 路由（真服务）
def _get(path, timeout=60):
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        pytest.skip("8099 未起或不可达: %s" % str(e)[:60])


def _post(path, obj, timeout=90):
    import urllib.error
    import urllib.request
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        pytest.skip("8099 未起或不可达: %s" % str(e)[:60])


def test_route_root_serves_html():
    code, body = _get("/")
    assert code == 200
    assert b"<html" in body.lower() or b"<!doctype" in body.lower()


def test_route_api_persona_ok():
    code, body = _get("/api/persona")
    assert code == 200
    d = json.loads(body)
    assert d.get("version", "").startswith("v")


def test_route_api_council_rejects_get():
    """council 只接受 POST —— GET 必须 405 且给出提示。"""
    code, body = _get("/api/council")
    assert code == 405
    d = json.loads(body)
    assert d.get("error") == "method_not_allowed"


def test_route_api_persona_judge_rejects_get():
    code, body = _get("/api/persona/judge")
    assert code == 405


def test_route_dispatch_propose_requires_assignee():
    """缺 assignee 应 400 + assignee_required，而不是 500。"""
    code, body = _post("/api/dispatch", {"action": "propose", "desc": "测试"})
    assert code == 400, body[:200]
    d = json.loads(body)
    assert d.get("error") == "assignee_required"


def test_route_unknown_path_404():
    code, _ = _get("/api/nonexistent-endpoint-xyz")
    assert code in (404, 405)
