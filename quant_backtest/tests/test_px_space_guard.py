# -*- coding: utf-8 -*-
"""中枢比较量纲守卫（2026-12-13 t75）。

守什么
------
中枢 zg/zd 由 market_scan 用**原始** high/low 算出（真实价格空间）；
而 `px()` 返回 `adj_close`（cumprod 归一化，**上市首日≈1**，实测 kfac≈0.17~0.49）。
⇒ **adj 价恒小于 raw 中枢价** ⇒ 「收盘跌破中枢上沿」恒成立
  ⇒ 历史事故：三买失效线**每笔都在买入当日击穿**。

**方向与直觉相反**：不是「复权价更高」，而是「归一化到≈1 所以远低于」。
按「复权价更高」写守卫，不等号会反，测试会变成永远通过。

怎么守（判据 = 数比较点，不是查写法）
------------------------------------
`px_raw(` 在引擎里**只允许出现在 `_vs_zg` 内**（本文件数它的调用点数）。
「只有一处」是可数的事实；「没有违规写法」是数不清的事实
（实测 grep / 简单 AST 对现有三处写法均 0 命中，见报告 §已知无效做法）。
"""
import ast
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "quant_backtest"))
import backtest_engine_v2 as eng  # noqa: E402

ENGINE = os.path.join(REPO, "quant_backtest", "backtest_engine_v2.py")


# ── ① 判据：px_raw 的调用点只有一处，且在 _vs_zg 内 ────────────────────────
def test_px_raw_has_exactly_one_call_site_inside_vs_zg():
    src = open(ENGINE, encoding="utf-8").read()
    tree = ast.parse(src)
    calls = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "px_raw":
            calls.append(node.lineno)
    assert len(calls) == 1, "px_raw 调用点应恰好 1 处（唯一入口），实际 %d 处：%s" % (
        len(calls), calls)

    # 该调用必须在 _vs_zg 函数体内
    vs_zg = next(n for n in ast.walk(tree)
                 if isinstance(n, ast.FunctionDef) and n.name == "_vs_zg")
    lo = min(x.lineno for x in ast.walk(vs_zg) if isinstance(x, ast.Call)
             and getattr(x.func, "id", "") == "px_raw") if calls else -1
    assert lo == calls[0], (
        "唯一的 px_raw 调用必须落在 _vs_zg 内，实际在 L%d（_vs_zg 内为 L%d）" % (calls[0], lo))


def test_three_sites_all_go_through_vs_zg():
    """三个原有比较点必须全部调用 _vs_zg（否则说明有人绕过了唯一入口）。"""
    src = open(ENGINE, encoding="utf-8").read()
    n = src.count("_vs_zg(s, day,")
    assert n >= 3, "应有 ≥3 处 _vs_zg 调用（追高门槛/三买失效/位置差闸门），实际 %d" % n


# ── ② 语义：与手工 px_raw 计算一致 ───────────────────────────────────────
def test_vs_zg_ratio_matches_manual_px_raw():
    eng._ensure_loaded(None)
    code = next(iter(eng.books))
    day = str(eng.books[code]["trade_date"].astype(str).iloc[-1])
    raw = eng.px_raw(code, day, "close")
    zg = raw * 1.02
    got = eng._vs_zg(code, day, zg, "ratio", "close")
    assert got == pytest.approx(raw / zg - 1.0)


def test_vs_zg_below_matches_manual_comparison():
    eng._ensure_loaded(None)
    code = next(iter(eng.books))
    day = str(eng.books[code]["trade_date"].astype(str).iloc[-1])
    raw = eng.px_raw(code, day, "close")
    assert eng._vs_zg(code, day, raw * 1.02, "below", "close") is True
    assert eng._vs_zg(code, day, raw * 0.98, "below", "close") is False


def test_vs_zg_returns_none_when_missing():
    assert eng._vs_zg("NO_SUCH_CODE", "20251215", 1.0) is None
    eng._ensure_loaded(None)
    code = next(iter(eng.books))
    day = str(eng.books[code]["trade_date"].astype(str).iloc[-1])
    assert eng._vs_zg(code, day, None) is None


# ── ③ 负控：注入历史 bug（px_raw → px），必须可观测 ──────────────────────
def test_injected_adj_price_makes_below_always_true(monkeypatch):
    """把 _vs_zg 内部依赖的 px_raw 换成 px（adj），`below` 必须恒为 True。

    这就是历史事故的形态：adj≈1 恒小于 raw 中枢≈2.7 ⇒ 「跌破」恒成立。
    本用例证明**换错函数会被测出来**，而不是静默。
    """
    eng._ensure_loaded(None)
    code = next(iter(eng.books))
    day = str(eng.books[code]["trade_date"].astype(str).iloc[-1])
    raw = eng.px_raw(code, day, "close")
    adj = eng.px(code, day, "close")
    assert adj < raw, "前提：adj 必须小于 raw（归一化到上市首日≈1）"

    # 中枢上沿取在**现价之下**（zg = raw*0.98）→ 正常情况「未跌破」
    # 注意：这个方向我自己先写反过一次（写成 raw*1.02 却期望 False）——
    # 正是本卡警告的「照直觉写会反」，留在这里当反面教材。
    zg = raw * 0.98
    assert eng._vs_zg(code, day, zg, "below", "close") is False   # 正常：未跌破

    monkeypatch.setattr(eng, "px_raw", eng.px)                   # 注入 bug
    assert eng._vs_zg(code, day, zg, "below", "close") is True    # 恒真 ← 事故形态
