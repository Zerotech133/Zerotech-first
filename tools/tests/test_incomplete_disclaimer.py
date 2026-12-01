# -*- coding: utf-8 -*-
"""「未完成自述」闸 + intent 风险清单（2026-11-30 t31）。

洞 1：D-20261130-003 的产出命中 `quantity:49d87d5c4`（t30 判据会过闸），但正文写着
「本席**未实跑** git 元数据命令（状态标注：不可达）」「会话归属：**待实跑取证定案**」。
它交的是「我该怎么查」的计划，不是调查结果 —— 诚实的产出，但工作没做。
洞 2：desc 带修改动词的卡落成 report，可能是实现任务被当文档交付。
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

import dispatch_task as D  # noqa: E402
import legion_worker as L  # noqa: E402
import reconcile_dispatch_ledgers as R  # noqa: E402

TID = "T-INC-1"
FOUR_WORDS = "执行结论：见 tools/legion_worker.py:100。证据：rc=0。风险：无。后续：观察。" + "细节" * 60
OUT_DIR = Path(r"C:\项目\老田的AI助手\agent_platform\data\worker_outputs")


def write_md(tmp_path, body):
    p = tmp_path / "out" / ("%s.md" % TID)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")
    return p


def validate(tmp_path, body, tid=TID):
    p = write_md(tmp_path, body)
    res = {"ok": True, "kind": "report", "produced": "md-only", "output": str(p)}
    return L.validate_output({"tid": tid, "desc": "调查某事", "legion_worker": True,
                              "deliverable_kind": "report"}, res), res


# ---------------------------------------------------------------- 1 真实 003 被拦
@pytest.mark.skipif(not (OUT_DIR / "D-20261130-003.md").is_file(), reason="真实产出不在")
def test_real_003_blocked():
    """诚实但没干的产出：证据条数再多也要拦。"""
    text = (OUT_DIR / "D-20261130-003.md").read_text(encoding="utf-8")
    hit = L.incomplete_disclaimer_hit(text)
    assert hit in ("待实跑", "未实跑"), hit   # 正文两处都有，取哪一处都算命中
    res = {"ok": True, "kind": "report", "produced": "md-only",
           "output": str(OUT_DIR / "D-20261130-003.md")}
    ok, findings = L.validate_output({"tid": "D-20261130-003", "desc": "查",
                                      "legion_worker": True,
                                      "deliverable_kind": "report"}, res)
    assert ok is False
    assert findings[0].startswith("needs_evidence_incomplete:")
    assert hit in findings[0] and "产出自述未完成" in findings[0]


@pytest.mark.skipif(not (OUT_DIR / "D-20261130-002.md").is_file(), reason="真实产出不在")
def test_real_002_still_blocked():
    text = (OUT_DIR / "D-20261130-002.md").read_text(encoding="utf-8")
    assert L.incomplete_disclaimer_hit(text) == "", "002 是设计稿，不含未完成自述"
    ok, findings = validate(OUT_DIR.parent.parent.parent / "tmp_unused" if False else
                            OUT_DIR, text, "D-20261130-002")[0] if False else (None, None)
    res = {"ok": True, "kind": "report", "produced": "md-only",
           "output": str(OUT_DIR / "D-20261130-002.md")}
    ok, findings = L.validate_output({"tid": "D-20261130-002", "desc": "改造门禁",
                                      "legion_worker": True,
                                      "deliverable_kind": "report"}, res)
    assert ok is False and findings[0].startswith("needs_evidence:")


# ---------------------------------------------------------------- 2 正常 md 过闸
def test_normal_md_passes(tmp_path):
    ok, findings = validate(tmp_path, FOUR_WORDS)[0]
    assert ok, findings
    assert L.incomplete_disclaimer_hit(FOUR_WORDS) == ""


# ---------------------------------------------------------------- 3 分节：后续动作里写不算
def test_disclaimer_in_followup_section_not_blocking(tmp_path):
    body = ("# 交付\n\n## 一、执行结论\n\n已核实：见 tools/legion_worker.py:100，实测 rc=0，"
            "覆盖 12 条样本。\n\n## 二、证据\n\nrc=0、12 条。\n\n## 三、风险\n\n无。\n\n"
            "## 四、后续动作\n\n下一步需实跑 git 元数据命令复核。\n" + "补充说明" * 30)
    assert L.incomplete_disclaimer_hit(body) == "", "后续动作里的剩余工作不算自述未完成"
    ok, findings = validate(tmp_path, body)[0]
    assert ok, findings


def test_disclaimer_in_conclusion_blocks(tmp_path):
    body = ("# 交付\n\n## 一、执行结论\n\n本席未实跑 git 元数据命令（不可达），"
            "见 tools/legion_worker.py:100。\n\n## 二、证据\n\nrc=0。\n\n"
            "## 三、风险\n\n无。\n\n## 四、后续动作\n\n下一步补跑。\n" + "补充说明" * 30)
    assert L.incomplete_disclaimer_hit(body)
    ok, findings = validate(tmp_path, body)[0]
    assert ok is False
    assert findings[0].startswith("needs_evidence_incomplete:")
    assert "未实跑" in findings[0] or "不可达" in findings[0]


# ---------------------------------------------------------------- 4 变体
@pytest.mark.parametrize("phrase", ["未实跑", "未實跑", "未 实 跑", "待取证", "待取證",
                                    "未能验证", "未能驗證", "无权限执行"])
def test_variants_hit(phrase):
    assert L.incomplete_disclaimer_hit("## 执行结论\n\n" + phrase + "完成\n"), phrase


# ---------------------------------------------------------------- run_once 落 md-only-incomplete
def test_run_once_marks_incomplete(tmp_path, monkeypatch):
    saved = {}
    body = "## 执行结论\n\n本席未实跑，待取证。\n" + FOUR_WORDS
    monkeypatch.setattr(L, "OUT", tmp_path / "out")
    monkeypatch.setattr(L, "heartbeat", lambda *a, **k: None)
    monkeypatch.setattr(L, "load_tasks",
                        lambda: {TID: {"tid": TID, "desc": "查", "legion_worker": True,
                                       "deliverable_kind": "report",
                                       "execution_status": "queued"}})
    monkeypatch.setattr(L, "save_tasks", lambda t: saved.update(t))
    monkeypatch.setattr(L, "_model_call", lambda a, l, p: (body, "fake"))
    out = L.run_once()
    rec = saved[TID]
    assert out["status"] == "needs_evidence"
    assert rec["produced"] == "md-only-incomplete"
    assert rec["execution_status"] == "needs_evidence" and rec["status"] == "review"
    assert rec["incomplete_hit"]
    assert "产出自述未完成" in rec["findings"][0]


# ---------------------------------------------------------------- 5 intent 标记 + warn
def test_intent_modify_report_warns_not_reject(tmp_path, capsys):
    q = tmp_path / "q.jsonl"
    rc = D.main(["--desc", "修复 dispatch_task.py 的 ref_task 写入", "--assignee", "ARCH1",
                 "--queue", str(q)])
    cap = capsys.readouterr()
    assert rc == 0, "不许拒绝（否则会挡住决策单）"
    ev = json.loads(q.read_text(encoding="utf-8").splitlines()[0])
    assert ev["intent"] == "modify" and ev["deliverable_kind"] == "report"
    # t39：warn 改走 stderr，避免污染 --json 的 stdout
    assert "[warn]" in cap.err and "intent=modify" in cap.err


def test_intent_none_for_doc_only_desc(tmp_path, capsys):
    q = tmp_path / "q.jsonl"
    D.main(["--desc", "写一份周报汇总", "--assignee", "DOC1", "--queue", str(q)])
    capsys.readouterr()
    ev = json.loads(q.read_text(encoding="utf-8").splitlines()[0])
    assert ev["intent"] == "none"


def test_intent_marked_code_card_no_warn(tmp_path, capsys):
    q = tmp_path / "q.jsonl"
    D.main(["--desc", "修 tools/a.py 的一行", "--assignee", "ARCH1",
            "--kind", "code", "--allowed-paths", "tools/a.py", "--queue", str(q)])
    out = capsys.readouterr().out
    ev = json.loads(q.read_text(encoding="utf-8").splitlines()[0])
    assert ev["intent"] == "modify" and ev["deliverable_kind"] == "code"
    assert "intent=modify" not in out, "code 卡不该 warn"


# ---------------------------------------------------------------- 6 reconcile 风险清单
def test_reconcile_intent_risk_list(tmp_path, monkeypatch, capsys):
    q = tmp_path / "q.jsonl"
    rows = [{"event": "proposed", "tid": "D-20261130-004",
             "desc": "晨会 5 件 0/5 全达：明日优先落地定派单", "desc_key": "k",
             "project": "general", "assignee": "A0", "dept": "", "level": "L2",
             "approver": "A0", "reasons": [], "ref_task": "",
             "created_at": "2026-11-30T00:00:00+08:00"},
            {"event": "approved", "tid": "D-20261130-004", "by": "A0", "why": "",
             "at": "2026-11-30T00:00:01+08:00"},
            {"event": "dispatched", "tid": "D-20261130-004", "by": "x", "ref_task": "",
             "at": "2026-11-30T00:00:02+08:00"}]
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    monkeypatch.setattr(D, "_devtask_status", lambda ref: None)
    monkeypatch.setattr(D, "probe_built", lambda tid: {"built": False, "ref": "", "evidence": [],
                                                       "kanban": "", "ledger": False,
                                                       "worktree": False, "branch": False})
    sent = []
    monkeypatch.setattr(R, "send_summary",
                        lambda text, send_fn=None: sent.append(text) or (True, "ok"))
    rc = R.main(["--queue", str(q), "--out-dir", str(tmp_path), "--log", str(tmp_path / "l.log")])
    out = capsys.readouterr().out
    assert rc == 0
    assert "[风险]" in out and "intent=modify" in out
    assert sent and "含修改动词却落成 report" in sent[0]


def test_reconcile_risk_skips_done_and_code(tmp_path, monkeypatch, capsys):
    q = tmp_path / "q.jsonl"
    rows = [
        {"event": "proposed", "tid": "D-DONE", "desc": "修复 x.py", "desc_key": "a",
         "project": "general", "assignee": "A0", "dept": "", "level": "L1", "approver": "A0",
         "reasons": [], "ref_task": "", "created_at": "2026-11-30T00:00:00+08:00"},
        {"event": "dispatched", "tid": "D-DONE", "by": "x", "ref_task": "r",
         "at": "2026-11-30T00:00:01+08:00"},
        {"event": "done", "tid": "D-DONE", "by": "AI1", "why": "",
         "at": "2026-11-30T00:00:02+08:00"},
        {"event": "proposed", "tid": "D-CODE", "desc": "修复 y.py", "desc_key": "b",
         "project": "general", "assignee": "A0", "dept": "", "level": "L1", "approver": "A0",
         "reasons": [], "ref_task": "", "deliverable_kind": "code",
         "allowed_paths": ["y.py"], "created_at": "2026-11-30T00:00:00+08:00"},
    ]
    q.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    res = R.analyze(q)
    assert res["intent_risk"] == [], res["intent_risk"]


# ======================================================================
# 2026-12-01 t46：D-20261201-005 钻过的那个洞
#
# 它写的是「未调用 events / devtask / 质量门等工具拉取当日留痕数据（本产出环境
# **无实跑记录可引**）」—— 明确自述没干活，但「未实跑」四个字没连在一起，
# 于是所有固定短语都没命中，status=done/produced=md-only 过了闸。
# 而且它开头声称「已按工单补生成 work/council/review_20261130.md」，文件并不存在。
# ======================================================================
@pytest.mark.parametrize("text,why", [
    ("## 一、执行结论\n本次生成未调用 events / devtask 等工具拉取当日留痕数据。",
     "「未调用…工具」是行为自述，等价于未实跑"),
    ("## 一、执行结论\n本产出环境无实跑记录可引，仅引用工单明示的两条事实。",
     "「无实跑记录可引」= 没跑过"),
    ("## 一、执行结论\n本席未读取留痕数据，故仅作框架性说明。",
     "「未读取…数据」= 没查过"),
    ("## 一、执行结论\n过程无留痕可引，细节一律标注待核实。",
     "「无留痕可引」= 没有执行痕迹"),
])
def test_behavior_disclaimer_variants_are_caught(text, why):
    """固定短语之外的「行为自述」也要拦 —— 换一种说法不等于干了活。"""
    hit = L.incomplete_disclaimer_hit(text)
    assert hit, "应当命中但没命中：%s" % why


def test_real_005_output_is_caught():
    """回归锚点：D-20261201-005 的真实产出必须被拦（修前返回空串）。"""
    p = OUT_DIR / "D-20261201-005.md"
    if not p.exists():
        pytest.skip("D-20261201-005 产出不在本机（非 CI 环境常见）")
    hit = L.incomplete_disclaimer_hit(p.read_text(encoding="utf-8"))
    assert hit, "005 自述未实跑却被放行（t46 回归）"
