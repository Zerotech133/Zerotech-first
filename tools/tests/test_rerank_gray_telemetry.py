# -*- coding: utf-8 -*-
"""kb_rerank_service + llm_telemetry 的单元测试。

覆盖的关键契约（这些都是线上不能破的）：
  1 灰度档位 fail-safe：非法 mode 一律当 off
  2 候选数硬上限 20（实测候选 50 无增益且慢 75%）
  3 模型未就绪时**不**同步加载（会阻塞 36s+），而是跳过 + 触发后台预热
  4 任何异常都必须降级返回原顺序，绝不抛、绝不返回空
  5 shadow 模式**不改**返回顺序，只产出对照样本
  6 埋点门面：台账不可用时不抛、不阻断；连续失败达阈值后熔断
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(r"C:/项目/老田的AI助手")
KB = REPO / "tools" / "kb_corpus"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def svc_mod():
    if str(KB) not in sys.path:
        sys.path.insert(0, str(KB))
    return _load("kb_rerank_service_test", KB / "kb_rerank_service.py")


@pytest.fixture(scope="module")
def tel_mod():
    return _load("llm_telemetry_test", REPO / "tools" / "llm_telemetry.py")


# ───────────────────────── 灰度服务 ─────────────────────────

def test_非法档位归零(svc_mod):
    """非法 mode 必须 fail-safe 到 off，不能进未知分支。"""
    assert svc_mod.RerankService(mode="bogus").mode == "off"
    assert svc_mod.RerankService(mode="").mode == "off"
    assert svc_mod.RerankService(mode="ON").mode == "off"   # 大小写敏感，只认小写


def test_候选数硬上限(svc_mod):
    """候选必须夹在 1..50；默认 20（社区实测 50 无增益且慢 75%）。"""
    assert svc_mod.RerankService(mode="on").candidates == 20
    assert svc_mod.RerankService(mode="on", candidates=999).candidates == 50
    assert svc_mod.RerankService(mode="on", candidates=0).candidates == 1
    assert svc_mod.RerankService(mode="on", candidates=-5).candidates == 1


def test_off档位完全不动(svc_mod):
    """off 档：原样返回、rerank_applied=False、且不触发预热线程。"""
    s = svc_mod.RerankService(mode="off")
    hits = [{"id": 1, "title": "a", "text": "x"}, {"id": 2, "title": "b", "text": "y"}]
    out = s.rerank_hits("问题", hits)
    assert out["rerank_applied"] is False
    assert out["rerank_skip_reason"] == "disabled"
    assert out["hits"] == hits
    assert s.stats["skipped_disabled"] == 1


def test_模型未就绪必须降级不阻塞(svc_mod):
    """未就绪时不能同步加载模型（冷加载 36s），必须跳过并触发后台预热。

    ★ 真正要验证的契约是「**请求路径不等模型加载**」：
      用一个 sleep 30 秒的阻塞桩模拟冷加载，若 rerank_hits 同步等它，
      本测试会超时失败。当前写法用后台线程 + 计数无法区分调用来源（竞态），
      因此改为耗时断言 —— 这才是线上真正担心的失败模式。
    """
    import time

    s = svc_mod.RerankService(mode="on")
    s._warm_state = "cold"

    def _slow_load():
        time.sleep(30)          # 模拟冷加载 36s
        raise RuntimeError("预热桩：不需要真实模型")

    s._load_model = _slow_load

    t0 = time.time()
    out = s.rerank_hits("问题", [{"id": 1, "title": "a", "text": "x"},
                                 {"id": 2, "title": "b", "text": "y"}])
    elapsed = time.time() - t0

    assert out["rerank_applied"] is False
    assert out["rerank_skip_reason"] == "not_ready"
    assert len(out["hits"]) == 2
    # 请求必须在 1 秒内返回（模型加载在后台线程里进行）
    assert elapsed < 1.0, "rerank_hits 阻塞了 %.1fs（不该同步加载模型）" % elapsed


def test_空命中与过少命中(svc_mod):
    s = svc_mod.RerankService(mode="on")
    assert s.rerank_hits("问题", [])["rerank_skip_reason"] == "empty_hits"
    assert s.rerank_hits("问题", [{"id": 1}])["rerank_skip_reason"] == "too_few_hits"


def test_精排异常必须降级不抛(svc_mod):
    """模型推理抛异常时，必须回退到原顺序并带上错误说明，不得抛给调用方。"""
    s = svc_mod.RerankService(mode="on")
    s._warm_state = "ready"

    class _Boom:
        def predict(self, pairs):
            raise RuntimeError("模拟推理失败")

    s._load_model = lambda: _Boom()
    hits = [{"id": 1, "title": "a", "text": "x"}, {"id": 2, "title": "b", "text": "y"}]
    out = s.rerank_hits("问题", hits)
    assert out["rerank_applied"] is False
    assert out["rerank_skip_reason"] == "error"
    assert "RuntimeError" in out["rerank_error"]
    assert out["hits"] == hits          # 原样返回，顺序不变


def test_shadow模式不改顺序只产样本(svc_mod):
    """shadow 的定义：算 rerank 但不改返回顺序。"""
    s = svc_mod.RerankService(mode="shadow")
    s._warm_state = "ready"

    class _Fake:
        def predict(self, pairs):
            # 让第 2 篇得分最高 —— 若顺序被改，top1 会变
            return [0.1 if i != 1 else 0.9 for i in range(len(pairs))]

    s._load_model = lambda: _Fake()
    hits = [{"id": "1", "title": "a", "text": "x"},
            {"id": "2", "title": "b", "text": "y"}]
    out = s.rerank_hits("问题", hits)
    assert out["rerank_applied"] is False
    assert [h["id"] for h in out["hits"]] == ["1", "2"]     # 顺序未变
    assert out["shadow_sample"] is not None
    assert out["shadow_sample"]["rerank_order"][0]["id"] == "2"   # 样本里有重排结果


def test_on模式确实改顺序(svc_mod):
    s = svc_mod.RerankService(mode="on")
    s._warm_state = "ready"

    class _Fake:
        def predict(self, pairs):
            return [0.1 if i != 1 else 0.9 for i in range(len(pairs))]

    s._load_model = lambda: _Fake()
    hits = [{"id": "1", "title": "a", "text": "x"},
            {"id": "2", "title": "b", "text": "y"}]
    out = s.rerank_hits("问题", hits)
    assert out["rerank_applied"] is True
    assert [h["id"] for h in out["hits"]] == ["2", "1"]
    assert out["hits"][0]["rerank_score"] == pytest.approx(0.9, abs=1e-6)


def test_标题回退提取(svc_mod):
    """lite 索引无 title 字段，标题在正文首行（实测确认）。"""
    assert svc_mod._title_from_text("# The MATH OF WINNING in trading\n- video_id: x") \
        == "The MATH OF WINNING in trading"
    assert svc_mod._title_from_text("") == ""
    assert svc_mod._title_from_text("plain first line\nsecond") == "plain first line"


def test_环境变量模式解析(svc_mod, monkeypatch):
    monkeypatch.setenv("KB_RERANK_MODE", "shadow")
    assert svc_mod._env_mode() == "shadow"
    monkeypatch.setenv("KB_RERANK_MODE", "bogus")
    assert svc_mod._env_mode() == "off"
    monkeypatch.setenv("KB_RERANK_MODE", "")
    assert svc_mod._env_mode() == "off"


def test_环境变量候选夹紧(svc_mod, monkeypatch):
    monkeypatch.setenv("KB_RERANK_CANDIDATES", "999")
    assert svc_mod._env_int("KB_RERANK_CANDIDATES", 20, 1, 50) == 50
    monkeypatch.setenv("KB_RERANK_CANDIDATES", "abc")
    assert svc_mod._env_int("KB_RERANK_CANDIDATES", 20, 1, 50) == 20


# ───────────────────────── 埋点门面 ─────────────────────────

def test_埋点不抛且返回布尔(tel_mod):
    """任何情况下都返回布尔，不抛异常。"""
    tel_mod.reset_circuit()
    ok = tel_mod.record_llm_call(model="m", endpoint="/api/chat",
                                  prompt_tokens=1, response_tokens=2,
                                  latency_ms=3, status="ok", caller="test.case")
    assert isinstance(ok, bool)


def test_台账缺失时不阻断(tel_mod, monkeypatch):
    """台账模块加载失败时，埋点必须静默跳过而不是抛。"""
    tel_mod.reset_circuit()
    monkeypatch.setattr(tel_mod, "_load_ledger", lambda: None)
    assert tel_mod.record_llm_call(model="m", caller="test.nomodule") is False


def test_连续失败触发熔断(tel_mod, monkeypatch):
    """连续失败达阈值后打开熔断，后续调用直接跳过（不打连接、不等超时）。"""
    tel_mod.reset_circuit()
    tel_mod._state["consecutive_failures"] = 0
    tel_mod._state["circuit_open_until"] = 0.0

    class _Fail:
        CallRecord = None

        @staticmethod
        def record_call(_rec):
            raise RuntimeError("模拟 PG 不可用")

    monkeypatch.setattr(tel_mod, "_load_ledger", lambda: _Fail())
    for _ in range(tel_mod.FAIL_THRESHOLD):
        assert tel_mod.record_llm_call(model="m", caller="test.fail") is False
    assert tel_mod._circuit_open() is True
    # 熔断期间即便底层可用也不该再连
    monkeypatch.setattr(tel_mod, "_load_ledger", lambda: (_ for _ in ()).throw(
        AssertionError("熔断期间不应再加载台账")))
    assert tel_mod.record_llm_call(model="m", caller="test.fail") is False
    tel_mod.reset_circuit()


def test_状态不含凭据(tel_mod):
    st = tel_mod.ledger_status()
    blob = repr(st)
    for bad in ("password", "PGPASSWORD", "secret"):
        assert bad not in blob.lower()
    assert "per_caller" in st
