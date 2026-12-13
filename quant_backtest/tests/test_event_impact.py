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
    assert row["anchor_rule"] == "next_session_open"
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
    assert row["anchor"] == d and row["anchor_rule"] == "same_day_open_after_publish"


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
    assert a1["anchor"] == a2["anchor"] == env["days"][11]
    assert a1["anchor_rule"] == a2["anchor_rule"] == "next_session_open"


# ── 4) 时钟倒挂 → 剔除，不修正 ──────────────────────────────────────────
def test_clock_anomaly_excluded_not_fixed(env):
    d = env["days"][10]
    ev = _ev("000002.SZ", d, "18:00", "17:00")     # first_seen 早于 published
    r = run_event_study([ev], env["snap"], env["days"][-5])
    assert r["results"] == []
    assert r["excluded"][0]["reason"] == "clock_anomaly"


# ── 5) 契约拒绝：缺 id / source_version / first_seen_at / 时区 ─────────
@pytest.mark.parametrize("missing", ["event_id", "source_version", "first_seen_at", "timezone"])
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
    assert r["excluded"][0]["reason"] == "after_asof"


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
