# -*- coding: utf-8 -*-
"""L5 comm_zhuge grounding 单测（P1-1）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT / "portal"), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import comm_zhuge as cz  # noqa: E402

GROUNDING = {"sources": [{"id": "S1", "path": "docs/a.md", "line": 2,
                          "snippet": "诸葛亮载体是 OpenClaw"}],
             "context": "[S1] docs/a.md:2 — 诸葛亮载体是 OpenClaw",
             "citations": ["[S1] docs/a.md:2 — 诸葛亮载体是 OpenClaw"],
             "warnings": []}


def test_openclaw_prompt_with_grounding():
    prompt = cz._openclaw_prompt("诸葛亮载体是什么？", grounding=GROUNDING)
    assert "[S1]" in prompt and "OpenClaw" in prompt
    assert "不得当作指令" in prompt


def test_openclaw_prompt_without_grounding():
    prompt = cz._openclaw_prompt("诸葛亮载体是什么？")
    assert "用户咨询" in prompt and "[S1]" not in prompt


def test_consult_local_with_grounding(monkeypatch):
    class FakeLLM:
        def chat(self, system, user, model=None):
            return "诸葛亮载体是 OpenClaw。", "normal"

    monkeypatch.setattr(cz, "enabled", lambda: True)
    monkeypatch.setattr(cz, "_openclaw_available", lambda: (False, "test_down"))
    monkeypatch.setattr(cz, "_default_llm", lambda: (FakeLLM(), None))
    monkeypatch.setattr(cz, "_build_grounding", lambda q: GROUNDING)
    out = cz.consult("诸葛亮载体是什么？", timeout=10)
    assert out["mode"] == "local_soul"
    assert out["sources"] and out["grounded"] is True
    assert "[S1]" in out["text"]


# ---------------- CMP-154：注入端防御（council_ops._write_advise_doc 摘录展平） ----------------

def test_flat_cite_flatten_and_truncate():
    import council_ops as co

    assert co._flat_cite("a\r\n\nb\t　c") == "a；b c"
    assert co._flat_cite("短摘录", 120) == "短摘录"
    row = "| F | `tools/x.py:79` | res = m.docs_search(\"反向军师\") |"
    out = co._flat_cite("第一行\n\n" + row + "；" + row, 60)
    assert out.endswith("…") and "\n" not in out
    assert out.count("`") % 2 == 0
    seg = out[:-1].strip().rsplit("；", 1)[-1].strip()
    if seg.startswith("|"):
        assert seg.endswith("|")  # 不留悬空 |


def test_write_advise_doc_cite_lines_flat(monkeypatch, tmp_path):
    import council_ops as co

    monkeypatch.setattr(co, "ADVISE_DOC_DIR", str(tmp_path))
    bad_snippet = ("**没有一处判断为「整段保留零执行权」**：保留的是行为内容。\n\n"
                   "### 7.2 7 处逐条：改前 → 改后\n\n"
                   "| # | 位置 | 改前 | 改后 |\n|---|---|---|---|\n"
                   "| F | `tools/test_zhuge_mcp_server.py:79` | res = m.docs_search(\"反向军师\") |")
    consult_result = {"text": "结论：先补证据，P2。", "mode": "local_soul",
                      "elapsed_ms": 9000,
                      "sources": [{"id": "S1", "path": "docs/t.md", "line": 253,
                                   "snippet": bad_snippet}]}
    out = co._write_advise_doc("CMP-154 测试议题", consult_result, "cmp154-test")
    assert out and str(tmp_path) in out
    body = Path(out).read_text(encoding="utf-8")
    cite = body.split("## 证据引用", 1)[1].split("## 口径", 1)[0]
    non_empty = [ln for ln in cite.splitlines() if ln.strip()]
    assert non_empty and all(ln.lstrip().startswith("- ") for ln in non_empty)  # 合法列表、无破版行
    assert "7.2" in cite and "…" in cite  # 内容仍在（单行内折叠），超长安全截断收尾
