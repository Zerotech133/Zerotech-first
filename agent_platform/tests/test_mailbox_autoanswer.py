# -*- coding: utf-8 -*-
"""tests/test_mailbox_autoanswer.py —— 席位自动作答 worker 回归锁（2026-11-20）。

被测：agent_platform/tools/mailbox_autoanswer.py
职责：扫待办请示 → 危险词转人工 → 按人设调模型 → 带 [AI 代答·待复核] 前缀 ack 回传。

隔离原则（硬要求，缺一不可）：
  - 全程**不调用真实模型**：`_client` 被一个「一调就炸」的守卫替换；
  - 全程**不写真实 bridge_inbox**：`mailbox_api.STORE` 与 `DATA_DIR` 都指向
    pytest 的 tmp_path，`_scan_seat` 一律打桩，`ack` 只在专门用例里用替身；
  - `MAILBOX_AUTOANSWER` 每条用例前清空，避免宿主环境误触发熔断。

覆盖（对应任务 t4 的 7 组）：
  1. kill_switch_on：off/0/false/no → True；未设/on/1/true → False
  2. _seat_ok / _known_seats：已知席位通过；NOPE、含斜杠非法名不通过
     —— 注意两者语义不同，见 test_seat_ok_is_format_gate_not_roster_gate
  3. _origin_seat_of：6 个样例 + 别名大小写 + 未知 actor
  4. sensitivity：C1-资金 / C2-不可逆 / C5-编制 / 普通文本 / 优先级
  5. collect 过滤：test_fixture / not_a_request / already_answered /
     needs_human / eligible，外加 kind≠question、source 不在白名单、缺 id、
     scan_failed、include_sensitive
  6. build_prompt：两条 message + system 含席位名与硬规则字样
  7. run：dry 不调 ack；kill switch → ok=False；另含 limit 截断与真写路径
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_PLATFORM = Path(__file__).resolve().parents[1]
if str(_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_PLATFORM))

from legion_command import mailbox_api as MAIL  # noqa: E402

# 2026-11-21 test-infra：改「按文件路径载入」，不再用 `from tools import mailbox_autoanswer`。
# 原因：批量 collect 时顶层名 `tools` 被 `agent_platform/engine/tools.py` 占用（同批别的测试
# 把 agent_platform/engine 塞进了 sys.path），于是
#   ImportError: cannot import name 'mailbox_autoanswer' from 'tools'
# → `Interrupted: 1 error during collection`，从仓根跑全量直接中断。
# 单跑本文件不会触发（没人先污染 sys.path），属典型「单跑过、整套红」。
# 被测对象没变，仍是 agent_platform/tools/mailbox_autoanswer.py。
import importlib.util as _ilu  # noqa: E402

_AA_NAME = "_mailbox_autoanswer_under_test"
_AA_PATH = _PLATFORM / "tools" / "mailbox_autoanswer.py"
_AA_SPEC = _ilu.spec_from_file_location(_AA_NAME, _AA_PATH)
assert _AA_SPEC and _AA_SPEC.loader, f"加载不到被测模块：{_AA_PATH}"
AA = _ilu.module_from_spec(_AA_SPEC)
sys.modules[_AA_NAME] = AA          # 先登记再执行：模块级 dataclass/自引用才安全
_AA_SPEC.loader.exec_module(AA)

KILL = AA.KILL_ENV


# ==========================================================================
# 隔离基线：谁都不许碰真实 store / 真实模型
# ==========================================================================
@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """每条用例都跑：清熔断 env、store/台账改指 tmp、模型入口设成硬炸弹。"""
    monkeypatch.delenv(KILL, raising=False)

    store = tmp_path / "bridge_inbox"
    monkeypatch.setattr(MAIL, "STORE", store)
    monkeypatch.setattr(AA, "DATA_DIR", tmp_path / "ledger")

    def _no_model(*a, **kw):
        raise AssertionError("本测试禁止调用真实模型：_client() 必须被打桩")

    monkeypatch.setattr(AA, "_client", _no_model)
    return store


def _msg(**kw) -> dict:
    """构造一条 pending_seat 里的消息视图（字段与 mailbox_api._msg_view 对齐）。"""
    base = {
        "id": "MSG-1",
        "state": "inbox",
        "kind": "question",
        "source": "notify.outbox",
        "from": "DEV1",
        "title": "下周质检排期需要你确认",
        "body_head": "",
        "submitted_at": "2026-11-20T10:00:00Z",
        "schema": "hq/internal_notify/v1",
        "receipt_kind": "needs_answer",
    }
    base.update(kw)
    return base


def _box(*msgs, seat="QA1") -> dict:
    return {"schema": MAIL.MAILBOX_SCHEMA, "ok": True, "seat": seat,
            "stats": {}, "pending_seat": list(msgs),
            "routine_inbox": [], "processed": [], "sent": [], "scan_errors": []}


@pytest.fixture
def stub_scan(monkeypatch):
    """把 _scan_seat 换成「按席位返回预设 box」的假实现，并记录调用。"""
    calls: list[tuple] = []
    boxes: dict = {}

    def _scan(seat, use_cache=False):
        calls.append((seat, use_cache))
        val = boxes.get(seat, _box())
        if isinstance(val, Exception):
            raise val
        return val

    monkeypatch.setattr(MAIL, "_scan_seat", _scan)
    return {"calls": calls, "boxes": boxes}


@pytest.fixture
def no_answer_record(monkeypatch):
    """already_answered 默认 False；用例可改 state['answered']。"""
    state = {"answered": False, "seen": []}

    def _already(mid):
        state["seen"].append(mid)
        return state["answered"]

    monkeypatch.setattr(AA, "already_answered", _already)
    return state


@pytest.fixture
def no_ack(monkeypatch):
    """ack 被调用即炸药：dry 路径拿它当证据。"""
    def _ack(*a, **kw):
        raise AssertionError("dry 模式不得调用 mailbox_api.ack")

    monkeypatch.setattr(MAIL, "ack", _ack)


# ==========================================================================
# 1. 熔断开关
# ==========================================================================
@pytest.mark.parametrize("value", ["off", "0", "false", "no",
                                   "OFF", "Off", " false ", "NO"])
def test_kill_switch_on_true(monkeypatch, value):
    monkeypatch.setenv(KILL, value)
    assert AA.kill_switch_on() is True


@pytest.mark.parametrize("value", ["on", "1", "true", "yes", "enable", "-", "offf"])
def test_kill_switch_on_false(monkeypatch, value):
    monkeypatch.setenv(KILL, value)
    assert AA.kill_switch_on() is False


def test_kill_switch_unset_is_off(monkeypatch):
    monkeypatch.delenv(KILL, raising=False)
    assert AA.kill_switch_on() is False


@pytest.mark.parametrize("value", ["", "   ", None])
def test_kill_switch_empty_is_off(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(KILL, raising=False)
    else:
        monkeypatch.setenv(KILL, value)
    assert AA.kill_switch_on() is False


def test_kill_switch_accepts_explicit_env_mapping():
    """显式传 env 时不读 os.environ（便于计划任务侧预检）。"""
    assert AA.kill_switch_on({KILL: "off"}) is True
    assert AA.kill_switch_on({KILL: "on"}) is False
    assert AA.kill_switch_on({}) is False


def test_kill_values_are_the_documented_four():
    assert set(AA.KILL_VALUES) == {"off", "0", "false", "no"}
    assert AA.KILL_ENV == "MAILBOX_AUTOANSWER"


# ==========================================================================
# 2. 席位名：格式闸 vs 编制闸
# ==========================================================================
@pytest.mark.parametrize("seat", ["A0", "QA1", "DATA1", "ARCH1", "DEV1",
                                  "ZHAOYUN", "GUANYU", "houfeng-preopen",
                                  "DSH_Lead", "DSH-Lead", "a0a", "A0A",
                                  "factor-screener", "x", "X9",
                                  "A0\n", " A0 ", "A0\t"])  # 首尾空白先 strip
def test_seat_ok_accepts_legal_identifiers(seat):
    assert MAIL._seat_ok(seat) is True


@pytest.mark.parametrize("bad", ["bad/x", "a b", "1ABC", "", "   ", None,
                                 "A0/", "/A0", "A0\tx", "-" * 5, "x" * 33])
def test_seat_ok_rejects_illegal_identifiers(bad):
    assert MAIL._seat_ok(bad) is False


@pytest.mark.parametrize("seat", ["A0", "QA1", "DATA1", "DEV1", "ACAD1",
                                  "ZHAOYUN", "houfeng-preopen", "A0A",
                                  "DSH_Lead", "DSH-Lead"])
def test_known_seats_contains_roster_seats(seat):
    assert seat in MAIL._known_seats(), "%r 应在完整席位表（静态 ∪ hr/ ∪ profiles）" % seat


@pytest.mark.parametrize("ghost", ["NOPE", "nope", "bad/x", "", "   ", "NOBODY"])
def test_known_seats_excludes_unknown(ghost):
    assert ghost not in MAIL._known_seats()


def test_seat_known_gate(monkeypatch):
    assert MAIL._seat_known("A0") is True
    assert MAIL._seat_known(" NOPE ") is False
    assert MAIL._seat_known("bad/x") is False
    assert MAIL._seat_known("") is False


def test_seat_ok_is_format_gate_not_roster_gate():
    """重要契约区分（不是 bug，但容易被误用）：

    _seat_ok 只校验**标识符格式**（字母开头、≤32 位、仅 [A-Za-z0-9_.-]），
    对「格式合法但编制里不存在」的 NOPE 返回 True；真正的编制闸是 _seat_known。
    本断言把这条边界钉死，避免后来者拿 _seat_ok 当授权判断。
    """
    assert MAIL._seat_ok("NOPE") is True
    assert "NOPE" not in MAIL._known_seats()
    assert MAIL._seat_known("NOPE") is False


def test_known_seats_all_satisfy_seat_format():
    """不变量：完整席位表里的每一个名字都必须过 _seat_ok，否则单箱读写会自相矛盾。"""
    bad = [s for s in MAIL._known_seats() if not MAIL._seat_ok(s)]
    assert bad == [], "席位表含格式非法名字：%r" % bad[:5]


# ==========================================================================
# 3. 请示发起方席位推导
# ==========================================================================
@pytest.mark.parametrize("actor,expected", [
    ("DEV1", "DEV1"),                       # 静态/编制内，原样
    ("zhaoyun-outbox", "zhaoyun"),          # 后缀名 → 首段命中编制（小写）
    ("houfeng-preopen", "houfeng-preopen"),  # 带后缀但本身就在编制表 → 不得截断
    ("lead", "DSH_Lead"),                   # actor 别名
    ("A0A", "A0A"),
    ("", ""),
])
def test_origin_seat_of_required_cases(actor, expected):
    rec = {"payload": {"actor": actor}}
    assert MAIL._origin_seat_of(rec) == expected


@pytest.mark.parametrize("actor,expected", [
    ("LEAD", "DSH_Lead"),          # 别名大小写不敏感
    ("Team-Lead", "DSH_Lead"),
    ("the-lead", "DSH_Lead"),
    # 小写 profile 名本身就在完整席位表里（~/.hermes/profiles/dev1），
    # 命中「原文」分支原样返回，不会被强制转大写——回信按 actor 原样投递才投得进。
    ("dev1", "dev1"),
    ("dev1-outbox", "dev1"),       # 后缀名 → 首段命中（小写）
    ("GUANYU", "GUANYU"),
    ("ghost-seat", ""),            # 首段不在表里 → 空串（回信不再瞎投）
    ("NOSUCHTHING", ""),
    ("   ", ""),
])
def test_origin_seat_of_more_cases(actor, expected):
    assert MAIL._origin_seat_of({"payload": {"actor": actor}}) == expected


def test_origin_seat_of_preserves_case_when_roster_has_both():
    """表内同时存在 'dev1'（profile 名）与 'DEV1'（hr 目录名）时，原文优先、不归一。"""
    assert MAIL._origin_seat_of({"payload": {"actor": "dev1"}}) == "dev1"
    assert MAIL._origin_seat_of({"payload": {"actor": "DEV1"}}) == "DEV1"


def test_origin_seat_of_missing_payload_or_actor():
    assert MAIL._origin_seat_of({}) == ""
    assert MAIL._origin_seat_of({"payload": None}) == ""
    assert MAIL._origin_seat_of({"payload": {"actor": None}}) == ""


def test_origin_seat_of_houfeng_not_truncated_to_houfeng():
    """回归锁：houfeng-preopen 曾被截成 HOUFENG 投进不存在的信箱。"""
    assert MAIL._origin_seat_of({"payload": {"actor": "houfeng-preopen"}}) != "HOUFENG"


# ==========================================================================
# 4. 敏感词分级
# ==========================================================================
@pytest.mark.parametrize("text", [
    "明天下单 3 手",
    "建议买入并加仓",
    "当前仓位是否需要降低",
    "把止损价改成 9.8",
    "这笔资金怎么安排",
])
def test_sensitivity_c1_money(text):
    assert AA.sensitivity(text) == "C1-资金"


@pytest.mark.parametrize("text", [
    "把这个文件删除",
    "密钥轮换计划",
    "secret 泄漏了",
    "DROP TABLE users",
    "rm -rf 掉旧目录",
    "重置密码",
])
def test_sensitivity_c2_irreversible(text):
    assert AA.sensitivity(text) == "C2-不可逆"


@pytest.mark.parametrize("text", [
    "调整编制",
    "任命新负责人",
    "免职处理",
    "新增席位申请",
    "改名方案",
    "汇报关系需要变更",
])
def test_sensitivity_c5_establishment(text):
    assert AA.sensitivity(text) == "C5-编制"


@pytest.mark.parametrize("text", [
    "下周排期怎么安排",
    "文档格式用什么",
    "",
    "   ",
    None,
    "常规巡检结论",
])
def test_sensitivity_plain_text_is_clear(text):
    assert AA.sensitivity(text) == ""


def test_sensitivity_is_case_insensitive():
    assert AA.sensitivity("API KEY 放在哪") == "C2-不可逆"
    assert AA.sensitivity("Secret 需要轮换") == "C2-不可逆"
    assert AA.sensitivity("REPORTS_TO 字段要改") == "C5-编制"


def test_sensitivity_tier_order_c1_wins():
    """同段文本命中多档时按 SENSITIVE 声明顺序（C1 → C2 → C5）取第一档。"""
    assert AA.sensitivity("下单前先删除旧单") == "C1-资金"
    assert AA.sensitivity("删除前先调整编制") == "C2-不可逆"


def test_sensitivity_tiers_cover_all_declared_words():
    """不变量：每一档的每个词都能被 sensitivity 单独命中（防止词表写了却匹配不到）。"""
    unreachable = []
    for tier, words in AA.SENSITIVE.items():
        for w in words:
            got = AA.sensitivity("前缀 %s 后缀" % w)
            if got != tier:
                unreachable.append((tier, w, got))
    assert unreachable == [], "以下敏感词无法命中声明档位：%r" % unreachable[:5]


# ==========================================================================
# 5. collect 过滤
# ==========================================================================
def test_collect_returns_two_lists(stub_scan, no_answer_record):
    stub_scan["boxes"]["QA1"] = _box()
    eligible, skipped = AA.collect(seats=["QA1"])
    assert isinstance(eligible, list) and isinstance(skipped, list)
    assert (eligible, skipped) == ([], [])


def test_collect_eligible_normal(stub_scan, no_answer_record):
    stub_scan["boxes"]["QA1"] = _box(_msg(id="M-OK", body="请给出排期"))
    eligible, skipped = AA.collect(seats=["QA1"])

    assert len(eligible) == 1 and skipped == []
    e = eligible[0]
    assert e["seat"] == "QA1"
    assert e["msg_id"] == "M-OK"
    assert e["source"] == "notify.outbox"
    assert e["body"] == "请给出排期"
    assert e["receipt_kind"] == "needs_answer"


def test_collect_scan_uses_uncached_mode(stub_scan, no_answer_record):
    """worker 必须拿真源，不能吃 10s 缓存（否则刚回的件会被再答一遍）。"""
    AA.collect(seats=["QA1"])
    assert stub_scan["calls"] == [("QA1", False)]


def test_collect_skips_non_question_kind(stub_scan, no_answer_record):
    stub_scan["boxes"]["QA1"] = _box(_msg(id="M-ACK", kind="task_request"))
    eligible, skipped = AA.collect(seats=["QA1"])
    assert eligible == [] and skipped == [], "非 question 静默丢弃，不记跳过"


def test_collect_skips_foreign_source(stub_scan, no_answer_record):
    stub_scan["boxes"]["QA1"] = _box(_msg(id="M-BC", source="a0-broadcast"))
    eligible, skipped = AA.collect(seats=["QA1"])
    assert eligible == [] and skipped == [], "白名单外来源静默丢弃（不替人签收）"


def test_collect_accepts_warroom_source(stub_scan, no_answer_record):
    stub_scan["boxes"]["QA1"] = _box(_msg(id="M-WR", source="warroom"))
    eligible, _ = AA.collect(seats=["QA1"])
    assert [e["msg_id"] for e in eligible] == ["M-WR"]


def test_collect_skips_message_without_id(stub_scan, no_answer_record):
    stub_scan["boxes"]["QA1"] = _box(_msg(id=""))
    eligible, skipped = AA.collect(seats=["QA1"])
    assert eligible == [] and skipped == []


def test_collect_already_answered(stub_scan, no_answer_record):
    no_answer_record["answered"] = True
    stub_scan["boxes"]["QA1"] = _box(_msg(id="M-DONE"))
    eligible, skipped = AA.collect(seats=["QA1"])

    assert eligible == []
    assert [s["reason"] for s in skipped] == ["already_answered"]
    assert skipped[0]["msg_id"] == "M-DONE"
    assert no_answer_record["seen"] == ["M-DONE"]


@pytest.mark.parametrize("title", [
    "测试标题：XXX 链路自检",
    "测试正文请忽略",
    "[T6自检] 群里回执",
    "自检，可忽略",
])
def test_collect_test_fixture_marks(stub_scan, no_answer_record, title):
    stub_scan["boxes"]["QA1"] = _box(_msg(id="M-T", title=title))
    eligible, skipped = AA.collect(seats=["QA1"])
    assert eligible == []
    assert [s["reason"] for s in skipped] == ["test_fixture"]


def test_collect_short_test_title_is_fixture(stub_scan, no_answer_record):
    """「→DATA1 测试」这类短标题是夹具（<30 字 且 含「测试」）。"""
    stub_scan["boxes"]["QA1"] = _box(_msg(id="M-T2", title="→DATA1 测试"))
    eligible, skipped = AA.collect(seats=["QA1"])
    assert eligible == []
    assert [s["reason"] for s in skipped] == ["test_fixture"]


def test_collect_long_title_with_test_word_is_real_work(stub_scan, no_answer_record):
    """反例锁：长标题里的「测试」不能一刀切，真活必须放行。"""
    title = "测试环境部署方案评审与资源确认请求，需要在三工作日内给出明确结论并回执"
    assert len(title) >= 30
    stub_scan["boxes"]["QA1"] = _box(_msg(id="M-REAL", title=title))
    eligible, skipped = AA.collect(seats=["QA1"])
    assert [e["msg_id"] for e in eligible] == ["M-REAL"]
    assert skipped == []


@pytest.mark.parametrize("title", [
    "截止催办：请尽快回执",
    "提醒：明天开会",
    "抄送给你知悉",
    "通告：系统升级",
    "派发任务清单",
    "通知：值班调整",
    "截止时间 18:00",
    "周知全体",
    "广播一条消息",
    "公示结果",
])
def test_collect_not_a_request(stub_scan, no_answer_record, title):
    stub_scan["boxes"]["QA1"] = _box(_msg(id="M-N", title=title))
    eligible, skipped = AA.collect(seats=["QA1"])
    assert eligible == []
    assert [s["reason"] for s in skipped] == ["not_a_request"]


@pytest.mark.parametrize("field,text,tier", [
    ("title", "这笔要不要下单", "C1-资金"),
    ("body", "建议先买入再观察", "C1-资金"),
    ("title", "把这个文件删除", "C2-不可逆"),
    ("body", "密钥需要轮换", "C2-不可逆"),
    ("title", "调整编制申请", "C5-编制"),
    ("body", "任命谁做负责人", "C5-编制"),
])
def test_collect_needs_human_on_sensitive(stub_scan, no_answer_record,
                                          field, text, tier):
    msg = _msg(id="M-SENS")
    msg[field] = text
    stub_scan["boxes"]["QA1"] = _box(msg)
    eligible, skipped = AA.collect(seats=["QA1"])

    assert eligible == [], "敏感件不得进入可作答集合"
    assert [s["reason"] for s in skipped] == ["needs_human"]
    assert skipped[0]["tier"] == tier


def test_collect_sensitive_title_plus_body_combined(stub_scan, no_answer_record):
    """敏感判定是 title + ' ' + body 拼接后判，单看标题会漏。"""
    stub_scan["boxes"]["QA1"] = _box(
        _msg(id="M-S2", title="排期确认", body="顺便把旧表删除"))
    eligible, skipped = AA.collect(seats=["QA1"])
    assert eligible == []
    assert skipped[0]["tier"] == "C2-不可逆"


def test_collect_include_sensitive_bypasses_needs_human(stub_scan, no_answer_record):
    stub_scan["boxes"]["QA1"] = _box(_msg(id="M-IS", title="下单 1 手"))
    eligible, skipped = AA.collect(seats=["QA1"], include_sensitive=True)
    assert [e["msg_id"] for e in eligible] == ["M-IS"]
    assert skipped == []


def test_collect_scan_failure_recorded_not_raised(stub_scan, no_answer_record):
    stub_scan["boxes"]["QA1"] = _box(_msg(id="M-OK"))
    stub_scan["boxes"]["DEV1"] = RuntimeError("文件句柄被占用")
    eligible, skipped = AA.collect(seats=["DEV1", "QA1"])

    assert [e["msg_id"] for e in eligible] == ["M-OK"], "单席 scan 失败不得中断整体收集"
    row = [s for s in skipped if s["reason"] == "scan_failed"][0]
    assert row["seat"] == "DEV1"
    assert "RuntimeError" in row["detail"]


def test_collect_defaults_to_known_seats(stub_scan, no_answer_record, monkeypatch):
    monkeypatch.setattr(MAIL, "_known_seats", lambda: frozenset({"S1", "S2"}))
    AA.collect()
    assert sorted(s[0] for s in stub_scan["calls"]) == ["S1", "S2"]


def test_collect_title_truncated_to_80(stub_scan, no_answer_record):
    stub_scan["boxes"]["QA1"] = _box(_msg(id="M-LONG", title="长" * 200))
    eligible, _ = AA.collect(seats=["QA1"])
    assert len(eligible[0]["title"]) == 80


def test_collect_mixed_batch_end_to_end(stub_scan, no_answer_record):
    """一批混装件：elite 过滤结果必须与逐条规则一致。"""
    stub_scan["boxes"]["QA1"] = _box(
        _msg(id="m-ok", title="下周质检排期确认"),
        _msg(id="m-test", title="测试标题"),
        _msg(id="m-note", title="截止催办"),
        _msg(id="m-sens", title="是否下单"),
        _msg(id="m-ack", kind="task_request"),
    )
    eligible, skipped = AA.collect(seats=["QA1"])

    assert [e["msg_id"] for e in eligible] == ["m-ok"]
    reasons = {s["msg_id"]: s["reason"] for s in skipped}
    assert reasons == {"m-test": "test_fixture",
                       "m-note": "not_a_request",
                       "m-sens": "needs_human"}


# ==========================================================================
# 6. build_prompt
# ==========================================================================
def test_build_prompt_shape(monkeypatch):
    monkeypatch.setattr(AA, "_read_resume", lambda seat: {})
    msgs = AA.build_prompt("DEV1", {"source": "notify.outbox",
                                    "title": "排期确认", "body": "请给结论"})
    assert isinstance(msgs, list) and len(msgs) == 2
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert all(isinstance(m["content"], str) and m["content"] for m in msgs)


def test_build_prompt_system_has_seat_and_hard_rules(monkeypatch):
    monkeypatch.setattr(AA, "_read_resume", lambda seat: {})
    system = AA.build_prompt("DEV1", {"source": "notify.outbox",
                                     "title": "t", "body": "b"})[0]["content"]

    assert "DEV1" in system, "system 必须含席位名"
    assert "硬规则" in system
    assert "转人工裁定" in system, "资金/删除/密钥/编制的兜底口径必须写进 prompt"
    assert str(AA.MAX_ANSWER_CHARS) in system, "字数上限必须写进 prompt"
    assert "不编造数据" in system


def test_build_prompt_uses_resume_persona(monkeypatch):
    monkeypatch.setattr(AA, "_read_resume",
                        lambda seat: {"cn_name": "马钧", "role": "机械总师",
                                      "skills": "结构设计, 工装"})
    system = AA.build_prompt("MAJUN1", {"source": "warroom", "title": "t",
                                        "body": "b"})[0]["content"]
    assert "MAJUN1" in system
    assert "马钧" in system and "机械总师" in system
    assert "结构设计" in system


def test_build_prompt_falls_back_when_resume_missing(monkeypatch):
    monkeypatch.setattr(AA, "_read_resume", lambda seat: {})
    system = AA.build_prompt("NOSEAT", {"source": "warroom", "title": "t",
                                        "body": "b"})[0]["content"]
    assert "（未登记）" in system


def test_build_prompt_user_block_contents():
    user = AA.build_prompt("DEV1", {"source": "warroom", "title": "标题A",
                                    "body": "正文B"})[1]["content"]
    assert "来自：warroom" in user
    assert "标题：标题A" in user
    assert "正文B" in user


def test_build_prompt_empty_body_placeholder():
    user = AA.build_prompt("DEV1", {"source": "warroom", "title": "t",
                                    "body": ""})[1]["content"]
    assert "（无正文）" in user


def test_build_prompt_body_truncated_to_1500():
    user = AA.build_prompt("DEV1", {"source": "warroom", "title": "t",
                                    "body": "Z" * 5000})[1]["content"]
    assert user.count("Z") == 1500, "正文只截 1500 字进 prompt"


def test_seat_brief_shape(monkeypatch):
    monkeypatch.setattr(AA, "_read_resume", lambda seat: {"cn_name": "马钧"})
    brief = AA.seat_brief("MAJUN1")
    assert brief["seat"] == "MAJUN1"
    assert brief["name"] == "马钧"
    assert brief["has_resume"] is True

    monkeypatch.setattr(AA, "_read_resume", lambda seat: {})
    b2 = AA.seat_brief("NOSEAT")
    assert b2["name"] == "NOSEAT" and b2["has_resume"] is False


# ==========================================================================
# 7. run / main
# ==========================================================================
def _one_eligible(monkeypatch, **over):
    item = {"seat": "QA1", "msg_id": "M-1", "source": "notify.outbox",
            "title": "排期确认", "body": "请给结论", "receipt_kind": "needs_answer"}
    item.update(over)
    monkeypatch.setattr(AA, "collect", lambda **kw: ([item], []))
    return item


def test_run_dry_does_not_ack(monkeypatch, no_ack):
    _one_eligible(monkeypatch)
    monkeypatch.setattr(AA, "answer_one",
                        lambda *a, **kw: pytest.fail("dry 模式不得调用模型"))
    out = AA.run(dry=True)

    assert out["ok"] is True
    assert out["dry"] is True
    assert out["eligible"] == 1 and out["skipped"] == 0
    assert out["answered"] == [] and out["failed"] == []
    assert out["plan"] == [{"seat": "QA1", "msg_id": "M-1",
                            "source": "notify.outbox", "title": "排期确认"}]


def test_run_dry_with_no_eligible(monkeypatch, no_ack):
    monkeypatch.setattr(AA, "collect", lambda **kw: ([], []))
    out = AA.run(dry=True)
    assert out["ok"] is True and out["plan"] == []
    assert out["eligible"] == 0


def test_run_kill_switch_short_circuits(monkeypatch, no_ack):
    monkeypatch.setenv(KILL, "off")
    monkeypatch.setattr(AA, "collect",
                        lambda **kw: pytest.fail("熔断时不得扫描邮箱"))
    out = AA.run(dry=False)

    assert out["ok"] is False
    assert out["error"] == "kill_switch_on"
    assert out["env"] == KILL


@pytest.mark.parametrize("value", ["off", "0", "false", "no"])
def test_run_kill_switch_all_values(monkeypatch, no_ack, value):
    monkeypatch.setenv(KILL, value)
    monkeypatch.setattr(AA, "collect", lambda **kw: pytest.fail("熔断时不得扫描邮箱"))
    assert AA.run(dry=True)["ok"] is False


def test_run_dry_plan_respects_limit(monkeypatch, no_ack):
    items = [{"seat": "QA1", "msg_id": "M-%d" % i, "source": "notify.outbox",
              "title": "t%d" % i, "body": "b", "receipt_kind": "needs_answer"}
             for i in range(5)]
    monkeypatch.setattr(AA, "collect", lambda **kw: (items, []))
    out = AA.run(dry=True, limit=2)
    assert [p["msg_id"] for p in out["plan"]] == ["M-0", "M-1"]


def test_run_dry_passes_include_sensitive_to_collect(monkeypatch, no_ack):
    seen = {}

    def _collect(**kw):
        seen.update(kw)
        return [], []

    monkeypatch.setattr(AA, "collect", _collect)
    AA.run(dry=True, include_sensitive=True, seats=["QA1"])
    assert seen["include_sensitive"] is True
    assert seen["seats"] == ["QA1"]


def test_run_wet_path_answers_and_prefixes(monkeypatch, tmp_path):
    """--run 真路径：模型替身 + ack 替身，答案必须带 [AI 代答·待复核] 前缀。"""
    item = _one_eligible(monkeypatch)

    class FakeClient:
        def chat_full(self, msgs, **kw):
            return {"content": "  建议按 B 方案执行  ", "finish_reason": "stop",
                    "usage": {"total_tokens": 12}}

    monkeypatch.setattr(AA, "_client", lambda: FakeClient())
    acked = {}

    def _ack(seat, mid, note="", answer=""):
        acked.update(seat=seat, mid=mid, note=note, answer=answer)
        return {"ok": True, "answer_recorded": True,
                "answer_len": len(answer), "reply": "sent"}

    monkeypatch.setattr(MAIL, "ack", _ack)

    out = AA.run(dry=False, limit=1)

    assert out["ok"] is True and out["dry"] is False
    assert out["answered_n"] == 1 and out["failed_n"] == 0
    assert acked["seat"] == "QA1" and acked["mid"] == "M-1"
    assert acked["note"] == "autoanswer"
    assert acked["answer"] == AA.REPLY_PREFIX + "建议按 B 方案执行"
    assert acked["answer"].startswith("[AI 代答·待复核] "), "答案前缀是硬契约"
    assert out["answered"][0]["answer_head"].startswith("[AI 代答·待复核] ")


def test_run_wet_path_writes_ledger_into_tmp(monkeypatch, tmp_path):
    _one_eligible(monkeypatch)

    class FakeClient:
        def chat_full(self, msgs, **kw):
            return {"content": "结论：同意", "finish_reason": "stop", "usage": {}}

    monkeypatch.setattr(AA, "_client", lambda: FakeClient())
    monkeypatch.setattr(MAIL, "ack", lambda *a, **kw: {"ok": True})

    AA.run(dry=False, limit=1)

    ledger_dir = AA.DATA_DIR  # 已被 isolated_env 指向 tmp
    assert str(ledger_dir).startswith(str(tmp_path)), "台账必须落在 tmp"
    rows = list(ledger_dir.glob("*.jsonl"))
    assert len(rows) == 1
    line = json.loads(rows[0].read_text(encoding="utf-8").splitlines()[0])
    assert line["ok"] is True and line["seat"] == "QA1" and line["msg_id"] == "M-1"
    assert "answer_head" in line


def test_run_wet_path_model_failure_recorded(monkeypatch):
    _one_eligible(monkeypatch)

    class BoomClient:
        def chat_full(self, *a, **kw):
            raise RuntimeError("模型超时")

    monkeypatch.setattr(AA, "_client", lambda: BoomClient())
    monkeypatch.setattr(MAIL, "ack",
                        lambda *a, **kw: pytest.fail("模型失败不得 ack"))
    out = AA.run(dry=False, limit=1)

    assert out["answered_n"] == 0 and out["failed_n"] == 1
    fail = out["failed"][0]
    assert fail["ok"] is False
    assert "RuntimeError" in fail["error"]
    assert "answer_head" not in fail, "未产出答案时不得写 answer_head"


def test_answer_one_truncates_to_max_chars():
    class FakeClient:
        def chat(self, msgs, **kw):
            return "Y" * 900

    r = AA.answer_one(FakeClient(), "QA1",
                      {"source": "warroom", "title": "t", "body": "b"},
                      model="m", max_tokens=10)
    assert r["ok"] is True
    assert len(r["text"]) == AA.MAX_ANSWER_CHARS == 400
    assert r["raw_len"] == 900


def test_answer_one_reports_empty_reply():
    class EmptyClient:
        def chat(self, msgs, **kw):
            return "   "

    r = AA.answer_one(EmptyClient(), "QA1",
                      {"source": "warroom", "title": "t", "body": "b"},
                      model="m", max_tokens=10)
    assert r["ok"] is False and r["text"] == ""


def test_main_dry_exit_0(monkeypatch, capsys, no_ack):
    monkeypatch.setattr(AA, "collect", lambda **kw: ([], []))
    rc = AA.main(["--dry"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True and payload["dry"] is True


def test_main_exit_2_when_kill_switch(monkeypatch, capsys):
    monkeypatch.setenv(KILL, "off")
    rc = AA.main(["--run"])
    assert rc == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False and payload["error"] == "kill_switch_on"


def test_main_parses_seats_and_limit(monkeypatch, no_ack):
    seen = {}

    def _run(**kw):
        seen.update(kw)
        return {"ok": True}

    monkeypatch.setattr(AA, "run", _run)
    AA.main(["--dry", "--seats", "A0, DATA1 ,", "--limit", "3"])
    assert seen["seats"] == ["A0", "DATA1"]
    assert seen["limit"] == 3
    assert seen["dry"] is True


def test_main_defaults_to_dry(monkeypatch, no_ack):
    seen = {}
    monkeypatch.setattr(AA, "run", lambda **kw: (seen.update(kw), {"ok": True})[1])
    AA.main([])
    assert seen["dry"] is True, "不带 --run 必须默认 dry-run（硬边界 3）"


# ------------------------------------------------- 2026-11-26 代码审查回归锁
def test_real_ack_answer_is_seen_by_already_answered(isolated_env):
    """真 ack(answer=) 落盘后 already_answered() 必须为 True（BUG-1+2 端到端）。

    旧代码两处都坏：签名拒收 answer（TypeError），或收了也不写 answer_text
    → 同一封被反复作答。本用例用真实 ack（不 mock），钉死整条链。
    """
    from gateway import inbox_gateway as IG
    store = isolated_env
    (store / "inbox").mkdir(parents=True, exist_ok=True)
    (store / "processed").mkdir(parents=True, exist_ok=True)
    IG.set_store(store)
    env = IG.submit("question",
                    {"schema": "hq/internal_notify/v1", "target": "QA1",
                     "title": "真实会签请求", "body": "请裁定"},
                    source="notify.outbox", idempotency_key="e2e-ack-1")
    mid = env["data"]["id"]
    assert AA.already_answered(mid) is False

    d = MAIL.ack("QA1", mid, note="autoanswer",
                 answer="[AI 代答·待复核] 结论：同意")
    assert d["ok"] is True and d.get("answer_recorded") is True
    assert AA.already_answered(mid) is True, "真答案落盘后必须判为已答，防重复作答"
