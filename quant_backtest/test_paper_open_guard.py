# -*- coding: utf-8 -*-
"""v2.2 换股护栏 / 早盘时段诊断的金测（纯逻辑，不碰生产账户与分钟数据）。

背景：2026-11-13 首次真实 open 前的就绪性 dry-run 发现两个缺陷——
  ① 卖出段 del positions[c] 后，同票若仍在隔夜买入挂单里会被当首仓买回；
  ② 早盘触发 09:28 早于开盘，_assert_session 抛异常、包装脚本却 exit 0。
本文件把这两条固化成回归护栏；成交价/复权/抑制令全部 mock，跑得快且确定。
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paper_trade as P  # noqa: E402

# 日期字面量一律码点构造（防 Write/Edit 通道串味）
DAY = ''.join(chr(c) for c in (50, 48, 50, 54, 49, 49, 49, 52))  # 20261114


def _src(tag):
    return [{"s": "chanlun", "tag": tag, "dt": DAY}]


def _setup(tmp_path, monkeypatch):
    # v2.3 起挂单必须带名单时点契约；缺字段的旧挂单会被 open 硬拒。
    g = "%s-%s-%s 18:20:16" % (DAY[:4], DAY[4:6], DAY[6:])
    stamp = {"list_generated_at": g, "list_basis_date": DAY,
             "list_basis_source": "trade_basis"}
    acc = {
        "created": "test", "cash": 9_000_000.0, "realized_pnl": 0.0,
        "addon_used": 0.0,
        "positions": {
            "A.SZ": {"name": "A", "shares": 10000, "avg_cost": 10.0,
                     "opened": DAY, "cost_adj": 10.0},
            "B.SZ": {"name": "B", "shares": 10000, "avg_cost": 10.0,
                     "opened": DAY, "cost_adj": 10.0},
        },
        "pending_sells": [{"code": "A.SZ", "why": "盘中降级"}],
        "pending_buys": [
            {"code": "A.SZ", "name": "A", "tier": "T2", "sources": _src("3买")},
            {"code": "B.SZ", "name": "B", "tier": "T2", "sources": _src("3买")},
            {"code": "C.SZ", "name": "C", "tier": "T2", "sources": _src("3买")},
        ],
        "pending_buys_meta": {
            "generated_at": g, "basis_date": DAY,
            "trade_basis": "%s-%s-%s 收盘（测试）" % (DAY[:4], DAY[4:6], DAY[6:]),
            "risk_gate": {"weak_day": True},
        },
    }
    for b in acc["pending_buys"]:
        b.update(stamp)
    monkeypatch.setattr(P, "ACC", str(tmp_path / "account.json"))
    monkeypatch.setattr(P, "TRADES", str(tmp_path / "trades.jsonl"))
    monkeypatch.setattr(P, "EQUITY", str(tmp_path / "equity.jsonl"))
    monkeypatch.setattr(P, "load_suppression", lambda day: None)
    monkeypatch.setattr(P, "adj_factors", lambda codes, day: {})
    monkeypatch.setattr(P, "_load_live_picks", lambda: {
        "generated_at": g,
        "trade_basis": acc["pending_buys_meta"]["trade_basis"],
        "risk_gate": {"weak_day": True}, "stocks": []})

    def fake_px(codes, day, decision_time, **kw):
        # **kw 吸收 resolve_visible_prices 的扩展参数（2026-11-24 起有 max_wait=）。
        # 桩不接受新参数会让"签名升级"直接变成 TypeError，掩盖真实行为。
        assert "max_wait" not in kw or kw["max_wait"] is not None
        return {c: {"price": 10.0, "name": "", "price_source": "unit_test",
                    "price_visible_at": "unit_test"}
                for c in codes}

    monkeypatch.setattr(P, "resolve_visible_prices", fake_px)
    (tmp_path / "account.json").write_text(json.dumps(acc), encoding="utf-8")
    return acc


def _trades():
    out = []
    if os.path.exists(P.TRADES):
        for line in open(P.TRADES, encoding="utf-8"):
            if line.strip():
                out.append(json.loads(line))
    return out


def test_rules_version_v23():
    assert P.RULES["version"] == "v2.3"


def test_sold_stock_never_rebought_same_open(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    P.cmd_open(day=DAY, decision_time="09:42")
    acc = json.load(open(P.ACC, encoding="utf-8"))
    acts = _trades()

    assert "A.SZ" not in acc["positions"], "当日卖出的票不得在同一次 open 买回"
    assert not [t for t in acts if t["action"] == "BUY" and t["code"] == "A.SZ"]
    assert [t for t in acts if t["action"] == "SELL" and t["code"] == "A.SZ"]
    assert "C.SZ" in acc["positions"], "无关新票应正常建仓，护栏不能误伤"
    assert acc["rebound_blocked_last"]["codes"] == ["A.SZ"]
    assert acc["rebound_blocked_last"]["why"] == "same_day_sell_then_buy"
    assert len(acc["pending_buys"]) == 0 and len(acc["pending_sells"]) == 0
    assert all(t["rules"] == "v2.3" for t in acts)


def test_preopen_decision_is_actionable_error(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    with pytest.raises(RuntimeError) as e:
        P.cmd_open(day=DAY, decision_time="09:28")
    msg = str(e.value)
    assert "09:30" in msg and "触发" in msg, "报错必须指向可操作的修复动作"
    acc = json.load(open(P.ACC, encoding="utf-8"))
    assert len(acc["positions"]) == 2, "崩溃前不得改动账户"
    assert _trades() == [], "崩溃前不得写流水"


def test_guard_does_not_block_unrelated_add(tmp_path, monkeypatch):
    """护栏只拦卖出票；已持仓但没卖的票仍可走加仓分支。"""
    _setup(tmp_path, monkeypatch)
    P.cmd_open(day=DAY, decision_time="09:42")
    acts = _trades()
    assert any(t["action"] == "ADD" and t["code"] == "B.SZ" for t in acts)


SAT = ''.join(chr(c) for c in (50, 48, 50, 54, 49, 49, 49, 52))  # 20261114
MON = ''.join(chr(c) for c in (50, 48, 50, 54, 49, 49, 49, 54))  # 20261116
HOL = ''.join(chr(c) for c in (50, 48, 50, 54, 49, 48, 48, 49))  # 20261001


def test_trading_calendar_covers_future():
    """必须用 ts_trade_cal（覆盖未来），不能用只到数据日的历史日历。"""
    assert P.is_trading_day(SAT) == (False, "ts_trade_cal")
    assert P.is_trading_day(MON) == (True, "ts_trade_cal")
    assert P.is_trading_day(HOL) == (False, "ts_trade_cal"), "国庆节假日要挡住"


def test_main_skips_non_trading_day(tmp_path, monkeypatch, capsys):
    """周末 main 直接 SKIP：不调用 cmd_open、不写账户/流水，rc=0。"""
    monkeypatch.setattr(P, "ACC", str(tmp_path / "account.json"))
    monkeypatch.setattr(P, "TRADES", str(tmp_path / "trades.jsonl"))
    monkeypatch.setattr(P, "EQUITY", str(tmp_path / "equity.jsonl"))
    monkeypatch.setattr(P, "cmd_open",
                        lambda *a, **k: pytest.fail("非交易日不应调用 cmd_open"))
    monkeypatch.setattr(sys, "argv", ["paper_trade.py", "open",
                                      "--date", SAT, "--decision-time", "09:42"])
    rc = P.main()
    assert rc == 0
    assert "[SKIP]" in capsys.readouterr().out
    assert not os.path.exists(P.TRADES) and not os.path.exists(P.EQUITY)


# ── 2026-11-24 max_wait：分钟线落盘时序竞态的回归护栏 ─────────────────────
# 背景：TdxRtMinRoll 每 5 分钟落一个 part_*.parquet，启动时 glob 到的列表不含
# 之后落地的文件。实测 11-23 首片早 55s（侥幸成功）、11-24 首片晚 49s（失败）。
# 修复手段是「每轮重新 glob」。上面那条桩里的 **kw 只证明「签名升级不 TypeError」，
# 证明不了重试逻辑本身 —— 下面五条才是把它锁住的。
#
# 日历字面量沿用本文件的码点约定，不直接写日期。
ISO = "%s-%s-%s" % (DAY[:4], DAY[4:6], DAY[6:])


def _minute_root(tmp_path, monkeypatch):
    root = tmp_path / "ts_rt_min_roll"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(P, "MINUTE_ROOT", str(root))
    return root


def _write_part(root, day, name, rows):
    """rows = [(time_str, ts_code, open, close)]，写成 TdxRtMinRoll 的 part 布局。"""
    import pandas as pd
    d = root / ("d_" + day)
    d.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows, columns=["time", "ts_code", "open", "close"]).to_parquet(
        d / name, index=False)


def _fast_sleep(monkeypatch):
    """等待窗内不真睡（deadline 仍由真实时钟推进），把单条用例压到亚秒级。

    必须先存原函数再 patch：`setattr(_t, "sleep", fn)` 是改模块属性，
    fn 内部再叫 `_t.sleep` 就会调到自己 → RecursionError。
    """
    import time as _t
    real = _t.sleep
    monkeypatch.setattr(_t, "sleep", lambda s: real(min(float(s), 0.02)))


def test_max_wait_zero_keeps_no_wait_semantics(tmp_path, monkeypatch, capsys):
    """反向对照：max_wait=0（默认）无片时必须立刻返回 {}，不等待、不告警。"""
    import time as _t
    _minute_root(tmp_path, monkeypatch)
    t0 = _t.time()
    out = P.resolve_visible_prices(["600000.SH"], DAY, "09:42", max_wait=0)
    dt = _t.time() - t0
    assert out == {}
    assert dt < 0.5, "max_wait=0 不得引入等待，实际 %.2fs" % dt
    assert "WARN" not in capsys.readouterr().out


def test_max_wait_re_glob_sees_part_landing_during_wait(tmp_path, monkeypatch, capsys):
    """核心：首轮 glob 为空，等待窗内新 part 落地，第二轮必须能看到并成交。

    这是本次修复的唯一实际价值。把 glob 挪到 while 之外（11-24 之前的行为）
    时本条必红 —— 反向验证见交付说明。
    """
    import time as _t
    root = _minute_root(tmp_path, monkeypatch)
    assert not (root / ("d_" + DAY)).exists(), "起始必须无片，否则测不到等待"

    real = _t.sleep  # 同 _fast_sleep：先存原函数，否则自递归
    landed = {"done": False}

    def fake_sleep(sec):
        if not landed["done"]:
            _write_part(root, DAY, "part_0001.parquet",
                        [(ISO + " 09:35:00", "600000.SH", 10.0, 10.5)])
            landed["done"] = True
        real(min(float(sec), 0.02))

    monkeypatch.setattr(_t, "sleep", fake_sleep)
    out = P.resolve_visible_prices(["600000.SH"], DAY, "09:42", max_wait=3.0)
    assert out, "等待窗内落地的 part 未被看到 —— 竞态修复失效"
    assert out["600000.SH"]["price"] == 10.5
    assert out["600000.SH"]["price_source"] == "minute_last_close"
    assert "分钟线就绪" in capsys.readouterr().out


def test_max_wait_timeout_returns_empty_and_warns(tmp_path, monkeypatch, capsys):
    """超时：片在但无「09:30 之后、决策时刻之前」的线 → {} + WARN，不假装有价。"""
    root = _minute_root(tmp_path, monkeypatch)
    _write_part(root, DAY, "part_0000.parquet",
                [(ISO + " 09:29:00", "600000.SH", 10.0, 10.1)])
    _fast_sleep(monkeypatch)
    out = P.resolve_visible_prices(["600000.SH"], DAY, "09:40", max_wait=0.3)
    assert out == {}
    assert "WARN" in capsys.readouterr().out, "超时必须留痕，不能静默返回空"


def test_max_wait_never_prices_from_future_bar(tmp_path, monkeypatch, capsys):
    """反向对照：只有比决策时刻更晚的线（09:45 > 09:40）→ 仍必须 {}。

    等待绝不能变成「等到未来 bar 再取值」，那会破坏 I1 时点单调性。
    """
    root = _minute_root(tmp_path, monkeypatch)
    _write_part(root, DAY, "part_0000.parquet",
                [(ISO + " 09:45:00", "600000.SH", 10.0, 11.9)])
    _fast_sleep(monkeypatch)
    out = P.resolve_visible_prices(["600000.SH"], DAY, "09:40", max_wait=0.3)
    assert out == {}, "未来 bar 不得用于成交定价"


def test_max_wait_0930_uses_auction_bar(tmp_path, monkeypatch):
    """09:30 档判据不同：必须有 09:30:00 那根，且取 auction_open 而非 close。"""
    root = _minute_root(tmp_path, monkeypatch)
    _write_part(root, DAY, "part_0000.parquet",
                [(ISO + " 09:30:00", "600000.SH", 10.25, 10.3)])
    out = P.resolve_visible_prices(["600000.SH"], DAY, "09:30", max_wait=1.0)
    assert out["600000.SH"]["price"] == 10.25, "09:30 档必须取 open（集合竞价）"
    assert out["600000.SH"]["price_source"] == "auction_open_0930"


def test_max_wait_warn_reports_real_seconds_not_fixed_five(tmp_path, monkeypatch, capsys):
    """WARN 里的秒数必须是真实等待预算，不能固定报 5。

    2026-11-24 前的实现是 `sleep(...)` 后 `waited += 5.0`，剩余预算不足 5 秒时
    只睡零点几秒却记 5 秒，日志「等 5s」系统性虚高。本条钉住这个读数。
    """
    import re
    root = _minute_root(tmp_path, monkeypatch)
    _write_part(root, DAY, "part_0000.parquet",
                [(ISO + " 09:29:00", "600000.SH", 10.0, 10.1)])
    _fast_sleep(monkeypatch)
    out = P.resolve_visible_prices(["600000.SH"], DAY, "09:40", max_wait=0.6)
    assert out == {}
    txt = capsys.readouterr().out
    m = re.search(r"等 ([0-9.]+)s", txt)
    assert m, "WARN 必须带秒数：%r" % txt
    reported = float(m.group(1))
    assert reported < 5.0, "旧实现固定报 5s；实际只等了 %.1fs" % reported
    assert reported <= 0.7, "报的 %.1fs 不能超过 max_wait=0.6 的预算" % reported
