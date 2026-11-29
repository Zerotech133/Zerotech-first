# -*- coding: utf-8 -*-
"""弱市闸门 C 方案回归（2026-11-26 老田批准）+ 量纲修正回归（2026-11-29）。

覆盖 ``_weak_market_state`` 的双向交易日约束：
  lag = _trading_lag(情绪基准, 清单基准) ∈ [0, basis_lag_max]
  aft = _trading_lag(清单基准, 快照生成日) ∈ [0, 1]

六个场景与裁定取证脚本 ``_weakday_gate_ruling_probe_20261126.py`` 逐条对齐：
  S1 盘前重跑 lag=0/aft=1 放行（C 新增覆盖，旧硬门误拒）
  S2 常规 18:20 调度 lag=1/aft=0 放行（行为不变）
  S3 11-16 旧陷阱 lag=1/aft=0 放行（数据差 1 交易日属盘前正常）
  S4 陈旧快照 lag=3 拒绝
  S5 未来情绪基准 lag=-1/aft=1 拒绝（提案 B 的未来函数漏洞，C 的下界防线；
      aft 取合法值以单独暴露 lag 下界，避免被 aft 门兜底成假阴性）
  S6 生成日超前 aft=3 拒绝（C 的 aft 上界防线）
  S7 生成日早于清单基准 aft=-1 拒绝（aft 双向）

2026-11-29 量纲修正（老田指令「执行情绪阈值口径差异」）：WEAK_DAY 由
旧量表 score_max=30/prob_min=70 改为 K97 ±100 量纲 overall_bear_max=-10。
S1/S2 改传显著偏空值保住「判弱」断言；S3（偏多日）断言翻转 weak=False；
新增 S8（11-27 实际中性值 score=1/prob=53 必须 weak=False，变异锚点）、
S9（显著偏空 weak=True，闸门功能不丢）。

全部离线：快照写入 tempfile 自建目录，monkeypatch 模块级 QB，不读写真实 reports。
日期字面量一律码点构造，避免本机输出通道把数字串味。
"""
import json
import os
import sys
import tempfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
PORTAL = os.path.dirname(HERE)
sys.path.insert(0, PORTAL)

import build_todays_picks as B  # noqa: E402


def _d8(codes):
    return "".join(chr(c) for c in codes)


# 20261113 / 20261116 / 20261120 / 20261124 / 20261125 / 20261126 / 20261128
D13 = _d8((0x32, 0x30, 0x32, 0x36, 0x31, 0x31, 0x31, 0x33))
D16 = _d8((0x32, 0x30, 0x32, 0x36, 0x31, 0x31, 0x31, 0x36))
D20 = _d8((0x32, 0x30, 0x32, 0x36, 0x31, 0x31, 0x32, 0x30))
D24 = _d8((0x32, 0x30, 0x32, 0x36, 0x31, 0x31, 0x32, 0x34))
D25 = _d8((0x32, 0x30, 0x32, 0x36, 0x31, 0x31, 0x32, 0x35))
D26 = _d8((0x32, 0x30, 0x32, 0x36, 0x31, 0x31, 0x32, 0x36))
D28 = _d8((0x32, 0x30, 0x32, 0x36, 0x31, 0x31, 0x32, 0x38))


def _ts(d8):
    return d8[:4] + "-" + d8[4:6] + "-" + d8[6:] + "T08:15:00+08:00"


def _snap(ts_day, basis, score=6, prob=66):
    return {"ts": _ts(ts_day), "trade_date": ts_day,
            "basis_asof": basis, "overall": score, "prob": prob}


@pytest.fixture
def put_snap(monkeypatch):
    """把模块级 QB 指到临时目录，写入一份 premarket_latest.json。

    关键一：交易日历 _open_trade_days() 也从 QB 读（data/tdx/ts_trade_cal）。
    若只换 QB 不固定日历，lag/aft 会全变 None，「拒绝类」用例随即变成
    假阳性（任何实现都拒）。故先在真实 QB 下取到日历再注入。
    关键二：临时目录由 tempfile 自建且不回收——pytest 的 tmp_path 清理会
    触发本机沙箱批量删除守卫（SystemExit 1），与测试本身无关。
    """
    real_cal = B._open_trade_days()
    assert real_cal, "弱市闸门测试依赖真实 A 股交易日历"
    monkeypatch.setattr(B, "_open_trade_days", lambda: real_cal)
    tmp = tempfile.mkdtemp(prefix="weakday_gate_")
    monkeypatch.setattr(B, "QB", tmp)

    def _put(snap):
        rp = os.path.join(tmp, "reports")
        os.makedirs(rp, exist_ok=True)
        with open(os.path.join(rp, "premarket_latest.json"), "w", encoding="utf-8") as f:
            json.dump(snap, f, ensure_ascii=False)

    return _put


def test_s1_preopen_rerun_lag0_aft1_accepted(put_snap):
    """S1：11-25 盘前重跑（快照为 11-25 生成、情绪覆盖 11-24、基准 11-24）必须放行。"""
    put_snap(_snap(D25, D24, score=-20, prob=11))
    out = B._weak_market_state(D24)
    assert out is not None, "C 方案必须覆盖 aft=1 的盘前重跑边界"
    assert out["lag_td"] == 0
    assert out["weak"] is True


def test_s2_regular_1830_dispatch_unchanged(put_snap):
    """S2：昨晚 18:20 常规调度（lag=1/aft=0）行为不得改变。"""
    put_snap(_snap(D25, D24, score=-20, prob=11))
    out = B._weak_market_state(D25)
    assert out is not None
    assert out["lag_td"] == 1
    assert out["weak"] is True


def test_s3_old_trap_lag1_aft0_accepted(put_snap):
    """S3：11-16 旧陷阱场景（数据基准 11-13、生成日 11-16、清单基准 11-16）。

    lag=1 属盘前正常，11-17 修的上界判据继续放行；C 方案不改变这一结论。
    ★ 2026-11-29 量纲修正：score=16/prob=86（K97 映射自洽的偏多日）
    不再判弱——旧阈值 prob>=70 把偏多日判成弱市（方向反转缺陷），
    本例断言由 weak=True 翻转为 False，锁「偏多不联动」。
    """
    put_snap(_snap(D16, D13, score=16, prob=86))
    out = B._weak_market_state(D16)
    assert out is not None
    assert out["lag_td"] == 1
    assert out["weak"] is False


def test_s4_stale_basis_lag3_rejected(put_snap):
    """S4：情绪基准落后 3 个交易日必须拒绝（上界防线）。"""
    put_snap(_snap(D25, D20))
    assert B._weak_market_state(D25) is None


def test_s5_future_basis_lag_negative_rejected(put_snap):
    """S5：情绪基准晚于清单基准（lag=-1）且 aft=1 合法时必须拒绝。

    这是提案「只判 lag 上界」的未来函数漏洞——负数不满足 lag>1，
    若不补下界会拿未来情绪缩今天的名单。aft 特意取合法值（1），
    确保本例只由 lag 下界拦截，不被 aft 门兜底而掩盖变异。
    """
    put_snap(_snap(D25, D25))
    assert B._weak_market_state(D24) is None


def test_s6_future_snapshot_aft3_rejected(put_snap):
    """S6：快照生成日超前清单基准 3 个交易日（aft=3）必须拒绝。"""
    put_snap(_snap(D28, D24))
    assert B._weak_market_state(D24) is None


def test_s7_snapshot_before_basis_aft_negative_rejected(put_snap):
    """S7：快照生成日早于清单基准（aft=-1）同样拒绝，aft 也双向。"""
    put_snap(_snap(D24, D24))
    assert B._weak_market_state(D25) is None


def test_s8_neutral_band_not_weak(put_snap):
    """S8（2026-11-29 量纲修正）：中性日不判弱。

    score=1/prob=53 正是 11-27 生产快照实际值（sigmoid(1/9)=53 与 K97
    映射吻合）。旧阈值 score_max=30 把整个中性带吞进弱市（本例在旧
    口径下 weak=True），修正后必须 weak=False——这是本次缺陷的直接
    复现用例，也是「阈值改回旧行为必须 FAIL」的变异锚点。
    """
    put_snap(_snap(D25, D24, score=1, prob=53))
    out = B._weak_market_state(D25)
    assert out is not None
    assert out["weak"] is False


def test_s9_clear_bear_still_linked(put_snap):
    """S9（2026-11-29 量纲修正）：显著偏空仍联动弱市（闸门功能不丢）。

    score=-16/prob=14 为 K97 映射自洽的显著偏空（sigmoid(-16/9)≈14），
    低于 overall_bear_max=-10，弱市联动必须继续触发——修正只删量纲
    漂移的假阳性，不删闸门本身。
    """
    put_snap(_snap(D25, D24, score=-16, prob=14))
    out = B._weak_market_state(D25)
    assert out is not None
    assert out["weak"] is True
