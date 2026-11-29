# -*- coding: utf-8 -*-
"""tools/build_persona.py 单测（2026-11-29 诸葛亮补，v3 计划 B1 第 5 个文件）。

467 行的「主公分身」投影器（把认知账本 + 使用统计折叠成契约 §4 的 persona JSON）。
本文件只测不碰真账本的部分，全部走 tmp_path。

覆盖：
  _cid_num         C-0007 → 7；认不出 → 0
  _read_jsonl      混合好坏行 → (对象, 总行, 坏行)；文件不存在 → 空三元组
  load_cognitions  created/verified/edited/deprecated 折叠；with_meta 计数
  _month_of        month 字段 → at 前 7 位 → fallback
  load_usage       文件不存在 → 全 0；汇总 dict；月份不符 → 全 0
  _dim_state       契约 §4 三档（≥0.6 forming / <0.3 needs_attention / 其余 unverified）
  _headline        空维度给提示句；取最近 verified 的 claim；无 verified 用 draft
  _public          元素形状（实际 7 键，docstring 说五个 —— 锁真实行为）
  load_history     每个去重 verified 事件一个版本节点
  build_persona    端到端投影：纯读，不创建目录不写文件

为什么值得测：persona 的「已核验占比」直接决定前端显示 forming 还是
needs_attention；而 load_cognitions 的折叠规则里 deprecated 是终态、
edited 只改 claim，折叠错就是把作废的认知当成有效判断。
"""
from __future__ import annotations

import json
import os
import sys

import pytest

_TOOLS = os.path.join(os.environ.get("DSH_REPO", r"C:\项目\老田的AI助手"), "tools")
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

import build_persona as BP  # noqa: E402


# ---------------------------------------------------------------------- _cid_num
@pytest.mark.parametrize("cid,expect", [
    ("C-0007", 7), ("C-10", 10), ("C-0000", 0),
    ("X-0007", 0), ("C-abc", 0), ("", 0), (None, 0), ("C-", 0),
])
def test_cid_num(cid, expect):
    assert BP._cid_num(cid) == expect


# -------------------------------------------------------------------- _read_jsonl
def test_read_jsonl_mixed(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text(
        '{"a":1}\n'
        '\n'
        'not-json\n'
        '[1,2,3]\n'
        '{"b":2}\n',
        encoding="utf-8")
    rows, total, bad = BP._read_jsonl(p)
    assert len(rows) == 2 and total == 4 and bad == 2
    assert rows[0]["a"] == 1 and rows[1]["b"] == 2


def test_read_jsonl_missing_file(tmp_path):
    assert BP._read_jsonl(tmp_path / "nope.jsonl") == ([], 0, 0)


def test_read_jsonl_empty(tmp_path):
    p = tmp_path / "e.jsonl"
    p.write_text("", encoding="utf-8")
    assert BP._read_jsonl(p) == ([], 0, 0)


# -------------------------------------------------------------- load_cognitions
def _write_ledger(tmp_path, events):
    p = tmp_path / "cog.jsonl"
    p.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n",
                 encoding="utf-8")
    return p


def test_load_cognitions_created_verified(tmp_path):
    p = _write_ledger(tmp_path, [
        {"cid": "C-0001", "ev": "created", "at": "2026-11-01T10:00:00+08:00",
         "dim": "action", "claim": "先量后拆"},
        {"cid": "C-0001", "ev": "verified", "at": "2026-11-02T10:00:00+08:00"},
    ])
    recs = BP.load_cognitions(p)
    assert recs["C-0001"]["status"] == "verified"
    assert recs["C-0001"]["claim"] == "先量后拆"
    assert recs["C-0001"]["dim"] == "action"


def test_load_cognitions_draft_by_default(tmp_path):
    p = _write_ledger(tmp_path, [
        {"cid": "C-0002", "ev": "created", "at": "2026-11-01T10:00:00+08:00",
         "claim": "想法"},
    ])
    assert BP.load_cognitions(p)["C-0002"]["status"] == "draft"


def test_load_cognitions_edited_only_changes_claim(tmp_path):
    p = _write_ledger(tmp_path, [
        {"cid": "C-0003", "ev": "created", "at": "2026-11-01T10:00:00+08:00",
         "dim": "fact", "claim": "旧说法"},
        {"cid": "C-0003", "ev": "edited", "at": "2026-11-02T10:00:00+08:00",
         "claim": "新说法"},
    ])
    r = BP.load_cognitions(p)["C-0003"]
    assert r["claim"] == "新说法"
    assert r["dim"] == "fact"           # dim 不被 edited 改
    assert r["status"] == "draft"       # status 也不被 edited 改


def test_load_cognitions_edited_empty_claim_ignored(tmp_path):
    p = _write_ledger(tmp_path, [
        {"cid": "C-0004", "ev": "created", "at": "2026-11-01T10:00:00+08:00",
         "claim": "保留我"},
        {"cid": "C-0004", "ev": "edited", "at": "2026-11-02T10:00:00+08:00",
         "claim": ""},
    ])
    assert BP.load_cognitions(p)["C-0004"]["claim"] == "保留我"


def test_load_cognitions_deprecated_is_terminal(tmp_path):
    """deprecated 之后的 verified 只计数，不改状态 —— 作废的不能再复活。"""
    p = _write_ledger(tmp_path, [
        {"cid": "C-0005", "ev": "created", "at": "2026-11-01T10:00:00+08:00",
         "claim": "x"},
        {"cid": "C-0005", "ev": "deprecated", "at": "2026-11-02T10:00:00+08:00"},
        {"cid": "C-0005", "ev": "verified", "at": "2026-11-03T10:00:00+08:00"},
    ])
    recs, meta = BP.load_cognitions(p, with_meta=True)
    assert recs["C-0005"]["status"] == "deprecated"
    assert meta["revived_ignored"], "复活事件应被记入 revived_ignored"


def test_load_cognitions_with_meta_shape(tmp_path):
    p = _write_ledger(tmp_path, [
        {"cid": "C-0006", "ev": "created", "at": "2026-11-01T10:00:00+08:00",
         "claim": "x"},
        {"cid": "C-0006", "ev": "verified", "at": "2026-11-02T10:00:00+08:00"},
    ])
    recs, meta = BP.load_cognitions(p, with_meta=True)
    for k in ("verified_events", "lines", "bad_lines"):
        assert k in meta
    assert meta["verified_events"] >= 1


def test_load_cognitions_skips_events_without_cid_or_ev(tmp_path):
    p = _write_ledger(tmp_path, [
        {"cid": "", "ev": "created"},
        {"cid": "C-0007", "ev": ""},
        {"cid": "C-0008", "ev": "created", "at": "2026-11-01T10:00:00+08:00", "claim": "ok"},
    ])
    recs, meta = BP.load_cognitions(p, with_meta=True)
    assert list(recs) == ["C-0008"]
    assert meta["bad_lines"] >= 2


# --------------------------------------------------------------------- _month_of
@pytest.mark.parametrize("row,fallback,expect", [
    ({"month": "2026-11"}, "2026-12", "2026-11"),
    ({"at": "2026-10-15T10:00:00+08:00"}, "2026-12", "2026-10"),
    ({}, "2026-12", "2026-12"),
    ({"month": "bad"}, "2026-12", "2026-12"),
    ({"month": "2026-11", "at": "2026-10-01"}, "2026-12", "2026-11"),  # month 优先
])
def test_month_of(row, fallback, expect):
    assert BP._month_of(row, fallback) == expect


# -------------------------------------------------------------------- load_usage
def test_load_usage_missing_file_zeroes(tmp_path):
    r = BP.load_usage(month="2026-11", path=str(tmp_path / "nope.jsonl"))
    assert r == {"month": "2026-11", "calls": 0, "adopted": 0,
                 "rejected": 0, "pending": 0}


def test_load_usage_summary_dict(tmp_path):
    """汇总 dict 必须多行写 —— 单行 JSON 本身是合法 JSONL，会被当事件走另一分支。

    这是真实的坑：导出工具常把汇总写成 pretty JSON，而手写脚本常写单行。
    """
    p = tmp_path / "u.json"
    p.write_text(json.dumps({"month": "2026-11", "calls": 3, "adopted": 2,
                             "rejected": 1, "pending": 0}, indent=2), encoding="utf-8")
    r = BP.load_usage(month="2026-11", path=str(p))
    assert r["calls"] == 3 and r["adopted"] == 2 and r["rejected"] == 1


def test_load_usage_single_line_dict_counts_as_event(tmp_path):
    """单行汇总 dict 回落成「一条事件」—— 只计 calls，不计明细（锁住这个已知行为）。"""
    p = tmp_path / "u.json"
    p.write_text(json.dumps({"month": "2026-11", "calls": 3, "adopted": 2}),
                 encoding="utf-8")
    r = BP.load_usage(month="2026-11", path=str(p))
    assert r["calls"] == 1          # 被当成一条无 outcome 的调用
    assert r["adopted"] == 0


def test_load_usage_summary_other_month_ignored(tmp_path):
    """汇总 dict 的 month 与请求月份不符 → 全 0，不张冠李戴。"""
    p = tmp_path / "u.json"
    p.write_text(json.dumps({"month": "2026-10", "calls": 99}), encoding="utf-8")
    r = BP.load_usage(month="2026-11", path=str(p))
    assert r["calls"] == 0


def test_load_usage_event_lines(tmp_path):
    p = tmp_path / "u.jsonl"
    p.write_text(
        '{"at":"2026-11-05T10:00:00+08:00","outcome":"adopted"}\n'
        '{"at":"2026-11-06T10:00:00+08:00","outcome":"rejected"}\n'
        '{"at":"2026-11-07T10:00:00+08:00","outcome":"pending"}\n'
        '{"at":"2026-10-01T10:00:00+08:00","outcome":"adopted"}\n',   # 上月，不计
        encoding="utf-8")
    r = BP.load_usage(month="2026-11", path=str(p))
    assert r["calls"] == 3
    assert r["adopted"] == 1 and r["rejected"] == 1 and r["pending"] == 1


# -------------------------------------------------------------------- _dim_state
def _rec(status, cid="C-0001", claim="x"):
    return {"cid": cid, "status": status, "claim": claim}


def test_dim_state_empty():
    assert BP._dim_state([]) == "unverified"


@pytest.mark.parametrize("statuses,expect", [
    (["verified"] * 6, "forming"),                       # 1.0
    (["verified"] * 3 + ["draft"] * 2, "forming"),       # 0.6 边界
    (["verified"] * 2 + ["draft"] * 2, "unverified"),    # 0.5
    (["verified"] + ["draft"] * 9, "needs_attention"),   # 0.1
    (["draft"] * 10, "needs_attention"),                 # 0.0
])
def test_dim_state_thresholds(statuses, expect):
    items = [_rec(s, cid="C-%04d" % i) for i, s in enumerate(statuses)]
    assert BP._dim_state(items) == expect


def test_dim_state_boundary_029_vs_030():
    """0.3 是 needs_attention 的上界（不含），0.3 应落 unverified。"""
    ten = [_rec("verified")] + [_rec("draft")] * 9      # 0.1
    assert BP._dim_state(ten) == "needs_attention"
    # 3/10 = 0.3 → 不是 < 0.3，落 unverified
    three = [_rec("verified")] * 3 + [_rec("draft")] * 7
    assert BP._dim_state(three) == "unverified"


# --------------------------------------------------------------------- _headline
def test_headline_empty():
    assert "还没有认知" in BP._headline([])


def test_headline_prefers_latest_verified():
    items = [
        {"cid": "C-0001", "status": "verified", "claim": "旧的",
         "verified_at": "2026-11-01T00:00:00+08:00"},
        {"cid": "C-0002", "status": "verified", "claim": "新的",
         "verified_at": "2026-11-05T00:00:00+08:00"},
        {"cid": "C-0003", "status": "draft", "claim": "草稿",
         "updated_at": "2026-11-09T00:00:00+08:00"},
    ]
    assert BP._headline(items) == "新的"     # verified 优先于更新的 draft


def test_headline_falls_back_to_draft():
    items = [{"cid": "C-0009", "status": "draft", "claim": "草稿想法",
              "updated_at": "2026-11-01T00:00:00+08:00"}]
    assert BP._headline(items) == "草稿想法"


def test_headline_empty_claim_message():
    items = [{"cid": "C-0001", "status": "verified", "claim": ""}]
    assert "还没有可读的认知表述" in BP._headline(items)


# ----------------------------------------------------------------------- _public
def test_public_key_set():
    """锁真实形状：7 个键（docstring 写「五个」，代码是七个 —— 以代码为准）。"""
    rec = {"cid": "C-0001", "claim": "x", "status": "verified", "risk": "",
           "evidence": [], "source": "user", "applies_when": "场景", "dim": "fact"}
    out = BP._public(rec)
    assert set(out) == {"source", "applies_when", "cid", "claim",
                        "status", "risk", "evidence"}
    assert "dim" not in out          # 内部字段不外泄


def test_public_source_defaults_to_user():
    rec = {"cid": "C-1", "claim": "x", "status": "draft",
           "risk": "", "evidence": []}
    assert BP._public(rec)["source"] == "user"


# ------------------------------------------------------------------ load_history
def test_load_history_one_node_per_verified(tmp_path):
    p = _write_ledger(tmp_path, [
        {"cid": "C-0001", "ev": "created", "at": "2026-11-01T10:00:00+08:00",
         "claim": "x"},
        {"cid": "C-0001", "ev": "verified", "at": "2026-11-02T10:00:00+08:00"},
        {"cid": "C-0002", "ev": "created", "at": "2026-11-03T10:00:00+08:00",
         "claim": "y"},
        {"cid": "C-0002", "ev": "verified", "at": "2026-11-04T10:00:00+08:00"},
    ])
    hist = BP.load_history(p)
    assert isinstance(hist, list)
    assert len(hist) == 2
    # 按时间升序
    assert hist[0]["at"] <= hist[1]["at"]


def test_load_history_empty_returns_placeholder(tmp_path):
    """无任何 verified 时返回 v0001 占位节点 —— 前端要有东西画，不能给空。"""
    hist = BP.load_history(tmp_path / "nope.jsonl")
    assert len(hist) == 1
    assert hist[0]["version"] == "v0001"
    assert hist[0]["verified"] == 0


def test_load_history_version_sequence(tmp_path):
    p = _write_ledger(tmp_path, [
        {"cid": "C-0001", "ev": "created", "at": "2026-11-01T10:00:00+08:00", "claim": "a"},
        {"cid": "C-0001", "ev": "verified", "at": "2026-11-02T10:00:00+08:00"},
        {"cid": "C-0002", "ev": "created", "at": "2026-11-03T10:00:00+08:00", "claim": "b"},
        {"cid": "C-0002", "ev": "verified", "at": "2026-11-04T10:00:00+08:00"},
    ])
    hist = BP.load_history(p)
    assert [h["version"] for h in hist] == ["v0001", "v0002"]
    assert [h["verified"] for h in hist] == [1, 2]


# ----------------------------------------------------------------- build_persona
def test_build_persona_end_to_end(tmp_path):
    ledger = _write_ledger(tmp_path, [
        {"cid": "C-0001", "ev": "created", "at": "2026-11-01T10:00:00+08:00",
         "dim": "action", "claim": "先量后拆"},
        {"cid": "C-0001", "ev": "verified", "at": "2026-11-02T10:00:00+08:00"},
        {"cid": "C-0002", "ev": "created", "at": "2026-11-01T10:00:00+08:00",
         "dim": "fact", "claim": "草稿想法"},
    ])
    usage = tmp_path / "u.jsonl"
    usage.write_text('{"at":"2026-11-05T10:00:00+08:00","outcome":"adopted"}\n',
                     encoding="utf-8")
    p = BP.build_persona(path=ledger, usage_path=str(usage), month="2026-11")

    assert set(p) == {"ok", "version", "updated_at", "tally",
                      "dimensions", "usage", "history"}
    assert p["ok"] is True
    assert p["version"].startswith("v")
    assert p["usage"]["month"] == "2026-11"
    # 四个维度按 DIM_ORDER 全在
    dims = [d["dim"] for d in p["dimensions"]]
    assert dims == list(BP.DIM_ORDER)
    # action 维度 1/1 verified → forming
    action = next(d for d in p["dimensions"] if d["dim"] == "action")
    assert action["state"] == "forming"
    assert action["headline"] == "先量后拆"
    # fact 维度 0/1 → needs_attention
    fact = next(d for d in p["dimensions"] if d["dim"] == "fact")
    assert fact["state"] == "needs_attention"
    # usage 里 adopted 1
    assert p["usage"]["adopted"] == 1
    # 总览计数
    assert p["tally"]["total"] == 2
    assert p["tally"]["verified"] == 1
    assert p["tally"]["draft"] == 1


def test_build_persona_is_readonly(tmp_path):
    """纯读：不创建目录、不写账本、不改 usage。"""
    ledger = _write_ledger(tmp_path, [
        {"cid": "C-0001", "ev": "created", "at": "2026-11-01T10:00:00+08:00",
         "claim": "x"}])
    before = {f: (os.path.getmtime(str(tmp_path / f)), os.path.getsize(str(tmp_path / f)))
              for f in os.listdir(str(tmp_path))}
    BP.build_persona(path=ledger, usage_path=str(tmp_path / "none.jsonl"), month="2026-11")
    after = {f: (os.path.getmtime(str(tmp_path / f)), os.path.getsize(str(tmp_path / f)))
             for f in os.listdir(str(tmp_path))}
    assert before == after


def test_build_persona_empty_ledger(tmp_path):
    p = BP.build_persona(path=tmp_path / "nope.jsonl",
                         usage_path=str(tmp_path / "nope2.jsonl"), month="2026-11")
    assert p["tally"]["total"] == 0
    assert all(d["state"] == "unverified" for d in p["dimensions"])
