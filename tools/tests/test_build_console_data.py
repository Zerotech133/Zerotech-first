# -*- coding: utf-8 -*-
"""tools/build_console_data.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 6 个文件）。

1856 行的指挥台数据聚合器 —— 驾驶舱那 6 张卡的数据全由它产出。它有 6 条历史
修复注释，却一直没有测试文件（干跑扫全仓时排第一：6 条 / 1856 行 / 无测试）。

本文件锁住六类判据：

  1. classify_rc —— 计划任务 LastTaskResult 的七档分类
     （0 / 267011 从未运行 / 267009 正在运行 / 267014 被终止 / 267008 就绪未跑 /
      267008-267015 其他状态码 / 其余真失败）。**把 sched 状态码当真失败会让
      整改清单里一半是误报**。
  2. is_vendor_task / is_zero_bound —— 「非厂商即零界」口径（2026-11-28 二修：
     前缀白名单只认出 190 个、实测 351，改成反向排除法）
  3. owner_kind / _owner_states —— owner 四态（seat / session / unfilled /
     unclaimed）与编制外占比。**「N 席在办」必须同时说明「另有 M 条不在口径内」**，
     2026-11-28 实测 2306 条里 994 条（43.1%）署名是会话/工具身份。
  4. carrier_kind —— 席位载体四档优先级（profile > script > profile_empty > none）
  5. card_sla / _pick_dispatch / days_since —— 时间与反查的边界
  6. build_problems —— 同 target_task + dimension 只留最新一条，附 repeat

所有用例都不碰真账本：要么是纯函数，要么 monkeypatch 掉 io 入口。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

BEIJING = timezone(timedelta(hours=8))
_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import build_console_data as BC  # noqa: E402


# ------------------------------------------------------------------ classify_rc
@pytest.mark.parametrize("rc,expect", [
    (0, "ok"),
    ("0", "ok"),                      # 字符串数字也认
    (267011, "never_run"),
    (267009, "running"),
    (267014, "terminated"),
    (267008, "ready_not_run"),
    (267010, "sched_state"),          # 区间内、非具名
    (267012, "sched_state"),
    (267015, "sched_state"),          # 区间上界（含）
    (267016, "error"),                # 区间外
    (2, "error"),                     # 普通非零退出码
    (1, "error"),
    ("abc", "error"),
    (None, "error"),
])
def test_classify_rc(rc, expect):
    assert BC.classify_rc(rc) == expect


def test_classify_rc_named_codes_take_precedence_over_range():
    """四个具名码都在 267008-267015 区间内，必须先被判成具名而不是 sched_state。"""
    for rc, name in ((267008, "ready_not_run"), (267009, "running"),
                     (267011, "never_run"), (267014, "terminated")):
        assert BC.classify_rc(rc) == name, "%d 应判 %s" % (rc, name)


# ----------------------------------------------------- is_vendor_task / zero_bound
@pytest.mark.parametrize("name,path", [
    ("ScheduledDefrag", "\\Microsoft\\Windows\\Defrag\\"),
    ("OneDrive Standalone Update", "\\Microsoft\\OneDrive\\"),
    ("MicrosoftEdgeUpdateTaskMachineCore", "\\Edge\\"),   # 命中靠路径里的 \edge
    ("SoftLanding", ""),
    ("MemoryDiagnostic", ""),
    ("WindowsActionDialog", ""),
])
def test_is_vendor_task_true(name, path):
    assert BC.is_vendor_task(name, path) is True


@pytest.mark.parametrize("name,path", [
    ("Hermes_Gateway", "\\Hermes\\"),
    ("ZhugeChallengeDaily", ""),
    ("TEngine-DailySync-5F", ""),
])
def test_is_vendor_task_false_for_ours(name, path):
    assert BC.is_vendor_task(name, path) is False


def test_is_vendor_task_case_insensitive():
    assert BC.is_vendor_task("ONEDRIVE", "") is True


def test_is_zero_bound_is_exact_inverse():
    """2026-11-28 二修：改成「非厂商即零界」，所以两者必然互斥且穷尽。"""
    for name, path in [("Hermes_Gateway", "\\Hermes\\"),
                       ("ScheduledDefrag", "\\Microsoft\\Windows\\Defrag\\"),
                       ("ZhugeChallengeDaily", "")]:
        assert BC.is_zero_bound(name, path) != BC.is_vendor_task(name, path)


def test_is_zero_bound_counts_unknown_vendor_as_ours():
    """口径代价：用户自装软件（如 Chrome 更新）会被算成零界 —— 锁住这个已知偏差。"""
    assert BC.is_zero_bound("GoogleUpdateTaskMachineCore", "") is True


# ------------------------------------------------------------------- carrier_kind
@pytest.mark.parametrize("env_ok,script,prodir,expect", [
    (True, True, True, "profile"),        # profile 优先级最高
    (True, False, False, "profile"),
    (False, True, True, "script"),        # 次之
    (False, True, False, "script"),
    (False, False, True, "profile_empty"),  # 目录在但 .env 空
    (False, False, False, "none"),
])
def test_carrier_kind(env_ok, script, prodir, expect):
    assert BC.carrier_kind(env_ok, script, prodir) == expect


# --------------------------------------------------------------------- _abs_link
@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8080/x", "https://example.com/y",
])
def test_abs_link_keeps_absolute(url):
    assert BC._abs_link(url) == url


def test_abs_link_empty():
    assert BC._abs_link("") == ""
    assert BC._abs_link(None) == ""


def test_abs_link_exact_key_gets_origin():
    """已知 key 补 host；用真实映射项断言，不写死 host。"""
    path = next(iter(BC._LINK_ORIGIN))
    origin = BC._LINK_ORIGIN[path]
    assert BC._abs_link(path) == origin + path


def test_abs_link_is_exact_not_prefix():
    """docstring 写「按路径前缀选正确服务」，实现是「去掉 query 后精确匹配」。

    锁住真实行为：`/dev/a/b` **不会**被改写成绝对地址（保持相对 → 点击可能 404）。
    这是文档与代码的差异，不是测试写错；改实现前先看这条断言。
    """
    path = next(iter(BC._LINK_ORIGIN))
    assert BC._abs_link(path + "/a/b") == path + "/a/b"


def test_abs_link_unknown_path_kept_relative():
    """未知路径不猜 host：宁可 404，也不把请求发去错的站点。"""
    assert BC._abs_link("/totally-unknown/path") == "/totally-unknown/path"


def test_abs_link_query_stripped_for_lookup_but_kept_in_result():
    path = next(iter(BC._LINK_ORIGIN))
    origin = BC._LINK_ORIGIN[path]
    got = BC._abs_link(path + "?x=1&y=2")
    assert got == origin + path + "?x=1&y=2"


def test_abs_link_strips_surrounding_space():
    assert BC._abs_link("  http://a/b  ") == "http://a/b"


# --------------------------------------------------------------------- days_since
def test_days_since_iso_with_tz():
    ts = (datetime.now(BEIJING) - timedelta(days=2)).isoformat(timespec="seconds")
    assert 1.9 < BC.days_since(ts) < 2.1


def test_days_since_z_suffix():
    ts = (datetime.now(BEIJING) - timedelta(days=1)).astimezone(timezone.utc)\
        .isoformat().replace("+00:00", "Z")
    assert 0.9 < BC.days_since(ts) < 1.1


def test_days_since_naive_space_format():
    """兼容 "YYYY-MM-DD HH:MM:SS"（无 T）—— 计划任务 LastRunTime 常见形态。"""
    ts = (datetime.now(BEIJING) - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")
    assert 2.9 < BC.days_since(ts) < 3.1


@pytest.mark.parametrize("bad", ["", None, "not-a-date", "2026/11/29"])
def test_days_since_invalid_returns_none(bad):
    assert BC.days_since(bad) is None


# ---------------------------------------------------------------------- card_sla
def _freeze_now(monkeypatch, dt):
    monkeypatch.setattr(BC, "now", lambda: dt)


def test_card_sla_fresh(monkeypatch):
    _freeze_now(monkeypatch, datetime(2026, 11, 29, 12, 0, tzinfo=BEIJING))
    r = BC.card_sla({"severity": "medium", "status": "open",
                     "created_at": "2026-11-28T12:00:00+08:00", "owner": "ZHAOYUN"})
    assert r["sla_days"] == 3
    assert r["overdue"] is False and r["overdue_days"] is None
    assert r["owner"] == "ZHAOYUN" and r["escalate_to"] == "ZHAOYUN"


def test_card_sla_overdue(monkeypatch):
    _freeze_now(monkeypatch, datetime(2026, 11, 29, 12, 0, tzinfo=BEIJING))
    r = BC.card_sla({"severity": "critical", "status": "open",
                     "created_at": "2026-11-27T12:00:00+08:00", "owner": "DEV1"})
    assert r["sla_days"] == 1          # critical 只给 1 天
    assert r["overdue"] is True
    assert r["overdue_days"] > 0.9     # 已过 2 天，超期 1 天


def test_card_sla_closed_never_overdue(monkeypatch):
    _freeze_now(monkeypatch, datetime(2026, 11, 29, 12, 0, tzinfo=BEIJING))
    r = BC.card_sla({"severity": "critical", "status": "closed",
                     "created_at": "2026-11-01T12:00:00+08:00", "owner": "DEV1"})
    assert r["overdue"] is False and r["overdue_days"] is None


def test_card_sla_unowned_escalates_to_A0(monkeypatch):
    _freeze_now(monkeypatch, datetime(2026, 11, 29, 12, 0, tzinfo=BEIJING))
    r = BC.card_sla({"severity": "medium", "status": "open",
                     "created_at": "2026-11-28T12:00:00+08:00"})
    assert r["owner"] == "UNOWNED"
    assert r["escalate_to"] == BC.ESCALATE_TO == "A0"


def test_card_sla_unknown_severity_defaults_to_3():
    r = BC.card_sla({"severity": "weird", "status": "open"})
    assert r["sla_days"] == 3


def test_card_sla_bad_created_at_no_overdue():
    """created_at 解析不出来时不判超期（不能凭空造一个超期）。"""
    r = BC.card_sla({"severity": "medium", "status": "open", "created_at": "垃圾"})
    assert r["overdue"] is False and r["overdue_days"] is None


# ---------------------------------------------------------------- _pick_dispatch
def test_pick_dispatch_by_ref_exact():
    dm = {"by_ref": {"K-1": {"tid": "D-001", "status": "approved"}},
          "by_desc": [("任意前缀", "D-999", "done")]}
    assert BC._pick_dispatch(dm, "K-1", "任意前缀xxxx") == ("D-001", "approved")


def test_pick_dispatch_falls_back_to_desc_prefix():
    """老单没有 ref_task（2026-11-27 的修复点），只能靠 desc 前 40 字兜底。"""
    dm = {"by_ref": {}, "by_desc": [("补全判据 aaa", "D-777", "proposed")]}
    assert BC._pick_dispatch(dm, "K-none", "补全判据 aaa") == ("D-777", "proposed")


def test_pick_dispatch_desc_beyond_40_chars_not_matched():
    """兜底只比前 40 字符 —— 第 41 位起不同不算同一件事。"""
    desc = "x" * 40 + "Y"
    dm = {"by_ref": {}, "by_desc": [("x" * 40 + "Z", "D-1", "done")]}
    got = BC._pick_dispatch(dm, "K", desc)
    # 前 40 字相同 → 仍会命中（这是既有行为：只比前缀，不比全长）
    assert got == ("D-1", "done")


def test_pick_dispatch_no_match():
    assert BC._pick_dispatch({"by_ref": {}, "by_desc": []}, "K", "abc") == ("", "")
    assert BC._pick_dispatch({"by_ref": {}, "by_desc": []}, "K", "") == ("", "")


def test_pick_dispatch_non_dict():
    assert BC._pick_dispatch(None, "K", "abc") == ("", "")


# ----------------------------------------------- owner_kind / normalize_owner
@pytest.fixture
def fake_seats(monkeypatch):
    """替换 org.json 读取入口，让 owner 判定可离线复现。"""
    seats = {
        "ZHAOYUN": {"cn": "赵云", "dept": "指挥部", "post": "治理官", "grade": "E2"},
        "DEV1": {"cn": "马钧", "dept": "研发部", "post": "主工程师", "grade": "E1"},
        "A0": {"cn": "田丰", "dept": "幕府", "post": "参谋长", "grade": "E4"},
        "": {"cn": "", "dept": "", "post": "", "grade": ""},   # 空 key 不该算 seat
    }
    monkeypatch.setattr(BC, "load_seat_map", lambda: seats)
    monkeypatch.setattr(BC, "_owner_alias_map",
                        lambda: {"赵云": "ZHAOYUN", "马钧": "DEV1", "田丰": "A0"})
    return seats


@pytest.mark.parametrize("owner,expect", [
    ("ZHAOYUN", "seat"),
    ("zhaoyun", "seat"),          # 大小写不敏感
    ("DSH-Lead", "session"),
    ("Codex", "session"),
    ("UNOWNED", "unclaimed"),
    ("unknown-agent", "unfilled"),
    ("随便写的", "unfilled"),
])
def test_owner_kind(fake_seats, owner, expect):
    assert BC.owner_kind(owner) == expect


def test_owner_kind_empty_owner_is_seat_if_map_has_empty_key(fake_seats):
    """已知怪行为：第二段（大小写不敏感）只比 key、不再检查 cn。

    假 seat map 里放了个 ``""`` 条目 → ``owner_kind("")`` 返回 ``"seat"``。
    生产上不可达，因为 ``_owner_states`` 先拦了空 owner（计入 unclaimed 后 continue）。
    锁住现状：真要给第二段补 cn 检查，必须先确认没有下游依赖这个返回值。
    """
    assert BC.owner_kind("") == "seat"


def test_owner_kind_empty_owner_unfilled_without_empty_key(monkeypatch):
    """正常 seat map（无空 key）下，空 owner 落到 unfilled。"""
    monkeypatch.setattr(BC, "load_seat_map",
                        lambda: {"ZHAOYUN": {"cn": "赵云", "dept": "", "post": "", "grade": ""}})
    assert BC.owner_kind("") == "unfilled"


@pytest.mark.parametrize("raw,expect", [
    ("ZHAOYUN", "ZHAOYUN"),          # 已是 agent_id
    ("赵云", "ZHAOYUN"),              # 中文名
    ("ARCH1-曹操", "ARCH1"),          # 「ID-中文」取连字符前（曹操不在 map 里则原样 head）
    ("zhaoyun", "ZHAOYUN"),          # 大小写归一
    ("干脆不认识", "干脆不认识"),        # 归不到原值返回，不猜
    ("", ""),
])
def test_normalize_owner(fake_seats, raw, expect):
    got = BC.normalize_owner(raw)
    if raw == "ARCH1-曹操":
        # 曹操不在假 seat map 里 → head=ARCH1 也不在 → 原值返回
        assert got == "ARCH1-曹操"
    else:
        assert got == expect


def test_normalize_owner_head_that_is_seat(fake_seats):
    """「ZHAOYUN-赵云」→ 取 head ZHAOYUN，命中 seat map。"""
    assert BC.normalize_owner("ZHAOYUN-赵云") == "ZHAOYUN"


# ---------------------------------------------------------------- _owner_states
def test_owner_states_counts(fake_seats):
    tasks = {
        "T1": {"owner": "ZHAOYUN"},
        "T2": {"owner": "DEV1"},
        "T3": {"owner": "DSH-Lead"},     # session
        "T4": {"owner": "unknown-agent"},  # unfilled
        "T5": {"owner": ""},               # 空 → unclaimed
        "T6": "not-a-dict",                # 跳过，不计入 total
    }
    r = BC._owner_states(tasks)
    assert r["seat"] == 2
    assert r["session"] == 1
    assert r["unfilled"] == 1
    assert r["unclaimed"] == 1
    assert r["total"] == 5             # T6 不算
    assert r["_ratio"] == round(1 / 5, 4)


def test_owner_states_empty():
    r = BC._owner_states({})
    assert r["total"] == 0 and r["_ratio"] == 0.0


def test_owner_states_ratio_is_session_share(fake_seats):
    """_ratio 是「会话/工具身份占比」—— 用来向用户说明「另有 M 条不在口径内」。"""
    tasks = {"T%d" % i: {"owner": "DSH-Lead"} for i in range(9)}
    tasks["T9"] = {"owner": "ZHAOYUN"}
    r = BC._owner_states(tasks)
    assert r["_ratio"] == 0.9


# ----------------------------------------------------------------- build_problems
def _card(cid, date, questions, status="open", owner="ZHAOYUN"):
    return {"card_id": cid, "date": date, "status": status,
            "created_at": date + "T10:00:00+08:00",
            "sla": {"owner": owner},
            "ref_questions": questions}


def test_build_problems_dedups_same_target_and_dim():
    """同 target_task + dimension 只留最新一条，repeat 累加 ——
    质询卡每天重复问同一任务，逐条展开会把议题聚合淹没（实测某任务被问 48 次）。"""
    cards = [
        _card("ZQ-1", "2026-11-27", [{"q_id": "Q1", "target_task": "T1",
                                      "dimension": "risk", "question": "旧问题"}]),
        _card("ZQ-2", "2026-11-28", [{"q_id": "Q1", "target_task": "T1",
                                      "dimension": "risk", "question": "新问题"}]),
    ]
    rows = BC.build_problems(cards)
    assert len(rows) == 1
    assert rows[0]["repeat"] == 2
    assert rows[0]["detail"] == "新问题"      # 保留最新表述
    assert rows[0]["source"].startswith("质询卡 ZQ-2")


def test_build_problems_different_dim_not_merged():
    cards = [_card("ZQ-1", "2026-11-27", [
        {"q_id": "Q1", "target_task": "T1", "dimension": "risk", "question": "a"},
        {"q_id": "Q2", "target_task": "T1", "dimension": "budget", "question": "b"},
    ])]
    assert len(BC.build_problems(cards)) == 2


def test_build_problems_sorted_by_repeat_then_age():
    cards = [
        _card("ZQ-1", "2026-11-20", [{"q_id": "Q1", "target_task": "T1",
                                      "dimension": "risk", "question": "x"}]),
        _card("ZQ-2", "2026-11-21", [{"q_id": "Q1", "target_task": "T2",
                                      "dimension": "risk", "question": "y"}]),
        _card("ZQ-3", "2026-11-22", [{"q_id": "Q1", "target_task": "T2",
                                      "dimension": "risk", "question": "y"}]),
    ]
    rows = BC.build_problems(cards)
    assert rows[0]["target_task"] == "T2"      # repeat=2 排第一
    assert rows[0]["repeat"] == 2


def test_build_problems_owner_from_tasks_first():
    """tasks 里查得到 owner 时优先用它，其次才用卡的 sla.owner。"""
    cards = [_card("ZQ-1", "2026-11-27", [{"q_id": "Q1", "target_task": "T1",
                                           "dimension": "risk", "question": "x"}]),
             _card("ZQ-2", "2026-11-27", [{"q_id": "Q1", "target_task": "T2",
                                           "dimension": "risk", "question": "y"}])]
    rows = BC.build_problems(cards, tasks={"T1": {"owner": "DEV1"}})
    by_task = {r["target_task"]: r for r in rows}
    assert by_task["T1"]["owner"] == "DEV1"
    assert by_task["T2"]["owner"] == "ZHAOYUN"   # 回落到卡的 sla.owner


def test_build_problems_unowned_fallback():
    cards = [{"card_id": "ZQ-1", "date": "2026-11-27", "status": "open",
              "created_at": "2026-11-27T10:00:00+08:00",
              "ref_questions": [{"q_id": "Q1", "target_task": "T1",
                                 "dimension": "risk", "question": "x"}]}]
    rows = BC.build_problems(cards)
    assert rows[0]["owner"] == "UNOWNED"


def test_build_problems_empty():
    assert BC.build_problems([]) == []


# ------------------------------------------------------------- ledger_liveness
def test_liveness_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(BC, "REPO", str(tmp_path))
    live, note = BC.ledger_liveness("nope.jsonl", 1.0, False)
    assert live == "missing"


def test_liveness_unregistered_rel_gets_poll_only(tmp_path, monkeypatch):
    monkeypatch.setattr(BC, "REPO", str(tmp_path))
    live, note = BC.ledger_liveness("some/unknown.jsonl", 1.0, True)
    assert live == "poll-only"
    assert "未登记" in note


def test_liveness_never_fired_small_and_stale(tmp_path, monkeypatch):
    """文件极小且 ≥3 天未变 → 配了但从未真正写入（这是 2026-11-25 的判据）。"""
    monkeypatch.setattr(BC, "REPO", str(tmp_path))
    rel = next(iter(BC.LIVENESS))
    p = tmp_path / rel.replace("/", os.sep)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{}", encoding="utf-8")           # 2 字节 < 200
    live, note = BC.ledger_liveness(rel, 100.0, True)
    assert live == "never-fired"
    assert "疑从未写入" in note


def test_liveness_registered_rel_keeps_its_kind(tmp_path, monkeypatch):
    monkeypatch.setattr(BC, "REPO", str(tmp_path))
    rel = next(iter(BC.LIVENESS))
    kind_expected, _ = BC.LIVENESS[rel]
    live, _ = BC.ledger_liveness(rel, 1.0, True)
    assert live == kind_expected
