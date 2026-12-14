# -*- coding: utf-8 -*-
"""event/v1 研究引擎：可知时点 / 对照组 / 覆盖率的正负控。

全部在 tmp_path 造合成快照与事件，**不碰仓内 event 库与真实价格目录**。
"""
import json
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "quant_backtest"))

from event_impact import ContractError, run_event_study            # noqa: E402
from event_impact import contracts as C                            # noqa: E402
from event_impact.fixture import make_events, make_snapshot         # noqa: E402


@pytest.fixture()
def env(tmp_path):
    s = make_snapshot(str(tmp_path / "snap"))
    return {"snap": str(tmp_path / "snap"), "days": s["days"], "sha": s["sha256"]}


def _ev(sym, day, pub, seen=None, **over):
    iso = "%s-%s-%s" % (day[:4], day[4:6], day[6:])
    e = {"event_id": "evt:synthetic:%s:%s:x" % (sym, day), "source": "synthetic",
         "source_version": "fixture/1", "event_type": "news_hot", "symbol": sym,
         "timezone": "Asia/Shanghai",
         "published_at": "%sT%s+08:00" % (iso, pub),
         "first_seen_at": "%sT%s+08:00" % (iso, seen or pub)}
    e.update(over)
    return e


# ── 1) 18:00 盘后发布：绝不能用当日收盘作信号 ───────────────────────────
def test_after_close_publish_anchors_next_session(env):
    d = env["days"][10]
    r = run_event_study([_ev("600000.SH", d, "18:00", "18:05")], env["snap"], env["days"][-5])
    row = r["results"][0]
    assert row["anchor_rule"] == "next_session_close"   # strict_close 口径
    assert row["anchor"] == env["days"][11], (row["anchor"], env["days"][11])
    # 基准必须是 anchor 当日收盘，而不是发布当日收盘
    series_close_pubday = None
    import pandas as pd
    df = pd.read_parquet(os.path.join(env["snap"], "bars.parquet"))
    sub = df[df["symbol"] == "600000.SH"].set_index("date")["close"]
    series_close_pubday = float(sub[d])
    base = float(sub[env["days"][11]])
    assert row["returns"]["1"] == pytest.approx(float(sub[env["days"][12]]) / base - 1.0)
    assert row["returns"]["1"] != pytest.approx(float(sub[env["days"][11]]) / series_close_pubday - 1.0)


# ── 2) 08:00 开盘前发布：当日开盘晚于可知时刻，允许 same-day anchor ────
def test_pre_open_publish_same_day_anchor(env):
    d = env["days"][10]
    r = run_event_study([_ev("600036.SH", d, "08:00", "08:03")], env["snap"], env["days"][-5])
    row = r["results"][0]
    assert row["anchor"] == d and row["anchor_rule"] == "same_day_close_at_or_after_event"
    assert row["delay_vs_earliest_days"] == 1      # 08:00 事件同日开盘不可成交 → 多延 1 日
    assert row["timing_mode"] == "strict_close"
    assert row["first_eligible_open"].startswith(d[:4])
    assert row["actual_exec_open"] == "unknown"   # 研究侧不假设成交


# ── 3) 盘中发布 → 次日；UTC 表示等价 ────────────────────────────────────
def test_intraday_and_utc_equivalence(env):
    d = env["days"][10]
    ev_local = _ev("300750.SZ", d, "10:00", "10:01")
    ev_utc = _ev("601318.SH", d, "10:00", "10:01",
                 published_at="%s-%s-%sT02:00:00Z" % (d[:4], d[4:6], d[6:]),
                 first_seen_at="%s-%s-%sT02:01:00Z" % (d[:4], d[4:6], d[6:]),
                 event_id="evt:synthetic:601318.SH:utc")
    r = run_event_study([ev_local, ev_utc], env["snap"], env["days"][-5])
    by = {x["event_id"]: x for x in r["results"]}
    a1, a2 = by[ev_local["event_id"]], by[ev_utc["event_id"]]
    # strict_close：盘中 10:00 的当日收盘已在事件之后 ⇒ anchor = 当日、delay = 0
    assert a1["anchor"] == a2["anchor"] == d
    assert a1["anchor_rule"] == a2["anchor_rule"] == "same_day_close_at_or_after_event"
    assert a1["delay_vs_earliest_days"] == a2["delay_vs_earliest_days"] == 0


# ── 4) 时钟倒挂 → 剔除，不修正 ──────────────────────────────────────────
def test_clock_anomaly_excluded_not_fixed(env):
    d = env["days"][10]
    ev = _ev("000002.SZ", d, "18:00", "17:00")     # first_seen 早于 published
    r = run_event_study([ev], env["snap"], env["days"][-5])
    assert r["results"] == []
    assert r["excluded"][0]["reason"] == "clock_anomaly"


# ── 5) 契约拒绝：缺 id / source_version / first_seen_at / 时区 ─────────
@pytest.mark.parametrize("missing", ["event_id", "source_version", "first_seen_at"])
def test_required_fields_rejected(env, missing):
    d = env["days"][10]
    ev = _ev("600000.SH", d, "18:00")
    ev.pop(missing)
    with pytest.raises(ContractError):
        run_event_study([ev], env["snap"], env["days"][-5])


def test_naive_timestamp_rejected(env):
    d = env["days"][10]
    ev = _ev("600000.SH", d, "18:00")
    ev["published_at"] = "%s-%s-%sT18:00:00" % (d[:4], d[4:6], d[6:])   # 无时区
    with pytest.raises(ContractError):
        run_event_study([ev], env["snap"], env["days"][-5])


# ── 6) published_at=unknown：必须显式声明 + 不许用事件日回填 ───────────
def test_unknown_published_at_requires_raw_date(env):
    d = env["days"][10]
    ev = _ev("000001.SZ", d, "10:00")
    ev["published_at"] = "unknown"
    ev.pop("granularity", None)
    with pytest.raises(ContractError):                 # 不给 provenance.raw_date 就拒
        run_event_study([ev], env["snap"], env["days"][-5])


def test_date_only_event_marked_unknown_and_effective_from_first_seen(env):
    d = env["days"][10]
    ev = _ev("000001.SZ", d, "10:00", "10:01")
    ev["published_at"] = "unknown"
    ev["granularity"] = "date_only"
    ev["provenance"] = {"raw_date": d}
    r = run_event_study([ev], env["snap"], env["days"][-5])
    row = r["results"][0]
    assert row["granularity"] == "date_only"
    assert "published_at" in row["unknown_fields"]
    from datetime import datetime as _dt
    assert (_dt.fromisoformat(row["effective_at"])
            == _dt.fromisoformat(ev["first_seen_at"]))      # 取 first_seen，不是事件日


def test_declared_effective_at_must_match_derived(env):
    d = env["days"][10]
    ev = _ev("600000.SH", d, "18:00", "18:05")
    ev["effective_at"] = "%s-%s-%sT09:00:00+08:00" % (d[:4], d[4:6], d[6:])
    with pytest.raises(ContractError):
        run_event_study([ev], env["snap"], env["days"][-5])


# ── 7) asof：未来事件不得进入结果 ───────────────────────────────────────
def test_after_asof_excluded(env):
    d = env["days"][20]
    r = run_event_study([_ev("600000.SH", d, "18:00")], env["snap"], env["days"][10])
    assert r["results"] == []
    assert r["excluded"][0]["reason"] == "event_after_snapshot_calendar"
    assert r["excluded"][0]["source_reason"] == "after_asof"


# ── 8) 缺对照基准 → unknown，不伪造 0 ──────────────────────────────────
def test_single_symbol_snapshot_has_no_benchmark(tmp_path):
    s = make_snapshot(str(tmp_path / "one"), symbols=["600000.SH"])
    d = s["days"][10]
    r = run_event_study([_ev("600000.SH", d, "18:00")], str(tmp_path / "one"), s["days"][-5])
    row = r["results"][0]
    assert row["benchmark"]["1"]["return"] == "unknown"
    assert row["benchmark"]["1"]["reason"] == "no_benchmark_members"
    assert row["excess"]["1"] == "unknown"
    assert r["coverage"]["1"]["pct_excess"] in (0.0, 0)      # 不把 unknown 算成 0 收益
    assert isinstance(row["returns"]["1"], float)            # 但个股收益仍可算


# ── 9) 缺 bar（停牌）→ unknown + reason，不补 0 ────────────────────────
def test_missing_bar_is_unknown(tmp_path):
    s = make_snapshot(str(tmp_path / "susp"), suspend=None)
    days = s["days"]
    # 让 T0 当日与 T+1 当日都缺价
    s2 = make_snapshot(str(tmp_path / "susp2"),
                       suspend=("600000.SH", days[11]))
    r = run_event_study([_ev("600000.SH", days[10], "18:00")], str(tmp_path / "susp2"),
                        days[-5])
    row = r["results"][0]
    assert row["returns"]["1"] == "unknown" and "missing_bar" in row["reason"]


# ── 10) 确定性：同输入两次一致；摘要稳定 ───────────────────────────────
def test_determinism_and_digest(env):
    evs = make_events(env["days"])
    a = run_event_study(evs, env["snap"], env["days"][-5])
    b = run_event_study(list(reversed(evs)), env["snap"], env["days"][-5])
    assert a["input_digest"] == b["input_digest"]
    assert a["results"] == b["results"]          # 内部按 event_id 排序，与输入顺序无关
    assert a["snapshot"]["sha256"] == env["sha"]


# ── 11) 结果必须标研究口径、不得出现 null ──────────────────────────────
def test_result_labels_and_no_null(env):
    r = run_event_study(make_events(env["days"]), env["snap"], env["days"][-5])
    assert r["kind"] == "event_study" and r["tradability"] == "not_assumed"
    assert "非交易收益" in r["note"]
    def _walk(x):
        if isinstance(x, dict):
            for v in x.values():
                yield from _walk(v)
        elif isinstance(x, list):
            for v in x:
                yield from _walk(v)
        else:
            yield x
    leaked = [v for v in _walk(r)
              if v is None or (isinstance(v, float) and v != v)]   # None 或 NaN
    assert leaked == [], "不得出现 None/NaN（缺失必须写成 'unknown'）"
    assert json.dumps(r, ensure_ascii=False)      # 仍要求可序列化


# ── 12) 全覆盖夹具：四类边界都在（B1/B2/B3/B4）────────────────────────
def test_fixture_covers_four_boundaries(env):
    r = run_event_study(make_events(env["days"]), env["snap"], env["days"][-5])
    ids = " ".join(x["event_id"] for x in r["results"])
    assert ":b1" in ids and ":b2" in ids and ":b3" in ids
    assert any(e["reason"] == "clock_anomaly" for e in r["excluded"])   # B4 被剔除
    gran = {x["granularity"] for x in r["results"]}
    assert gran == {"timestamp", "date_only"}


# ══ 13) t92 定稿字段 & 关羽 t94 桥接口径 ═══════════════════════════════
def test_strict_close_three_canonical_events(tmp_path):
    """captain：2025-01-02/03/06/07 四交易日 + 周五18 / 周六18 / 周一08 + 一个 unknown。"""
    s = make_snapshot(str(tmp_path / "snap"), n_days=12, start="20250102")
    cal = s["days"]
    assert cal[:4] == ["20250102", "20250103", "20250106", "20250107"]
    evs = [
        _ev("600000.SH", "20250103", "18:00", "18:02", event_id="evt:syn:fri18"),
        _ev("600036.SH", "20250104", "18:00", "18:02", event_id="evt:syn:sat18"),
        _ev("000001.SZ", "20250106", "08:00", "08:01", event_id="evt:syn:mon08"),
        {"event_id": "evt:syn:unknown", "source": "synthetic", "source_version": "fixture/1",
         "event_type": "news_hot", "symbol": "000002.SZ", "timezone": "Asia/Shanghai",
         "published_at": "unknown", "granularity": "date_only",
         "provenance": {"raw_date": "20250106"},
         "first_seen_at": "2025-01-06T10:00:00+08:00"},
    ]
    r = run_event_study(evs, str(tmp_path / "snap"), cal[-1])
    by = {x["event_id"]: x for x in r["results"]}
    for eid in ("evt:syn:fri18", "evt:syn:sat18", "evt:syn:mon08"):
        assert by[eid]["anchor"] == "20250106", (eid, by[eid]["anchor"])
        assert by[eid]["timing_mode"] == "strict_close"
        assert by[eid]["trade_gate"] is True
        assert by[eid]["delay_vs_earliest_days"] == 1
    assert by["evt:syn:fri18"]["anchor_rule"] == "next_session_close"
    assert by["evt:syn:mon08"]["anchor_rule"] == "same_day_close_at_or_after_event"
    u = by["evt:syn:unknown"]
    assert u["published_at"] == "unknown" and u["granularity"] == "date_only"
    assert u["trade_gate"] is False and u["trade_gate_reason"] == "timestamp_granularity_date"
    assert "published_at" in u["unknown_fields"]
    assert u["available_at"] != "unknown"      # 派生值存在 ≠ 可交易
    assert r["coverage"]["n_date_only_proxy"] == 1


def test_raw_strings_preserved_for_bridge(tmp_path):
    """关羽 t94 N9：原文逐字符保留，规范化字段不能冒充原文。"""
    s = make_snapshot(str(tmp_path / "snap"), n_days=12, start="20250102")
    day = "20250107"
    ev = {"event_id": "evt:syn:utc", "source": "synthetic", "source_version": "fixture/1",
          "event_type": "news_hot", "symbol": "600000.SH", "timezone": "Asia/Shanghai",
          "published_at": "%s-%s-%sT02:00:00Z" % (day[:4], day[4:6], day[6:]),
          "first_seen_at": "%s-%s-%sT02:01:00Z" % (day[:4], day[4:6], day[6:])}
    r = run_event_study([ev], str(tmp_path / "snap"), s["days"][-1])
    row = r["results"][0]
    assert row["published_at_raw"].endswith("Z")        # 原串保留 Z
    assert row["published_at"].endswith("+00:00")       # 规范化字段
    assert row["first_seen_at_raw"] == ev["first_seen_at"]


def test_clock_anomaly_truly_excluded_from_denominators(tmp_path):
    """剔除要真剔除：不进 results、不进 n_events_total，另立计数字段。"""
    s = make_snapshot(str(tmp_path / "snap"), n_days=12, start="20250102")
    bad = _ev("000002.SZ", "20250107", "18:00", "17:00", event_id="evt:syn:bad")
    good = _ev("600000.SH", "20250107", "18:00", "18:05", event_id="evt:syn:good")
    r = run_event_study([bad, good], str(tmp_path / "snap"), s["days"][-1])
    assert [x["event_id"] for x in r["results"]] == ["evt:syn:good"]
    assert r["coverage"]["n_events_total"] == 1
    assert r["coverage"]["n_excluded_clock_anomaly"] == 1
    assert r["excluded"][0]["reason"] == "clock_anomaly"


def test_snapshot_calendar_accessor(tmp_path):
    """关羽 t94 ④：日历由数据层提供，桥不再自行解析快照。"""
    from event_impact.data import snapshot_calendar
    s = make_snapshot(str(tmp_path / "snap"), n_days=12, start="20250102")
    cal = snapshot_calendar(str(tmp_path / "snap"))
    assert cal == s["days"] and cal[0] == "20250102"


def test_horizon_beyond_snapshot_is_unavailable_not_zero(tmp_path):
    """captain：h=5 快照不足时明确 unavailable，不得补 0。"""
    s = make_snapshot(str(tmp_path / "snap"), n_days=6, start="20250102")
    cal = s["days"]
    ev = _ev("600000.SH", cal[2], "18:00", "18:05", event_id="evt:syn:short")
    r = run_event_study([ev], str(tmp_path / "snap"), cal[-1])
    row = r["results"][0]
    assert row["anchor"] == cal[3]
    assert isinstance(row["returns"]["1"], float)        # T+1 还在快照内
    assert row["returns"]["3"] == "unknown"              # 超出快照 → unavailable
    assert row["returns"]["5"] == "unknown"
    assert "h3:beyond_snapshot" in row["reason"]


# ══ 14) t98：R13 契约对齐（先写红，后修绿）═════════════════════════════
def test_r13_trade_gate_requires_empty_unknown_fields(tmp_path):
    """闸门 = granularity==timestamp **且** unknown_fields 为空。

    构造：published_at 有真时戳，但 first_seen_at 是**估算值**（`first_seen_at_estimated`），
    ⇒ granularity 仍是 timestamp，但 unknown_fields=["first_seen_at"] ⇒ 交易候选必须为 False。
    """
    s = make_snapshot(str(tmp_path / "snap"), n_days=12, start="20250102")
    ev = _ev("600000.SH", "20250107", "18:00", "18:05",
             event_id="evt:syn:est", first_seen_at_estimated=True)
    r = run_event_study([ev], str(tmp_path / "snap"), s["days"][-1])
    row = r["results"][0]
    assert row["granularity"] == "timestamp"
    assert row["unknown_fields"] == ["first_seen_at"]
    assert row["trade_gate"] is False
    assert row["trade_gate_reason"] == "available_at_unknown"


def test_r13_rejected_reason_uses_canonical_enum_with_source(tmp_path):
    """拒绝原因用曹操枚举名，同时**保留原内部判定**到 source_reason（可溯源）。"""
    s = make_snapshot(str(tmp_path / "snap"), n_days=12, start="20250102")
    cal = s["days"]
    late = _ev("600000.SH", cal[8], "18:00", "18:05", event_id="evt:syn:late")
    r = run_event_study([late], str(tmp_path / "snap"), cal[3])        # asof 在事件之前
    assert r["excluded"][0]["reason"] == "event_after_snapshot_calendar"
    assert r["excluded"][0]["source_reason"] == "after_asof"

    # 无可用会话（事件晚于快照最后一个交易日之后）
    far = _ev("600000.SH", cal[-1], "18:00", "18:05", event_id="evt:syn:far")
    r2 = run_event_study([far], str(tmp_path / "snap"), cal[-1])
    assert r2["excluded"][0]["reason"] == "no_eligible_session"
    assert r2["excluded"][0]["source_reason"] == "no_session_after_known"


def test_r13_missing_timezone_rejects_only_that_event(tmp_path):
    """缺真实时区 → 逐事件 timezone_missing（不再整批 ContractError，也不猜 Asia/Shanghai）。"""
    s = make_snapshot(str(tmp_path / "snap"), n_days=12, start="20250102")
    good = _ev("600000.SH", "20250107", "18:00", "18:05", event_id="evt:syn:good")
    bad = _ev("600036.SH", "20250107", "18:00", "18:05", event_id="evt:syn:notz")
    bad.pop("timezone")
    r = run_event_study([good, bad], str(tmp_path / "snap"), s["days"][-1])
    assert [x["event_id"] for x in r["results"]] == ["evt:syn:good"]     # 好样本照常出结果
    assert r["excluded"][0]["event_id"] == "evt:syn:notz"
    assert r["excluded"][0]["reason"] == "timezone_missing"
    assert r["coverage"]["n_events_total"] == 1


def test_r13_granularity_unknown_accepted_but_not_tradable(tmp_path):
    """granularity 新增 "unknown" 取值：可进研究，交易侧必须拒。"""
    s = make_snapshot(str(tmp_path / "snap"), n_days=12, start="20250102")
    ev = _ev("600000.SH", "20250107", "18:00", "18:05", event_id="evt:syn:gunk")
    ev["published_at"] = "unknown"
    ev["granularity"] = "unknown"
    ev["provenance"] = {"raw_date": "20250107"}
    r = run_event_study([ev], str(tmp_path / "snap"), s["days"][-1])
    row = r["results"][0]
    assert row["granularity"] == "unknown"
    assert row["trade_gate"] is False
    assert row["trade_gate_reason"] == "available_at_unknown"
    assert isinstance(row["returns"]["1"], float)         # 研究侧照常算收益


# ══ 15) t100：双分母显式（输入总数 / 研究有效数 / 剔除总数）══════════════
def test_t100_dual_denominators_fixture(tmp_path):
    """黄忠 t96 读数：输入 20、研究有效 19、clock_anomaly 剔 1。三列必须显式且自洽。"""
    s = make_snapshot(str(tmp_path / "snap"), n_days=24, start="20250102")
    evs = make_events(s["days"])
    r = run_event_study(evs, str(tmp_path / "snap"), s["days"][-1])
    cov = r["coverage"]
    assert len(evs) == 20
    assert cov["n_events_input"] == 20
    assert cov["n_events_research_valid"] == len(r["results"]) == 19
    assert cov["n_excluded_total"] == len(r["excluded"]) == 1
    assert cov["n_events_total"] == 19                  # 旧字段向后兼容 = 研究有效
    assert cov["n_events_input"] == cov["n_events_research_valid"] + cov["n_excluded_total"]


def test_t100_dual_denominators_close_under_multi_exclusion(tmp_path):
    """四类排除（倒挂/缺时区/超asof/无会话）同时存在时，恒等式仍闭合。"""
    s = make_snapshot(str(tmp_path / "snap"), n_days=24, start="20250102")
    cal = s["days"]
    ok1 = _ev("600000.SH", "20250107", "18:00", "18:05", event_id="evt:ok1")
    ok2 = _ev("600036.SH", "20250108", "18:00", "18:05", event_id="evt:ok2")
    anomaly = _ev("000002.SZ", "20250107", "18:00", "17:00", event_id="evt:anomaly")
    notz = _ev("000001.SZ", "20250107", "18:00", "18:05", event_id="evt:notz")
    notz.pop("timezone")
    late = _ev("300750.SZ", cal[12], "18:00", "18:05", event_id="evt:late")
    far = _ev("600519.SH", cal[-1], "18:00", "18:05", event_id="evt:far")
    evs = [ok1, ok2, anomaly, notz, late, far]
    r = run_event_study(evs, str(tmp_path / "snap"), cal[6])       # asof = cal[6]
    cov = r["coverage"]
    # 实测：asof=cal[6] 时 late 与 far 都先被「晚于 asof」挡下（far 还轮不到 no_eligible_session）
    got = sorted((e["event_id"], e["reason"]) for e in r["excluded"])
    assert got == [("evt:anomaly", "clock_anomaly"),
                   ("evt:far", "event_after_snapshot_calendar"),
                   ("evt:late", "event_after_snapshot_calendar"),
                   ("evt:notz", "timezone_missing")], got
    assert cov["n_events_input"] == 6
    assert cov["n_events_research_valid"] == len(r["results"]) == 2
    assert cov["n_excluded_total"] == len(r["excluded"]) == 4
    assert cov["n_events_input"] == cov["n_events_research_valid"] + cov["n_excluded_total"]


def test_t100_no_eligible_session_closes_identity(tmp_path):
    """asof 放到最后一日：`far` 才会落到 no_eligible_session，恒等式同样闭合。"""
    s = make_snapshot(str(tmp_path / "snap"), n_days=24, start="20250102")
    cal = s["days"]
    good = _ev("600000.SH", "20250107", "18:00", "18:05", event_id="evt:good")
    far = _ev("600519.SH", cal[-1], "18:00", "18:05", event_id="evt:far")
    r = run_event_study([good, far], str(tmp_path / "snap"), cal[-1])
    assert [e["reason"] for e in r["excluded"]] == ["no_eligible_session"]
    cov = r["coverage"]
    assert (cov["n_events_input"], cov["n_events_research_valid"],
            cov["n_excluded_total"]) == (2, 1, 1)
    assert cov["n_excluded_no_eligible_session"] == 1


def test_t100_research_valid_is_not_inflated_and_unknown_not_zero(tmp_path):
    """分母是研究有效数，不是输入总数；缺行情的 unknown 不得填 0。"""
    s = make_snapshot(str(tmp_path / "snap"), n_days=24, start="20250102")
    cal = s["days"]
    good = _ev("600000.SH", "20250107", "18:00", "18:05", event_id="evt:good")
    nobar = _ev("999999.SZ", "20250107", "18:00", "18:05", event_id="evt:nobar")
    r = run_event_study([good, nobar], str(tmp_path / "snap"), cal[-1])
    cov = r["coverage"]
    assert cov["n_events_input"] == 2
    assert cov["n_events_research_valid"] == 2          # 两条都进了研究（缺 bar 仍是一行）
    assert cov["n_excluded_total"] == 0
    assert cov["1"]["n_events"] == 2                    # 分horizon 分母 = 研究有效
    assert cov["1"]["n_return"] == 1                    # 只有一条算得出收益
    assert cov["1"]["pct_return"] == 50.0               # 分母用 2，不是输入以外的数
    rows = {x["event_id"]: x for x in r["results"]}
    assert rows["evt:nobar"]["returns"]["1"] == "unknown"   # 不填 0


# ══ 16) t118 / P0-1：快照身份必须与 general_bt 同标准（声明值 vs 实测值）════
def test_p01_manifest_consistent_snapshot_is_reproducible(tmp_path):
    """① 快照与清单一致 → 正常出结果，且 reproducible=True 出现在 study 结果里。"""
    s = make_snapshot(str(tmp_path / "snap"), n_days=24, start="20250102")
    ev = _ev("600000.SH", "20250107", "18:00", "18:05", event_id="evt:ident:ok")
    r = run_event_study([ev], str(tmp_path / "snap"), s["days"][-1])
    snap = r["snapshot"]
    assert snap["reproducible"] is True
    assert snap["sha_mismatch"] is False
    assert snap["declared_sha256"] == snap["actual_sha256"] == snap["sha256"]


def test_p01_bars_changed_without_manifest_is_rejected(tmp_path):
    """② 只改 bars.parquet、不动 manifest → 必须 ContractError(snapshot_manifest_sha_mismatch)。

    修前（旧实现）这一步是**绿的**：它只读清单里的声明值，不与文件实测比对，
    于是按新数据算却挂旧身份 —— 这正是 P0-1 要堵的洞。
    """
    import pandas as pd
    s = make_snapshot(str(tmp_path / "snap"), n_days=24, start="20250102")
    snap = str(tmp_path / "snap")
    ev = _ev("600000.SH", "20250107", "18:00", "18:05", event_id="evt:ident:bad")

    # 先证明改前这份快照本身是好的
    r0 = run_event_study([ev], snap, s["days"][-1])
    assert r0["snapshot"]["reproducible"] is True

    # 只改 bars，不动 manifest
    fp = os.path.join(snap, "bars.parquet")
    df = pd.read_parquet(fp)
    df.loc[df.index[0], "close"] = float(df.loc[df.index[0], "close"]) * 1.01
    df.to_parquet(fp, index=False)

    with pytest.raises(ContractError) as ei:
        run_event_study([ev], snap, s["days"][-1])
    assert "snapshot_manifest_sha_mismatch" in str(ei.value), str(ei.value)
