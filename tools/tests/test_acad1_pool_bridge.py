# -*- coding: utf-8 -*-
"""tools/acad1_pool_bridge.py 单测（2026-11-29 诸葛亮补，覆盖驱动第 11 个文件）。

336 行的 ACAD1 池 → D1 裁决桥。两条历史修复注释都在 main() 的守卫里（stale 提示
不硬拒 / projection 单日视图缺 CN 要 REFUSED 而不是「无事可做」），本文件锁的是
它之前那一步的**纯决策函数**：

  1. decide(item) —— ACAD1 池条目 → D1 五档。四条规则有严格优先级，
     搞错顺序会把「已标风险的票」判成 BUY：
       risk_flags 非空 → HOLD（ACAD1 已标风险，D1 不硬顶）
       signal 含卖 → SELL
       selection_reason 含买 或 signal 含买 → BUY
       其余 → HOLD
     置信度来自 score 归一：0.45 + 0.25×score/100，clamp [0.45, 0.70]；
     带风险 -0.10，无买点依据 -0.05。**不另造数字**。
  2. _gid(code) —— 股票代码 → 腾讯行情 gid。两个容易踩的默认：
     无后缀一律当 sz（不猜 sh）；后缀大小写敏感（`.sh` 小写不被识别）。
  3. _resolve_token_file() —— 凭据路径配置化（断言用 Path.as_posix()，
     Windows 上 str(Path("/a/b")) 会变成 "\\a\\b"）（2026-11-16 从硬编码绝对路径改来，
     因为硬编码会把本机目录结构推进 PUBLIC 仓库、被 pre-push 公开面护栏阻断）。
"""
from __future__ import annotations

import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import acad1_pool_bridge as APB  # noqa: E402


# ---------------------------------------------------------------------- decide
def _item(**kw):
    """默认构造一条「ACAD1 买点候选」——与 2026-11-16 实测的 29 只同形。"""
    base = {"signal": "基础信号：买点", "selection_reason": "基础信号：买点",
            "risk_flags": [], "score": 90}
    base.update(kw)
    return base


def test_decide_buy_from_reason():
    r = APB.decide(_item())
    assert r["tier"] == "BUY"
    assert "买点" in r["why"]


def test_decide_buy_from_signal_only():
    r = APB.decide(_item(signal="买", selection_reason=""))
    assert r["tier"] == "BUY"


def test_decide_sell_beats_buy():
    """规则 2 在规则 3 之前：signal 含卖 时即便 reason 含买也判 SELL。"""
    r = APB.decide(_item(signal="卖点出现", selection_reason="基础信号：买点"))
    assert r["tier"] == "SELL"
    assert "卖点" in r["why"]


def test_decide_sell_uppercase():
    r = APB.decide(_item(signal="SELL NOW", selection_reason=""))
    assert r["tier"] == "SELL"


def test_decide_sell_case_insensitive():
    r = APB.decide(_item(signal="sell", selection_reason=""))
    assert r["tier"] == "SELL"


def test_decide_risk_flags_beat_everything():
    """★ 规则 1 优先：ACAD1 已标风险 → HOLD，即便信号是买点也不硬顶。"""
    r = APB.decide(_item(risk_flags=["流动性不足"]))
    assert r["tier"] == "HOLD"
    assert "风险标记" in r["why"]
    assert "流动性不足" in r["why"]


def test_decide_risk_flags_beat_sell_too():
    """带风险时连 SELL 也不出（风险标记优先级最高）。"""
    r = APB.decide(_item(signal="卖点", risk_flags=["停牌风险"]))
    assert r["tier"] == "HOLD"


def test_decide_hold_without_buy_evidence():
    r = APB.decide(_item(signal="横盘", selection_reason="无明显信号"))
    assert r["tier"] == "HOLD"
    assert "无可采信买点依据" in r["why"]


# ---- 置信度公式 ----
def test_confidence_at_score_90():
    """0.45 + 0.25×0.90 = 0.675。"""
    assert APB.decide(_item(score=90))["confidence"] == 0.675


def test_confidence_lower_clamp_at_score_0():
    """score=0 → 0.45（下界）。"""
    assert APB.decide(_item(score=0))["confidence"] == 0.45


def test_confidence_upper_clamp():
    """score=100 → 0.70（上界）；score=200 也不超过 0.70。"""
    assert APB.decide(_item(score=100))["confidence"] == 0.70
    assert APB.decide(_item(score=200))["confidence"] == 0.70


def test_confidence_negative_score_floored():
    assert APB.decide(_item(score=-50))["confidence"] == 0.45


def test_confidence_score_as_string():
    """ACAD1 的 score 有时是字符串 —— float() 必须吃得下。"""
    assert APB.decide(_item(score="90"))["confidence"] == 0.675


def test_confidence_missing_score_treated_as_zero():
    it = _item()
    del it["score"]
    assert APB.decide(it)["confidence"] == 0.45


def test_confidence_penalty_with_risk_flags():
    """带风险再降 0.10：0.675 - 0.10 = 0.575。"""
    assert APB.decide(_item(score=90, risk_flags=["x"]))["confidence"] == 0.575


def test_confidence_penalty_without_buy_evidence():
    """无买点依据降 0.05：0.675 - 0.05 = 0.625。"""
    r = APB.decide(_item(score=90, signal="横盘", selection_reason="无"))
    assert r["confidence"] == 0.625


def test_confidence_floor_is_dead_code():
    """已知死路径：`max(0.30, ...)` 两处都进不去 —— 下界 0.45，降完最低 0.35。

    锁住是为了将来有人把下界调低（比如改成 0.20）时，这条会先红，
    强制重新审视「0.30 这个地板到底还要不要」。
    """
    assert APB.decide(_item(score=0, risk_flags=["x"]))["confidence"] == 0.35
    assert APB.decide(_item(score=0, signal="横盘",
                            selection_reason="无"))["confidence"] == 0.40


def test_decide_empty_item():
    """全空条目 → HOLD，不抛。"""
    r = APB.decide({})
    assert r["tier"] == "HOLD"
    assert r["confidence"] == 0.40       # 0.45 - 0.05


def test_decide_only_three_tiers():
    """D1 五档里这个桥只出 BUY / SELL / HOLD 三档。"""
    seen = {APB.decide(_item())["tier"], APB.decide(_item(signal="卖"))["tier"],
            APB.decide({})["tier"]}
    assert seen == {"BUY", "SELL", "HOLD"}


# ------------------------------------------------------------------------ _gid
@pytest.mark.parametrize("code,expect", [
    ("600100.SH", "sh600100"),
    ("000001.SZ", "sz000001"),
    ("300750.SZ", "sz300750"),
    ("601318.SH", "sh601318"),
])
def test_gid_with_suffix(code, expect):
    assert APB._gid(code) == expect


def test_gid_no_suffix_defaults_to_sz():
    """★ 无后缀一律当 sz —— 不猜 sh。给 600xxx 不带后缀会得到 sz600100（错市场）。

    锁住这个默认：调用方必须带后缀，否则行情取错（或取不到）。
    """
    assert APB._gid("600100") == "sz600100"


def test_gid_lowercase_suffix_not_recognized():
    """★ 后缀大小写敏感：`.sh` 小写不被识别 → 落到 sz 分支。"""
    assert APB._gid("600100.sh") == "sz600100"
    assert APB._gid("600100.SH") == "sh600100"


def test_gid_suffix_check_is_on_whole_string():
    """`.SH` 检查的是**整串结尾**，不是 split 后的第二段。

    所以 `600100.SH.X`（结尾是 .X）走 sz 分支 → `sz600100`，
    但代码主体仍是 split(".")[0] 的 600100。锁住这个组合行为。
    """
    assert APB._gid("600100.SH.X") == "sz600100"


def test_gid_int_code():
    assert APB._gid(600100) == "sz600100"


def test_gid_empty():
    assert APB._gid("") == "sz"


# ------------------------------------------------------------- _resolve_token_file
def test_token_file_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("ACAD1_PORTAL_TOKEN_FILE", str(tmp_path / "tok"))
    assert APB._resolve_token_file().name == "tok"


def test_token_file_env_wins_over_env_local(monkeypatch, tmp_path):
    monkeypatch.setenv("ACAD1_PORTAL_TOKEN_FILE", str(tmp_path / "from_env"))
    local = tmp_path / ".env.local"
    local.write_text("ACAD1_PORTAL_TOKEN_FILE=/from/file\n", encoding="utf-8")
    monkeypatch.setattr(APB, "REPO", tmp_path)
    assert APB._resolve_token_file().name == "from_env"


def test_token_file_from_env_local(monkeypatch, tmp_path):
    monkeypatch.delenv("ACAD1_PORTAL_TOKEN_FILE", raising=False)
    (tmp_path / ".env.local").write_text(
        "# 注释行\nACAD1_PORTAL_TOKEN_FILE=/vault/tok\nOTHER=1\n", encoding="utf-8")
    monkeypatch.setattr(APB, "REPO", tmp_path)
    assert APB._resolve_token_file().as_posix() == "/vault/tok"


def test_token_file_env_local_strips_quotes(monkeypatch, tmp_path):
    """值可能被引号包着，两种引号都要剥。"""
    monkeypatch.delenv("ACAD1_PORTAL_TOKEN_FILE", raising=False)
    (tmp_path / ".env.local").write_text(
        'ACAD1_PORTAL_TOKEN_FILE="/vault/a b"\n', encoding="utf-8")
    monkeypatch.setattr(APB, "REPO", tmp_path)
    assert APB._resolve_token_file().as_posix() == "/vault/a b"
    (tmp_path / ".env.local").write_text(
        "ACAD1_PORTAL_TOKEN_FILE='/vault/c'\n", encoding="utf-8")
    assert APB._resolve_token_file().as_posix() == "/vault/c"


def test_token_file_env_local_bom_tolerated(monkeypatch, tmp_path):
    """带 BOM 的 .env.local 也要能读（用 utf-8-sig）。"""
    monkeypatch.delenv("ACAD1_PORTAL_TOKEN_FILE", raising=False)
    (tmp_path / ".env.local").write_bytes(
        "\ufeffACAD1_PORTAL_TOKEN_FILE=/vault/bom\n".encode("utf-8"))
    monkeypatch.setattr(APB, "REPO", tmp_path)
    assert APB._resolve_token_file().as_posix() == "/vault/bom"


def test_token_file_env_local_empty_value_ignored(monkeypatch, tmp_path):
    """值为空视为没配 → 继续找，最终 SystemExit。"""
    monkeypatch.delenv("ACAD1_PORTAL_TOKEN_FILE", raising=False)
    (tmp_path / ".env.local").write_text("ACAD1_PORTAL_TOKEN_FILE=\n", encoding="utf-8")
    monkeypatch.setattr(APB, "REPO", tmp_path)
    with pytest.raises(SystemExit):
        APB._resolve_token_file()


def test_token_file_missing_config_exits_with_hint(monkeypatch, tmp_path):
    """★ 没配就 SystemExit 并给出两条配置方式 —— 不能悄悄用空 token 去请求。"""
    monkeypatch.delenv("ACAD1_PORTAL_TOKEN_FILE", raising=False)
    monkeypatch.setattr(APB, "REPO", tmp_path)
    with pytest.raises(SystemExit) as ei:
        APB._resolve_token_file()
    msg = str(ei.value)
    assert "ACAD1_PORTAL_TOKEN_FILE" in msg
    assert ".env.local" in msg


def test_token_file_no_env_local_file(monkeypatch, tmp_path):
    monkeypatch.delenv("ACAD1_PORTAL_TOKEN_FILE", raising=False)
    monkeypatch.setattr(APB, "REPO", tmp_path)
    with pytest.raises(SystemExit):
        APB._resolve_token_file()


def test_token_file_env_local_without_the_key(monkeypatch, tmp_path):
    monkeypatch.delenv("ACAD1_PORTAL_TOKEN_FILE", raising=False)
    (tmp_path / ".env.local").write_text("OTHER=1\n", encoding="utf-8")
    monkeypatch.setattr(APB, "REPO", tmp_path)
    with pytest.raises(SystemExit):
        APB._resolve_token_file()


# ------------------------------------------------------------------- last_close
def test_last_close_returns_none_on_error(monkeypatch):
    """行情取不到返回 None（不造价）—— 不能编一个收盘价出来。"""
    import urllib.error
    def boom(*a, **k):
        raise urllib.error.URLError("no network")
    monkeypatch.setattr(APB.urllib.request, "build_opener",
                        lambda *a, **k: type("O", (), {"open": staticmethod(boom)})())
    assert APB.last_close("600100.SH") is None


def test_last_close_parses_qfqday(monkeypatch):
    """优先取 qfqday（前复权），取最后一根的收盘（第 3 列，下标 2）。"""
    import io as _io
    import json as _json
    payload = {"data": {"sh600100": {"qfqday": [
        ["2026-11-27", "10.0", "10.5", "11.0", "9.9", "1000"],
        ["2026-11-28", "10.5", "11.2", "11.5", "10.4", "1200"],
    ]}}}
    class R:
        def read(self): return _json.dumps(payload).encode()
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(APB.urllib.request, "build_opener",
                        lambda *a, **k: type("O", (), {"open": staticmethod(lambda *x, **y: R())})())
    assert APB.last_close("600100.SH") == 11.2


def test_last_close_falls_back_to_day(monkeypatch):
    """没有 qfqday 时退回 day。"""
    import json as _json
    payload = {"data": {"sz000001": {"day": [["2026-11-28", "10", "12.34", "13", "9", "1"]]}}}
    class R:
        def read(self): return _json.dumps(payload).encode()
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(APB.urllib.request, "build_opener",
                        lambda *a, **k: type("O", (), {"open": staticmethod(lambda *x, **y: R())})())
    assert APB.last_close("000001.SZ") == 12.34


def test_last_close_empty_bars_returns_none(monkeypatch):
    import json as _json
    payload = {"data": {"sh600100": {"qfqday": []}}}
    class R:
        def read(self): return _json.dumps(payload).encode()
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(APB.urllib.request, "build_opener",
                        lambda *a, **k: type("O", (), {"open": staticmethod(lambda *x, **y: R())})())
    assert APB.last_close("600100.SH") is None
