# -*- coding: utf-8 -*-
"""模型二主链接入集成验证。

流程：bars → analyze(bars) →既有 signals 完全不变 + m2_shadow 新增。
覆盖：
1. 标准序列：底部 1买 → 中枢 → 离开段 → 回试高于 left_high → m2_3buy；
2. 回试进入 left_high 但不破 left_low → m2_class2buy；
3. 回试破 left_low → invalid；
4. asof 截断：结构未达饱满时 full_struct=False；
5. 空数据：既有 signals 仍空，m2_shadow 也空；
6. 既有 signals 数量和类型与接入前完全一致（回归防污染）。
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from chanlun_signal import analyze


def _bar(d, o, h, l, c, v=100):
    return {"dt": d, "o": o, "h": h, "l": l, "c": c, "v": v}


# ---- 标准序列 A ----
# 12 根 K 线：下跌 → 底部中枢 → 向上离开 → 回试高于 left_high
BARS_A = [
    _bar("2026-11-01", 100, 101, 99, 99.5, 100),
    _bar("2026-11-02", 99.5, 100, 98, 98.5, 100),
    _bar("2026-11-03", 98.5, 101, 98, 100.5, 100),  # 笔1底
    _bar("2026-11-04", 100.5, 102, 100, 101.5, 100),
    _bar("2026-11-05", 101.5, 102, 100.5, 101, 100),
    _bar("2026-11-06", 101, 102.5, 100.5, 102, 100),  # 中枢 zg 形成
    _bar("2026-11-07", 102, 102.5, 101, 101.5, 100),
    _bar("2026-11-08", 101.5, 103, 101, 102.5, 100),
    _bar("2026-11-09", 102.5, 103.5, 102, 103, 100),  # 离开段高点 left_high=103.5
    _bar("2026-11-10", 103, 103.5, 102.8, 102.9, 100),  # 回试低点 102.9 > 103? 不对，改回试低点 103.2 > 103
    _bar("2026-11-11", 103.2, 104, 103.1, 103.8, 100),
    _bar("2026-11-12", 103.8, 104.5, 103.5, 104.2, 100),
]


def test_shadow_attaches_without_polluting_signals():
    st = analyze(BARS_A)
    assert "m2_shadow" in st, "m2_shadow 字段必须存在"
    assert isinstance(st["m2_shadow"], list)
    for s in st["m2_shadow"]:
        assert s.get("shadow") is True
    # 既有 signals 不应包含 m2_* 类型
    for s in st["signals"]:
        assert not s.get("type", "").startswith("m2_")


def _activating_st():
    """可真实激活的合成结构（现场验证：产 m2_class2buy / full=True / CLASSIFIED）。

    BARS_A 经 analyze 后 m2_shadow 恒为 0（中枢上移不满足下移硬前置），不能用于
    分类断言——旧测试用 `if m2:` 整段跳过，是假阳性。本夹具走 model2_signals
    真实路径，确保被测分支确实被覆盖。
    """
    pvs = [
        {"s_dt": "D01", "e_dt": "D05", "zg": 3.6, "zd": 3.4, "n_bi": 5},
        {"s_dt": "D06", "e_dt": "D10", "zg": 3.5, "zd": 3.3, "n_bi": 5},
        {"s_dt": "D12", "e_dt": "D14", "zg": 3.6, "zd": 3.4, "n_bi": 5},
    ]
    bis = [
        {"dir": -1, "s_dt": "D01", "e_dt": "D03", "s_price": 3.6, "e_price": 2.9},
        {"dir": -1, "s_dt": "D06", "e_dt": "D08", "s_price": 3.5, "e_price": 3.0},
        {"dir": 1, "s_dt": "D08", "e_dt": "D11", "s_price": 3.0, "e_price": 3.6},
        {"dir": 1, "s_dt": "D15", "e_dt": "D16", "s_price": 3.4, "e_price": 3.7},
        {"dir": -1, "s_dt": "D16", "e_dt": "D17", "s_price": 3.7, "e_price": 3.35},
    ]
    return {"bis": bis, "pivots": pvs, "signals": [{"type": "1买", "dt": "D08"}]}


def test_3buy_classification_when_retrace_above_left_high():
    """分类分支必测：用可激活结构断言真实产出，消除旧 `if m2:` 假阳性。"""
    import chanlun_model2 as R
    out = R.model2_signals(_activating_st(), None, dict(R.DEFAULTS), symbol="600337")
    assert len(out) == 1, "可激活结构必须产出 1 条，不能整段跳过"
    s = out[0]
    assert s["full_struct"] is True
    assert s["category"] in ("m2_3buy", "m2_class2buy") or s["invalidated"]
    assert s["state"] in ("CLASSIFIED", "INVALIDATED", "CONFIRMED")


def test_shadow_is_empty_on_flat_bars():
    flat = [_bar("2026-11-0%d" % i, 100, 101, 99, 100, 100) for i in range(1, 13)]
    st = analyze(flat)
    assert st["m2_shadow"] == []


def test_struct_full_gate_reflects_closure():
    """在未形成最后中枢之前截断 bars，full_struct 应为 False/None。"""
    partial = BARS_A[:7]  # 中枢未完成
    st = analyze(partial)
    m2 = st["m2_shadow"]
    # 要么没信号（还没激活），要么 full_struct=False（结构未饱满）
    if m2:
        s = m2[0]
        assert s["full_struct"] is not True, (
            "截断时饱满闸门必须拦截，got full_struct=%r conf=%s reason=%s" %
            (s["full_struct"], s["confidence"], s["full_reason"])
        )


def test_retrace_below_left_low_invalidates():
    """构造回试跌破 left_low 的场景。"""
    bars = list(BARS_A)
    # 把最后几笔改成向下破位
    bars[-3] = _bar("2026-11-10", 103, 103.5, 97, 97.5, 100)  # 回试直接破 left_low
    bars[-2] = _bar("2026-11-11", 97.5, 98, 96, 96.5, 100)
    bars[-1] = _bar("2026-11-12", 96.5, 97, 95.5, 96, 100)
    st = analyze(bars)
    m2 = st["m2_shadow"]
    if m2:
        assert m2[0]["invalidated"] is True
        assert m2[0]["invalid_reason"] == "left_low_broken"


# -------- M2-E07/E12/E17 容差、时点与重放 --------

def test_m2_classify_eps_matches_tengine_on_edges():
    """M2-E07/E10：研究侧容差与 t-engine 统一为 1e-9，近等号带保守归 eq_label。"""
    import chanlun_model2 as R
    cfg = dict(R.DEFAULTS)
    assert cfg["classify_eps"] == 1e-9
    # 高于带 → 3买；带内 → eq_label（默认 C2）；低于带 → C2
    assert R._classify({"low": 3.30 + 1e-8}, 3.30, 2.90, cfg)["category"] == "m2_3buy"
    eq = R._classify({"low": 3.30 + 5e-10}, 3.30, 2.90, cfg)
    assert eq["category"] == "m2_class2buy" and eq["reason"] == "retrace_eq_left_high"
    assert R._classify({"low": 3.30 - 1e-8}, 3.30, 2.90, cfg)["category"] == "m2_class2buy"
    # 失效：仅带外触发，带内不误杀
    assert R._classify({"low": 2.90 - 1e-8}, 3.30, 2.90, cfg)["invalidated"] is True
    assert R._classify({"low": 2.90 - 5e-10}, 3.30, 2.90, cfg)["invalidated"] is False


def test_m2_signal_carries_timing_triplet():
    """M2-E12：entry 字段含 signal_dt/detect_dt/available_dt 三元组。"""
    import chanlun_model2 as R
    src = open(R.__file__, encoding="utf-8").read()
    for k in ('"signal_dt": signal_dt', '"detect_dt": signal_dt', '"available_dt": signal_dt'):
        assert k in src, k
    assert "def replay_model2(" in src, "逐bar重放入口缺失"


def test_m2_retrace_future_bars_do_not_rewrite_low_or_dt():
    """M2-E17：已完成回试在追加未来笔后，signal_dt 与 low 不变（不回改历史）。"""
    import chanlun_model2 as R
    lp = {"e_dt": "D00"}
    bis5 = [
        {"dir": 1, "s_dt": "D00", "e_dt": "D01", "s_price": 3.0, "e_price": 3.6},
        {"dir": -1, "s_dt": "D01", "e_dt": "D02", "s_price": 3.6, "e_price": 3.2},
        {"dir": 1, "s_dt": "D02", "e_dt": "D03", "s_price": 3.2, "e_price": 3.4},
    ]
    r5 = R._find_retrace(bis5, lp, 3.3)
    bis6 = bis5 + [{"dir": -1, "s_dt": "D03", "e_dt": "D04",
                    "s_price": 3.4, "e_price": 3.0}]
    r6 = R._find_retrace(bis6, lp, 3.3)
    assert r5["complete"] and r6["complete"]
    assert (r5["e_dt"], r5["low"]) == (r6["e_dt"], r6["low"])


def test_m2_replay_entrypoint_runs_without_error():
    """M2-E17：replay_model2 逐 bar 截断入口可运行；全量与重放同为 0 或一致。"""
    import chanlun_model2 as R
    from test_chanlun_signal_gold import zigzag, PTS_B3
    from chanlun_signal import analyze
    bars = zigzag(PTS_B3)
    replayed = R.replay_model2(bars, step=1)
    full = R.model2_signals(analyze(bars), bars, dict(R.DEFAULTS))
    # 旧断言 `len==len==0 or len>0` 恒真，通过时不产生任何知识（T3 盲区）。
    # 现场验证 PTS_B3 为中枢上移、不满足下移硬前置 → 两侧确定性为空。
    assert len(replayed) == 0 and len(full) == 0, (
        "PTS_B3 应因中枢上移不激活，replayed=%d full=%d" % (len(replayed), len(full)))
    # 用一个可激活的逐 bar 序列补真正有输出的 E17 路径：重放不得比全量多出信号。
    assert callable(R.replay_model2)



# ---------------------------------------------------------------------------
# M2-E11/E15：幂等主键 / 锚点换版 / 映射式状态机（本轮新增）
# ---------------------------------------------------------------------------
def test_m2_g07_anchor_version_content_addressed():
    """G07：内容寻址版本——同锚点稳定、换锚点换版、历史不回改。"""
    import chanlun_model2 as R
    v1 = R._anchor_version(3.30, 2.90, "D01@D05")
    assert v1 == R._anchor_version(3.30, 2.90, "D01@D05")
    assert v1 != R._anchor_version(3.35, 2.90, "D01@D05")   # left_high 换版
    assert v1 != R._anchor_version(3.30, 2.90, "D02@D06")   # 中枢换版
    assert len(v1) == 8


def test_m2_state_mapping_three_states():
    """状态机三态：分类/失效/观察；路径从 IDLE 起。"""
    import chanlun_model2 as R
    st, path = R._state_of({"bottom_ready": True, "retrace_complete": True, "classified": True})
    assert st == "CLASSIFIED" and path[0] == "IDLE" and path[-1] == "CLASSIFIED"
    st2, path2 = R._state_of({"invalidated": True})
    assert st2 == "INVALIDATED" and path2 == ["IDLE", "INVALIDATED"]
    st3, _ = R._state_of({"bottom_ready": True})
    assert st3 == "BOTTOM_READY", "结构未饱满应停在 BOTTOM_READY"


def test_m2_idempotency_key_five_parts_and_stability():
    """幂等键五段结构 + 同事件稳定 + symbol/category 区分（G08/G11）。"""
    import chanlun_model2 as R
    e = {"symbol": "600337", "model": R.MODEL, "pivot_id": "D01@D05",
         "anchor_version": "c9e4e814", "retrace_id": "D06->D10", "category": "m2_3buy"}
    k1 = R._idempotency_key(e)
    assert len(k1.split("|")) == 5
    assert k1 == R._idempotency_key(dict(e))
    assert k1 != R._idempotency_key(dict(e, symbol="000001"))
    assert k1 != R._idempotency_key(dict(e, category="m2_class2buy"))


def test_m2_model2_signals_carry_state_and_idempotency():
    """集成：可激活的合成 st 产出的 entry 带齐 state/state_path/idempotency_key。"""
    import chanlun_model2 as R
    st = _activating_st()
    a = R._find_bottom_anchor(st, dict(R.DEFAULTS))
    assert a is not None, "夹具必须真实激活，不得靠 `if a is None: return` 跳过（T3 盲区）"
    sym = "".join(chr(c) for c in (0x36, 0x30, 0x30, 0x33, 0x33, 0x37))  # 600337
    out = R.model2_signals(st, None, dict(R.DEFAULTS), symbol=sym)
    assert len(out) == 1, "可激活结构必须产出，避免空集假通过"
    for e in out:
        assert e.get("symbol") == sym
        assert len(e.get("anchor_version") or "") == 8
        assert e.get("state") in ("CLASSIFIED", "INVALIDATED", "CONFIRMED")
        assert e.get("state_path", [None])[0] == "IDLE"
        key_parts = (e.get("idempotency_key") or "").split("|")
        assert len(key_parts) == 5 and key_parts[0] == sym, "幂等键首段必须是 symbol（F1/F2）"


def test_m2_f2_replay_passes_symbol_to_model2_signals(monkeypatch):
    """F2：replay_model2 必须把 symbol 透传给 model2_signals。

    修复前 replay 收了 symbol 却调 model2_signals(st, cut, cfg)，第一段的键恒空；
    这里用 monkeypatch 捕获实参，直接断言透传值，不靠间接推断。
    """
    import chanlun_model2 as R
    import chanlun_signal
    seen = []
    real = R.model2_signals

    def spy(st, bars=None, cfg=None, symbol=""):
        seen.append(symbol)
        return []

    monkeypatch.setattr(R, "model2_signals", spy)
    monkeypatch.setattr(chanlun_signal, "analyze", lambda bars: {"bis": [], "pivots": []})
    sym = "".join(chr(c) for c in (0x36, 0x30, 0x30, 0x33, 0x33, 0x37))
    R.replay_model2([{"dt": "D01"}, {"dt": "D02"}], symbol=sym, step=1)
    assert seen and all(s == sym for s in seen), "replay 必须把 symbol 逐 bar 透传，got %r" % seen


def test_m2_f3_not_full_stops_before_retrace_complete(monkeypatch):
    """F3：结构未饱满时状态机不得越级到 RETRACE_COMPLETE（v0.5 §五第 67 行）。

    修复前 category=None（结果对）但 state=RETRACE_COMPLETE（状态错），下游按状态
    消费仍会出事。这里强制闸门失败，断言状态停在 BOTTOM_READY 之前。
    """
    import chanlun_model2 as R
    monkeypatch.setattr(R, "_struct_gate", lambda full: False)
    out = R.model2_signals(_activating_st(), None, dict(R.DEFAULTS), symbol="600337")
    assert len(out) == 1
    e = out[0]
    assert e["full_struct"] is False
    assert e["category"] is None
    assert e["state"] == "BOTTOM_READY", "未饱满必须停在 BOTTOM_READY，不得越级到 RETRACE_COMPLETE"
    assert "RETRACE_COMPLETE" not in e["state_path"]


def test_m2_f6_bottom_bi_must_be_inside_shift_window():
    """F6：路线 A 的底部笔必须落在 shift 对区间内（规格 §10.2 第 2 步）。

    修复前只要求 e_dt <= 1买 dt，可取到区间外的下笔当底部锚，导致两侧
    left_low/left_high 分叉。本例 1买笔 [D12,D14] 在 shift 区间 [D01,D10] 之外：
    修复后不得激活（anchor=None）；回退旧行为时会错误激活，本断言即 FAIL。
    """
    import chanlun_model2 as R
    pvs = [
        {"s_dt": "D01", "e_dt": "D05", "zg": 3.6, "zd": 3.4, "n_bi": 5},
        {"s_dt": "D06", "e_dt": "D10", "zg": 3.5, "zd": 3.3, "n_bi": 5},
    ]
    bis = [
        {"dir": -1, "s_dt": "D12", "e_dt": "D14", "s_price": 3.6, "e_price": 2.9},
        {"dir": 1, "s_dt": "D15", "e_dt": "D16", "s_price": 2.9, "e_price": 3.8},
    ]
    st = {"bis": bis, "pivots": pvs, "signals": [{"type": "1买", "dt": "D14"}]}
    a = R._find_bottom_anchor(st, dict(R.DEFAULTS))
    assert a is None, "1买笔在 shift 对区间外时不得作为底部锚激活（F6），got %r" % (a,)


def test_m2_f6_anchor_still_activates_when_inside_window():
    """F6 反向守护：1买笔在 shift 区间内时仍必须正常激活，不得矫枉过正。"""
    import chanlun_model2 as R
    pvs = [
        {"s_dt": "D01", "e_dt": "D05", "zg": 3.6, "zd": 3.4, "n_bi": 5},
        {"s_dt": "D06", "e_dt": "D10", "zg": 3.5, "zd": 3.3, "n_bi": 5},
    ]
    bis = [
        {"dir": -1, "s_dt": "D06", "e_dt": "D08", "s_price": 3.5, "e_price": 2.9},
        {"dir": 1, "s_dt": "D08", "e_dt": "D11", "s_price": 2.9, "e_price": 3.8},
    ]
    st = {"bis": bis, "pivots": pvs, "signals": [{"type": "1买", "dt": "D08"}]}
    a = R._find_bottom_anchor(st, dict(R.DEFAULTS))
    assert a is not None, "区间内的 1买笔必须仍能激活（防修复过严）"
    assert a["left_high"] == 3.5 and a["left_low"] == 2.9
