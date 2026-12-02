# -*- coding: utf-8 -*-
"""zhuge_grounding 单测（P1-1）。离线：临时 docs + mock post。"""
from __future__ import annotations

import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import zhuge_grounding as g  # noqa: E402
import zhuge_rag as r  # noqa: E402


def make_repo(tmp_path: Path, with_docs: bool = True) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    if with_docs:
        (repo / "docs" / "legion").mkdir(parents=True)
        (repo / "docs" / "legion" / "a.md").write_text(
            "# 诸葛亮\n\n诸葛亮当前 LLM 载体是 OpenClaw agent-config；8795 网关提供 /llm/chat。\n",
            encoding="utf-8")
        (repo / "docs" / "legion" / "b.md").write_text(
            "# 质询\n\n质询卡账本 cards.jsonl 记录证据与状态。\n", encoding="utf-8")
    return repo


def test_retrieve_finds_sources(monkeypatch, tmp_path):
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    src = g.retrieve("诸葛亮当前 LLM 载体是什么？")
    assert src and src[0]["id"] == "S1"
    assert "OpenClaw" in src[0]["snippet"]


def test_retrieve_empty(monkeypatch, tmp_path):
    repo = make_repo(tmp_path, with_docs=False)
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    assert g.retrieve("诸葛亮") == []


def test_build_grounding_and_prompt(monkeypatch, tmp_path):
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    grounded = g.build_grounding("诸葛亮载体是什么？")
    assert grounded["sources"] and grounded["citations"]
    prompt = g.grounded_prompt("诸葛亮载体是什么？", grounded)
    assert "[S1]" in prompt and "OpenClaw" in prompt
    assert "每个事实结论后用 [S#]" in prompt


def test_ensure_citations_appends_only_when_missing():
    sources = [{"id": "S1", "path": "docs/a.md", "line": 2, "snippet": "事实"}]
    assert g.ensure_citations("带 [S1] 的答案", sources) == "带 [S1] 的答案"
    out = g.ensure_citations("无引用答案", sources)
    assert "参考：" in out and "[S1]" in out


def test_grounded_chat_with_mock(monkeypatch, tmp_path):
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    monkeypatch.setattr(g, "_post_chat", lambda *a, **k: {
        "ok": True, "text": "载体是 OpenClaw。", "carrier": "deepseek/deepseek-chat",
        "relay": True, "status": "normal", "error": None})
    out = g.grounded_chat("诸葛亮载体是什么？")
    assert out["ok"] and out["grounded"] is True
    assert out["sources"] and "[S1]" in out["text"]


def test_memory_context_off_by_default(monkeypatch):
    monkeypatch.delenv("ZHUGE_MEMORY", raising=False)
    assert g._memory_context("任何问题") == []


def test_build_grounding_includes_memory(monkeypatch, tmp_path):
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    monkeypatch.setattr(g, "_memory_context", lambda q, k=3: [
        {"kind": "lesson", "text": "BM25 需要同义词扩展"}])
    grounded = g.build_grounding("诸葛亮载体是什么？")
    assert grounded["memory"] and "[M1]" in grounded["memory_context"]
    prompt = g.grounded_prompt("诸葛亮载体是什么？", grounded)
    assert "历史经验" in prompt and "BM25 需要同义词扩展" in prompt
    assert "[S1]" in prompt


def test_usage_log_skipped_under_pytest(monkeypatch, tmp_path):
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(tmp_path))
    g._log_usage("测试问题", [{"path": "docs/x.md"}], 1.0)
    assert not (tmp_path / "work" / "p1" / "rag" / "grounding_usage.jsonl").exists()


def test_usage_log_writes_outside_pytest(monkeypatch, tmp_path):
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(tmp_path))
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    g._log_usage("真实问题", [{"path": "docs/x.md"}], 1.0)
    p = tmp_path / "work" / "p1" / "rag" / "grounding_usage.jsonl"
    assert p.is_file() and '"q_chars": 4' in p.read_text(encoding="utf-8")


# ---------------- CMP-154：摘录单行化 + 表格上下文 + 安全截断 ----------------

def test_flatten_text_and_safe_truncate():
    assert r.flatten_text("a\r\n\nb\t　c") == "a；b c"
    assert r.is_table_row("| a | b |") and not r.is_table_row("|---|---|")
    assert r.is_table_row("| - | - |") and not r.is_table_row("| --- | --- |")
    # 未截断：原样返回、不补 …
    assert r.safe_truncate("| a | b |", 100) == "| a | b |"
    # 截断落在单元格中间：回退到最后一个完整单元边界
    out = r.safe_truncate("| a | b |", 8)
    assert out == "| a |…" and out[:-1].endswith("|")
    # 整行截断进第二行：回退后无悬空 |、无半截反引号
    row = "| F | `tools/x.py:79` | res = m.docs_search(\"反向军师\") |"
    out = r.safe_truncate(row + r.SNIPPET_SEP + row, 60)
    assert out.endswith("…") and "\n" not in out
    seg = out[:-1].strip().rsplit(r.SNIPPET_SEP, 1)[-1].strip()
    if seg.startswith("|"):
        assert seg.endswith("|")  # 不留悬空 |
    assert out.count("`") % 2 == 0  # 不留半截反引号
    # 半截反引号：丢弃未闭合段
    assert r.safe_truncate("文字 `代码未闭合继续继续", 12) == "文字…"
    # 只剩开头一个 | 的末段：整段丢弃
    out = r.safe_truncate("前一句完整。；| 截", 9)
    assert out.startswith("前一句完整。")


def test_rag_snippet_single_line(monkeypatch, tmp_path):
    repo = tmp_path / "repo_rag"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / "t.md").write_text(
        "# 载体\n\n诸葛亮当前 LLM 载体是 OpenClaw agent-config。\n"
        "8795 网关提供 /llm/chat 端点。\n\n## 质询\n\n质询卡账本 cards.jsonl 记录证据。\n",
        encoding="utf-8")
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    monkeypatch.setenv("ZHUGE_RAG_REPO", str(repo))  # 防止异 root 索引写穿生产路径
    monkeypatch.setenv("ZHUGE_RAG", "1")
    src = g.retrieve("诸葛亮当前 LLM 载体是什么？")
    assert src
    assert all("\n" not in s["snippet"] for s in src)  # 多行块折叠为单行
    assert "；" in src[0]["snippet"]


def test_rag_snippet_table_row_headerless_chunk(monkeypatch, tmp_path):
    repo = tmp_path / "repo_tbl"
    (repo / "docs").mkdir(parents=True)
    nums = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二"]
    rows = "\n".join("| %s | `%s.py:%d` | %s前 | %s后 | 标记%s |" % (n, n, i, n, n, n)
                     for i, n in enumerate(nums, 1))
    (repo / "docs" / "t.md").write_text(
        "# 对照\n\n逐条记录改前改后的位置对照，供审计复查引用。\n\n"
        "| # | 位置 | 改前 | 改后 | 为什么这么改 |\n|---|---|---|---|---|\n"
        + rows + "\n", encoding="utf-8")
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    monkeypatch.setenv("ZHUGE_RAG_REPO", str(repo))  # 防止异 root 索引写穿生产路径
    monkeypatch.setenv("ZHUGE_RAG", "1")
    src = g.retrieve("标记九")
    assert src
    s = src[0]["snippet"]
    assert "\n" not in s
    assert s.startswith("|")  # 块从表中间开始：单行摘录
    assert "为什么这么改" not in s  # chunk 内无表头 → 不附表头
    assert "标记九" in s


def test_keyword_snippet_table_header_attached(monkeypatch, tmp_path):
    repo = tmp_path / "repo_kw"
    (repo / "docs" / "legion").mkdir(parents=True)
    (repo / "docs" / "legion" / "t.md").write_text(
        "# 逐条清单\n\n前言无关。\n\n"
        "| # | 位置 | 改前 | 改后 | 为什么这么改 |\n|---|---|---|---|---|\n"
        "| F | `tools/test_zhuge_mcp_server.py:79` | res = m.docs_search(\"反向军师\")"
        " | res2 | 用词统一 |\n"
        "| C | `portal/agent_ide_bundle.json:1494` | \"AI1\": \"军师\""
        " | \"AI1\": \"军师（反向军师）\" | 名称收敛 |\n",
        encoding="utf-8")
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    monkeypatch.delenv("ZHUGE_RAG", raising=False)  # auto：临时仓无索引 → 走关键词路径
    src = g.retrieve("agent_ide_bundle 反向军师")
    assert src
    assert all("\n" not in s["snippet"] for s in src)
    assert any(s["snippet"].startswith("| # | 位置")
               and "agent_ide_bundle" in s["snippet"] for s in src)  # 表头附在命中行前


def test_build_grounding_context_and_citations_flat(monkeypatch, tmp_path):
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    grounded = g.build_grounding("诸葛亮载体是什么？")
    assert grounded["sources"] and grounded["citations"]
    # context 每个 [S#] 条目独占一行且条目内无换行（骨架不变，摘录单行）
    for entry in grounded["context"].split("\n"):
        assert entry.startswith("[S") and "—" in entry
    # 注入兜底：多行 snippet 经 format_sources/citations 展平 + 安全截断
    bad = [{"id": "S1", "path": "docs/t.md", "line": 2,
            "snippet": "第一行\n\n第二行 | a | b |\n|---|---|---|"}]
    refs = g.format_sources(bad)
    assert len(refs) == 1 and "\n" not in refs[0]
    assert refs[0].split("—", 1)[1].strip().endswith(("行", "|", "…"))
    assert "\n" not in g.make_snippet(bad[0]["snippet"], 100)
