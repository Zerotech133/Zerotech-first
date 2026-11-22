# -*- coding: utf-8 -*-
# 手动检查脚本，不是 pytest 用例，不要加 test_ 前缀。
# 本文件用 case() 在**模块级**逐个执行全部 12 个 case，末尾 assert len(PASS)==12；
# 一旦命名为 test_*.py，pytest 会在**收集期**导入并执行整份脚本，任一时点快照
# case 失败都会让「从仓根跑全量 pytest」在收集阶段 rc=2 中断（2026-11-20 实测：
# 11955 collected, 1 error）。故改名为 *_check.py，只手动跑：
#   python -X utf8 tools/tests/paper_trade_temporal_suppress_check.py
# 若将来要进 CI，请重写成真 pytest 用例（tmp_path 夹具替代写死日期），
# 再改回 test_* 前缀并登记进 tools/test_gate.ps1 的 tools_key。
"""paper_trade v2 行为检查（手动脚本，非 pytest 用例）：决策时点定价（I1）+ 抑制令感知。

时点快照：case 11/12 依赖 20261113 当日的生产流水与抑制令
（quant_backtest/data/paper/trades.jsonl、C:/项目/deliverables/preopen_suppressed_20261113.json）。
生产流水随时间前进后，「历史流水全为 v1」这类断言会**如期**失败——这表示快照已过期，
不等于脚本坏掉；需要复核当日结论时请自行核对两个文件，不要改断言去凑绿。

纪律：
  · 用 importlib.util.spec_from_file_location 真实加载（不用 exec，__file__ 必须真实）；
  · 所有账户/流水/分钟行情/抑制令都指向临时目录，绝不碰生产文件；
  · 日期字面量一律码点构造，输出通道串味不可信。
"""
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import time
from contextlib import redirect_stdout

import pandas as pd

FP = "C:/项目/老田的AI助手/quant_backtest/paper_trade.py"
PROD_ACC = "C:/项目/老田的AI助手/quant_backtest/data/paper/account.json"
PROD_TRADES = "C:/项目/老田的AI助手/quant_backtest/data/paper/trades.jsonl"
AUDIT = "C:/项目/老田的AI助手/var/audit"


def D(seq):
    return "".join(chr(c) for c in seq)


DAY = D([50, 48, 50, 54, 49, 49, 49, 51])      # 20261113
PREV = D([50, 48, 50, 54, 49, 49, 49, 50])     # 20261112
ISO = DAY[:4] + "-" + DAY[4:6] + "-" + DAY[6:]
CODE = "000001.SZ"
CONSUMER = "quant_backtest/paper_trade.py"

_mtime0 = (os.path.getmtime(PROD_ACC), os.path.getmtime(PROD_TRADES))
_eq0_path = os.path.join(os.path.dirname(PROD_ACC), "equity.jsonl")
_eq0 = os.path.getmtime(_eq0_path) if os.path.isfile(_eq0_path) else None


def load(path=FP, name="pt_probe"):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def sandbox():
    """造一个完全隔离的临时世界，返回 (mod, tmp, iso)。"""
    tmp = tempfile.mkdtemp(prefix="pt_test_")
    qb = os.path.join(tmp, "quant_backtest")
    os.makedirs(qb)
    os.makedirs(os.path.join(tmp, "portal", "data"))
    os.makedirs(os.path.join(tmp, "deliverables"))
    d = os.path.join(tmp, "minutes", "d_" + DAY)
    os.makedirs(d)

    rows = []
    for hhmm, o, c in (("09:30", 10.0, 10.0), ("09:40", 10.4, 10.5),
                       ("09:41", 10.6, 10.8), ("09:42", 10.9, 11.0),
                       ("09:45", 11.1, 11.2)):
        rows.append({"ts_code": CODE, "time": ISO + " " + hhmm + ":00",
                     "open": o, "close": c, "high": max(o, c),
                     "low": min(o, c), "vol": 1000.0, "amount": 10000.0,
                     "_fetched_at": ISO + " " + hhmm + ":15"})
    pd.DataFrame(rows).to_parquet(os.path.join(d, "part_000001.parquet"),
                                  index=False)

    picks = {"generated_at": ISO + " 22:23:00", "trade_basis": PREV,
             "risk_gate": {"weak_day": False},
             "stocks": [{"code": CODE, "name": "测试票", "tier": "T2",
                         "sources": []}]}
    with open(os.path.join(tmp, "portal", "data", "todays_picks.json"),
              "w", encoding="utf-8") as f:
        json.dump(picks, f, ensure_ascii=False)

    m = load()
    m.HERE = qb
    m.PAPER_DIR = os.path.join(qb, "data", "paper")
    m.ACC = os.path.join(m.PAPER_DIR, "account.json")
    m.TRADES = os.path.join(m.PAPER_DIR, "trades.jsonl")
    m.EQUITY = os.path.join(m.PAPER_DIR, "equity.jsonl")
    m.MINUTE_ROOT = os.path.join(tmp, "minutes")
    m.DELIVERABLES = os.path.join(tmp, "deliverables")
    return m, tmp


def write_suppression(tmp, **overrides):
    j = {"schema": "preopen_suppressed/v1", "exec_day": DAY,
         "action": "suppress", "reason": "测试用抑制令",
         "consumers": ["tools/review/close_review.py",
                       "zerobound-kg/factor_proto/paper_engine.py",
                       "zerobound-kg/factor_proto/portfolio_today.py",
                       CONSUMER]}
    j.update(overrides)
    p = os.path.join(tmp, "deliverables", "preopen_suppressed_" + DAY + ".json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(j, f, ensure_ascii=False)
    return p


def seed_account(m, *, positions=None, pending_buys=None, pending_sells=None):
    acc = {"created": ISO + " 08:00:00", "rules": dict(m.RULES),
           "cash": 10_000_000.0, "positions": positions or {},
           "pending_buys": pending_buys if pending_buys is not None else
           [{"code": CODE, "name": "测试票", "tier": "T2",
             # 名单时点契约：open 会硬判倒挂，夹具必须带基准日；
             # 通道闸门 fail-closed，夹具必须带有效 chanlun 买点。
             "sources": [{"s": "chanlun", "tag": "3买"}],
             "list_generated_at": ISO + " 22:23:00",
             "list_basis_date": DAY, "list_basis_source": "trade_basis"}],
           "pending_sells": pending_sells or [], "realized_pnl": 0.0}
    os.makedirs(os.path.dirname(m.ACC), exist_ok=True)
    m._atomic_write_json(m.ACC, acc)
    return acc


def run(fn):
    """捕获 stdout 返回 (result, text)。"""
    buf = io.StringIO()
    with redirect_stdout(buf):
        r = fn()
    return r, buf.getvalue()


PASS = []


def case(name, fn):
    fn()
    PASS.append(name)
    print("  OK", name)


# ── 1. 版本与废弃标注 ───────────────────────────────────────────────
def t_version():
    m = load()
    assert str(m.RULES["version"]).startswith("v2"), m.RULES["version"]  # 规则升档不再锁死小版本
    assert "DEPRECATED" in (m._today_open_prices.__doc__ or "")
    assert hasattr(m, "resolve_visible_prices") and hasattr(m, "load_suppression")
case("v2 版本 + open 取价函数已标废弃", t_version)


# ── 2. 盘中决策：只取决策时刻前已可见的价 ───────────────────────────
def t_visible_0942():
    m, tmp = sandbox()
    try:
        out = m.resolve_visible_prices([CODE], DAY, "09:42")
        assert CODE in out
        q = out[CODE]
        assert abs(q["price"] - 10.8) < 1e-9, ("取到未来价/旧价", q)
        assert abs(q["price"] - 10.0) > 1e-9, "仍回填 09:30 开盘价"
        assert q["price_source"] == "minute_last_close"
        assert q["price_visible_at"] == ISO + " 09:41:00"
        assert q["price_visible_at"] < ISO + " 09:42:00"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
case("09:42 成交价 = 09:41 已可见收盘，不是 09:30 开盘", t_visible_0942)


# ── 3. 09:30 集合竞价特例 ──────────────────────────────────────────
def t_auction():
    m, tmp = sandbox()
    try:
        out = m.resolve_visible_prices([CODE], DAY, "09:30")
        assert CODE in out, "09:30 开盘单无法定价"
        assert abs(out[CODE]["price"] - 10.0) < 1e-9
        assert out[CODE]["price_source"] == "auction_open_0930"
        assert out[CODE]["price_visible_at"] == ISO + " 09:30:00"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
case("09:30 集合竞价用当日 open 并显式标注，不算回填", t_auction)


# ── 4. 无可见价不成交，绝不回退 ─────────────────────────────────────
def t_no_fallback():
    m, tmp = sandbox()
    try:
        assert m.resolve_visible_prices(["999999.SZ"], DAY, "09:42") == {}
        r31 = m.resolve_visible_prices([CODE], DAY, "09:31")
        assert r31[CODE]["price_visible_at"] == ISO + " 09:30:00", \
            "09:31 决策只能取 09:30 那根，不能取到 09:31 或更晚"
        assert r31[CODE]["price"] == 10.0
        assert m.resolve_visible_prices([], DAY, "09:42") == {}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
case("无可见分钟数据 → 不成交，不回退 open/实时价", t_no_fallback)


# ── 5. 可复算 ──────────────────────────────────────────────────────
def t_reproducible():
    m, tmp = sandbox()
    try:
        a = m.resolve_visible_prices([CODE], DAY, "09:42")
        b = m.resolve_visible_prices([CODE], DAY, "09:42")
        assert a == b
        assert m._resolve_day(DAY) == DAY
        assert m._resolve_day(None) == time.strftime("%Y%m%d")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
case("同一 (day, decision_time) 复算结果逐字段一致", t_reproducible)


# ── 6. 非交易时段阻断 ───────────────────────────────────────────────
def t_session():
    m, tmp = sandbox()
    try:
        for bad in ("16:30", "12:00", "08:00", "9:42"):
            try:
                m.resolve_visible_prices([CODE], DAY, bad)
            except RuntimeError:
                continue
            raise AssertionError("非交易时刻未阻断：" + bad)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
case("盘后/午休/格式错误一律阻断，不许补录开盘单", t_session)


# ── 7. 抑制日 open：不写账户、不写流水 ───────────────────────────────
def t_open_suppressed():
    m, tmp = sandbox()
    try:
        write_suppression(tmp)
        seed_account(m)
        before = open(m.ACC, "rb").read()
        r, text = run(lambda: m.cmd_open(DAY, "09:42"))
        assert r == 0, r
        assert "[SKIP]" in text, text
        assert open(m.ACC, "rb").read() == before, "抑制日改写了账户"
        assert not os.path.exists(m.TRADES), "抑制日写交易流水"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
case("抑制日 open → [SKIP] rc=0，账户与流水零改动", t_open_suppressed)


# ── 8. 抑制令字段损坏：失败关闭 ─────────────────────────────────────
def t_suppression_fail_closed():
    m, tmp = sandbox()
    try:
        variants = [
            {"schema": "preopen_suppressed/v0"},
            {"action": "UNKNOWN"},
            {"exec_day": PREV},
            {"consumers": ["tools/review/close_review.py"]},
        ]
        for v in variants:
            write_suppression(tmp, **v)
            try:
                m.load_suppression(DAY)
            except RuntimeError:
                continue
            raise AssertionError("损坏的抑制令未阻断：%s" % v)
        os.remove(os.path.join(tmp, "deliverables",
                               "preopen_suppressed_" + DAY + ".json"))
        assert m.load_suppression(DAY) is None
        write_suppression(tmp, action="allow")
        assert m.load_suppression(DAY) is None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
case("schema/action/exec_day/consumers 不符一律抛错，不静默放行", t_suppression_fail_closed)


# ── 9. 抑制日 review：不发买单，但保留止损卖出 ───────────────────────
def t_review_suppressed():
    m, tmp = sandbox()
    try:
        write_suppression(tmp)
        pos = {CODE: {"name": "测试票", "shares": 1000, "avg_cost": 20.0,
                      "opened": PREV, "snapshot": {}}}
        seed_account(m, positions=pos, pending_buys=[], pending_sells=[])
        m._cur_price_map = lambda codes: {CODE: 18.0}   # 浮亏 -10%
        _, text = run(lambda: m.cmd_review(DAY))
        acc = json.load(open(m.ACC, encoding="utf-8"))
        assert not acc["pending_buys"], acc["pending_buys"]
        assert len(acc["pending_sells"]) == 1, acc["pending_sells"]
        assert "[review] 抑制日" in text
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
case("抑制日不生成买入挂单；止损卖出判定保留（只减敞口）", t_review_suppressed)


# ── 10. 正常日 open：成交价=可见价，流水带完整时点证据 ────────────────
def t_open_normal():
    m, tmp = sandbox()
    try:
        seed_account(m)
        _, text = run(lambda: m.cmd_open(DAY, "09:42"))
        rows = [json.loads(x) for x in open(m.TRADES, encoding="utf-8") if x.strip()]
        assert len(rows) == 1, rows
        r = rows[0]
        assert r["action"] == "BUY"
        assert abs(r["price"] - 10.8) < 1e-9, ("成交价不是可见价", r["price"])
        assert r["rules"] == m.RULES["version"], r["rules"]
        assert r["price_source"] == "minute_last_close"
        assert r["price_visible_at"] == ISO + " 09:41:00"
        assert r["decision_time"] == ISO + " 09:42:00"
        assert r["exec_basis"] == "visible_minute_close_before_decision"
        assert "open" not in r, "流水里不应出现裸 open 成交价字段"
        acc = json.load(open(m.ACC, encoding="utf-8"))
        assert abs(acc["positions"][CODE]["avg_cost"] - 10.8) < 1e-9
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
case("正常日按可见价成交，流水含 decision_time / price_source / visible_at", t_open_normal)


# ── 11. 历史 v1 样本隔离清单 ────────────────────────────────────────
def t_quarantine():
    p = os.path.join(AUDIT, "paper_trade_v1_quarantine_" + DAY + ".json")
    assert os.path.isfile(p), "缺少 v1 样本隔离清单"
    j = json.load(open(p, encoding="utf-8"))
    assert j["training_usable"] is False
    assert j["n_records"] == 6, j["n_records"]
    assert all(x["rules"] == "v1" for x in j["records"])
    assert j["fill_bias_vs_decision_time_pct_mean"] > 1.0
    src = [json.loads(x) for x in open(PROD_TRADES, encoding="utf-8") if x.strip()]
    assert all(x.get("rules") == "v1" for x in src), "历史流水被改写"
case("历史 6 条 v1 样本整批隔离，原流水未改写", t_quarantine)


# ── 12. 抑制令登记了本消费方 + 生产文件零副作用 ─────────────────────
def t_registered_and_no_side_effect():
    j = json.load(open("C:/项目/deliverables/preopen_suppressed_" + DAY + ".json",
                       encoding="utf-8"))
    assert CONSUMER in j["consumers"], j["consumers"]
    assert len(j["consumers"]) == 4
    assert any("[SKIP]" in x for x in j["not_affected"])
    m = load()
    assert m.SUP_CONSUMER_ID in j["consumers"]
    assert (os.path.getmtime(PROD_ACC), os.path.getmtime(PROD_TRADES)) == _mtime0
    # 净值入账启用后 equity.jsonl 长期存在；零副作用的判据是「本次未改写」，
    # 不再用「文件不存在」这个已失效的前提。
    assert (os.path.getmtime(_eq0_path)
            if os.path.isfile(_eq0_path) else None) == _eq0
case("抑制令已登记第 4 消费方；生产账户/流水/净值零改动", t_registered_and_no_side_effect)


print("\nPASSED %d/%d" % (len(PASS), 12))
assert len(PASS) == 12
