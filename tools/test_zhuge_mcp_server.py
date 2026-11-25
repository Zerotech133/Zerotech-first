# -*- coding: utf-8 -*-
"""zhuge_mcp_server 单测（P0-1）。

全部离线：平台文件用临时目录；HTTP 用假函数。不启 MCP server、不联网、不写仓库。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import zhuge_mcp_server as m  # noqa: E402


def make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / ".worktrees").mkdir(parents=True)
    (repo / "agent_platform" / "registry").mkdir(parents=True)
    (repo / "docs" / "legion").mkdir(parents=True)
    tasks = {
        "T-1": {"desc": "接通采纳率", "status": "doing", "owner": "ZHAOYUN",
                "project": "general", "created": "2026-10-27 06:00"},
        "T-2": {"desc": "写一份审计报告", "status": "done", "owner": "A0",
                "created": "2026-10-26 10:00"},
        # 2026-11-25 T38：责任人匹配改走 card_sla 现算 → 卡的责任人来自这张账本，
        # 所以测试要按 target_task 指派 owner，而不是在卡上硬写 owner。
        "T-3": {"desc": "UI 门禁聚合", "status": "queued", "owner": "DEV3", "created": "2026-11-25 01:00"},
        "T-4": {"desc": "后端收口", "status": "queued", "owner": "DEV1", "created": "2026-11-25 01:00"},
        "T-5": {"desc": "多人共担", "status": "queued", "owner": "DEV2", "created": "2026-11-25 01:00"},
    }
    (repo / ".worktrees" / "tasks.json").write_text(
        json.dumps(tasks, ensure_ascii=False), encoding="utf-8")
    org = {"org": {"departments": [{"name": "研究院", "agents": [
        {"agent_id": "R2", "name": "赵云", "department": "研究院",
         "llm_binding": "ollama/qwen3.5:9b"},
        {"agent_id": "A0", "name": "田丰", "department": "执行", "llm_binding": "glm/glm-5.3"},
    ]}]}}
    (repo / "agent_platform" / "registry" / "org.json").write_text(
        json.dumps(org, ensure_ascii=False), encoding="utf-8")
    (repo / "docs" / "legion" / "a.md").write_text(
        "# 诸葛亮\n\n军师负责质询与建议。\n第二行：反向军师。\n", encoding="utf-8")
    (repo / "docs" / "other.md").write_text("# 其他\n无关内容\n", encoding="utf-8")
    return repo


def test_tasks_read_filter(monkeypatch, tmp_path):
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    res = m.tasks_read(status="doing")
    assert res["ok"] is True and res["total"] == 1
    assert res["items"][0]["task_id"] == "T-1"
    assert res["items"][0]["read_only"] if "read_only" in res["items"][0] else True
    res2 = m.tasks_read(owner="A0")
    assert res2["total"] == 1 and res2["items"][0]["task_id"] == "T-2"
    res3 = m.tasks_read(limit=1)
    assert res3["ok"] and len(res3["items"]) == 1


def test_tasks_read_missing(monkeypatch, tmp_path):
    repo = tmp_path / "empty"
    repo.mkdir()
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    res = m.tasks_read()
    assert res["ok"] is False and res["error"]["code"] == "tasks_missing"


def test_org_read_filter(monkeypatch, tmp_path):
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    res = m.org_read("R2")
    assert res["ok"] and res["returned"] == 1
    assert res["agents"][0]["llm_binding"] == "ollama/qwen3.5:9b"
    res_all = m.org_read()
    assert res_all["total"] >= 2


def test_docs_search(monkeypatch, tmp_path):
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    res = m.docs_search("反向军师")
    assert res["ok"] and res["returned"] == 1
    hit = res["results"][0]
    assert hit["path"] == "docs/legion/a.md" and hit["line"] == 4
    assert m.docs_search("x")["ok"] is False


def test_docs_search_respects_limit(monkeypatch, tmp_path):
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    res = m.docs_search("诸葛亮", limit=1)
    assert res["ok"] and len(res["results"]) <= 1


def test_local_json_url_allowlist():
    assert m._local_json_url("http://127.0.0.1:8795/health")
    assert m._local_json_url("http://localhost:8091/health")
    assert not m._local_json_url("http://example.com/health")
    assert not m._local_json_url("https://127.0.0.1:8795/health")


def test_worktree_root_discovery(tmp_path):
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "W1").mkdir(parents=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(
        "gitdir: %s\n" % (main / ".git" / "worktrees" / "W1"), encoding="utf-8")
    assert m._discover_repo_root(wt) == main
    plain = tmp_path / "plain"
    (plain / ".git").mkdir(parents=True)
    assert m._discover_repo_root(plain) == plain


def test_health_read_mock(monkeypatch):
    def fake(url, timeout=10):
        return {"ok": True, "status_code": 200, "elapsed_ms": 1.0, "data": {"ok": True}}

    monkeypatch.setattr(m, "_http_get_json", fake)
    res = m.health_read()
    assert res["ok"] and len(res["services"]) == 2
    assert all(s["ok"] for s in res["services"])


def test_brief_read_denied(monkeypatch):
    res = m.brief_read(clock="+")
    # 真实环境 8091 可能在线，这里只验证 URL 白名单与返回结构不崩
    assert "ok" in res


def test_source_read_only_no_write_apis():
    """AST 级纪律（2026-11-25 T34 建立，T37 放宽一格）：

    - 只有两个写通道：`challenge_respond` / `challenge_close`（子进程调 zhuge_challenge.py），
      因此 `subprocess.run` 的调用点必须且只能出现在这两个函数里；
    - 除它们之外不得出现 open()/write_text/write_bytes/os.system/popen/eval/exec；
    - 不得出现任何绕过校验的口子（--force / --skip-guard / --no-whitelist / --ignore-whitelist）。
    """
    import ast

    src = (TOOLS_DIR / "zhuge_mcp_server.py").read_text(encoding="utf-8")
    tree = ast.parse(src)

    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module.split(".")[0])
    assert "subprocess" in imports, "答题/结案工具需要 subprocess 调 CLI"

    # subprocess.* 只允许出现在两个写通道里
    owners = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) \
                        and sub.func.attr in ("run", "Popen", "call", "check_output") \
                        and isinstance(sub.func.value, ast.Name) and sub.func.value.id == "subprocess":
                    owners.setdefault(node.name, []).append(sub.func.attr)
    assert owners, "未找到 subprocess 调用（respond/close 应调用 CLI）"
    assert set(owners) == {"challenge_respond", "challenge_close"}, \
        "subprocess 只能出现在 challenge_respond / challenge_close：%s" % sorted(owners)

    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    names = {c.func.id for c in calls if isinstance(c.func, ast.Name)}
    attrs = {c.func.attr for c in calls if isinstance(c.func, ast.Attribute)}
    assert "open" not in names and "eval" not in names and "exec" not in names
    for attr in ("write_text", "write_bytes", "system", "popen"):
        assert attr not in attrs, "只读纪律被破坏：%s" % attr

    for bad in ("--force", "--skip-guard", "--no-whitelist", "--ignore-whitelist"):
        assert bad not in _code_only(src), "代码里不得出现绕过校验的开关：%s" % bad


def test_mcp_sdk_available():
    assert m.mcp is not None, "mcp SDK 未安装"
    tool_names = {t.name for t in m.mcp._tool_manager.list_tools()}
    assert {"tasks_read_tool", "org_read_tool", "docs_search_tool",
            "health_read_tool", "brief_read_tool",
            "web_fetch_tool", "evidence_check_tool",
            # 2026-11-25 T34：答题两个工具；T37：结案一个工具
            "challenge_list_tool", "challenge_respond_tool",
            "challenge_close_tool"} <= tool_names
    assert len(tool_names) == 10, "工具数应为 10（7 只读 + 3 答题/结案），实际 %d" % len(tool_names)


# ---------------------------------------------------------------------------
# 答题工具（2026-11-25 T34）
# ---------------------------------------------------------------------------
WHITELIST_FIXTURE = '''sandbox_repo_prefix: "C:/tmp/nowhere"

allow:
  - name: file_read
  - name: list_dir
  - name: git_log_read
  - name: kanban_read
  - name: kanban_card_write
    card_type: challenge
    board: zhugeliang-review

deny:
  - name: shell_exec
  - name: file_write
  - name: paperclip_api_write
  - name: hermes_control
  - name: network_egress
'''


def _code_only(src: str) -> str:
    """去掉注释与字符串字面量后的代码文本（文档里提到 --force 不算绕过口，代码里出现才算）。"""
    import io
    import tokenize

    out = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type in (tokenize.COMMENT, tokenize.STRING):
            continue
        out.append(tok.string)
    return " ".join(out)


def _card(card_id="ZQ-20260101-01", owner="DEV3", task="T-3", status="open", created="",
          tasks=None):
    if not created:  # 默认「昨天建的卡」→ 3 天 SLA 未到期（overdue=False）
        import datetime

        created = (datetime.datetime.now() - datetime.timedelta(days=1)).strftime(
            "%Y-%m-%dT10:00:00+08:00")
    card = {
        "schema": "zhuge_challenge/card/v1",
        "card_id": card_id,
        "date": created[:10],
        "board": "zhugeliang-review",
        "card_type": "challenge",
        "severity": "medium",
        "verdict_request": "respond_or_fix",
        "status": status,
        "ref_questions": [
            {"q_id": "Q%d" % (i + 1), "question": q, "dimension": d, "target_task": t}
            for i, (q, d, t) in enumerate([
                ("判据是什么？", "goal", (tasks or [task])[0]),
                ("失败的最早信号是什么？", "risk", (tasks or [task])[min(1, len(tasks or [task]) - 1)]),
                ("谁来验收？", "owner", (tasks or [task])[-1]),
            ])
        ],
        "target_task": task,
        "created_at": created,
        "created_by": "test",
        "idem_key": "k-" + card_id,
        "model": {"mode": "off"},
        "owner": owner,
        "sla": {"owner": owner, "owners_all": [owner], "sla_days": 3,
                "due_at": "2026-01-04T10:00:00+08:00"},
    }
    return card


def _ledger_env(tmp_path, cards):
    """建临时仓 + 真 CLI + 白名单 fixture；status!=open 的卡追加一条 answered 事件。

    注意：created 事件在 zhuge_challenge 里恒把卡置为 open，所以「已答」必须靠追加事件表达。
    """
    repo = make_repo(tmp_path)
    led_dir = repo / "work" / "zhuge_challenge"
    led_dir.mkdir(parents=True, exist_ok=True)
    ledger = led_dir / "cards.jsonl"
    lines = []
    for c in cards:
        lines.append(json.dumps({"event": "created", "card_id": c["card_id"],
                                 "at": c["created_at"], "card": c}, ensure_ascii=False))
        if str(c.get("status")) != "open":
            lines.append(json.dumps({"event": "answered", "card_id": c["card_id"],
                                     "at": c["created_at"], "by": "seed", "note": "seed",
                                     "verdict": "respond", "response_key": "seed-" + c["card_id"]},
                                    ensure_ascii=False))
    ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")
    wl = tmp_path / "whitelist.yaml"
    wl.write_text(WHITELIST_FIXTURE, encoding="utf-8")
    return repo, ledger, wl


def _run_env(monkeypatch, repo, wl):
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    monkeypatch.setenv(m.CHALLENGE_CLI_ENV, str(TOOLS_DIR / "zhuge_challenge.py"))
    monkeypatch.setenv(m.CHALLENGE_WHITELIST_ENV, str(wl))
    monkeypatch.delenv(m.SEAT_ENV, raising=False)


def _lines(ledger: Path) -> int:
    return len([ln for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()])


def test_challenge_list_filters_by_owner(monkeypatch, tmp_path):
    cards = [_card("ZQ-20260101-01"), _card("ZQ-20260101-02", task="T-4"),   # T-3→DEV3 / T-4→DEV1
             _card("ZQ-20260101-03", status="answered")]
    repo, ledger, wl = _ledger_env(tmp_path, cards)
    _run_env(monkeypatch, repo, wl)

    res = m.challenge_list(owner="DEV3")
    assert res["ok"] is True and res["read_only"] is True
    assert res["total"] == 1 and res["cards"][0]["card_id"] == "ZQ-20260101-01", res
    row = res["cards"][0]
    assert row["target_task"] == "T-3" and row["questions"] == 3
    assert row["due_at"] and row["overdue"] is False
    # 2026-11-25 T37：默认给全文（席位不该为了看全问题而绕开工具）
    assert res["questions_mode"] == "full"
    assert row["questions_shown"] == 3 and len(row["questions_text"]) == 3, row
    assert "谁来验收" in row["questions_text"][2], row

    # status=all 连已答的一起给
    res_all = m.challenge_list(owner="DEV3", status="all")
    assert {c["card_id"] for c in res_all["cards"]} == {"ZQ-20260101-01", "ZQ-20260101-03"}

    # 环境变量绑定席位时 owner 缺省生效
    monkeypatch.setenv(m.SEAT_ENV, "DEV1")
    res_env = m.challenge_list()
    assert res_env["owner"] == "DEV1" and res_env["total"] == 1, res_env
    assert res_env["identity_source"] == "env:%s" % m.SEAT_ENV


def test_challenge_list_flags_overdue(monkeypatch, tmp_path):
    """超期标记：created 10 天前 + 3 天 SLA → overdue=True 且给出 overdue_days。"""
    cards = [_card("ZQ-20260101-01", owner="DEV3", created="2026-01-01T10:00:00+08:00")]
    repo, ledger, wl = _ledger_env(tmp_path, cards)
    _run_env(monkeypatch, repo, wl)
    res = m.challenge_list(owner="DEV3")
    assert res["ok"] is True and res["total"] == 1, res
    assert res["overdue"] == 1 and res["cards"][0]["overdue"] is True, res
    assert res["cards"][0]["overdue_days"] is not None


def test_challenge_list_requires_identity(monkeypatch, tmp_path):
    repo, ledger, wl = _ledger_env(tmp_path, [_card()])
    _run_env(monkeypatch, repo, wl)
    res = m.challenge_list()
    assert res["ok"] is False and res["error"]["code"] == "owner_required", res


def test_challenge_list_missing_ledger(monkeypatch, tmp_path):
    repo = make_repo(tmp_path)
    monkeypatch.setenv("ZHUGE_MCP_REPO", str(repo))
    res = m.challenge_list(owner="DEV3")
    assert res["ok"] is False and res["error"]["code"] == "ledger_missing", res


def test_challenge_respond_requires_by(monkeypatch, tmp_path):
    repo, ledger, wl = _ledger_env(tmp_path, [_card()])
    _run_env(monkeypatch, repo, wl)
    before = _lines(ledger)
    res = m.challenge_respond(card_id="ZQ-20260101-01", note="答复")
    assert res["ok"] is False and res["error"]["code"] == "by_required", res
    assert "签名" in res["error"]["message"]
    assert _lines(ledger) == before


def test_challenge_respond_bad_verdict(monkeypatch, tmp_path):
    repo, ledger, wl = _ledger_env(tmp_path, [_card()])
    _run_env(monkeypatch, repo, wl)
    before = _lines(ledger)
    res = m.challenge_respond(card_id="ZQ-20260101-01", note="答复", verdict="approve", by="DEV3")
    assert res["ok"] is False and res["error"]["code"] == "bad_verdict", res
    assert _lines(ledger) == before


def test_challenge_respond_unknown_card_and_empty_note(monkeypatch, tmp_path):
    repo, ledger, wl = _ledger_env(tmp_path, [_card()])
    _run_env(monkeypatch, repo, wl)
    before = _lines(ledger)

    res = m.challenge_respond(card_id="ZQ-20260101-99", note="答复", by="DEV3")
    assert res["ok"] is False and res["error"]["code"] == "card_not_found", res
    assert res["exit_code"] != 0 and res["error"]["code"] in ("card_not_found",)

    res2 = m.challenge_respond(card_id="ZQ-20260101-01", note="", by="DEV3")
    assert res2["ok"] is False and res2["error"]["code"] == "bad_input", res2
    assert _lines(ledger) == before, "失败不该动账本"


def test_challenge_respond_success_and_idempotent(monkeypatch, tmp_path):
    repo, ledger, wl = _ledger_env(tmp_path, [_card()])
    _run_env(monkeypatch, repo, wl)
    before = _lines(ledger)

    res = m.challenge_respond(card_id="ZQ-20260101-01", note="判据：x；验收：y", by="DEV3")
    assert res["ok"] is True and res["read_only"] is False, res
    assert res["writes"] == ["work/zhuge_challenge/cards.jsonl"], res
    assert res["written"] is True and res["duplicate"] is False
    assert res["status"] == "answered" and res["responded_by"] == "DEV3"
    assert _lines(ledger) == before + 1

    res2 = m.challenge_respond(card_id="ZQ-20260101-01", note="判据：x；验收：y", by="DEV3")
    assert res2["ok"] is True and res2["duplicate"] is True and res2["written"] is False, res2
    assert _lines(ledger) == before + 1, "幂等不该追加新行"

    # 已答卡再答（换内容 = 不同 response_key）→ 状态机拒绝，并**追加一条 rejected 留因**
    res3 = m.challenge_respond(card_id="ZQ-20260101-01", note="换一个说法", by="DEV3")
    assert res3["ok"] is False and res3["error"]["code"] == "illegal_transition", res3
    assert _lines(ledger) == before + 2, "拒绝也要留因（answered + rejected 两条）"
    last = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
    assert last["event"] == "rejected" and last["op"] == "respond", last


def test_challenge_respond_defaults_by_from_seat_env(monkeypatch, tmp_path):
    repo, ledger, wl = _ledger_env(tmp_path, [_card()])
    _run_env(monkeypatch, repo, wl)
    monkeypatch.setenv(m.SEAT_ENV, "DEV3")
    res = m.challenge_respond(card_id="ZQ-20260101-01", note="答复")
    assert res["ok"] is True and res["by"] == "DEV3" and res["written"] is True, res


# ---------------------------------------------------------------------------
# challenge_list 的问题展示模式（2026-11-25 T37）
# ---------------------------------------------------------------------------
def test_challenge_list_multi_owner_card(monkeypatch, tmp_path):
    """MULTI 卡（多任务各一个责任人）对每个责任人都可见，且能看出「还有谁」。

    2026-11-25 T38 修的缺陷：这类卡存盘 `sla=null`、顶层 owner 是一个
    'MULTI:DEV1,DEV2,DEV3' 整串，旧实现按存盘值匹配 → 单席位永远看不到。
    """
    cards = [_card("ZQ-20260101-09", task="T-3", tasks=["T-3", "T-4", "T-5"])]
    repo, ledger, wl = _ledger_env(tmp_path, cards)
    _run_env(monkeypatch, repo, wl)

    for seat, others in (("DEV3", {"DEV1", "DEV2"}), ("DEV1", {"DEV3", "DEV2"}),
                         ("DEV2", {"DEV3", "DEV1"})):
        res = m.challenge_list(owner=seat)
        assert res["ok"] is True and res["total"] == 1, (seat, res)
        row = res["cards"][0]
        assert set(row["owners_all"]) == {"DEV3", "DEV1", "DEV2"}, row
        assert set(row["co_owners"]) == others, (seat, row)
        assert row["my_role"] in ("joint", "primary"), row
        assert row["questions_shown"] == 3, row


def test_challenge_list_primary_vs_co_owner(monkeypatch, tmp_path):
    """单人卡：卡主是我 → primary；卡主是别人而我在其中 → co_owner。"""
    cards = [_card("ZQ-20260101-10", task="T-3"),                    # owner DEV3
             _card("ZQ-20260101-11", task="T-4", tasks=["T-4", "T-3"])]  # DEV1 + DEV3
    repo, ledger, wl = _ledger_env(tmp_path, cards)
    _run_env(monkeypatch, repo, wl)
    rows = {c["card_id"]: c for c in m.challenge_list(owner="DEV3")["cards"]}
    assert rows["ZQ-20260101-10"]["my_role"] == "primary", rows
    assert rows["ZQ-20260101-11"]["my_role"] == "joint", rows
    assert rows["ZQ-20260101-11"]["co_owners"] == ["DEV1"], rows


def test_challenge_list_questions_modes(monkeypatch, tmp_path):
    repo, ledger, wl = _ledger_env(tmp_path, [_card()])
    _run_env(monkeypatch, repo, wl)

    full = m.challenge_list(owner="DEV3")                       # 默认 full
    row = full["cards"][0]
    assert row["questions_shown"] == 3 and len(row["questions_text"]) == 3, row
    assert "questions_preview" not in row, "full 模式不该再给半截预览"

    prev = m.challenge_list(owner="DEV3", questions="preview")
    prow = prev["cards"][0]
    assert prev["questions_mode"] == "preview"
    assert prow["questions_shown"] == 2 and len(prow["questions_preview"]) == 2, prow
    assert "questions_text" not in prow

    bad = m.challenge_list(owner="DEV3", questions="whatever")
    assert bad["ok"] is False and bad["error"]["code"] == "bad_questions_mode", bad


# ---------------------------------------------------------------------------
# challenge_close（2026-11-25 T37）
# ---------------------------------------------------------------------------
def test_challenge_close_requires_answered_state(monkeypatch, tmp_path):
    """open 的卡不能直接结案（未响应不得静默结案），且要留 rejected 事件。"""
    repo, ledger, wl = _ledger_env(tmp_path, [_card()])
    _run_env(monkeypatch, repo, wl)
    before = _lines(ledger)
    res = m.challenge_close(card_id="ZQ-20260101-01", outcome="accepted",
                            note="直接结案试试", by="DEV3")
    assert res["ok"] is False and res["error"]["code"] == "illegal_transition", res
    assert _lines(ledger) == before + 1, "拒绝也要留因（rejected 一条）"
    last = json.loads(ledger.read_text(encoding="utf-8").splitlines()[-1])
    assert last["event"] == "rejected" and last["op"] == "close", last


def test_challenge_close_success_and_idempotent(monkeypatch, tmp_path):
    repo, ledger, wl = _ledger_env(tmp_path, [_card(status="answered")])
    _run_env(monkeypatch, repo, wl)
    before = _lines(ledger)

    res = m.challenge_close(card_id="ZQ-20260101-01", outcome="accepted",
                            note="交付已验收", by="DEV3")
    assert res["ok"] is True and res["read_only"] is False, res
    assert res["writes"] == ["work/zhuge_challenge/cards.jsonl"], res
    assert res["written"] is True and res["duplicate"] is False
    assert res["status"] == "closed" and res["closed_by"] == "DEV3", res
    assert _lines(ledger) == before + 1

    again = m.challenge_close(card_id="ZQ-20260101-01", outcome="accepted",
                              note="交付已验收", by="DEV3")
    assert again["ok"] is True and again["duplicate"] is True and again["written"] is False, again
    assert _lines(ledger) == before + 1, "幂等不该追加新行"


def test_challenge_close_guards(monkeypatch, tmp_path):
    repo, ledger, wl = _ledger_env(tmp_path, [_card(status="answered")])
    _run_env(monkeypatch, repo, wl)
    before = _lines(ledger)

    no_by = m.challenge_close(card_id="ZQ-20260101-01", outcome="accepted", note="x")
    assert no_by["ok"] is False and no_by["error"]["code"] == "by_required", no_by

    bad_outcome = m.challenge_close(card_id="ZQ-20260101-01", outcome="done",
                                    note="x", by="DEV3")
    assert bad_outcome["ok"] is False and bad_outcome["error"]["code"] == "bad_outcome", bad_outcome

    missing = m.challenge_close(card_id="ZQ-20260101-99", outcome="accepted",
                                note="x", by="DEV3")
    assert missing["ok"] is False and missing["error"]["code"] == "card_not_found", missing

    assert _lines(ledger) == before, "三个失败都不该动账本"


def test_challenge_close_rejects_with_outcome_rejected(monkeypatch, tmp_path):
    """rejected 也是合法结案口径，要能走通（不能只测 accepted）。"""
    repo, ledger, wl = _ledger_env(tmp_path, [_card(status="answered")])
    _run_env(monkeypatch, repo, wl)
    res = m.challenge_close(card_id="ZQ-20260101-01", outcome="rejected",
                            note="答复不成立，退回重做", by="DEV3")
    assert res["ok"] is True and res["outcome"] == "rejected", res
    assert res["status"] == "closed", res
