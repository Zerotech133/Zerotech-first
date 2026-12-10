# -*- coding: utf-8 -*-
"""N7 单测第二程（2026-12-10 饿死审计裁决）：redeliver 侧接线。

裁决① pending() FIFO+only_pending 窗；② compact() 四类不可补达行归档；
③ run_once 内务（compact+轮转触发）；④ observe() 饿死判据两只眼。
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
    """死信账/归档账/补达状态/策略/计数全部指到 tmp_path。"""
    monkeypatch.setattr(dead_letter, "DEAD_PATH", str(tmp_path / "dead.jsonl"))
    monkeypatch.setattr(dead_letter, "ARCHIVE_PATH", str(tmp_path / "archive.jsonl"))
    monkeypatch.setattr(redeliver, "STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(policy, "WORK", str(tmp_path))
    monkeypatch.setattr(policy, "POLICY_PATH", str(tmp_path / "policy.json"))
    monkeypatch.setattr(policy, "ATTEMPTS_PATH", str(tmp_path / "attempts.json"))
    monkeypatch.setattr(policy, "ALERTS_PATH", str(tmp_path / "alerts.jsonl"))
    pol = dict(policy.DEFAULT_POLICY)
    pol["blacklist"] = []
    pol["selftest_targets"] = []
    (tmp_path / "policy.json").write_text(json.dumps(pol), encoding="utf-8")
    policy.reset_cache()
    yield tmp_path
    policy.reset_cache()


def _row(did, ts="2026-12-10T00:00:00", why="err timeout", target="ou_x",
         payload="p", **extra):
    row = {
        "ts": ts,
        "dead_id": did,
        "kind": "hub",
        "channel": "openapi",
        "target": target,
        "why": why,
        "evidence": "dead_letter",
        "redelivered_at": None,
        "redelivery_message_id": None,
        "payload": payload,
    }
    row.update(extra)
    dead_letter._append(row)
    return did


# ── 裁决①：pending() FIFO + only_pending 窗 ──────────────────
def test_pending_window_is_fifo_not_newest_first(env):
    """501 条全 ready：FIFO 窗必须保住**最老**的一条、截掉最新一条。
    （旧实现 newest-first 窗恰好相反——老 ready 被新死信挤出窗口=饿死根源。）"""
    ids = []
    for i in range(501):
        ids.append(_row("fifo-%03d" % i, target="ou_fifo_%03d" % i,
                        payload="p%d" % i))
    now = redeliver.time.time() + 120  # 距 register 的 ts > 60s 退避 → 全 ready
    items = redeliver.pending(now=now)
    got = {i["dead_id"] for i in items}
    assert len(items) == 500, "窗口仍为 500 行"
    assert ids[0] in got, "最老的 ready 行必须进窗（旧实现必丢）"
    assert ids[-1] not in got, "最新的行被 FIFO 窗截掉（下轮扫到，不丢）"


# ── 裁决②：compact() 四类不可补达行归档 ─────────────────────
def test_compact_archives_non_redeliverable_keeps_active(env):
    now = redeliver.time.time()
    d_kg = _row("kg-1", payload="kg", known_gap=True, known_gap_reason="A0")
    d_si = dead_letter.register("hub", "openapi", "ou_s", "suppressed: silent window")
    dead_letter.mark_redelivered(d_si, False, why="err")  # 失败补达行随原行走
    d_pf = dead_letter.register("hub", "openapi", "ou_p", "230002 not in chat")
    d_ex = _row("ex-1", ts="2026-12-01T00:00:00")  # >48h 过期
    d_rd = dead_letter.register("hub", "openapi", "ou_r", "err timeout")  # 活跃·ready
    d_bk = dead_letter.register("hub", "openapi", "ou_b", "err timeout")  # 活跃·backoff
    dead_letter.mark_redelivered(d_bk, False, why="err")

    res = redeliver.compact(now=now)
    # gone 行数：kg 原行1 + silent 原行1+补达行1 + permanent 1 + expired 1 = 5
    assert res["archived"] == 5
    assert res["kept"] == 3

    main = dead_letter.list_dead_letters(10 ** 9, newest_first=False)
    main_ids = {r["dead_id"] for r in main}
    assert main_ids == {d_rd, d_bk}, "主账只留活跃行"
    bk = next(r for r in main if r["dead_id"] == d_bk)
    assert bk["redeliveries"] and bk["redeliveries"][0]["ok"] is False, \
        "保留行的补达行留在主账、关联不断"

    arch = [json.loads(x) for x in
            open(dead_letter.ARCHIVE_PATH, "rb").read().decode("utf-8").splitlines()
            if x.strip()]
    arch_orig = {r.get("dead_id") for r in arch if r.get("dead_id")}
    assert {d_kg, d_si, d_pf, d_ex} <= arch_orig, "四类不可补达原行全部入归档"
    assert any(r.get("redelivery_of") == d_si for r in arch), \
        "被归档原行的补达行跟随入归档（证据不拆散）"


def test_compact_noop_on_clean_ledger(env):
    dead_letter.register("hub", "openapi", "ou_r", "err timeout")
    res = redeliver.compact()
    assert res["archived"] == 0


# ── 裁决④：observe() 饿死判据 ────────────────────────────────
def test_observe_green_when_window_covers_all(env):
    now = redeliver.time.time() + 120
    dead_letter.register("hub", "openapi", "ou_r", "err timeout", payload="p")
    dead_letter.register("hub", "openapi", "ou_s", "silent window suppressed")
    obs = redeliver.observe(now=now)
    assert obs["all_ready"] == 1 and obs["window_ready"] == 1
    assert obs["starved"] is False
    assert obs["all_pending"] == 2


def test_observe_starved_when_ready_only_outside_window(env):
    """窗口被 500 条非 ready 行（黑名单，判定与时间无关）占满、ready 行在
    窗外 → starved=True（N7 修复后仅当 pending>500 才可能出现）。"""
    base = redeliver.time.time() - 3600
    for i in range(500):
        _row("bl-%03d" % i, ts="2026-12-10T00:00:00",
             target="ou_bl_%03d" % i, payload="b%d" % i)
    _row("ready-1", ts="2026-12-10T00:00:00", target="ou_ok", payload="p")
    pol = dict(policy.DEFAULT_POLICY)
    pol["blacklist"] = ["ou_bl_"]
    (env / "policy.json").write_text(json.dumps(pol), encoding="utf-8")
    policy.reset_cache()
    now = redeliver.time.time() + 120
    obs = redeliver.observe(now=now)
    assert obs["all_ready"] == 1 and obs["window_ready"] == 0
    assert obs["starved"] is True
    assert obs["all_pending"] == 501


# ── 裁决②③：run_once 内务接线 ───────────────────────────────
def test_run_once_houskeeeps_then_redelivers(env):
    now = redeliver.time.time() + 120
    d_si = dead_letter.register("hub", "openapi", "ou_s", "silent window suppressed")
    d_rd = dead_letter.register("hub", "openapi", "ou_r", "err timeout", payload="p")
    sent = []
    res = redeliver.run_once(
        lambda p, i: (sent.append(i["dead_id"]), (True, "m1", ""))[1], now=now
    )
    assert res["tried"] == 1 and res["ok"] == 1 and sent == [d_rd], \
        "内务先归档 silent 行，补达只处理活跃行"
    assert res["housekeep"]["compact"]["archived"] == 1
    assert res["starved"] is False
    assert res["obs"]["all_ready"] == 0, "ready 行已被补达，观测面归零"
    main_ids = {r["dead_id"] for r in
                dead_letter.list_dead_letters(10 ** 9, newest_first=False)}
    assert d_si not in main_ids and d_rd in main_ids
    arch = open(dead_letter.ARCHIVE_PATH, "rb").read().decode("utf-8")
    assert d_si in arch


def test_run_once_houskeep_fail_does_not_break_main_chain(env, monkeypatch):
    """内务全挂 → 补达主链照跑（fail-safe 纪律）。"""
    now = redeliver.time.time() + 120
    d = dead_letter.register("hub", "openapi", "ou_r", "err timeout", payload="p")

    def _boom(*a, **kw):
        raise RuntimeError("compact boom")

    monkeypatch.setattr(redeliver, "compact", _boom)
    monkeypatch.setattr(dead_letter, "rotate_main", _boom)
    sent = []
    res = redeliver.run_once(
        lambda p, i: (sent.append(i["dead_id"]), (True, "m", ""))[1], now=now
    )
    assert res["tried"] == 1 and sent == [d]
    assert res["housekeep"]["compact"] is None
    assert res["housekeep"]["rotated"] is None
