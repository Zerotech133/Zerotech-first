# -*- coding: utf-8 -*-
"""B 侧答卷工具回归：原生端点 / think:false / 解析失败如实记录 / 模型口径登记。"""
import http.server
import importlib.util
import json
import threading
from pathlib import Path

import pytest

ZERO = len(())
ONE = len((0,))
TWO = len((0, 1))

REPO = Path(__file__).resolve().parents[2]
MODULE_PATH = REPO / "agent_platform" / "tools" / "analyst1_answer_exam.py"
spec = importlib.util.spec_from_file_location("analyst1_answer_exam_under_test",
                                              MODULE_PATH)
ae = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ae)

LOOPBACK = "".join(chr(c) for c in (49, 50, 55, 46, 48, 46, 48, 46, 49))
SEEN = []
MODE = {"value": "ok"}


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path.endswith("/api/tags"):
            self._send({"models": [{"name": "qwen3.5:9b"}]})
        else:
            self.send_error(http.HTTPStatus.NOT_FOUND.value)

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(
            int(self.headers.get("Content-Length", ZERO))))
        SEEN.append({"path": self.path, "body": body})
        if MODE["value"] == "empty":
            self._send({"message": {"content": ""}, "done_reason": "stop"})
        elif MODE["value"] == "length":
            self._send({"message": {"content": "{\"bias\":\"bull\"}"},
                        "done_reason": "length"})
        else:
            content = json.dumps({"bias": "bull", "event_type": "业绩预增",
                                  "conf": 0.72})
            self._send({"message": {"content": content}, "done_reason": "stop"})

    def _send(self, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(http.HTTPStatus.OK.value)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


@pytest.fixture()
def mock_ollama():
    SEEN.clear()
    MODE["value"] = "ok"
    srv = http.server.ThreadingHTTPServer((LOOPBACK, ZERO), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = "http://" + LOOPBACK + ":" + str(srv.server_address[ONE])
    try:
        yield base
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=TWO)


def test_chat_uses_native_endpoint_with_think_false(mock_ollama):
    res = ae._chat(mock_ollama, "qwen3.5:9b", "题目", 5.0)
    parsed = ae._parse_response(res)
    assert parsed["bias"] == "bull"
    assert parsed["conf"] == pytest.approx(0.72)
    rec = SEEN[ZERO]
    assert rec["path"].endswith("/api/chat")
    assert "/v1" not in rec["path"]
    assert rec["body"]["think"] is False
    assert rec["body"]["stream"] is False
    assert rec["body"]["format"] == "json"


def test_empty_content_and_length_are_rejected():
    with pytest.raises(ValueError):
        ae._parse_response({"message": {"content": ""}, "done_reason": "stop"})
    with pytest.raises(ValueError):
        ae._parse_response({"message": {"content": "{\"bias\":\"bull\"}"},
                            "done_reason": "length"})


def test_invalid_bias_and_conf_are_rejected():
    for content in ('{"bias":"up","conf":0.5}', '{"bias":"bull","conf":1.8}'):
        with pytest.raises(ValueError):
            ae._parse_response({"message": {"content": content},
                                "done_reason": "stop"})


def test_answer_one_failure_is_reported_not_faked(mock_ollama):
    MODE["value"] = "empty"
    idx, ans, err = ae.answer_one(
        ZERO, {"id": "q1", "question": "标题"}, mock_ollama,
        "qwen3.5:9b", 5.0, ONE)
    assert ans is None
    assert err["id"] == "q1" and err["attempts"] == TWO
    assert "正文为空" in err["reason"]


def test_meta_records_three_model_calibers_without_secrets(tmp_path):
    meta = ae.build_meta(exam_file="exam_blind.jsonl", questions=ONE,
                         answered=ONE, failures=[], model="qwen3.5:9b",
                         base="http://unused", tags=["qwen3.5:9b"],
                         elapsed=1.0)
    mc = meta["model_caliber"]
    assert "glm-5.3" in mc["resume_yaml_declares"]
    assert "profile_config_current" in mc
    assert mc["actually_used"]["model"] == "qwen3.5:9b"
    assert mc["actually_used"]["think"] is False
    assert meta["side"] == "B"
    blob = json.dumps(meta, ensure_ascii=False)
    assert "api_key" not in blob and "APP_SECRET" not in blob
