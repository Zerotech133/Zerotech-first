# -*- coding: utf-8 -*-
"""analysis/post_monitor.py 单测（2026-11-29 诸葛亮收尾补写）。

背景：D-20261129-008（批量监控运营化）由 dev1 交付，功能已用真数据实测通过
（--dry-run --no-push → rc=0 / scanned=3 / alerts=3 / high=2），但它声称的
「62 passed」测试没落盘（scratch 里临时跑完就丢了）。本文件把那次验证固化下来。

覆盖：
  1. select_new_items   —— 新增切分（含 fail-visible：pre_keys=None 全算新增）
  2. _fmt_alert         —— 单条格式化（截断 / 规则去重）
  3. build_message      —— 消息构造（正常 / 失败 / top_n 截断 / 严重度排序）
  4. resolve_personal_open_id —— env 优先 / receivers.json 兜底 / 都没有返回 None
  5. run_post_monitor   —— 主流程（正常 / 干净日 / 运行失败 / push 开关 / 引擎抛异常）
  6. main               —— CLI 参数传递

全部函数级，不起子进程、不发飞书、不写真库。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from analysis import post_monitor as pm  # noqa: E402


# ---------------------------------------------------------------- select_new_items
def test_select_new_items_empty_items():
    assert pm.select_new_items([], {"a"}) == []
    assert pm.select_new_items(None, {"a"}) == []


def test_select_new_items_pre_keys_none_returns_all():
    """pre_keys=None（读库失败）→ 全部算新增，fail-visible 宁可多推不漏推。"""
    items = [{"dedupe_key": "k1"}, {"dedupe_key": "k2"}]
    assert pm.select_new_items(items, None) == items


def test_select_new_items_filters_known():
    items = [
        {"dedupe_key": "old1", "code": "A"},
        {"dedupe_key": "new1", "code": "B"},
        {"dedupe_key": "old2", "code": "C"},
    ]
    got = pm.select_new_items(items, {"old1", "old2"})
    assert [x["code"] for x in got] == ["B"]


def test_select_new_items_missing_key_counts_as_new():
    """没有 dedupe_key 的项 → 不在 pre_keys 里 → 算新增。"""
    items = [{"code": "X"}]
    assert pm.select_new_items(items, {"anything"}) == items


# ---------------------------------------------------------------------- _fmt_alert
def test_fmt_alert_basic():
    a = {"severity": "high", "code": "688023.SH", "title": "触及涨停（+10.56%）",
         "trade_date": "2026-11-27", "rule": "limit_move"}
    out = pm._fmt_alert(1, a)
    assert out.startswith("1. [high] 688023.SH · 触及涨停（+10.56%）（2026-11-27）")
    assert "规则: limit_move" in out


def test_fmt_alert_truncates_detail():
    a = {"severity": "low", "code": "X", "title": "t",
         "detail": "长" * (pm.DETAIL_CHARS + 50)}
    out = pm._fmt_alert(2, a)
    assert "…" in out
    # 截断后 detail 部分不超过 DETAIL_CHARS + 省略号
    detail_line = [ln for ln in out.split("\n") if ln.strip().startswith("长")]
    assert detail_line and len(detail_line[0].strip()) <= pm.DETAIL_CHARS + 1


def test_fmt_alert_skips_rule_when_inside_title():
    """rule 已出现在 title 里就不重复打印。"""
    a = {"severity": "low", "code": "X", "title": "limit_move 触发了", "rule": "limit_move"}
    out = pm._fmt_alert(1, a)
    assert "规则:" not in out


def test_fmt_alert_newline_in_detail_flattened():
    a = {"severity": "low", "code": "X", "title": "t", "detail": "行1\n行2"}
    out = pm._fmt_alert(1, a)
    assert "行1 行2" in out
    assert out.count("\n") == 1  # head + detail 两行


# ------------------------------------------------------------------- build_message
def _run_ok(**kw):
    base = {"ok": True, "run_id": "mon-test", "pool": "watchlist", "as_of": "2026-11-29",
            "scanned": 3, "alerts": 3, "new_alerts": 3,
            "by_severity": {"high": 2, "medium": 1, "low": 0}, "error": None}
    base.update(kw)
    return base


def test_build_message_normal():
    items = [
        {"severity": "high", "code": "688023.SH", "title": "触及涨停", "dedupe_key": "k1"},
        {"severity": "medium", "code": "605258.SH", "title": "上涨 9.11%", "dedupe_key": "k2"},
    ]
    msg = pm.build_message(_run_ok(), items, date="2026-11-29", top_n=10)
    assert "盘后批量监控 · 2026-11-29" in msg
    assert "池: watchlist" in msg
    assert "扫描 3 只 | 告警 3 条 | 新增 2 条（high 2 / medium 1 / low 0）" in msg
    assert "新增告警：" in msg
    assert pm.DISCLAIMER in msg
    assert pm.PORTAL_MONITOR_URL in msg


def test_build_message_sorts_high_first():
    items = [
        {"severity": "low", "code": "L", "title": "t"},
        {"severity": "high", "code": "H", "title": "t"},
        {"severity": "medium", "code": "M", "title": "t"},
    ]
    msg = pm.build_message(_run_ok(), items, date="2026-11-29")
    # 1. 应是 high
    assert "1. [high] H" in msg
    assert "2. [medium] M" in msg
    assert "3. [low] L" in msg


def test_build_message_top_n_truncates_with_remainder():
    items = [{"severity": "high", "code": "C%d" % i, "title": "t"} for i in range(5)]
    msg = pm.build_message(_run_ok(), items, date="2026-11-29", top_n=2)
    assert "1. [high] C0" in msg
    assert "2. [high] C1" in msg
    assert "C2" not in msg
    assert "另 3 条，见门户" in msg


def test_build_message_no_new_items_omits_section():
    msg = pm.build_message(_run_ok(alerts=0, new_alerts=0,
                                   by_severity={"high": 0, "medium": 0, "low": 0}),
                           [], date="2026-11-29")
    assert "新增告警：" not in msg


def test_build_message_error_note():
    run = _run_ok(ok=False, error="boom")
    msg = pm.build_message(run, [], date="2026-11-29", error_note="boom")
    assert "运行失败" in msg
    assert "错误: boom" in msg
    assert "处置:" in msg


def test_build_message_scanned_non_int_skips_stats():
    run = _run_ok(scanned=None)
    msg = pm.build_message(run, [], date="2026-11-29")
    assert "扫描" not in msg


# ------------------------------------------------------- resolve_personal_open_id
def test_resolve_open_id_from_env(monkeypatch):
    monkeypatch.setenv("TEST_MONITOR_OPEN_ID", "ou_from_env")
    assert pm.resolve_personal_open_id("TEST_MONITOR_OPEN_ID") == "ou_from_env"


def test_resolve_open_id_from_receivers(tmp_path, monkeypatch):
    monkeypatch.delenv("TEST_MONITOR_OPEN_ID", raising=False)
    rec = tmp_path / "receivers.json"
    rec.write_text(
        '{"receivers": [{"name": "别人", "open_id": "ou_other"},'
        ' {"name": "老田", "open_id": "ou_laotian"}]}',
        encoding="utf-8")
    monkeypatch.setattr(pm, "_receivers_path", lambda: str(rec))
    assert pm.resolve_personal_open_id("TEST_MONITOR_OPEN_ID") == "ou_laotian"


def test_resolve_open_id_missing_returns_none(tmp_path, monkeypatch):
    monkeypatch.delenv("TEST_MONITOR_OPEN_ID", raising=False)
    monkeypatch.setattr(pm, "_receivers_path", lambda: str(tmp_path / "nope.json"))
    assert pm.resolve_personal_open_id("TEST_MONITOR_OPEN_ID") is None


def test_resolve_open_id_empty_env_falls_through(tmp_path, monkeypatch):
    """env 是空串（不是未设置）→ 继续走 receivers。"""
    monkeypatch.setenv("TEST_MONITOR_OPEN_ID", "   ")
    rec = tmp_path / "receivers.json"
    rec.write_text('{"receivers": [{"name": "个人", "open_id": "ou_p"}]}', encoding="utf-8")
    monkeypatch.setattr(pm, "_receivers_path", lambda: str(rec))
    assert pm.resolve_personal_open_id("TEST_MONITOR_OPEN_ID") == "ou_p"


# ------------------------------------------------------------------ run_post_monitor
@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    """隔离真库与真推送：pre_keys 空集、out_dir 指临时目录。"""
    monkeypatch.setattr(pm, "existing_dedupe_keys", lambda: set())
    return {"out_dir": str(tmp_path)}


def test_run_post_monitor_normal_pushes(isolated):
    def fake_run(pool="watchlist", as_of=None):
        return _run_ok(items=[
            {"severity": "high", "code": "688023.SH", "title": "触及涨停", "dedupe_key": "k1"}])

    sent = []

    def fake_send(text, receive_id=None, critical=False, dry_run=False):
        sent.append({"text": text, "critical": critical})
        return {"ok": True, "why": ""}

    receipt, rc = pm.run_post_monitor(
        push=True, dry_run=False, out_dir=isolated["out_dir"],
        run_monitor_fn=fake_run, send_fn=fake_send)
    assert rc == 0
    assert receipt["ok"] is True
    assert receipt["run"]["ok"] is True
    assert len(receipt["new_items"]) == 1
    assert receipt["new_items"][0]["code"] == "688023.SH"
    assert len(sent) == 1
    assert sent[0]["critical"] is True    # 含 high → critical


def test_run_post_monitor_clean_day_no_push(isolated):
    """干净日（无新增、运行成功）→ 不推送。"""
    def fake_run(pool="watchlist", as_of=None):
        return _run_ok(scanned=3, alerts=0, new_alerts=0,
                       by_severity={"high": 0, "medium": 0, "low": 0}, items=[])

    sent = []
    receipt, rc = pm.run_post_monitor(
        push=True, dry_run=False, out_dir=isolated["out_dir"],
        run_monitor_fn=fake_run,
        send_fn=lambda *a, **k: sent.append(1) or {"ok": True})
    assert rc == 0
    assert receipt["new_items"] == []
    assert sent == []
    assert "clean day" in str(receipt["push"].get("skipped", ""))


def test_run_post_monitor_run_failure_pushes(isolated):
    """引擎 ok=False → 即使无新增也要推（fail-visible）。"""
    def fake_run(pool="watchlist", as_of=None):
        return {"ok": False, "error": "engine boom", "pool": "watchlist",
                "items": [], "scanned": None}

    sent = []
    def fake_send(text, receive_id=None, critical=False, dry_run=False):
        sent.append({"text": text, "critical": critical})
        return {"ok": True}

    receipt, rc = pm.run_post_monitor(
        push=True, dry_run=False, out_dir=isolated["out_dir"],
        run_monitor_fn=fake_run, send_fn=fake_send)
    assert rc == 3                     # 运行失败 → rc=3
    assert receipt["run"]["ok"] is False
    assert len(sent) == 1
    assert "运行失败" in sent[0]["text"]
    assert sent[0]["critical"] is True


def test_run_post_monitor_engine_raises_captured(isolated):
    """引擎抛异常 → 被捕获进 receipt，rc=3。"""
    def boom(pool="watchlist", as_of=None):
        raise RuntimeError("kaboom")

    receipt, rc = pm.run_post_monitor(
        push=False, out_dir=isolated["out_dir"], run_monitor_fn=boom,
        send_fn=lambda *a, **k: {"ok": True})
    assert rc == 3
    assert receipt["run"]["ok"] is False
    assert "kaboom" in str(receipt["run"]["error"])


def test_run_post_monitor_no_push_flag(isolated):
    def fake_run(pool="watchlist", as_of=None):
        return _run_ok(items=[{"severity": "high", "code": "X", "title": "t",
                               "dedupe_key": "k1"}])

    receipt, rc = pm.run_post_monitor(
        push=False, out_dir=isolated["out_dir"], run_monitor_fn=fake_run,
        send_fn=lambda *a, **k: pytest.fail("--no-push 不应调用 send"))
    assert rc == 0
    assert receipt["push"] == {"skipped": "no-push-flag"}


def test_run_post_monitor_dry_run_builds_not_sends(isolated):
    def fake_run(pool="watchlist", as_of=None):
        return _run_ok(items=[{"severity": "high", "code": "X", "title": "t",
                               "dedupe_key": "k1"}])

    receipt, rc = pm.run_post_monitor(
        push=True, dry_run=True, out_dir=isolated["out_dir"], run_monitor_fn=fake_run,
        send_fn=lambda *a, **k: pytest.fail("dry_run 不应真发"))
    assert rc == 0
    assert receipt["push"]["dry_run"] is True
    assert receipt["push"]["dry_run_needed"] is True
    assert "盘后批量监控" in receipt["push"]["text"]


def test_run_post_monitor_push_failure_rc2(isolated):
    """推送失败 → rc=2（fail-visible：告警在、送达没保证）。"""
    def fake_run(pool="watchlist", as_of=None):
        return _run_ok(items=[{"severity": "high", "code": "X", "title": "t",
                               "dedupe_key": "k1"}])

    receipt, rc = pm.run_post_monitor(
        push=True, dry_run=False, out_dir=isolated["out_dir"], run_monitor_fn=fake_run,
        send_fn=lambda *a, **k: {"ok": False, "why": "hub rejected"})
    assert rc == 2
    assert receipt["push"]["ok"] is False


def test_run_post_monitor_pre_keys_none_fail_visible(isolated, monkeypatch):
    """读库失败（pre_keys=None）→ 全部算新增，宁可多推。"""
    monkeypatch.setattr(pm, "existing_dedupe_keys", lambda: None)

    def fake_run(pool="watchlist", as_of=None):
        return _run_ok(items=[{"severity": "medium", "code": "Y", "title": "t",
                               "dedupe_key": "already-there"}])

    receipt, _rc = pm.run_post_monitor(
        push=False, out_dir=isolated["out_dir"], run_monitor_fn=fake_run,
        send_fn=lambda *a, **k: {"ok": True})
    assert len(receipt["new_items"]) == 1   # 即使 dedupe_key 存在也算新增


# ---------------------------------------------------------------------------- main
def test_main_no_push_and_dry_run_flags(tmp_path):
    """CLI 两个开关都能透传到 run_post_monitor。"""
    calls = {}
    orig = pm.run_post_monitor

    def spy(**kw):
        calls.update(kw)
        return {"ok": True, "push": {"skipped": "x"}}, 0

    pm.run_post_monitor = spy
    try:
        pm.main(["--no-push", "--dry-run", "--pool", "watchlist", "--top", "3"])
    finally:
        pm.run_post_monitor = orig
    assert calls["push"] is False
    assert calls["dry_run"] is True
    assert calls["pool"] == "watchlist"
    assert calls["top_n"] == 3


def test_main_default_pushes():
    calls = {}
    orig = pm.run_post_monitor

    def spy(**kw):
        calls.update(kw)
        return {"ok": True}, 0

    pm.run_post_monitor = spy
    try:
        pm.main([])
    finally:
        pm.run_post_monitor = orig
    assert calls["push"] is True
    assert calls["dry_run"] is False
