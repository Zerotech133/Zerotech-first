"""模型双端点健康探针：全用桩，不接触真实模型或网络。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


@pytest.fixture
def health(monkeypatch):
    import sys
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    import os
    path = Path(os.environ.get("HEALTH_MODULE_UNDER_TEST") or
                (Path(__file__).resolve().parents[1] / "gen_health_card.py"))
    spec = importlib.util.spec_from_file_location("_model_endpoint_health", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _response(health, monkeypatch, *, models, embedding=None, remote=None):
    calls = []

    def fake(url, timeout, payload=None):
        calls.append((url, payload))
        if url.endswith("/api/tags"):
            return {"models": [{"name": item} for item in models]}, None, False
        if url.endswith("/api/embeddings"):
            return embedding, None, False
        if url.endswith("/v1/models"):
            return remote, None, remote is None
        raise AssertionError(url)

    monkeypatch.setattr(health, "_ai_http_json", fake)
    return calls


def test_empty_models_cannot_be_healthy_or_trigger_embedding(health, monkeypatch):
    calls = _response(health, monkeypatch, models=[], remote=None)
    result = health.collect_model_endpoints("http://127.0.0.1:9000", "http://127.0.0.1:9001")
    assert result["local_embedding"]["state"] == "missing_model"
    assert result["local_embedding"]["models"] == []
    assert result["local_embedding"]["embedding_ok"] is None
    assert not any(url.endswith("/api/embeddings") for url, _ in calls)
    assert result["remote_service"]["state"] == "unknown"
    assert result["remote_service"]["models"] is None  # 超时非空列表


def test_installed_model_requires_real_embedding_and_remote_list(health, monkeypatch):
    calls = _response(health, monkeypatch, models=["bge-m3:latest"],
                      embedding={"embedding": [0.125] * 1024},
                      remote={"data": [{"id": "remote-model"}]})
    result = health.collect_model_endpoints("http://127.0.0.1:9000", "http://127.0.0.1:9001")
    assert result["local_embedding"]["state"] == "healthy"
    assert result["local_embedding"]["dimension"] == 1024
    assert result["remote_service"]["state"] == "reachable"
    assert result["remote_service"]["models"] == ["remote-model"]
    assert [(url, payload) for url, payload in calls if payload] == [
        ("http://127.0.0.1:9000/api/embeddings",
         {"model": "bge-m3", "prompt": "健康探针"})]


@pytest.mark.parametrize("vector", [[], [0.1] * 9, [True] * 1024])
def test_tags_200_but_invalid_embedding_never_healthy(health, monkeypatch, vector):
    _response(health, monkeypatch, models=["bge-m3"],
              embedding={"embedding": vector}, remote={"data": []})
    result = health.collect_model_endpoints("http://127.0.0.1:9000", "http://127.0.0.1:9001")
    assert result["local_embedding"]["state"] == "embedding_failed"
    assert result["local_embedding"]["embedding_ok"] is False
    assert result["remote_service"]["models"] == []  # 只有明确 HTTP 正常空清单才为空


def test_remote_transport_failure_is_unreachable_not_empty_models(health, monkeypatch):
    def fake(url, timeout, payload=None):
        if url.endswith("/api/tags"):
            return {"models": []}, None, False
        return None, "connection refused", False
    monkeypatch.setattr(health, "_ai_http_json", fake)
    result = health.collect_model_endpoints("http://127.0.0.1:9000", "http://127.0.0.1:9001")
    assert result["remote_service"]["state"] == "unreachable"
    assert result["remote_service"]["models"] is None
