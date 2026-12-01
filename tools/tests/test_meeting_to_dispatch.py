# -*- coding: utf-8 -*-
"""tools/meeting_to_dispatch.py 单测（2026-11-30 P1-a 根因修复配套）。

锁住五件事（改这个脚本最容易悄悄退化的地方）：

  1. 默认 dry-run 一条都不写（含「将会 approve / 将会 dispatch」计划要打出来）
  2. --apply 后临时队列出现 approved + dispatched 两个事件（三步透传真的接上了）
  3. L3 永远不自动批（哪怕 --only-level 显式写了 L3），只留 proposed
  4. --no-devtask 时只批不建单
  5. parse_action_table 对 review_20261129.md 仍解析出 4 条（回归）

隔离方式：
  · 队列一律 --queue 指向 tmp_path，绝不碰 work/p1/dispatch_queue.jsonl（末尾有断言）
  · dispatch 的「真建单」会写生产 .worktrees/tasks.json，测试里改用替身脚本
    （--dispatch-script），只让替身往临时队列写事件，并记录 argv 供契约断言
  · 另外有一条用**真** dispatch_task.py 的集成用例，只跑到 approve（--no-devtask），
    验证真实脚本的 approve 事件确实落到临时队列
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import meeting_to_dispatch as M  # noqa: E402

REPO = Path(_TOOLS).resolve().parent
REVIEW = REPO / "work" / "council" / "review_20261129.md"
REAL_QUEUE = REPO / "work" / "p1" / "dispatch_queue.jsonl"

# --------------------------------------------------------------- 替身 dispatch 脚本
STUB_SRC = r'''# -*- coding: utf-8 -*-
"""dispatch_task.py 的替身：只往 --queue 写事件 + 记录 argv，不建任何真单。"""
import json, os, sys
from datetime import datetime, timezone, timedelta

BEIJING = timezone(timedelta(hours=8))

def grade(assignee, desc):
    """模仿 review_20261129.md 的真实定级（dispatch_task + grade_approvals 的结果）：
    #1 关羽→L1/A0、#2 黄忠+ARCH1→L3/老田、#3 A0 定案→**L2/A0**、#4 晨会复盘→L2/A0。
    #3 在 t3 收窄 ledger 正则之前是 L3·资金/交易（desc 里带 FLOW-LEDGER），收窄后
    降到 L2/A0 —— 替身必须跟真判级同口径，否则用例会拿过期定级自嗨。
    同一 assignee（tianfeng）会出现 L3 与 L2 两种，所以按 desc 关键字判，不按人判。
    """
    if '晨会' in desc:
        return 'L2', 'A0'
    if assignee == 'ARCH1':
        return 'L3', '老田'
    if assignee == 'GUANYU':
        return 'L1', 'A0'
    return 'L2', 'A0'

def val(flag, default=''):
    a = sys.argv
    return a[a.index(flag) + 1] if flag in a else default

queue = val('--queue')
log = os.environ.get('STUB_LOG', '')
if log:
    with open(log, 'a', encoding='utf-8') as fh:
        fh.write(' '.join(sys.argv[1:]) + '\n')
if not queue:
    print('stub: 需要 --queue')
    sys.exit(2)

def now():
    return datetime.now(BEIJING).isoformat(timespec='seconds')

def rows():
    try:
        return [json.loads(l) for l in open(queue, encoding='utf-8') if l.strip()]
    except FileNotFoundError:
        return []

def append(ev):
    with open(queue, 'a', encoding='utf-8') as fh:
        fh.write(json.dumps(ev, ensure_ascii=False) + '\n')

if '--desc' in sys.argv:
    if '--dry-run' in sys.argv:
        print(json.dumps([{'tid': 'DRY-TID', 'level': 'L1', 'approver': 'A0',
                           'reasons': [], 'dept': ''}], ensure_ascii=False))
        sys.exit(0)
    assignee = val('--assignee').upper()
    desc = val('--desc')
    lv, ap = grade(assignee, desc)
    n = sum(1 for e in rows() if e.get('event') == 'proposed') + 1
    tid = 'D-TEST-%03d' % n
    append({'event': 'proposed', 'tid': tid, 'desc': desc[:300],
            'desc_key': 'k%d' % n, 'project': val('--project') or 'general',
            'assignee': assignee, 'dept': '', 'level': lv, 'approver': ap,
            'reasons': [], 'meeting_id': val('--meeting'), 'ref_task': '',
            'created_at': now()})
    print(json.dumps([{'tid': tid, 'level': lv, 'approver': ap,
                       'reasons': [], 'dept': ''}], ensure_ascii=False))
    sys.exit(0)

if '--approve' in sys.argv:
    tid = val('--approve')
    append({'event': 'approved', 'tid': tid, 'by': val('--by'),
            'why': val('--why'), 'at': now()})
    print('%s 已批准 -> %s' % (tid, val('--by')))
    sys.exit(0)

if '--dispatch' in sys.argv:
    tid = val('--dispatch')
    if '--devtask' not in sys.argv or '--apply' not in sys.argv:
        print('stub: dispatch 缺 --devtask/--apply')
        sys.exit(3)
    append({'event': 'dispatched', 'tid': tid, 'by': 'stub/devtask', 'at': now()})
    print('%s 已建单' % tid)
    sys.exit(0)

print('stub: 未识别的调用')
sys.exit(9)
'''


@pytest.fixture()
def stub(tmp_path, monkeypatch):
    """替身 dispatch 脚本 + argv 日志。返回 (script_path, log_path)。

    STUB_LOG 走 monkeypatch.setenv：被测模块用 dict(os.environ) 传子进程环境，
    所以只要本进程环境里有，替身就能落到日志。
    """
    p = tmp_path / "stub_dispatch_task.py"
    p.write_text(STUB_SRC, encoding="utf-8")
    log = tmp_path / "calls.log"
    monkeypatch.setenv("STUB_LOG", str(log))
    return p, log


def calls(log: Path) -> list:
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def events(queue: Path) -> list:
    if not queue.exists():
        return []
    return [json.loads(l) for l in queue.read_text(encoding="utf-8").splitlines() if l.strip()]


def by_event(queue: Path, name: str) -> list:
    return [e for e in events(queue) if e.get("event") == name]


def digest(queue: Path) -> dict:
    """{tid: {'level','approver','events':[...]}}"""
    out = {}
    for e in events(queue):
        rec = out.setdefault(e.get("tid"), {"events": []})
        rec["events"].append(e.get("event"))
        for k in ("level", "approver", "ref_task"):
            if k in e and k not in rec:
                rec[k] = e[k]
    return out


def real_queue_lines() -> int:
    return len(REAL_QUEUE.read_text(encoding="utf-8").splitlines()) if REAL_QUEUE.exists() else 0


# ------------------------------------------------------------------ 纯函数
def test_parse_action_table_regression_4_rows():
    """⑤ 回归：现有 review_20261129.md 仍解析出 4 条。"""
    seg = M._read_section(REVIEW, r'## 四、建议动作')
    rows = M.parse_action_table(seg)
    assert len(rows) == 4
    assert all(r['act'] for r in rows)
    # 负责席位列也要在
    assert all(r['who_raw'] for r in rows)


@pytest.mark.parametrize("who,expect", [
    ("关羽（实施）/ 黄忠（验收）", "guanyu"),
    ("黄忠（判据）/ ARCH1（落门禁）", "arch1"),
    ("A0 定案 / 关羽出清单", "tianfeng"),
    ("田丰定案", "tianfeng"),
])
def test_resolve_assignee(who, expect):
    prof, _note = M.resolve_assignee(who)
    assert prof == expect


@pytest.mark.parametrize("pid", ["general", "General", "GENERAL", "", "  "])
def test_project_supported_general_is_allowed(pid):
    """2026-11-30 收口：general/空 是 devtask 的**合法缺省路径**，必须放行。

    历史：t6 之前 dispatch_task 会无条件拼 `--project general`、devtask 拒收 →
    那时一律拦是对的；t6 改成「非空且非 general 才拼」后，再拦就会让会议卡
    （project 恒为 general）天天停在 approved、永远建不出任务。
    """
    ok, why = M.project_supported(pid)
    assert ok is True, "project=%r 应放行，实际被拦：%s" % (pid, why)
    assert why == ""


def test_project_supported_registered_line():
    ok, why = M.project_supported("quant")
    assert ok is True and why == ""


def test_project_supported_unknown_line_lists_registered():
    """非空、非 general、未登记 —— 这条保护保留（防真错配）。"""
    ok, why = M.project_supported("nope-line")
    assert ok is False and "registry/projects.json" in why


@pytest.mark.parametrize("assignee,override,expect", [
    ("guanyu", "", "GUANYU"),
    ("tianfeng", "", "A0"),        # owner_domain 没有 TIANFENG
    ("arch1", "", "ARCH1"),
    ("guanyu", "OPS1", "OPS1"),    # 显式覆盖优先
])
def test_dispatch_agent(assignee, override, expect):
    assert M.dispatch_agent(assignee, override) == expect


@pytest.mark.parametrize("level,approver,devtask,proj_ok,approve,dispatch", [
    ("L1", "A0", True, True, True, True),
    ("L2", "A0", True, True, True, True),
    ("L3", "老田", True, True, False, False),      # L3 永不自动批
    ("L1", "INTEL0", True, True, False, False),    # 审批人不是 A0，不代签
    ("L1", "A0", False, True, True, False),        # --no-devtask
    ("L1", "A0", True, False, True, False),        # 项目线未登记：批但不建单
])
def test_decide_matrix(level, approver, devtask, proj_ok, approve, dispatch):
    d = M.decide(level, approver, ("L1", "L2"), devtask, proj_ok, "项目线未登记")
    assert d["approve"] is approve
    assert d["dispatch"] is dispatch


def test_decide_l3_never_approved_even_if_asked():
    """① L3 就算被显式写进 only_levels 也不批。"""
    d = M.decide("L3", "老田", ("L1", "L2", "L3"), True, True)
    assert d["approve"] is False and "老田" in d["approve_why"]


# ------------------------------------------------------------------ dry-run
def test_dry_run_writes_nothing_and_prints_plan(tmp_path, stub, capsys):
    """① 默认 dry-run 不写盘，但要打出「将会 approve / 将会 dispatch」计划。"""
    script, log = stub
    q = tmp_path / "q.jsonl"
    before = real_queue_lines()

    rc = M.main(["--review", str(REVIEW), "--queue", str(q),
                 "--dispatch-script", str(script)])
    # 2026-12-01 t45：叙述行已从 stdout 改到 stderr（--json 的 stdout 只允许有 JSON）。
    # 断言文本不变，只把取值改成 out+err 合并 —— 这些用例验的是"计划/结论被打印出来"，
    # 不验"打印到哪个流"。反向断言（not in out）已确认不存在，合并不削弱用例。
    _c = capsys.readouterr(); out = _c.out + _c.err

    assert rc == 0
    assert not q.exists() or q.read_text(encoding="utf-8").strip() == ""
    assert "将会 approve" in out and "将会 dispatch" in out
    assert "[dry] 未写盘" in out
    assert real_queue_lines() == before


# ------------------------------------------------------------------ apply 三步透传
def test_apply_writes_approved_and_dispatched(tmp_path, stub, capsys):
    """② --apply 后队列出现 approved + dispatched 两个事件（三步透传接上了）。"""
    script, log = stub
    q = tmp_path / "q.jsonl"
    before = real_queue_lines()

    rc = M.main(["--review", str(REVIEW), "--queue", str(q),
                 "--project", "quant",              # 登记过的线，dispatch 闸放行
                 "--dispatch-script", str(script), "--apply"])
    # 2026-12-01 t45：叙述行已从 stdout 改到 stderr（--json 的 stdout 只允许有 JSON）。
    # 断言文本不变，只把取值改成 out+err 合并 —— 这些用例验的是"计划/结论被打印出来"，
    # 不验"打印到哪个流"。反向断言（not in out）已确认不存在，合并不削弱用例。
    _c = capsys.readouterr(); out = _c.out + _c.err
    assert rc == 0

    st = digest(q)
    approved = {t for t, v in st.items() if "approved" in v["events"]}
    dispatched = {t for t, v in st.items() if "dispatched" in v["events"]}
    assert len(st) == 4                       # 4 条都建了卡
    assert approved, "至少要有一张被批准"
    assert dispatched == approved, "approved 的都应该被建单"
    assert all(st[t].get("level") in ("L1", "L2") for t in approved)
    # 每张 approved 的卡：proposed → approved → dispatched 顺序
    for t in approved:
        evs = st[t]["events"]
        assert evs.index("approved") < evs.index("dispatched")
        assert evs[0] == "proposed"
    assert real_queue_lines() == before

    argv_lines = calls(log)
    assert any("--approve" in c and "--by A0" in c for c in argv_lines)
    assert any("--dispatch" in c and "--devtask" in c and "--apply" in c for c in argv_lines)


def test_apply_l3_card_stays_proposed(tmp_path, stub, capsys):
    """③ L3 的卡不被自动批准，只留 proposed（且不建单）。"""
    script, _log = stub
    q = tmp_path / "q.jsonl"
    M.main(["--review", str(REVIEW), "--queue", str(q), "--project", "quant",
            "--dispatch-script", str(script), "--apply"])
    capsys.readouterr()

    l3 = [t for t, v in digest(q).items() if v.get("level") == "L3"]
    assert l3, "本份复盘应有 L3 卡（ARCH1 / TIANFENG 行）"
    for t in l3:
        evs = digest(q)[t]["events"]
        assert evs == ["proposed"], "L3 只该停在 proposed，实际 %s" % evs


def test_apply_l3_still_refused_when_only_level_says_l3(tmp_path, stub, capsys):
    """③ 加码：--only-level 显式写 L3 也不批。"""
    script, _log = stub
    q = tmp_path / "q.jsonl"
    rc = M.main(["--review", str(REVIEW), "--queue", str(q), "--project", "quant",
                 "--only-level", "L1,L2,L3",
                 "--dispatch-script", str(script), "--apply"])
    # 2026-12-01 t45：叙述行已从 stdout 改到 stderr（--json 的 stdout 只允许有 JSON）。
    # 断言文本不变，只把取值改成 out+err 合并 —— 这些用例验的是"计划/结论被打印出来"，
    # 不验"打印到哪个流"。反向断言（not in out）已确认不存在，合并不削弱用例。
    _c = capsys.readouterr(); out = _c.out + _c.err
    assert rc == 0
    assert "L3 恒定不自动批准" in out
    for t, v in digest(q).items():
        if v.get("level") == "L3":
            assert v["events"] == ["proposed"]


def test_no_devtask_approves_only(tmp_path, stub, capsys):
    """④ --no-devtask 时只 approve 不 dispatch。"""
    script, log = stub
    q = tmp_path / "q.jsonl"
    rc = M.main(["--review", str(REVIEW), "--queue", str(q), "--project", "quant",
                 "--no-devtask", "--dispatch-script", str(script), "--apply"])
    capsys.readouterr()
    assert rc == 0
    assert by_event(q, "approved")
    assert by_event(q, "dispatched") == []
    assert not any("--dispatch" in c for c in calls(log))


def test_general_project_is_dispatched_not_blocked(tmp_path, stub, capsys):
    """2026-11-30 收口（这条曾是反向用例）：general 现在必须一路走到 dispatched。

    t6 之后 dispatch_task 不再拼 `--project general`、devtask 缺省即归 general，
    所以「会议卡 project 恒为 general」不再是阻断项；若这里又被拦，17:50 的自动
    派单就会天天停在 approved、永远建不出任务。
    """
    script, log = stub
    q = tmp_path / "q.jsonl"
    rc = M.main(["--review", str(REVIEW), "--queue", str(q),
                 "--dispatch-script", str(script), "--apply"])   # 不传 --project → general
    # 2026-12-01 t45：叙述行已从 stdout 改到 stderr（--json 的 stdout 只允许有 JSON）。
    # 断言文本不变，只把取值改成 out+err 合并 —— 这些用例验的是"计划/结论被打印出来"，
    # 不验"打印到哪个流"。反向断言（not in out）已确认不存在，合并不削弱用例。
    _c = capsys.readouterr(); out = _c.out + _c.err
    assert rc == 0
    assert "（devtask 缺省路径，放行）" in out
    assert by_event(q, "approved")
    assert by_event(q, "dispatched"), "general 卡必须被建单，不能再被项目线闸拦下"
    assert by_event(q, "rejected") == []
    assert any("--dispatch" in c for c in calls(log))


def test_dispatch_skipped_when_project_not_registered(tmp_path, stub, capsys):
    """生产护栏（范围已收窄）：**非空、非 general、未登记** 的线才拦。

    保留这条保护的理由没变：真错配（手写一个不存在的项目线）会让 devtask 的
    _resolve_project 拒收、dispatch_task 写 rejected 把卡打脏，所以不调 dispatch。
    """
    script, log = stub
    q = tmp_path / "q.jsonl"
    rc = M.main(["--review", str(REVIEW), "--queue", str(q),
                 "--project", "nope-line",
                 "--dispatch-script", str(script), "--apply"])
    # 2026-12-01 t45：叙述行已从 stdout 改到 stderr（--json 的 stdout 只允许有 JSON）。
    # 断言文本不变，只把取值改成 out+err 合并 —— 这些用例验的是"计划/结论被打印出来"，
    # 不验"打印到哪个流"。反向断言（not in out）已确认不存在，合并不削弱用例。
    _c = capsys.readouterr(); out = _c.out + _c.err
    assert rc == 0
    assert by_event(q, "approved"), "批还是要批的"
    assert by_event(q, "dispatched") == []
    assert by_event(q, "rejected") == []
    assert "未在 registry/projects.json 登记" in out
    assert not any("--dispatch" in c for c in calls(log))


def test_empty_project_is_allowed(tmp_path, stub, capsys):
    """--project 传空串 == 未声明，走 devtask 缺省路径，放行。"""
    script, _log = stub
    q = tmp_path / "q.jsonl"
    rc = M.main(["--review", str(REVIEW), "--queue", str(q), "--project", "",
                 "--dispatch-script", str(script), "--apply"])
    capsys.readouterr()
    assert rc == 0
    assert by_event(q, "dispatched")


# ------------------------------------------------------- 真脚本集成（只到 approve）
@pytest.mark.timeout(180)
def test_real_dispatch_task_approve_only(tmp_path, capsys):
    """用真 dispatch_task.py 跑一遍：approve 事件确实落到临时队列，真实队列不动。

    只跑 --no-devtask：真建单会写生产 .worktrees/tasks.json，测试绝不允许。
    """
    q = tmp_path / "q.jsonl"
    before = real_queue_lines()
    rc = M.main(["--review", str(REVIEW), "--queue", str(q), "--no-devtask", "--apply"])
    # 2026-12-01 t45：叙述行已从 stdout 改到 stderr（--json 的 stdout 只允许有 JSON）。
    # 断言文本不变，只把取值改成 out+err 合并 —— 这些用例验的是"计划/结论被打印出来"，
    # 不验"打印到哪个流"。反向断言（not in out）已确认不存在，合并不削弱用例。
    _c = capsys.readouterr(); out = _c.out + _c.err
    assert rc == 0
    assert "approve  rc=0" in out

    st = digest(q)
    approved = {t for t, v in st.items() if "approved" in v["events"]}
    # 2026-11-30：期望从 2 改为 3 —— 这是 t3 收窄 ledger 正则的**正当后果**，不是回归。
    #   #1 关羽 → L1 / approver=A0            → 自动批 ✔
    #   #2 黄忠+ARCH1 → L3 / 老田            → 不批   ✘（L3 恒定不批）
    #   #3 A0 定案 → 收窄前 L3·资金/交易，收窄后 L2 / A0 → 自动批 ✔（t3 之前是 2 张的那张差）
    #   #4 晨会复盘 → L2 / A0                → 自动批 ✔
    # 所以 3 张 = {001, 003, 004}；若哪天变回 2，先看 grade_approvals 的 L3 规则是不是又被放宽了。
    assert len(approved) == 3, "本份复盘应有 3 张 L1/L2/A0 的卡被自动批（001/003/004）"
    assert by_event(q, "dispatched") == []
    for t in approved:
        assert st[t].get("level") in ("L1", "L2")
        assert st[t].get("approver") == "A0"
    for t, v in st.items():
        if v.get("level") == "L3":
            assert v["events"] == ["proposed"]
    assert real_queue_lines() == before, "真实 work/p1/dispatch_queue.jsonl 不能被动到"
