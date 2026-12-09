# -*- coding: utf-8 -*-
"""2026-12-09 代码审查回归锁：判定链路的入参健壮性与端点契约。

背景：12-09 D 批件把生产判定临时指向 5 号机 :11435（本地 ollama 索引故障），
同时引入「端点可 env 覆盖 / 模型标记可分离 / 内网绕代理」。审查中发现三处缺陷，
本文件把它们钉住，防止回退：

1) no_proxy 用子串匹配 → 环境里已有 `10.8.0.50` 时 `10.8.0.5` 被误判"已存在"
   而跳过添加，5 号机请求重新被 http_proxy 劫持（403 / ConnectionReset）。
2) 关联标的拼接直接 `"/".join(stocks)`：数字列表（json [600519]）抛 TypeError
   导致整条判定失败；裸字符串 "600519" 被逐字符拆成 "6/0/0/5/1/9" 喂给模型，
   静默污染口径——这类"不报错的错"比崩溃更危险。
3) 同名变量不同义：jev-gate.env.ps1 里 JEV_OLLAMA_URL 填基址，本文件要完整 URL，
   填错就是 404 全失败。归一后两种写法都接受。

另锁 v4 提示词的两条硬条款存在（E0 证据门 / 判定优先级）。改口径必须走批件，
不能让后续改动把它们悄悄删掉。
"""
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import news_ai  # noqa: E402


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return {"message": {"content": json.dumps(self._payload)}}


# ---------- 1. no_proxy 精确匹配 ----------

def test_merge_no_proxy_not_fooled_by_longer_host():
    """10.8.0.50 存在时，10.8.0.5 仍必须被加进去（子串匹配会漏）。"""
    out = news_ai._merge_no_proxy("10.8.0.50,example.com")
    parts = out.split(",")
    assert "10.8.0.5" in parts, "10.8.0.5 被 10.8.0.50 子串误挡，代理会劫持内网请求"
    assert "10.8.0.50" in parts, "既有条目不得丢失"


def test_merge_no_proxy_keeps_existing_entries():
    out = news_ai._merge_no_proxy("corp.bypass.local")
    assert out.startswith("corp.bypass.local"), "外层 bypass 列表必须保留（合并而非覆盖）"
    for h in ("127.0.0.1", "localhost", "10.8.0.5"):
        assert h in out.split(",")


def test_merge_no_proxy_dedup_and_blank_safe():
    out = news_ai._merge_no_proxy(" 127.0.0.1 ,, 127.0.0.1 , ")
    parts = out.split(",")
    assert parts.count("127.0.0.1") == 1, "重复项必须去重"
    assert "" not in parts, "不得留下空段（空段会让 requests 判空 host 走代理）"


def test_merge_no_proxy_handles_empty():
    out = news_ai._merge_no_proxy("")
    assert out == "127.0.0.1,localhost,10.8.0.5"


# ---------- 2. 端点归一 ----------

@pytest.mark.parametrize("raw,expect", [
    ("http://10.8.0.5:11435", "http://10.8.0.5:11435/api/chat"),
    ("http://10.8.0.5:11435/", "http://10.8.0.5:11435/api/chat"),
    ("http://10.8.0.5:11435/api/chat", "http://10.8.0.5:11435/api/chat"),
    ("http://10.8.0.5:11435/api/chat/", "http://10.8.0.5:11435/api/chat"),
    ("  http://127.0.0.1:11434  ", "http://127.0.0.1:11434/api/chat"),
])
def test_normalize_url_accepts_base_and_full(raw, expect):
    """基址与完整 URL 都必须被接受（同名变量不同义，填错曾致 404）。"""
    assert news_ai._normalize_ollama_url(raw) == expect


def test_normalize_url_default_when_unset():
    default = "http://127.0.0.1:11434/api/chat"
    for raw in (None, "", "   ", "/"):
        assert news_ai._normalize_ollama_url(raw) == default


# ---------- 3. 关联标的拼接 ----------

def test_stocks_tag_numeric_list_no_crash():
    """DB 里 stocks 可能是数字列表，必须转字符串而不是抛 TypeError。"""
    assert news_ai._stocks_tag([600519, 1]) == "（关联标的：600519/1）"


def test_stocks_tag_bare_string_not_split_into_chars():
    """裸字符串必须当单个标的，不能被 "/".join 逐字符拆散。"""
    tag = news_ai._stocks_tag("600519")
    assert tag == "（关联标的：600519）"
    assert "6/0/0" not in tag, "标的被拆成单字符会静默污染判定口径"


def test_stocks_tag_empty_and_blank():
    for v in (None, [], "", [None], ["  "]):
        assert news_ai._stocks_tag(v) == ""


def test_stocks_tag_skips_blank_entries():
    assert news_ai._stocks_tag(["600519", "", None]) == "（关联标的：600519）"


def test_jev_prompt_uses_safe_tag():
    """prompt 层同样不得因入参类型崩（这是生产调用链的实际入口）。"""
    p = news_ai.jev_prompt("某公司中标 5 亿元项目", [600519])
    assert "（关联标的：600519）" in p


# ---------- 4. v4 口径硬条款在位 ----------

def test_prompt_keeps_e0_gate():
    """E0 证据门是全局的（金标 58 条 E0 100% neutral，证明门本身正确）。"""
    p = news_ai.jev_prompt("测试", [])
    assert "E0必须 neutral+low" in p


def test_prompt_keeps_scope_narrowing():
    """传导门从严只对政策/宏观类生效，经营类不得因传导链不完整回落 neutral。"""
    p = news_ai.jev_prompt("测试", [])
    assert "【范围界定】" in p
    assert "只适用于政策/利率/贸易/地缘/宏观类" in p


def test_prompt_keeps_priority_clause():
    """判定优先级条款必须压过上文冲突项（v4 追平旧版的关键）。"""
    p = news_ai.jev_prompt("测试", [])
    assert "【判定优先级｜与上文任何一条冲突时以本条为准】" in p
    assert "禁止输出 neutral" in p


# ---------- 5. 模型标记与调用名可分离 ----------

_ANS = {
    "bias": "bull",
    "conf": 0.9,
    "scope": "cn",
    "event_type": "price",
    "impact": "low",
    "companies": ["600519"],
    "reason": "中标金额占营收比例高",
}


def _judge(monkeypatch, ans=None):
    seen = {}

    def fake_post(url, **kwargs):  # noqa: ANN001
        seen["url"] = url
        seen["model"] = kwargs["json"].get("model")
        return _FakeResp(ans or _ANS)

    monkeypatch.setattr(news_ai.requests, "post", fake_post)
    d = news_ai.jev_judge_one_local("某公司中标 5 亿元项目", ["600519"])
    assert d is not None
    return d, seen


def test_model_tag_separated_from_call_model(monkeypatch):
    """JEV_MODEL_TAG 只改落库标记，不改实际调用的模型名。"""
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3.5:9b")
    monkeypatch.setenv("JEV_MODEL_TAG", "qwen3.5:9b@100805")
    d, seen = _judge(monkeypatch)
    assert seen["model"] == "qwen3.5:9b", "实际调用必须用 OLLAMA_MODEL"
    assert d["meter"]["model"] == "qwen3.5:9b@100805", "落库标记必须可区分算力来源"


def test_model_tag_defaults_to_model(monkeypatch):
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3.5:9b")
    monkeypatch.delenv("JEV_MODEL_TAG", raising=False)
    d, _ = _judge(monkeypatch)
    assert d["meter"]["model"] == "qwen3.5:9b"


def test_judge_hits_configured_endpoint(monkeypatch):
    """判定必须打到 OLLAMA 常量指向的端点（不是硬编码 localhost）。"""
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3.5:9b")
    _, seen = _judge(monkeypatch)
    assert seen["url"] == news_ai.OLLAMA
