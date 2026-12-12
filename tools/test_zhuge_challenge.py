# -*- coding: utf-8 -*-
"""zhuge_challenge 单测（WO-LEGION-ZHUGE-CHALLENGE-20261027 / C1）。

覆盖：白名单放行/拒绝（缺写点、allow∩deny）、PyYAML→fallback 显式降级、
快照 doing 过滤、坏 JSON、空快照拒绝、状态机合法/非法迁移、幂等、干跑不写、
账本损坏行号、沙盘仓写拒绝、strict-sandbox、无网络/无 shell 静态断言。

全部用例 tmp_path 隔离：不碰主仓 work/、不碰 digital-legion-sandbox、不联网。
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import zhuge_challenge as zc  # noqa: E402

BEIJING = timezone(timedelta(hours=8))

DEFAULT_SANDBOX = "C:/tmp/zhuge-challenge-fixture-sandbox"
DEFAULT_ALLOW = ["file_read", "list_dir", "git_log_read", "kanban_read", "kanban_card_write"]
DEFAULT_DENY = ["shell_exec", "file_write", "paperclip_api_write", "hermes_control", "network_egress"]


# ---------------------------------------------------------------------------
# fixtures / helpers
# ---------------------------------------------------------------------------
def whitelist_text(allow=None, deny=None, card_type="challenge", board="zhugeliang-review",
                   prefix=DEFAULT_SANDBOX) -> str:
    allow = list(DEFAULT_ALLOW if allow is None else allow)
    deny = list(DEFAULT_DENY if deny is None else deny)
    lines = ['sandbox_repo_prefix: "%s"' % prefix, "", "allow:"]
    for name in allow:
        lines.append("  - name: %s" % name)
        if name == "kanban_card_write":
            lines.append("    card_type: %s" % card_type)
            lines.append("    board: %s" % board)
    lines.append("")
    lines.append("deny:")
    for name in deny:
        lines.append("  - name: %s" % name)
    return "\n".join(lines) + "\n"


SNAPSHOT_ROWS = [
    {"task_id": "T-1", "title": "晨报定时发送器", "status": "doing", "owner": "A0"},
    {"task_id": "T-2", "title": "采纳率接线", "status": "doing", "owner": "A0"},
    {"task_id": "T-3", "title": "已完成项", "status": "done", "owner": "A0"},
]


def write_json(path: Path, obj) -> Path:
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture()
def env(tmp_path: Path) -> SimpleNamespace:
    root = tmp_path / "repo"
    root.mkdir()
    ledger = root / "work" / "zhuge_challenge" / "cards.jsonl"
    wl = tmp_path / "whitelist.yaml"
    wl.write_text(whitelist_text(), encoding="utf-8")
    snap = write_json(tmp_path / "snapshot.json", SNAPSHOT_ROWS)
    empty = write_json(tmp_path / "empty.json", [])
    bad = tmp_path / "bad.json"
    bad.write_text("{not-json", encoding="utf-8")
    tasks = write_json(tmp_path / "tasks.json", {
        "T-A": {"desc": "做 A", "status": "doing", "owner": "A0", "project": "p1"},
        "T-B": {"desc": "做 B", "status": "done"},
        "T-C": {"desc": "评审 C", "status": "review"},
    })
    return SimpleNamespace(root=root, ledger=ledger, whitelist=wl, snapshot=snap,
                           empty=empty, bad=bad, tasks=tasks, tmp=tmp_path)


def base_args(env, *extra) -> list:
    return ["--json", "--ledger", str(env.ledger), "--whitelist", str(env.whitelist),
            "--repo-root", str(env.root), *extra]


def run(capsys, argv: list) -> tuple[int, dict]:
    rc = zc.main(argv)
    out = capsys.readouterr().out.strip()
    data = json.loads(out) if out else {}
    return rc, data


def do_emit(capsys, env, extra=()):
    argv = base_args(env, "emit", "--snapshot", str(env.snapshot),
                     "--date", "2026-10-27", *extra)
    return run(capsys, argv)


def ledger_lines(env) -> list:
    if not env.ledger.exists():
        return []
    return [ln for ln in env.ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]


def created_cards(env) -> dict:
    """账本里 created 事件折叠成 {card_id: card}（口径：落盘事实，不靠 CLI 摘要）。

    2026-11-24「方案 A」起 emit 默认按 target_task 拆卡：一次 emit 会写 N 条 created
    （一张任务一张卡），而 --json 摘要在拆卡模式下只回 {card_id, task, owner, questions}
    这几个字段，**不含 model / ref_questions 明细 / warnings**。所以凡是断言卡片内部
    字段的用例，都必须从这里读账本，而不是读 data["card"]（单卡口径，已于 2026-11-24
    废弃 —— 它也正是 13 条历史债的根因）。
    """
    out = {}
    for ln in ledger_lines(env):
        ev = json.loads(ln)
        if ev.get("event") == "created" and isinstance(ev.get("card"), dict):
            out[ev["card_id"]] = ev["card"]
    return out


def first_card_id(emit_data) -> str:
    """emit 返回里的第一张卡 id（拆卡模式取 cards[0]，--no-split 回退 card）。"""
    if "cards" in emit_data:
        return emit_data["cards"][0]["card_id"]
    return emit_data["card"]["card_id"]


# ---------------------------------------------------------------------------
# 1. 白名单（三件套②）校验
# ---------------------------------------------------------------------------
def test_check_whitelist_ok(capsys, env):
    rc, data = run(capsys, base_args(env, "check"))
    assert rc == 0
    assert data["ok"] is True
    assert data["parser"] in ("pyyaml", "fallback")
    assert data["ops_allowed"]["ledger_append"] is True
    assert data["sandbox_repo_prefix"] == DEFAULT_SANDBOX
    assert "kanban_card_write" in data["allow"]


def test_check_whitelist_reject_missing_card_write(capsys, env):
    env.whitelist.write_text(
        whitelist_text(allow=["file_read", "list_dir", "git_log_read", "kanban_read"]),
        encoding="utf-8")
    rc, data = run(capsys, base_args(env, "check"))
    assert rc == 2
    assert data["error"]["code"] == "whitelist_reject"
    assert "kanban_card_write" in data["error"]["detail"]


def test_check_whitelist_reject_intersection(capsys, env):
    env.whitelist.write_text(
        whitelist_text(deny=DEFAULT_DENY + ["kanban_card_write"]), encoding="utf-8")
    rc, data = run(capsys, base_args(env, "check"))
    assert rc == 2
    assert "交集" in data["error"]["detail"]


def test_whitelist_wrong_board_rejected(capsys, env):
    env.whitelist.write_text(whitelist_text(board="some-other-board"), encoding="utf-8")
    rc, data = run(capsys, base_args(env, "check"))
    assert rc == 2
    assert "zhugeliang-review" in data["error"]["detail"]


def test_whitelist_fallback_parser_explicit(capsys, env):
    loaded = zc.load_whitelist(env.whitelist, parser="fallback")
    assert loaded["_parser"] == "fallback"
    report = zc.validate_whitelist(loaded)
    assert report["ok"] is True
    assert report["parser"] == "fallback"
    # CLI 层同样可显式 fallback（全局参数须在子命令之前）
    argv = ["--json", "--ledger", str(env.ledger), "--whitelist", str(env.whitelist),
            "--repo-root", str(env.root), "--whitelist-parser", "fallback", "check"]
    rc, data = run(capsys, argv)
    assert rc == 0
    assert data["parser"] == "fallback"


def test_emit_refused_when_whitelist_missing(capsys, env):
    env.whitelist.unlink()
    rc, data = do_emit(capsys, env)
    assert rc == 2
    assert data["error"]["code"] == "whitelist_missing"
    assert not env.ledger.exists()  # fail-closed：拒绝时不产生任何写


# ---------------------------------------------------------------------------
# 2. 快照（本地文件 / tasks.json 过滤 doing）
# ---------------------------------------------------------------------------
def test_snapshot_filters_doing_from_tasks_ledger(capsys, env):
    argv = base_args(env, "snapshot", "--tasks", str(env.tasks))
    rc, data = run(capsys, argv)
    assert rc == 0
    assert data["meta"]["source_kind"] == "tasks_ledger"
    assert data["meta"]["selected"] == 1
    assert data["meta"]["total"] == 3
    assert [it["task_id"] for it in data["snapshot"]["items"]] == ["T-A"]
    assert data["snapshot"]["filter_status"] == ["doing"]


def test_snapshot_file_without_filter(capsys, env):
    rc, data = run(capsys, base_args(env, "snapshot", "--snapshot", str(env.snapshot)))
    assert rc == 0
    assert data["meta"]["selected"] == 3
    assert data["snapshot"]["inside_sandbox_prefix"] is False  # tmp 快照不在沙盘前缀
    assert data["meta"]["warnings"]  # MVP dev 适配提示必须显式记录


def test_emit_bad_json_snapshot(capsys, env):
    rc, data = run(capsys, base_args(env, "emit", "--snapshot", str(env.bad)))
    assert rc == 3
    assert data["error"]["code"] == "bad_snapshot_json"
    assert not env.ledger.exists()


def test_emit_empty_snapshot_refused(capsys, env):
    rc, data = run(capsys, base_args(env, "emit", "--snapshot", str(env.empty)))
    assert rc == 2
    assert data["error"]["code"] == "empty_snapshot"
    assert not env.ledger.exists()


def test_emit_strict_sandbox_refuses_external(capsys, env):
    argv = base_args(env, "emit", "--snapshot", str(env.snapshot), "--strict-sandbox")
    rc, data = run(capsys, argv)
    assert rc == 2
    assert data["error"]["code"] == "snapshot_outside_sandbox"


# ---------------------------------------------------------------------------
# 3. emit / 幂等 / 干跑 / 追加式
# ---------------------------------------------------------------------------
def test_emit_creates_open_card_append_only(capsys, env):
    """拆卡口径：一次 emit 写 N 张卡（一张任务一张卡），字段从账本核。

    2026-11-24「方案 A」把 emit 默认改成按 target_task 拆卡（--no-split 才回单卡），
    原断言读 data["card"]（单卡口径）已失效。这里不降强度，改成对**每张落盘卡**
    逐条核原用例断言过的全部字段，并补上拆卡后的新不变式（owner 唯一、每卡 3 问）。
    """
    rc, data = do_emit(capsys, env)
    assert rc == 0
    assert data["ok"] is True and data["mode"] == "split_by_task"
    assert data["written"] == 3 and data["duplicates"] == [] and data["skipped"] == []
    assert len(data["cards"]) == 3
    assert {c["task"] for c in data["cards"]} == {"T-1", "T-2", "T-3"}

    cards = created_cards(env)
    assert len(cards) == 3
    assert list(cards) == [c["card_id"] for c in data["cards"]]  # 摘要与落盘一一对应
    owners = set()
    for cid, card in cards.items():
        assert re.match(r"^ZQ-\d{8}-\d{2}$", cid)
        assert card["card_id"] == cid
        assert card["status"] == "open"
        assert card["board"] == "zhugeliang-review"
        assert card["card_type"] == "challenge"
        assert card["verdict_request"] == "respond_or_fix"
        assert card["severity"] == "medium"
        # 拆卡后每卡只答一个任务 → 3 问；owner 必须唯一（不得是 MULTI）
        assert len(card["ref_questions"]) == 3
        assert {q["target_task"] for q in card["ref_questions"]} == {card["target_task"]}
        assert not str(card.get("owner") or "").startswith("MULTI:")
        owners.add(card.get("owner"))
        assert card["target_plan_snapshot"]["source_kind"] == "snapshot_file"
        assert card["whitelist"]["ops_allowed"]["ledger_append"] is True

    lines = ledger_lines(env)
    assert len(lines) == 3
    for ln in lines:
        ev = json.loads(ln)
        assert ev["event"] == "created" and ev["card_id"] in cards
        assert ev["at"] == cards[ev["card_id"]]["created_at"]


def test_emit_idempotent_same_snapshot(capsys, env):
    """幂等：同快照二次 emit 不重复追加（拆卡口径下 N 张都命中重复）。"""
    rc1, data1 = do_emit(capsys, env)
    assert rc1 == 0 and data1["written"] == 3
    first = {c["card_id"]: c["task"] for c in data1["cards"]}
    assert len(ledger_lines(env)) == 3

    rc2, data2 = do_emit(capsys, env)
    assert rc2 == 0
    assert data2["written"] == 0
    assert len(data2["duplicates"]) == 3
    assert {(d["card_id"], d["task"]) for d in data2["duplicates"]} == set(first.items())
    assert data2["cards"] == []
    assert len(ledger_lines(env)) == 3  # 幂等不重复追加

    # 2026-11-25 T40：换日期再出同样的 task → 默认被「已有 open 卡」拦住（根因修复）
    rc3, data3 = do_emit(capsys, env, extra=("--date", "2026-10-28"))
    assert rc3 == 0 and data3["written"] == 0
    assert {s["reason"] for s in data3["skipped"]} == {"already_open"}
    assert {s["task"] for s in data3["skipped"]} == set(first.values())
    assert all(s["existing_card"] in first for s in data3["skipped"])
    assert data3["skip_reasons"] == {"already_open": 3}
    assert data3["forced_dup"] == []
    assert len(ledger_lines(env)) == 3


def test_emit_max_questions_capped(capsys, env):
    """--max-questions 上限：拆卡时总量受上限约束，单卡时整卡上限。

    原断言 len(data["card"]["ref_questions"]) == 4（单卡口径）。拆卡后一个任务至少
    3 问，上限 4 只会落在前两个任务上（3+1），所以断言改为「全量 + 分配」双口径。
    """
    rc, data = do_emit(capsys, env, extra=("--max-questions", "4", "--dry-run"))
    assert rc == 0
    got = {c["task"]: c["questions"] for c in data["cards"]}
    assert sum(got.values()) == 4  # 总量严格受 --max-questions 约束
    assert got == {"T-1": 3, "T-2": 1}  # 一任务一卡：3 问 + 1 问，T-3 未进上限内
    assert data["would_write"] == 2
    assert not env.ledger.exists(), "dry-run 不得写卡（上限用例顺带守这条）"

    # 单卡口径仍须成立（同一上限参数，整卡 4 问）
    rc2, data2 = do_emit(capsys, env, extra=("--max-questions", "4", "--no-split",
                                             "--dry-run"))
    assert rc2 == 0
    qs = data2["card"]["ref_questions"]
    assert len(qs) == 4
    assert [q["q_id"] for q in qs] == ["Q1", "Q2", "Q3", "Q4"]  # 编号连续，不空号


def test_emit_dry_run_no_write(capsys, env):
    """dry-run 契约：只算不写（split 与 --no-split 两条路径都必须零写盘）。

    2026-11-25 T3 修复：原断言读 data["card"]（单卡口径），11-24 默认改成按任务拆卡后
    这里直接 KeyError，守卫实际失效 —— 正是它失效才让「--dry-run 也写账本」逃过回归。
    """
    rc, data = do_emit(capsys, env, extra=("--dry-run",))
    assert rc == 0
    assert data["dry_run"] is True and data["mode"] == "split_by_task"
    assert data["would_write"] == 3  # 快照源默认不过滤状态 → T-1/T-2(doing)+T-3(done) 各一张
    assert len(data["cards"]) == 3
    assert {c["task"] for c in data["cards"]} == {"T-1", "T-2", "T-3"}
    assert not env.ledger.exists(), "dry-run（split）不得创建/写入账本"

    rc2, data2 = do_emit(capsys, env, extra=("--dry-run", "--no-split"))
    assert rc2 == 0
    assert data2["dry_run"] is True and data2["written"] is False
    assert data2["card"]["status"] == "open"
    assert not env.ledger.exists(), "dry-run（--no-split）不得创建/写入账本"


def test_emit_refuses_ledger_in_sandbox(capsys, env, tmp_path):
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    env.whitelist.write_text(whitelist_text(prefix=str(sandbox)), encoding="utf-8")
    env.ledger = sandbox / "cards.jsonl"
    rc, data = do_emit(capsys, env)
    assert rc == 2
    assert data["error"]["code"] == "sandbox_write_denied"
    assert not env.ledger.exists()


# ---------------------------------------------------------------------------
# 4. 状态机 open→answered→closed / 非法迁移留因
# ---------------------------------------------------------------------------
def test_respond_and_close_happy_path(capsys, env):
    _, emit_data = do_emit(capsys, env)
    cid = first_card_id(emit_data)  # 拆卡：3 张里取第一张走状态机
    rc, data = run(capsys, base_args(env, "respond", "--card-id", cid,
                                     "--by", "A0田丰", "--note", "已答辩：补了回滚预案"))
    assert rc == 0 and data["card"]["status"] == "answered"
    assert data["card"]["responded_by"] == "A0田丰"
    rc, data = run(capsys, base_args(env, "close", "--card-id", cid, "--outcome", "accepted",
                                     "--by", "laotian", "--note", "验收通过"))
    assert rc == 0
    assert data["card"]["status"] == "closed"
    assert data["card"]["outcome"] == "accepted"
    rc, show = run(capsys, base_args(env, "show", "--card-id", cid))
    assert rc == 0 and show["history_count"] == 3
    assert [e["event"] for e in show["history"]] == ["created", "answered", "closed"]
    # 只动这一张：同批另两张仍是 open（拆卡后状态机按卡独立）
    rc, opened = run(capsys, base_args(env, "list", "--status", "open"))
    assert rc == 0 and opened["count"] == 2
    assert cid not in [c["card_id"] for c in opened["cards"]]


def test_illegal_transition_close_before_answered_records_reason(capsys, env):
    _, emit_data = do_emit(capsys, env)
    cid = first_card_id(emit_data)
    rc, data = run(capsys, base_args(env, "close", "--card-id", cid, "--outcome", "accepted",
                                     "--by", "laotian", "--note", "直接结案"))
    assert rc == 2
    assert data["error"]["code"] == "illegal_transition"
    lines = ledger_lines(env)
    assert len(lines) == 4  # 3 张 created（T-1/T-2/T-3）+ 1 条 rejected（留因）
    rejected = json.loads(lines[-1])
    assert rejected["event"] == "rejected"
    assert rejected["card_id"] == cid
    assert rejected["op"] == "close"
    assert "answered" in rejected["reason"]
    rc, listed = run(capsys, base_args(env, "list", "--status", "open"))
    assert rc == 0 and listed["count"] == 3  # 状态未被非法迁移改变


def test_illegal_transition_respond_after_closed(capsys, env):
    _, emit_data = do_emit(capsys, env)
    cid = first_card_id(emit_data)
    run(capsys, base_args(env, "respond", "--card-id", cid, "--by", "A0", "--note", "答辩"))
    run(capsys, base_args(env, "close", "--card-id", cid, "--outcome", "accepted",
                          "--by", "laotian", "--note", "验收"))
    rc, data = run(capsys, base_args(env, "respond", "--card-id", cid,
                                     "--by", "A0", "--note", "再答辩一次"))
    assert rc == 2
    assert data["error"]["code"] == "illegal_transition"
    last = json.loads(ledger_lines(env)[-1])
    assert last["event"] == "rejected" and last["card_id"] == cid


def test_respond_idempotent_same_payload(capsys, env):
    _, emit_data = do_emit(capsys, env)
    cid = first_card_id(emit_data)
    args = base_args(env, "respond", "--card-id", cid, "--by", "A0", "--note", "同一份答辩")
    rc1, data1 = run(capsys, args)
    assert rc1 == 0 and data1["written"] is True
    assert data1["card"]["card_id"] == cid
    rc2, data2 = run(capsys, args)
    assert rc2 == 0
    assert data2["duplicate"] is True and data2["written"] is False
    assert data2["card"]["card_id"] == cid
    assert len(ledger_lines(env)) == 4  # 3 张 created + answered，未重复追加


def test_respond_requires_by_and_note(capsys, env):
    _, emit_data = do_emit(capsys, env)
    cid = first_card_id(emit_data)
    before = env.ledger.read_text(encoding="utf-8")
    rc, data = run(capsys, base_args(env, "respond", "--card-id", cid, "--by", " ", "--note", "x"))
    assert rc == 3
    assert data["error"]["code"] == "bad_input"
    assert env.ledger.read_text(encoding="utf-8") == before  # 参数错不落任何事件


def test_show_unknown_card(capsys, env):
    rc, data = run(capsys, base_args(env, "show", "--card-id", "ZQ-20261027-99"))
    assert rc == 3
    assert data["error"]["code"] == "card_not_found"


# ---------------------------------------------------------------------------
# 5. list / 干跑 / 账本损坏 / 静态纪律
# ---------------------------------------------------------------------------
def test_list_status_filter(capsys, env):
    _, emit1 = do_emit(capsys, env)
    rc, data = run(capsys, base_args(env, "list"))
    assert rc == 0 and data["count"] == 3 and data["status_filter"] is None
    cid = first_card_id(emit1)
    run(capsys, base_args(env, "respond", "--card-id", cid, "--by", "A0", "--note", "答辩"))
    rc, opened = run(capsys, base_args(env, "list", "--status", "open"))
    assert rc == 0 and opened["count"] == 2
    assert cid not in [c["card_id"] for c in opened["cards"]]
    rc, answered = run(capsys, base_args(env, "list", "--status", "answered"))
    assert rc == 0 and answered["count"] == 1
    assert answered["cards"][0]["card_id"] == cid


def test_mutation_dry_run_does_not_write(capsys, env):
    _, emit_data = do_emit(capsys, env)
    cid = emit_data["cards"][0]["card_id"]  # 2026-11-25：默认拆卡后取首张（原 data["card"]）
    before = env.ledger.read_text(encoding="utf-8")
    rc, data = run(capsys, base_args(env, "respond", "--card-id", cid, "--by", "A0",
                                     "--note", "dry", "--dry-run"))
    assert rc == 0 and data["dry_run"] is True and data["written"] is False
    assert env.ledger.read_text(encoding="utf-8") == before
    # 先真实响应，再干跑结案（非法迁移应被状态机拒绝，属另一用例）
    rc, _ = run(capsys, base_args(env, "respond", "--card-id", cid, "--by", "A0", "--note", "答辩"))
    assert rc == 0
    before = env.ledger.read_text(encoding="utf-8")
    rc, data = run(capsys, base_args(env, "close", "--card-id", cid, "--outcome", "accepted",
                                     "--by", "t", "--note", "dry", "--dry-run"))
    assert rc == 0 and data["dry_run"] is True
    assert env.ledger.read_text(encoding="utf-8") == before


def test_illegal_transition_dry_run_does_not_append_rejected(capsys, env):
    """dry-run 打非法迁移：只抛错、不写 rejected（2026-11-25 T3 同源缺陷）。

    原实现 respond/close 先走状态校验、_reject_transition 直接 append 再抛错，
    于是 --dry-run 也会往账本追加一行 rejected —— 与 emit 的写盘 bug 同源。
    """
    _, emit_data = do_emit(capsys, env)
    cid = emit_data["cards"][0]["card_id"]
    before = env.ledger.read_text(encoding="utf-8")
    rc, data = run(capsys, base_args(env, "close", "--card-id", cid, "--outcome", "accepted",
                                     "--by", "t", "--note", "dry", "--dry-run"))
    assert rc == 2
    assert data["error"]["code"] == "illegal_transition"
    assert env.ledger.read_text(encoding="utf-8") == before, "dry-run 不得写 rejected 留因行"

    # 同一条非法迁移真跑：必须留因（证明禁写只针对 dry-run，不是把留因关掉）
    rc2, _ = run(capsys, base_args(env, "close", "--card-id", cid, "--outcome", "accepted",
                                   "--by", "t", "--note", "real"))
    assert rc2 == 2
    lines = ledger_lines(env)
    assert len(lines) == 4, "3 张 created（T-1/T-2/T-3）+ 1 条 rejected"
    assert json.loads(lines[-1])["event"] == "rejected"
    assert json.loads(lines[-1])["op"] == "close"


def test_corrupt_ledger_reports_line_number(capsys, env):
    """坏行报的行号必须是真实行号（拆卡后 created 有 3 行，坏行落在第 4 行）。

    原断言写死「第 2 行」（单卡口径下 created 只有 1 行）。这里改成先算期望行号
    再断言：既覆盖真实行号，也不会因为将来拆卡数量的变化再次失配。
    """
    do_emit(capsys, env)
    good = len(ledger_lines(env))
    assert good == 3
    with open(env.ledger, "a", encoding="utf-8") as fh:
        fh.write("this-is-not-json\n")
    expected = good + 1  # 坏行紧跟在已有行之后
    rc, data = run(capsys, base_args(env, "list"))
    assert rc == 2
    assert data["error"]["code"] == "ledger_corrupt"
    assert "第 %d 行" % expected in data["error"]["detail"]
    assert "第 2 行" not in data["error"]["detail"]  # 不再误报首张卡的位置


def test_close_superseded_can_void_open_card(capsys, env):
    """T41：superseded 是唯一能关 open 卡的 outcome（作废「不需要答了」的卡）。"""
    rc1, d1 = do_emit(capsys, env)
    assert rc1 == 0 and d1["written"] == 3
    cid = d1["cards"][0]["card_id"]

    rc, data = run(capsys, base_args(env, "close", "--card-id", cid,
                                    "--outcome", "superseded", "--by", "T",
                                    "--note", "关联 task 已 done，质询对象不存在", "--json"))
    assert rc == 0, data
    assert data["ok"] is True and data["outcome"] == "superseded"
    assert data["card"]["status"] == "closed"


def test_close_accepted_cannot_void_open_card(capsys, env):
    """保护不放松：accepted / rejected 仍只能关 answered 卡。"""
    rc1, d1 = do_emit(capsys, env)
    cid = d1["cards"][0]["card_id"]
    for outcome in ("accepted", "rejected"):
        rc, data = run(capsys, base_args(env, "close", "--card-id", cid,
                                         "--outcome", outcome, "--by", "T",
                                         "--note", "想直接判死", "--json"))
        assert rc == 2 and data["error"]["code"] == "illegal_transition", (outcome, data)


def test_close_superseded_also_allows_answered_card(capsys, env):
    """answered 也能转 superseded（答了但作废），与 superseded 关 open 不冲突。"""
    rc1, d1 = do_emit(capsys, env)
    cid = d1["cards"][0]["card_id"]
    rc_r, _ = run(capsys, base_args(env, "respond", "--card-id", cid, "--by", "T",
                                    "--note", "先答", "--json"))
    assert rc_r == 0
    rc, data = run(capsys, base_args(env, "close", "--card-id", cid, "--outcome", "superseded",
                                     "--by", "T", "--note", "答了但作废", "--json"))
    assert rc == 0 and data["card"]["status"] == "closed", data


def test_close_superseded_requires_note(capsys, env):
    """note 必填对 superseded 一样生效（不留痕就作废 = 不可审计）。"""
    rc1, d1 = do_emit(capsys, env)
    cid = d1["cards"][0]["card_id"]
    rc, data = run(capsys, base_args(env, "close", "--card-id", cid,
                                     "--outcome", "superseded", "--by", "T",
                                     "--note", "", "--json"))
    assert rc == 3 and data["error"]["code"] == "bad_input", data


def test_emit_dedup_skips_task_with_open_card(capsys, env):
    """T40 根因：同一 target_task 已有 open 卡 → 不再出卡，且 skipped 能说清原因。"""
    rc1, d1 = do_emit(capsys, env)
    assert rc1 == 0 and d1["written"] == 3
    tasks = {c["task"] for c in d1["cards"]}

    rc2, d2 = do_emit(capsys, env, extra=("--date", "2026-10-29"))
    assert rc2 == 0 and d2["written"] == 0
    assert d2["skip_reasons"] == {"already_open": len(tasks)}
    for item in d2["skipped"]:
        assert item["reason"] == "already_open"
        assert item["existing_card"].startswith("ZQ-")
        assert item["task"] in tasks
    assert len(ledger_lines(env)) == 3, "去重命中不得写盘"


def test_emit_dedup_allows_new_card_after_answered(capsys, env):
    """判据1：answered 的卡不算「已覆盖」→ 同一 task 可以再出新卡。"""
    rc1, d1 = do_emit(capsys, env)
    assert rc1 == 0
    first = d1["cards"][0]
    cid = first["card_id"]

    rc_r, responded = run(capsys, base_args(
        env, "respond", "--card-id", cid, "--by", "T", "--note", "答了", "--json"))
    assert rc_r == 0 and responded["card"]["status"] == "answered"

    rc2, d2 = do_emit(capsys, env, extra=("--date", "2026-10-29"))
    assert rc2 == 0
    emitted = {c["task"] for c in d2["cards"]}
    skipped = {s["task"] for s in d2["skipped"] if s["reason"] == "already_open"}
    assert first["task"] in emitted, "已答的 task 应当能再出卡"
    assert first["task"] not in skipped
    assert len(emitted) == 1 and len(skipped) == 2


def test_emit_dedup_allows_all_after_closed(capsys, env):
    """判据1（极端）：open 卡全部 close 后 → 所有 task 都能再出新卡。"""
    rc1, d1 = do_emit(capsys, env)
    assert rc1 == 0 and d1["written"] == 3
    for c in d1["cards"]:
        rc_a, _ = run(capsys, base_args(env, "respond", "--card-id", c["card_id"],
                                        "--by", "T", "--note", "答", "--json"))
        rc_c, _ = run(capsys, base_args(env, "close", "--card-id", c["card_id"],
                                        "--outcome", "accepted", "--by", "T",
                                        "--note", "结", "--json"))
        assert rc_a == 0 and rc_c == 0

    rc2, d2 = do_emit(capsys, env, extra=("--date", "2026-10-29"))
    assert rc2 == 0 and d2["written"] == 3
    assert d2["skipped"] == []
    assert d2["forced_dup"] == []


def test_emit_allow_dup_task_forces_and_marks(capsys, env):
    """判据3：--allow-dup-task 显式强制出卡，并在 payload 标 forced_dup。"""
    rc1, d1 = do_emit(capsys, env)
    assert rc1 == 0 and d1["written"] == 3
    tasks = {c["task"] for c in d1["cards"]}

    rc2, d2 = do_emit(capsys, env, extra=("--date", "2026-10-28", "--allow-dup-task"))
    assert rc2 == 0 and d2["written"] == 3
    assert sorted(d2["forced_dup"]) == sorted(tasks)
    assert d2["skipped"] == []
    assert len(ledger_lines(env)) == 6, "强制模式应真的写出新的一批"


def _legacy_card(created_at: str, snap_ids: list) -> dict:
    """手写一张「旧单卡」：status=open、ref_questions 覆盖快照里的全部 task。"""
    return {
        "event": "created", "card_id": "ZQ-20261001-01", "at": created_at,
        "card": {
            "schema": zc.SCHEMA_CARD, "card_id": "ZQ-20261001-01", "date": "2026-10-01",
            "board": zc.BOARD, "card_type": zc.CARD_TYPE, "severity": "medium",
            "verdict_request": zc.VERDICT_REQUEST, "status": "open",
            "ref_questions": [{"q_id": "Q%d" % (i + 1), "question": "旧问法",
                               "dimension": "goal", "target_task": t}
                              for i, t in enumerate(snap_ids)],
            "target_task": None, "idem_key": "legacy", "model": {"mode": "off"},
            "created_at": created_at, "created_by": "test",
            "warnings": [],
        },
    }


def test_emit_old_multi_card_covers_its_tasks(capsys, env):
    """判据2（未超期口径）：一张旧单卡（多 task 共担）覆盖了这些 task → 它们都不再出卡。

    2026-12-12 L1-2：原用例把卡片时间写死在 2026-10-01，等于「超 SLA 的旧卡」，
    与 2026-11-28 的 TTL 解死锁设计（超期先 supersede 再重出）相冲突，HEAD 上即红。
    这里保留原意（未超期 → 覆盖），时间改成「刚建的」。
    """
    snap_ids = [r["task_id"] for r in SNAPSHOT_ROWS]
    fresh = (datetime.now(BEIJING) - timedelta(hours=6)).isoformat(timespec="seconds")
    env.ledger.parent.mkdir(parents=True, exist_ok=True)
    env.ledger.write_text(json.dumps(_legacy_card(fresh, snap_ids), ensure_ascii=False) + "\n",
                          encoding="utf-8")

    rc, data = do_emit(capsys, env, extra=("--date", "2026-10-29"))
    assert rc == 0 and data["written"] == 0
    reasons = {s["reason"] for s in data["skipped"]}
    assert reasons == {"already_open"}
    assert {s["existing_card"] for s in data["skipped"]} == {"ZQ-20261001-01"}
    assert len(ledger_lines(env)) == 1, "只有那张旧卡，没有新增"


def test_emit_expired_legacy_card_is_voided_then_reissued(capsys, env):
    """超 SLA 的旧单卡：先被 TTL 作废并**落盘**，再给这些 task 重新出卡。

    这条同时是「作废事件必须落盘」的账本级证据（2026-12-12 L1-2 修复）：
    如果 superseded 事件只 append 到内存、随函数栈丢弃，账本里就只有 created，
    永远看不到 by=SYSTEM:TTL 的 closed —— 那正是 12-02/12-03/12-07 三次 emit
    都报 voided、同一批卡却一直是 open 的根因。
    """
    snap_ids = [r["task_id"] for r in SNAPSHOT_ROWS]
    env.ledger.parent.mkdir(parents=True, exist_ok=True)
    env.ledger.write_text(json.dumps(_legacy_card("2026-10-01T10:00:00+08:00", snap_ids),
                                     ensure_ascii=False) + "\n", encoding="utf-8")

    rc, data = do_emit(capsys, env, extra=("--date", "2026-10-29"))
    assert rc == 0
    assert [v["card_id"] for v in data["voided"]] == ["ZQ-20261001-01"]
    assert data["voided_written"] == 1, "作废事件必须真的写进账本"
    assert data["written"] == len([r for r in SNAPSHOT_ROWS if r["status"] == "doing"]) or \
        data["written"] > 0
    events = [json.loads(ln) for ln in ledger_lines(env)]
    ttl = [e for e in events if e.get("by") == "SYSTEM:TTL"]
    assert len(ttl) == 1
    assert ttl[0]["event"] == "closed" and ttl[0]["outcome"] == "superseded"
    assert ttl[0]["card_id"] == "ZQ-20261001-01"
    # 折叠口径：旧卡 closed(superseded)，新卡 open
    folded, _ = zc.load_ledger(env.ledger)
    assert folded["ZQ-20261001-01"]["status"] == "closed"


def test_no_network_and_no_shell_imports():
    src = (TOOLS_DIR / "zhuge_challenge.py").read_text(encoding="utf-8")
    forbidden = [
        r"^\s*import\s+subprocess\b", r"^\s*from\s+subprocess\b",
        r"^\s*import\s+socket\b", r"^\s*from\s+socket\b",
        r"^\s*import\s+urllib\b", r"^\s*from\s+urllib\b",
        r"^\s*import\s+requests\b", r"^\s*import\s+http\.client\b",
        r"os\.system\s*\(", r"os\.popen\s*\(",
    ]
    for pat in forbidden:
        assert not re.search(pat, src, re.M), "离线纪律违反：命中 %s" % pat


def test_real_sandbox_whitelist_if_present():
    real = Path(zc.DEFAULT_WHITELIST)
    if not real.is_file():
        pytest.skip("本机无 digital-legion-sandbox 白名单")
    loaded = zc.load_whitelist(real)
    report = zc.validate_whitelist(loaded)
    assert report["ok"] is True, report["problems"]
    assert report["parser"] in ("pyyaml", "fallback")
    assert report["ops_allowed"]["ledger_append"] is True


def test_offline_default_ledger_path_is_checkout_local():
    # linked worktree 内默认账本落本 checkout 的 work/，不回落主仓（一单一事）
    root = zc.checkout_root(TOOLS_DIR / "zhuge_challenge.py")
    assert (root / "tools" / "zhuge_challenge.py").is_file()
    assert root == TOOLS_DIR.parent


# ---------------------------------------------------------------------------
# 8. W5 沙盘快照消费（--auto-snapshot，2026-10-27 P1）
# ---------------------------------------------------------------------------
def auto_args(tmp_path, snapshot_dir, strict=False):
    return SimpleNamespace(
        snapshot=None, tasks=None, filter_status=None, auto_snapshot=True,
        snapshot_dir=str(snapshot_dir), strict_sandbox=strict,
        _sandbox_prefix=str(tmp_path))


def make_repo_with_tasks(root: Path, rows=None):
    d = root / ".worktrees"
    d.mkdir(parents=True, exist_ok=True)
    write_json(d / "tasks.json", rows or {
        "T-A": {"desc": "做 A", "status": "doing"},
        "T-B": {"desc": "做 B", "status": "done"},
    })
    return root


def test_auto_snapshot_picks_newest_valid(tmp_path):
    plans = tmp_path / "plans"
    plans.mkdir()
    old = write_json(plans / "old_plan.json", SNAPSHOT_ROWS)
    bad = plans / "new_plan.json"
    bad.write_text("{bad-json", encoding="utf-8")
    latest = write_json(plans / "latest.json", [
        {"task_id": "T-Z", "title": "最新快照任务", "status": "doing"}])
    import os
    os.utime(old, (100, 100))
    os.utime(bad, (400, 400))  # 坏文件最新 → 先被扫描并跳过，再命中 latest 有效
    os.utime(latest, (300, 300))
    root = make_repo_with_tasks(tmp_path / "repo")
    snap, meta = zc.load_snapshot(auto_args(tmp_path, plans), root)
    assert snap["source_kind"] == "snapshot_file"
    assert snap["path"].endswith("latest.json")
    assert [it["task_id"] for it in snap["items"]] == ["T-Z"]
    assert meta["auto_snapshot"]["chosen"].endswith("latest.json")
    assert any("跳过" in w for w in meta["auto_snapshot"]["warnings"])


def test_auto_snapshot_missing_dir_falls_back_tasks(tmp_path):
    root = make_repo_with_tasks(tmp_path / "repo")
    snap, meta = zc.load_snapshot(
        auto_args(tmp_path, tmp_path / "no-such-plans"), root)
    assert snap["source_kind"] == "tasks_ledger"
    assert meta["auto_snapshot"]["fallback"] is True
    assert any("目录不存在" in w or "回落 tasks" in w
               for w in meta["auto_snapshot"]["warnings"])


def test_auto_snapshot_empty_skipped_then_falls_back(tmp_path):
    plans = tmp_path / "plans"
    plans.mkdir()
    write_json(plans / "empty_plan.json", [])
    root = make_repo_with_tasks(tmp_path / "repo")
    snap, meta = zc.load_snapshot(auto_args(tmp_path, plans), root)
    assert snap["source_kind"] == "tasks_ledger"
    assert meta["auto_snapshot"]["fallback"] is True


def test_auto_snapshot_strict_without_snapshot_rejects(tmp_path):
    root = make_repo_with_tasks(tmp_path / "repo")
    with pytest.raises(zc.WhitelistError):
        zc.load_snapshot(auto_args(tmp_path, tmp_path / "plans", strict=True), root)


def test_auto_snapshot_inside_prefix_strict_ok(tmp_path):
    plans = tmp_path / "plans"
    plans.mkdir()
    write_json(plans / "2026-10-27_plan.json", SNAPSHOT_ROWS)
    root = make_repo_with_tasks(tmp_path / "repo")
    snap, meta = zc.load_snapshot(auto_args(tmp_path, plans, strict=True), root)
    assert snap["source_kind"] == "snapshot_file"
    assert snap["inside_sandbox_prefix"] is True


def test_auto_snapshot_cli_smoke(capsys, env):
    plans = env.tmp / "plans"
    plans.mkdir()
    write_json(plans / "2026-10-27_plan.json", SNAPSHOT_ROWS)
    rc, data = run(capsys, base_args(
        env, "snapshot", "--auto-snapshot", "--snapshot-dir", str(plans)))
    assert rc == 0
    assert data["ok"] is True
    assert data["meta"]["auto_snapshot"]["chosen"].endswith("2026-10-27_plan.json")
    assert data["snapshot"]["source_kind"] == "snapshot_file"


# ---------------------------------------------------------------------------
# 9. P2 真模型质询（--model-mode real3；默认 off；测试用桩，不联网）
# ---------------------------------------------------------------------------
def test_emit_model_mode_off_default(capsys, env):
    """默认 off：每张落盘卡的 model 都是 {"mode": "off"}，且不含 model 维度问题。

    2026-11-24 拆卡后 --json 摘要只回 {card_id, task, owner, questions}，不含 model；
    原断言读 data["card"]["model"] 已成 KeyError。这里改为真 emit + 读账本，
    覆盖面积比原来更大（原来只看 1 张大卡，现在看 3 张拆卡）。
    """
    rc, data = do_emit(capsys, env)
    assert rc == 0 and data["written"] == 3
    assert "model" not in data["cards"][0]  # 摘要不含内部字段（形态说明，防再次误用）

    cards = created_cards(env)
    assert len(cards) == 3
    for cid, card in cards.items():
        assert card["model"] == {"mode": "off"}, cid
        assert not any(q["dimension"] == "model" for q in card["ref_questions"]), cid


def test_emit_model_mode_real3_uses_model(capsys, env, monkeypatch):
    """real3 成功：模型问题进卡、按 target_task 落到对应拆卡、q_id 重新连续编号。"""
    import zhuge_challenge_model as zcm

    def fake_gen(items, max_questions=3, **kw):
        return (["模型问一：完成判据？", "模型问二：失败信号？"],
                {"mode": "real3", "used": True, "requested": 2, "returned": 2})

    monkeypatch.setattr(zcm, "generate_questions", fake_gen)
    rc, data = do_emit(capsys, env, extra=("--model-mode", "real3"))
    assert rc == 0
    assert data["written"] == 3

    cards = created_cards(env)
    assert len(cards) == 3
    model_qs = [(cid, q["question"]) for cid, card in cards.items()
                for q in card["ref_questions"] if q["dimension"] == "model"]
    assert len(model_qs) == 2  # 只替换前 2 个任务，其余保持规则模板
    assert model_qs[0][1] == "模型问一：完成判据？"
    assert model_qs[1][1] == "模型问二：失败信号？"
    assert model_qs[0][0] != model_qs[1][0]  # 两问落在两张不同拆卡上（各答自己的任务）

    # q_id 的真实语义（2026-11-25 复查后收紧，勿再当「全局唯一」用）：
    #   · 生成时对**本批次**的全部问题连续编号 Q1..QN（批次 = 一次 emit）；
    #   · 拆卡时**不重编**，所以单卡的 q_id 可能从 Q2 之类开始，卡内不保证 Q1 起；
    #   · 跨批次会重复（生产账本实测 Q1~Q12 各出现多次），任何消费者都不得把
    #     q_id 当全局主键。
    # 因此这里只断言「本批次内唯一 + 本批次编号连续」，不写跨批次唯一
    # （which 在生产账本上根本不成立，写了就是下一个废守卫）。
    batch_ids = [q["q_id"] for card in cards.values() for q in card["ref_questions"]]
    assert len(batch_ids) == len(set(batch_ids)), "同一批次内 q_id 必须唯一"
    assert set(batch_ids) == {"Q%d" % i for i in range(1, len(batch_ids) + 1)}, \
        "同一批次的 q_id 必须连续编号 Q1..QN：%s" % sorted(batch_ids)
    for card in cards.values():
        assert card["model"]["used"] is True
        ids = [q["q_id"] for q in card["ref_questions"]]
        assert len(ids) == len(set(ids)), "同一张卡内 q_id 不得重复"
        assert all(re.match(r"^Q\d+$", i) for i in ids)


def test_qid_is_per_batch_not_global(capsys, env):
    """钉死 q_id 的适用范围：批次内连续、跨批次重复（防止有人把它当全局主键）。

    为什么要有这条：2026-11-25 复查发现生产账本里 Q1~Q12 各出现多次（每批次重新
    从 Q1 编号），而拆卡不重编。当前无消费者依赖全局唯一（主公台前端 grep `q_id`
    零命中），所以是无害形态；但正因为它"看起来像唯一键"，必须在测试里显式写明
    「跨批次会重复」，否则下一个维护者会写出靠 q_id 去重的逻辑。
    """
    rc1, d1 = do_emit(capsys, env)                                   # 批次 1
    # 批次 2（换日期）：2026-11-25 T40 起「同 target_task 已有 open 卡」默认不再出卡，
    # 所以要验「跨批次 q_id 重号」必须显式 --allow-dup-task（这正是该开关的用途）。
    rc2, d2 = do_emit(capsys, env,
                      extra=("--date", "2026-10-28", "--allow-dup-task"))
    assert rc1 == 0 and rc2 == 0
    assert d1["written"] == 3 and d2["written"] == 3
    assert sorted(d2["forced_dup"]) == sorted(c["task"] for c in d1["cards"])

    cards = created_cards(env)
    assert len(cards) == 6
    batch1 = {cid: c for cid, c in cards.items() if c["date"] == "2026-10-27"}
    batch2 = {cid: c for cid, c in cards.items() if c["date"] == "2026-10-28"}
    assert len(batch1) == 3 and len(batch2) == 3

    def ids_of(batch):
        return [q["q_id"] for c in batch.values() for q in c["ref_questions"]]

    for batch in (batch1, batch2):
        ids = ids_of(batch)
        assert len(ids) == len(set(ids)), "批次内必须唯一"
        assert set(ids) == {"Q%d" % i for i in range(1, len(ids) + 1)}, "批次内连续编号"

    # 跨批次重复是**预期形态**：两批问题数相同 → 编号完全重合。
    # 若哪天有人把编号改成全局唯一，这条会红 —— 那时先确认有没有消费者依赖旧形态。
    assert set(ids_of(batch1)) & set(ids_of(batch2)) == set(ids_of(batch1))
    # 但卡 id 是全账本唯一的（这才是可以当主键的东西）
    assert len({c["card_id"] for c in cards.values()}) == 6


def test_emit_model_mode_real3_failure_falls_back_rules(capsys, env, monkeypatch):
    """real3 失败：降级规则模板并逐卡留 warning，不产出任何 model 维度问题。"""
    import zhuge_challenge_model as zcm
    monkeypatch.setattr(zcm, "generate_questions",
                        lambda items, max_questions=3, **kw: (None, {"mode": "real3",
                                                                   "error": "timeout"}))
    rc, data = do_emit(capsys, env, extra=("--model-mode", "real3"))
    assert rc == 0 and data["written"] == 3

    cards = created_cards(env)
    assert len(cards) == 3
    for cid, card in cards.items():
        assert card["model"]["used"] is False, cid
        assert card["model"]["error"] == "timeout"
        assert any("降级规则模板" in w for w in card["warnings"]), cid
        assert not any(q["dimension"] == "model" for q in card["ref_questions"]), cid
