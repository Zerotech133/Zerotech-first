# -*- coding: utf-8 -*-
"""JEV 远端复核·下游可检索化与人工仲裁 工具层回归测试。

覆盖：
  - followup.analyze：宽口径方向冲突 / flip 口径（uncertain 档内）/ 标记幂等
  - followup._opt_bool 语义（经 portal API 侧验证）
  - arbitration.classify：四类口径归因判据
  - arbitration.collect_strict_opposite：严格反向集筛选
  - arbitration.resolve_one：裁决写入只改仲裁表，不动主队列
  - 验收器自身判据（对构造库跑）

原则：全部用**构造数据**，不依赖生产库；不写生产库。
"""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "portal"))
sys.path.insert(0, str(ROOT / "tools"))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FU = _load("jev_remote_followup", ROOT / "tools" / "jev_remote_followup.py")
ARB = _load("jev_manual_arbitration", ROOT / "tools" / "jev_manual_arbitration.py")
FUV = _load("jev_remote_followup_verify",
            ROOT / "tools" / "jev_remote_followup_verify.py")
ARBV = _load("jev_manual_arbitration_verify",
             ROOT / "tools" / "jev_manual_arbitration_verify.py")


# ---------------------------------------------------------------- 构造夹具
def _make_db(path, rows):
    con = sqlite3.connect(str(path))
    con.execute("""CREATE TABLE jev_review_queue (
        id TEXT PRIMARY KEY, queued_at TEXT, conf REAL, bias TEXT, title TEXT,
        stocks TEXT, original_jev TEXT, status TEXT DEFAULT 'pending',
        reviewer TEXT, reviewed_at TEXT, decision TEXT, note TEXT,
        review_type TEXT NOT NULL DEFAULT '')""")
    con.executemany(
        "INSERT INTO jev_review_queue (id,queued_at,conf,bias,title,status,"
        "decision,note,review_type) VALUES (?,?,?,?,?,?,?,?,?)", rows)
    # 验收器要核「主源零改动」，故 news 表必须存在
    con.execute("CREATE TABLE news (id TEXT PRIMARY KEY, jev TEXT)")
    con.commit()
    con.close()


def _row(rid, bias, decision, note, rt="ai_remote_review"):
    return (rid, "2026-12-10 10:00", 0.5, bias, "T-" + rid, "resolved",
            decision, note, rt)


def _delivered_file(path, rows):
    with open(path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- followup
def test_followup_analyze_wide_caliber(tmp_path):
    """宽口径：任一批次相反 → direction_conflict=1。"""
    db = tmp_path / "news.db"
    _make_db(db, [
        _row("a", "bull", "wrong", "ai_remote_review:X;n=2;llm_bias=bear"),
        _row("b", "bull", "wrong", "ai_remote_review:X;n=2;llm_bias=neutral"),
        _row("c", "bull", "correct", "ai_remote_review:X;n=1;llm_bias=bull"),
    ])
    d = tmp_path / "delivered"
    d.mkdir()
    _delivered_file(d / "x.done.jsonl", [
        # a：两批相反（bear 与 bull）→ 宽口径命中
        {"id": "a", "judge": "ok", "agree": False, "bias": "bull",
         "llm_bias": "bear", "judged_at": "2026-11-25T01:00:00"},
        {"id": "a", "judge": "ok", "agree": True, "bias": "bull",
         "llm_bias": "bull", "judged_at": "2026-11-25T02:00:00"},
        # b：曾相反（bear），末次转中性 → 宽口径命中，末次口径不命中
        {"id": "b", "judge": "ok", "agree": False, "bias": "bull",
         "llm_bias": "bear", "judged_at": "2026-11-25T01:00:00"},
        {"id": "b", "judge": "ok", "agree": False, "bias": "bull",
         "llm_bias": "neutral", "judged_at": "2026-11-25T02:00:00"},
        # c：始终一致 → 不命中
        {"id": "c", "judge": "ok", "agree": True, "bias": "bull",
         "llm_bias": "bull", "judged_at": "2026-11-25T01:00:00"},
    ])
    plan = FU.analyze(FU.load_delivered(d)[0], db)
    by = {it["id"]: it for it in plan["items"]}
    assert by["a"]["direction_conflict"] == 1
    assert by["b"]["direction_conflict"] == 1   # 曾判相反
    assert by["c"]["direction_conflict"] == 0


def test_followup_flip_only_in_uncertain(tmp_path):
    """flip 标记只落在 uncertain 档；wrong 档的多方向不标 flip。"""
    db = tmp_path / "news.db"
    _make_db(db, [
        _row("u", "bull", "uncertain", "ai_remote_review:X;n=2;llm_bias=bull"),
        _row("w", "bull", "wrong", "ai_remote_review:X;n=2;llm_bias=neutral"),
    ])
    d = tmp_path / "delivered"
    d.mkdir()
    _delivered_file(d / "x.done.jsonl", [
        {"id": "u", "judge": "ok", "agree": False, "bias": "bull",
         "llm_bias": "neutral", "judged_at": "2026-11-25T01:00:00"},
        {"id": "u", "judge": "ok", "agree": True, "bias": "bull",
         "llm_bias": "bull", "judged_at": "2026-11-25T02:00:00"},
        {"id": "w", "judge": "ok", "agree": False, "bias": "bull",
         "llm_bias": "bear", "judged_at": "2026-11-25T01:00:00"},
        {"id": "w", "judge": "ok", "agree": False, "bias": "bull",
         "llm_bias": "neutral", "judged_at": "2026-11-25T02:00:00"},
    ])
    plan = FU.analyze(FU.load_delivered(d)[0], db)
    by = {it["id"]: it for it in plan["items"]}
    assert "flip=1" in by["u"]["note"]
    assert "uncertain=1" in by["u"]["note"]
    assert "flip=1" not in by["w"]["note"]      # wrong 档不标 flip
    assert "uncertain=1" not in by["w"]["note"]


def test_followup_note_append_is_idempotent(tmp_path):
    """重跑不重复追加标记。"""
    db = tmp_path / "news.db"
    _make_db(db, [_row("u", "bull", "uncertain", "ai_remote_review:X;n=2")])
    d = tmp_path / "delivered"
    d.mkdir()
    _delivered_file(d / "x.done.jsonl", [
        {"id": "u", "judge": "ok", "agree": False, "bias": "bull",
         "llm_bias": "neutral", "judged_at": "2026-11-25T01:00:00"},
        {"id": "u", "judge": "ok", "agree": True, "bias": "bull",
         "llm_bias": "bull", "judged_at": "2026-11-25T02:00:00"},
    ])
    rows = FU.load_delivered(d)[0]
    p1 = FU.analyze(rows, db)
    assert "uncertain=1" in p1["items"][0]["note"]
    # 模拟已写库：把新 note 落回去，再算一次
    con = sqlite3.connect(str(db))
    con.execute("UPDATE jev_review_queue SET note=? WHERE id='u'",
                (p1["items"][0]["note"],))
    con.commit()
    con.close()
    p2 = FU.analyze(rows, db)
    assert p2["items"][0]["note"] == p1["items"][0]["note"]
    assert p2["stats"]["note_missing_uncertain"] == 0


def test_followup_verify_flags_missing_column(tmp_path):
    """验收器：无 direction_conflict 列 → V1 FAIL。"""
    db = tmp_path / "news.db"
    _make_db(db, [_row("u", "bull", "uncertain", "ai_remote_review:X;n=2")])
    d = tmp_path / "delivered"
    d.mkdir()
    _delivered_file(d / "x.done.jsonl", [
        {"id": "u", "judge": "ok", "agree": False, "bias": "bull",
         "llm_bias": "neutral", "judged_at": "2026-11-25T01:00:00"},
    ])
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = FUV.main(["--db", str(db), "--delivered", str(d)])
    assert rc == 1
    assert "V1" in buf.getvalue()


# ---------------------------------------------------------------- arbitration
def test_classify_four_calibers():
    assert ARB.classify({}, {"scope": "commodity", "companies": []})[0] == ARB.CLASS_A
    assert ARB.classify({}, {"scope": "hk", "companies": ["300158"]})[0] == ARB.CLASS_B
    assert ARB.classify({}, {"scope": "macro", "companies": []})[0] == ARB.CLASS_C
    assert ARB.classify({}, {"scope": "hk", "companies": [],
                             "event_type": "policy"})[0] == ARB.CLASS_C
    assert ARB.classify({}, {"scope": "hk", "companies": [],
                             "event_type": "price"})[0] == ARB.CLASS_D


def test_strict_opposite_filtering(tmp_path):
    """严格反向集：分歧池重跑后仍分歧 且 远端给相反方向。"""
    d = tmp_path / "delivered"
    d.mkdir()
    _delivered_file(d / ARB.POOL_FILE, [
        # 命中：disagree + bear（与 bull 相反）
        {"id": "hit", "judge": "ok", "agree": False, "bias": "bull",
         "llm_bias": "bear", "llm_conf": 0.8, "title": "T",
         "original_jev": json.dumps({"scope": "hk", "companies": ["300158"],
                                     "reason": "R"})},
        # 不命中：agree=True
        {"id": "agree", "judge": "ok", "agree": True, "bias": "bull",
         "llm_bias": "bull", "original_jev": "{}"},
        # 不命中：disagree 但同向
        {"id": "same", "judge": "ok", "agree": False, "bias": "bull",
         "llm_bias": "neutral", "original_jev": "{}"},
        # 不命中：judge=error
        {"id": "err", "judge": "error", "agree": None, "bias": "bull",
         "original_jev": "{}"},
    ])
    got = ARB.collect_strict_opposite(d)
    assert [x["id"] for x in got] == ["hit"]
    assert got[0]["class_code"] == ARB.CLASS_B
    assert got[0]["status"] == ARB.STATUS_PENDING


def test_arbitration_resolve_does_not_touch_main_queue(tmp_path):
    """裁决只写仲裁表；主队列的机器结论原样保留。"""
    db = tmp_path / "news.db"
    _make_db(db, [_row("x", "bull", "wrong", "ai_remote_review:X;n=2;llm_bias=bear")])
    con = sqlite3.connect(str(db))
    ARB.create_table(con)
    con.execute("INSERT INTO jev_manual_arbitration (id, class_code, main_bias, "
                "remote_bias, title, main_reason, class_reason, status) "
                "VALUES ('x','乙·个股方向确疑','bull','bear','T','R','W','pending')")
    con.commit()
    con.close()
    r = ARB.resolve_one(db, "x", "wrong", "老田", "扣非亏损")
    assert r["ok"]
    con = sqlite3.connect(str(db))
    row = con.execute("SELECT status, arbitration, reviewer, note FROM "
                      "jev_manual_arbitration WHERE id='x'").fetchone()
    assert row[0] == "resolved" and row[1] == "wrong" and row[2] == "老田"
    main = con.execute("SELECT decision, status FROM jev_review_queue "
                       "WHERE id='x'").fetchone()
    assert main == ("wrong", "resolved")   # 机器结论未被覆盖
    con.close()
    # 重复裁决被拒
    r2 = ARB.resolve_one(db, "x", "correct", "老田", "")
    assert r2["ok"] is False and r2["error"] == "already_resolved"


def test_arbitration_verify_detects_wrong_pending_count(tmp_path):
    """验收器：把乙类改成 pending（多送人工）→ 必须 FAIL。"""
    db = tmp_path / "news.db"
    _make_db(db, [_row("x", "bull", "wrong", "ai_remote_review:X;n=2;llm_bias=bear")])
    d = tmp_path / "delivered"
    d.mkdir()
    _delivered_file(d / ARB.POOL_FILE, [
        {"id": "x", "judge": "ok", "agree": False, "bias": "bull",
         "llm_bias": "bear", "original_jev": json.dumps(
             {"scope": "hk", "companies": ["300158"], "reason": "R"})},
    ])
    con = sqlite3.connect(str(db))
    ARB.create_table(con)
    con.execute("INSERT INTO jev_manual_arbitration (id, class_code, main_bias, "
                "remote_bias, title, main_reason, class_reason, status) "
                "VALUES ('x','乙·个股方向确疑','bull','bear','T','R','W','deferred')")
    con.commit()
    con.close()
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = ARBV.main(["--db", str(db), "--delivered", str(d)])
    assert rc == 1
    out = buf.getvalue()
    assert "A4" in out
