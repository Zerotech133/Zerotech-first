# -*- coding: utf-8 -*-
"""T77 单测：死信补达的三道闸（黑名单 / selftest 白名单 / 跨 dead_id 次数上限）。

场景全部在 tmp_path 里跑，不碰生产死信账、不发任何真实消息。
"""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import dead_letter  # noqa: E402
import redeliver  # noqa: E402
import redeliver_policy as policy  # noqa: E402


@pytest.fixture()
def env(monkeypatch, tmp_path):
    """把死信账、补达状态、策略与计数全部指到 tmp_path。"""
    monkeypatch.setattr(dead_letter, "DEAD_PATH", str(tmp_path / "dead.jsonl"))
    monkeypatch.setattr(redeliver, "STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(policy, "WORK", str(tmp_path))
    monkeypatch.setattr(policy, "POLICY_PATH", str(tmp_path / "policy.json"))
    monkeypatch.setattr(policy, "ATTEMPTS_PATH", str(tmp_path / "attempts.json"))
    monkeypatch.setattr(policy, "ALERTS_PATH", str(tmp_path / "alerts.jsonl"))
    monkeypatch.delenv("PUSH_ALLOW_SELFTEST", raising=False)
    policy.reset_cache()
    yield tmp_path
    policy.reset_cache()


def _alerts(tmp_path):
    p = tmp_path / "alerts.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


# ── ① 黑名单 ────────────────────────────────────────────
def test_blacklist_target_never_sent(env, monkeypatch):
    pol = dict(policy.DEFAULT_POLICY)
    pol["blacklist"] = ["ou_deadpayload"]      # 前缀匹配
    pol["selftest_targets"] = []               # 只留黑名单，便于隔离验证
    (env / "policy.json").write_text(json.dumps(pol), encoding="utf-8")
    policy.reset_cache()

    d = dead_letter.register("hub", "openapi", "ou_deadpayload_selftest_w41", "x", payload="p")
    items = redeliver.pending(now=redeliver.time.time() + 3600)
    it = next(i for i in items if i["dead_id"] == d)
    assert it["reason"] == "blacklist"

    sent = []
    r = redeliver.run_once(lambda p, i: (sent.append(i), (True, "m", ""))[1],
                           now=redeliver.time.time() + 3600)
    assert r["tried"] == 0 and not sent
    assert r["skipped"].get("blacklist", 0) >= 1


# ── ② selftest 白名单（只在测试模式放行）────────────────
def test_selftest_target_blocked_unless_test_mode(env, monkeypatch):
    # 默认策略里该目标同时在 blacklist 与 selftest_targets；先摘掉黑名单，
    # 单独验证「selftest 白名单」这一道闸。
    pol = dict(policy.DEFAULT_POLICY)
    pol["blacklist"] = []
    (env / "policy.json").write_text(json.dumps(pol), encoding="utf-8")
    policy.reset_cache()

    d = dead_letter.register("hub", "openapi", "ou_deadpayload_selftest_w41", "x", payload="p")
    now = redeliver.time.time() + 3600

    it = next(i for i in redeliver.pending(now=now) if i["dead_id"] == d)
    assert it["reason"] == "selftest_target"

    # 开测试模式 → 同一条死信变成 ready
    monkeypatch.setenv("PUSH_ALLOW_SELFTEST", "1")
    policy.reset_cache()
    it2 = next(i for i in redeliver.pending(now=now) if i["dead_id"] == d)
    assert it2["reason"] == "ready"


def test_marker_catches_new_selftest_targets(env):
    # 未写进配置、但名字里带 selftest 的新测试目标也应被拦
    d = dead_letter.register("hub", "openapi", "ou_brand_new_selftest_123", "x", payload="p")
    it = next(i for i in redeliver.pending(now=redeliver.time.time() + 3600)
              if i["dead_id"] == d)
    assert it["reason"] == "selftest_target"


# ── ③ 次数上限：跨 dead_id 累计 + 告警只一次 ─────────────
def test_max_retry_across_dead_ids_and_single_alert(env):
    """同一 (target,payload) 由 4 条不同 dead_id 反复失败：
    前 3 次放行、第 4 次起被拦；告警只写一次。"""
    target, payload = "oc_stormy_chat", "同一段正文"
    reasons, alerts_after = [], []
    now = redeliver.time.time() + 3600

    for i in range(5):
        # 每轮只留一条死信，模拟真实节奏：死目标不断**新产生**一条死信
        (env / "dead.jsonl").write_text("", encoding="utf-8")
        d = dead_letter.register("hub", "openapi", target, "err timeout", payload=payload)
        items = {x["dead_id"]: x for x in redeliver.pending(now=now + i * 4000)}
        reasons.append(items[d]["reason"])
        if items[d]["reason"] == "ready":
            r = redeliver.run_once(lambda p, it: (False, None, "err timeout"),
                                   now=now + i * 4000)
            assert r["tried"] == 1, r
        alerts_after.append(len(_alerts(env)))

    assert reasons == ["ready", "ready", "ready", "max_retry", "max_retry"], reasons
    # 告警只在跨过上限那一次写一行，之后不再重复
    assert alerts_after == [0, 0, 1, 1, 1], alerts_after
    a = _alerts(env)
    assert len(a) == 1
    assert a[0]["kind"] == "redeliver_cap_alert"
    assert a[0]["target"] == target and a[0]["cap"] == 3


def test_different_payload_not_blocked(env):
    """上限是按 (target,payload) 算的：同目标不同内容不受影响。"""
    target = "oc_busy_chat"
    now = redeliver.time.time() + 3600
    for i in range(3):
        d = dead_letter.register("hub", "openapi", target, "err", payload="正文-%d" % i)
        it = next(x for x in redeliver.pending(now=now + i * 4000) if x["dead_id"] == d)
        assert it["reason"] == "ready"
        redeliver.run_once(lambda p, it: (False, None, "err"), now=now + i * 4000)
    # 第 4 条是全新 payload → 仍应 ready（不是 max_retry）
    d4 = dead_letter.register("hub", "openapi", target, "err", payload="正文-3")
    it4 = next(x for x in redeliver.pending(now=now + 99999) if x["dead_id"] == d4)
    assert it4["reason"] == "ready"


# ── 正常路径不受影响 ─────────────────────────────────────
def test_normal_target_still_works(env):
    d = dead_letter.register("hub", "openapi", "oc_normal_chat", "timeout", payload="hello")
    now = redeliver.time.time() + 3600
    it = next(x for x in redeliver.pending(now=now) if x["dead_id"] == d)
    assert it["reason"] == "ready"
    sent = []
    r = redeliver.run_once(lambda p, i: (sent.append(p), (True, "om_1", ""))[1], now=now)
    assert r["tried"] == 1 and r["ok"] == 1 and sent == ["hello"]


# ── 闸可整体关闭（保留回退能力）──────────────────────────
def test_policy_can_be_disabled(env):
    pol = dict(policy.DEFAULT_POLICY)
    pol["enabled"] = False
    (env / "policy.json").write_text(json.dumps(pol), encoding="utf-8")
    policy.reset_cache()
    d = dead_letter.register("hub", "openapi", "ou_deadpayload_selftest_w41", "x", payload="p")
    it = next(x for x in redeliver.pending(now=redeliver.time.time() + 3600)
              if x["dead_id"] == d)
    assert it["reason"] == "ready"


# ── D-20261127-001：skip 流水（log_skips 开关 + reason 可选键）─────
def test_log_skips_writes_flow_row_with_reason(env, monkeypatch):
    """log_skips=True：被闸拦下的补达写一条 skip 流水——kind 后缀 + reason
    可选键，8 基字段结构不动；同 (dead_id, reason) 只写一次。"""
    import push_flow as _pf

    flow = env / "push_flow.jsonl"
    monkeypatch.setattr(_pf, "FLOW_PATH", str(flow))

    d = dead_letter.register("hub", "openapi", "ou_deadpayload_selftest_w41", "x",
                             payload="p")
    r = redeliver.run_once(lambda p, i: (True, "m", ""), log_skips=True,
                           now=redeliver.time.time() + 3600)
    assert r["skipped"].get("blacklist", 0) >= 1
    rows = [json.loads(x) for x in flow.read_text(encoding="utf-8").splitlines()
            if x.strip()]
    assert rows, "log_skips=True 应写一条 skip 流水"
    row = rows[0]
    assert row["reason"] == "blacklist"
    assert row["kind"] == "dead_letter_redelivery|skip:blacklist"
    assert row["ok"] is False
    assert set(row) >= {"ts", "date", "kind", "channel", "target", "count", "ok",
                        "tenant"}

    # 同一条死信再扫一轮不重复写
    redeliver.run_once(lambda p, i: (True, "m", ""), log_skips=True,
                       now=redeliver.time.time() + 7200)
    rows2 = [json.loads(x) for x in flow.read_text(encoding="utf-8").splitlines()
             if x.strip()]
    assert len(rows2) == 1


def test_log_skips_off_writes_nothing(env):
    """默认 log_skips=False：不写 skip 流水（测试环境不碰生产账）。"""
    dead_letter.register("hub", "openapi", "ou_deadpayload_selftest_w41", "x",
                         payload="p")
    r = redeliver.run_once(lambda p, i: (True, "m", ""),
                           now=redeliver.time.time() + 3600)
    assert r["skipped"].get("blacklist", 0) >= 1
    assert not (env / "push_flow.jsonl").exists()
