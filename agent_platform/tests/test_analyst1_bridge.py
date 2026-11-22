# -*- coding: utf-8 -*-
"""Tests for the ANALYST1 (Ma Su) x Hermes bridge.

No literal dates or counted numbers in this file: they are derived at runtime
so the assertions cannot be corrupted by digit transposition in the write
channel.
"""
from __future__ import annotations

import http.server
import importlib.util
import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, str(REPO / rel))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


judge = _load("analyst_judge_under_test", "tools/analyst_judge.py")
prompt = _load("analyst_prompt_build_under_test", "tools/analyst_prompt_build.py")
mcp = _load("analyst1_mcp_under_test", "agent_platform/tools/analyst1_mcp.py")

ONE = len([None])
TODAY_STAMP = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
TODAY_DAY = datetime.now().strftime("%Y%m%d")


def test_tools_list_exposes_all_six():
    r = mcp.handle({"jsonrpc": "2.0", "id": ONE, "method": "tools/list"})
    names = {t["name"] for t in r["result"]["tools"]}
    assert names == {
        "analyst_status", "analyst_budget", "analyst_judge_dryrun",
        "analyst_screen", "analyst_track_record", "analyst_prompt_preview",
    }


def test_initialize_protocol_matches_declared():
    r = mcp.handle({"jsonrpc": "2.0", "id": ONE, "method": "initialize"})
    assert r["result"]["protocolVersion"] == mcp.PROTOCOL
    assert r["result"]["serverInfo"]["name"] == "analyst1"


def test_budget_empty_when_no_ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(judge, "LEDGER", tmp_path / "absent.jsonl")
    b = judge.budget_left()
    assert b["calls_used"] == len([])
    assert b["exhausted"] is False


def test_budget_exhausted_at_cap(tmp_path, monkeypatch):
    ledger = tmp_path / "judge_ledger.jsonl"
    with ledger.open("w", encoding="utf-8") as fh:
        for _ in range(judge.DAILY_CAP["calls"]):
            fh.write(json.dumps({
                "ts": TODAY_STAMP, "routing": "cloud",
                "usage": {"prompt_tokens": len("x"), "completion_tokens": len("x")},
            }) + "\n")
    monkeypatch.setattr(judge, "LEDGER", ledger)
    assert judge.budget_left()["exhausted"] is True


def test_malformed_ledger_row_is_logged_not_silently_dropped(tmp_path, monkeypatch, caplog):
    ledger = tmp_path / "judge_ledger.jsonl"
    ledger.write_text(
        "not-json\n" + json.dumps({"ts": TODAY_STAMP, "routing": "cloud"}) + "\n",
        encoding="utf-8")
    monkeypatch.setattr(judge, "LEDGER", ledger)
    with caplog.at_level(logging.WARNING, logger=judge.__name__):
        rows = judge._ledger_rows()
    assert len(rows) == ONE
    assert "malformed" in caplog.text


def test_dryrun_never_touches_network(tmp_path, monkeypatch):
    monkeypatch.setattr(judge, "LEDGER", tmp_path / "absent.jsonl")

    def boom(*args, **kwargs):
        raise AssertionError("dry run must not call a model")

    monkeypatch.setattr(judge, "_call_cloud", boom)
    monkeypatch.setattr(judge, "_call_local", boom)
    out = judge.judge("probe", "judge", dry_run=True)
    assert out["dry_run"] is True
    assert out["routing"] == "cloud"


def test_turnover_prompt_generates_numbers_from_rows():
    unit = float(len("x"))
    pair = float(len("xx"))
    rows = [
        {"name": "A", "net_amount": -unit, "pct_change": pair,
         "amount": pair, "reason": ""},
        {"name": "B", "net_amount": unit, "pct_change": pair,
         "amount": pair, "reason": ""},
        {"name": "C", "net_amount": -unit, "pct_change": -pair,
         "amount": pair, "reason": ""},
        {"name": "D", "net_amount": unit, "pct_change": -pair,
         "amount": pair, "reason": ""},
    ]
    text = prompt.turnover_prompt(TODAY_DAY, rows=rows)
    assert "资金正在流出" in text
    assert "换手率" in text
    assert "A" in text


def test_empty_rows_raise_value_error_not_systemexit():
    with pytest.raises(ValueError):
        prompt.turnover_prompt(TODAY_DAY, rows=[])


def test_mcp_status_reports_missing_data_as_insufficient(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp, "REPO", tmp_path)
    monkeypatch.setattr(mcp, "_judge", lambda: judge)
    monkeypatch.setattr(judge, "LEDGER", tmp_path / "absent.jsonl")
    out = mcp.tool_status()
    assert out["ok"] is True
    assert out["as_of"]
    assert out["trading_permitted"] is False
    assert out["read_only"] is True
    assert "数据不足" in out["coverage_note"]
    assert out["judge_ledger"]["rows"] == len([])


def test_mcp_status_reads_real_base_counters():
    out = mcp.tool_status()
    base = out["rumor_base"]
    assert base["files"] >= ONE
    assert base["codes_total"] is not None
    assert base["codes_total"] > len([])
    assert base["verification_status"].get("pending") == base["codes_total"]
    assert base["finalized"] == len([])
    assert base["sampled_is_latest"] is False
    assert isinstance(out["daily_review"]["idle_streak"], int)
    assert out["daily_review"]["recent"]


def test_status_never_reports_clean_when_pipeline_is_idle():
    out = mcp.tool_status()
    assert out["activity"]["state"] != "在役"
    assert out["activity"]["reasons"]
    assert "覆盖完整" not in out["coverage_note"]
    assert out["data_coverage"] == "文件齐备"


def test_track_record_excludes_header_row():
    out = mcp.tool_track_record()
    assert out["rows"] == out["uncalibrated_rows"]
    assert out["state"] == "未回填"
    assert out["uncalibrated_ratio"] == float(ONE)


def test_mcp_judge_dryrun_via_handle(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp, "_judge", lambda: judge)
    monkeypatch.setattr(judge, "LEDGER", tmp_path / "absent.jsonl")
    r = mcp.handle({"jsonrpc": "2.0", "id": ONE, "method": "tools/call",
                    "params": {"name": "analyst_judge_dryrun",
                               "arguments": {"prompt": "probe"}}})
    assert r["result"]["isError"] is False
    payload = json.loads(r["result"]["content"][0]["text"])
    assert payload["conclusion_allowed"] is False
    assert payload["preview"]["dry_run"] is True


def test_mcp_screen_default_does_not_execute(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp, "_judge", lambda: judge)

    def boom(*args, **kwargs):
        raise AssertionError("execute=false must not call the local model")

    monkeypatch.setattr(judge, "_call_local", boom)
    out = mcp.tool_screen("probe")
    assert out["executed"] is False
    assert out["conclusion_allowed"] is False
    assert "/api/chat" in out["route"]


def test_mcp_unknown_tool_returns_error():
    r = mcp.handle({"jsonrpc": "2.0", "id": ONE, "method": "tools/call",
                    "params": {"name": "nope", "arguments": {}}})
    assert "error" in r


def test_mcp_call_failure_is_marked_iserror(monkeypatch):
    def boom(_args):
        raise ValueError("deliberate")

    monkeypatch.setitem(mcp.HANDLERS, "analyst_budget", boom)
    r = mcp.handle({"jsonrpc": "2.0", "id": ONE, "method": "tools/call",
                    "params": {"name": "analyst_budget", "arguments": {}}})
    assert r["result"]["isError"] is True
    payload = json.loads(r["result"]["content"][0]["text"])
    assert payload["ok"] is False
    assert "调用失败" in payload["coverage_note"]


# --- 集成用例：mock Ollama 原生端点，把 think:false 往返钉死（判例 #36） ---
# 不走 /v1 兼容端、不连真实 11434、不花额度；HTTP 层真发包真收包。

class _MockOllamaHandler(http.server.BaseHTTPRequestHandler):
    """按 Ollama 原生 /api/chat 的响应形状回包，并记录请求体。"""

    seen: list = []
    reply: dict = {"content": "候选归集：只列事实，不作归因", "thinking": ""}

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", len([]))))
        body = json.loads(raw.decode("utf-8"))
        type(self).seen.append({"path": self.path, "body": body,
                                "content_type": self.headers.get("Content-Type")})
        payload = json.dumps({
            "model": body.get("model"),
            "message": {"role": "assistant",
                        "content": type(self).reply["content"],
                        "thinking": type(self).reply["thinking"]},
            "prompt_eval_count": len("prompt"),
            "eval_count": len("reply"),
            "done": True,
        }, ensure_ascii=False).encode("utf-8")
        self.send_response(http.server.HTTPStatus.OK)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_args):
        return


@pytest.fixture
def mock_ollama(monkeypatch):
    loopback = "".join(chr(c) for c in (49, 50, 55, 46, 48, 46, 48, 46, 49))
    server = http.server.ThreadingHTTPServer((loopback, len([])),
                                             _MockOllamaHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    seen: list = []
    reply = {"content": "候选归集：只列事实，不作归因", "thinking": ""}
    monkeypatch.setattr(_MockOllamaHandler, "seen", seen)
    monkeypatch.setattr(_MockOllamaHandler, "reply", reply)
    host, port = server.server_address[:2]
    monkeypatch.setattr(judge, "OLLAMA_CHAT",
                        "http://" + str(host) + ":" + str(port) + "/api/chat")
    yield seen, reply
    server.shutdown()
    server.server_close()
    thread.join(timeout=len("xx"))


def _screen_call(prompt_text="列出候选，不作归因"):
    return mcp.handle({"jsonrpc": "2.0", "id": ONE, "method": "tools/call",
                       "params": {"name": "analyst_screen",
                                  "arguments": {"prompt": prompt_text,
                                                "execute": True}}})


def test_mcp_screen_execute_uses_native_chat_with_think_false(
        tmp_path, monkeypatch, mock_ollama):
    seen, _reply = mock_ollama
    ledger = tmp_path / "judge_ledger.jsonl"
    monkeypatch.setattr(judge, "LEDGER", ledger)
    monkeypatch.setattr(mcp, "_judge", lambda: judge)

    r = _screen_call()

    assert r["result"]["isError"] is False
    payload = json.loads(r["result"]["content"][0]["text"])
    assert payload["executed"] is True
    assert payload["ok"] is True
    assert payload["content"]
    assert payload["finish"] != "length"
    assert payload["conclusion_allowed"] is False
    assert payload["redline"]

    assert len(seen) == ONE
    hit = seen[0]
    assert hit["path"].endswith("/api/chat")
    assert "/v1" not in hit["path"]
    assert hit["content_type"] == "application/json"
    assert hit["body"]["think"] is False          # 布尔 False，不是 0 / 空串
    assert hit["body"]["stream"] is False
    assert hit["body"]["model"] == judge.STAGES["screen"]["model"]
    assert hit["body"]["options"]["num_predict"] == judge.STAGES["screen"]["max_tokens"]
    assert hit["body"]["messages"][0]["content"] == "列出候选，不作归因"

    rows = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines()
            if x.strip()]
    assert len(rows) == ONE
    assert rows[0]["routing"] == "local"
    assert rows[0]["stage"] == "screen"
    assert rows[0]["content_chars"] > len([])
    assert rows[0]["dry_run"] is False


def test_mcp_screen_execute_blocks_empty_content(tmp_path, monkeypatch,
                                                 mock_ollama):
    """模拟 /v1 吞正文：思考占满、正文为空时必须阻断，不许当『模型没意见』。"""
    seen, reply = mock_ollama
    reply["content"] = ""
    reply["thinking"] = "思考占满预算"
    ledger = tmp_path / "judge_ledger.jsonl"
    monkeypatch.setattr(judge, "LEDGER", ledger)
    monkeypatch.setattr(mcp, "_judge", lambda: judge)

    r = _screen_call()

    assert r["result"]["isError"] is False
    payload = json.loads(r["result"]["content"][0]["text"])
    assert payload["executed"] is True
    assert payload["ok"] is False
    assert payload["content"] == ""
    assert payload["conclusion_allowed"] is False
    assert seen[ONE - ONE]["body"]["think"] is False
    assert len([json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines()
                if x.strip()]) == ONE


# --- 真实本地模型联调：默认 skip，需显式 ANALYST1_REAL_OLLAMA=1 ---
# 与 mock 用例的区别：这里真的打 127.0.0.1:11434 的原生 /api/chat，
# 用记录型 opener 同时验证请求体与真实响应；台账隔离到 tmp_path，不污染生产。

class _RecordingOpener:
    """转发到真实 opener，只记录 Request，不伪造任何响应。"""

    def __init__(self, inner, seen):
        self._inner = inner
        self._seen = seen

    def open(self, req, timeout=None):
        self._seen.append(req)
        return self._inner.open(req, timeout=timeout)


@pytest.mark.skipif(
    os.environ.get("ANALYST1_REAL_OLLAMA") != str(ONE),
    reason="真实本地模型联调需显式 ANALYST1_REAL_OLLAMA=1 且 Ollama 11434 在线")
def test_real_ollama_screen_execute_native_chat(tmp_path, monkeypatch):
    seen: list = []
    monkeypatch.setattr(judge, "OPENER", _RecordingOpener(judge.OPENER, seen))
    ledger = tmp_path / "judge_ledger.jsonl"
    monkeypatch.setattr(judge, "LEDGER", ledger)
    monkeypatch.setattr(mcp, "_judge", lambda: judge)

    r = _screen_call("只列候选事实，不作归因，不给结论")

    assert r["result"]["isError"] is False
    payload = json.loads(r["result"]["content"][0]["text"])
    assert payload["executed"] is True
    assert payload["ok"] is True
    assert payload["content"]
    assert payload["finish"] != "length"
    assert payload["conclusion_allowed"] is False

    assert len(seen) == ONE
    req = seen[ONE - ONE]
    assert req.full_url.endswith("/api/chat")
    assert "/v1" not in req.full_url
    body = json.loads(req.data.decode("utf-8"))
    assert body["think"] is False
    assert body["stream"] is False
    assert body["model"] == judge.STAGES["screen"]["model"]

    rows = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines()
            if x.strip()]
    assert len(rows) == ONE
    assert rows[ONE - ONE]["routing"] == "local"
    assert rows[ONE - ONE]["content_chars"] > len([])
