# -*- coding: utf-8 -*-
"""jev_remote_writeback 回归：聚合/冲突/映射/幂等/事务/不越权（临时 DB）。

INTEL0 A-1 闭环：不碰生产 news.db、不联网、不写 news.jev。
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import jev_remote_writeback as W  # noqa: E402

SCHEMA = """CREATE TABLE jev_review_queue (
    id TEXT PRIMARY KEY, queued_at TEXT NOT NULL, conf REAL, bias TEXT, title TEXT,
    stocks TEXT, original_jev TEXT, status TEXT NOT NULL DEFAULT 'pending',
    reviewer TEXT, reviewed_at TEXT, decision TEXT, note TEXT)"""


def _mkdb(tmp_path, rows=None) -> Path:
    p = tmp_path / "news.db"
    con = sqlite3.connect(str(p))
    con.execute(SCHEMA)
    con.executemany(
        "INSERT INTO jev_review_queue (id,queued_at,status) VALUES (?,?,?)",
        rows or [("a", "2026-12-01 10:00", "unreviewed_legacy")])
    con.commit()
    con.close()
    return p


def _delivered(tmp_path, records, name="d.done.jsonl") -> Path:
    d = tmp_path / "delivered"
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    with open(p, "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return d


def _ok(rid, agree, at="2026-11-25T02:00:00", bias="bull", llm="bull", **kw):
    r = {"id": rid, "judge": "ok", "agree": agree, "judged_at": at,
         "bias": bias, "llm_bias": llm, "title": "t-" + rid,
         "stocks": "[]", "original_jev": "{}"}
    r.update(kw)
    return r


# ---------------------------------------------------------------- 聚合口径
def test_aggregate_single_agree_true_maps_correct():
    agg, st = W.aggregate([_ok("a", True)])
    assert agg["a"]["decision"] == "correct"
    assert st["ids_total"] == 1 and st["ids_conflict"] == 0


def test_aggregate_single_agree_false_maps_wrong():
    agg, _ = W.aggregate([_ok("a", False, bias="bull", llm="bear")])
    assert agg["a"]["decision"] == "wrong"


def test_aggregate_same_agree_twice_is_stable():
    agg, st = W.aggregate([_ok("a", True, at="2026-11-20T00:00:00"),
                            _ok("a", True, at="2026-11-25T00:00:00")])
    assert agg["a"]["decision"] == "correct"
    assert agg["a"]["conflict"] is False
    assert agg["a"]["n_valid"] == 2
    assert st["ids_conflict"] == 0


def test_aggregate_conflicting_agree_becomes_uncertain():
    """同 id 两次判定自相矛盾 → uncertain，不静默取最后一条。"""
    agg, st = W.aggregate([_ok("a", True, at="2026-11-20T00:00:00"),
                            _ok("a", False, at="2026-11-25T00:00:00")])
    assert agg["a"]["decision"] == "uncertain"
    assert agg["a"]["conflict"] is True
    assert st["ids_conflict"] == 1


def test_aggregate_all_error_becomes_uncertain_with_error_reason():
    agg, st = W.aggregate([{"id": "a", "judge": "error", "error": "timed out",
                            "judged_at": "2026-11-23T00:00:00"}])
    assert agg["a"]["decision"] == "uncertain"
    assert agg["a"]["n_valid"] == 0
    assert "timed out" in agg["a"]["error"]
    assert st["ids_no_valid"] == 1


def test_aggregate_error_row_does_not_poison_valid_row():
    """一条 error 与一条 ok 并存时，仍取有效判定（error 不计冲突）。"""
    agg, _ = W.aggregate([_ok("a", True, at="2026-11-20T00:00:00"),
                           {"id": "a", "judge": "error", "error": "timed out",
                            "judged_at": "2026-11-21T00:00:00"}])
    assert agg["a"]["decision"] == "correct"
    assert agg["a"]["conflict"] is False


def test_aggregate_bad_lines_are_fail_visible():
    rows, meta = W.load_delivered.__wrapped__ if False else (None, None)
    # 直接用 load_delivered 验证坏行计数
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "delivered"
        d.mkdir()
        (d / "x.done.jsonl").write_text(
            '{"id":"a","judge":"ok","agree":true}\nnot-json\n{"id":"","judge":"ok"}\n',
            encoding="utf-8")
        rs, mt = W.load_delivered(d)
        assert mt["lines"] == 3 and mt["bad_lines"] == 2
        assert len(rs) == 1


# ---------------------------------------------------------------- 计划与映射
def test_plan_maps_counts_and_only_legacy_writable(tmp_path):
    db = _mkdb(tmp_path, [("a", "2026-12-01 10:00", "unreviewed_legacy"),
                          ("b", "2026-12-01 10:01", "pending"),
                          ("c", "2026-12-01 10:02", "resolved")])
    d = _delivered(tmp_path, [_ok("a", True), _ok("b", True),
                              _ok("c", True), _ok("zz", True)])
    plan = W.build_plan(db_path=db, delivered_dir=d)
    c = plan["counts"]
    assert c["writable"] == 1
    assert c["skipped_non_legacy"] == 2
    assert c["missing_in_db"] == 1
    assert c["decisions_writable"]["correct"] == 1


def test_note_records_model_and_conflict(tmp_path):
    db = _mkdb(tmp_path, [("a", "2026-12-01 10:00", "unreviewed_legacy")])
    d = _delivered(tmp_path, [_ok("a", True, at="2026-11-20T00:00:00"),
                              _ok("a", False, at="2026-11-25T00:00:00")])
    plan = W.build_plan(db_path=db, delivered_dir=d)
    note = plan["items"][0]["note"]
    assert "ai_remote_review" in note
    assert "DeepSeek-R1-Distill-Qwen-32B" in note
    assert "conflict=1" in note
    assert len(note) <= W.MAX_NOTE


# ---------------------------------------------------------------- 写入行为
def _apply(tmp_path, db, d):
    plan = W.build_plan(db_path=db, delivered_dir=d)
    return W.apply_plan(plan, db_path=db, backup_dir=tmp_path / "bak",
                        manifest_path=tmp_path / "m.json")


def test_apply_writes_remote_review_type_and_resolved(tmp_path):
    db = _mkdb(tmp_path, [("a", "2026-12-01 10:00", "unreviewed_legacy")])
    d = _delivered(tmp_path, [_ok("a", True)])
    res = _apply(tmp_path, db, d)
    assert res["ok"] and res["written"] == 1
    con = sqlite3.connect(str(db))
    row = con.execute(
        "SELECT status,decision,reviewer,review_type,note FROM jev_review_queue "
        "WHERE id='a'").fetchone()
    con.close()
    assert row[0] == "resolved"
    assert row[1] == "correct"
    assert row[2] == W.REVIEWER
    assert row[3] == W.REVIEW_TYPE_AI_REMOTE
    assert "ai_remote_review" in row[4]


def test_apply_does_not_touch_non_legacy_rows(tmp_path):
    db = _mkdb(tmp_path, [("a", "2026-12-01 10:00", "unreviewed_legacy"),
                          ("b", "2026-12-01 10:01", "pending"),
                          ("c", "2026-12-01 10:02", "resolved")])
    d = _delivered(tmp_path, [_ok("a", True), _ok("b", True), _ok("c", True)])
    res = _apply(tmp_path, db, d)
    assert res["written"] == 1
    con = sqlite3.connect(str(db))
    states = dict(con.execute("SELECT id,status FROM jev_review_queue").fetchall())
    con.close()
    assert states["a"] == "resolved"
    assert states["b"] == "pending"
    assert states["c"] == "resolved"


def test_apply_is_idempotent_second_run_writes_zero(tmp_path):
    db = _mkdb(tmp_path, [("a", "2026-12-01 10:00", "unreviewed_legacy")])
    d = _delivered(tmp_path, [_ok("a", True)])
    r1 = _apply(tmp_path, db, d)
    assert r1["written"] == 1
    r2 = _apply(tmp_path, db, d)
    assert r2["ok"] and r2["written"] == 0
    assert r2.get("reason") == "no_writable_legacy"


def test_apply_creates_verifiable_backup(tmp_path):
    db = _mkdb(tmp_path, [("a", "2026-12-01 10:00", "unreviewed_legacy")])
    d = _delivered(tmp_path, [_ok("a", True)])
    res = _apply(tmp_path, db, d)
    bak = Path(res["backup"])
    assert bak.is_file()
    con = sqlite3.connect("file:" + bak.resolve().as_posix() + "?mode=ro", uri=True)
    n = con.execute("SELECT COUNT(*) FROM jev_review_queue").fetchone()[0]
    integ = con.execute("PRAGMA integrity_check").fetchone()[0]
    st = con.execute("SELECT status FROM jev_review_queue WHERE id='a'").fetchone()[0]
    con.close()
    assert n == 1 and str(integ).lower() == "ok"
    assert st == "unreviewed_legacy"   # 备份是写前快照


def test_apply_manifest_has_id_fingerprint_and_counts(tmp_path):
    db = _mkdb(tmp_path, [("a", "2026-12-01 10:00", "unreviewed_legacy")])
    d = _delivered(tmp_path, [_ok("a", True)])
    res = _apply(tmp_path, db, d)
    man = json.loads(Path(res["manifest"]).read_text(encoding="utf-8"))
    assert man["applied_ids_count"] == 1
    assert len(man["applied_ids_sha256"]) == 64
    assert man["review_type"] == W.REVIEW_TYPE_AI_REMOTE
    assert man["reviewer"] == W.REVIEWER
    assert man["post_state"]["resolved_ai_remote_review"] == 1


def test_apply_never_writes_news_jev(tmp_path):
    """不越权：本工具不写 news 表（主源判读不被自动改写）。"""
    db = tmp_path / "news.db"
    con = sqlite3.connect(str(db))
    con.execute(SCHEMA)
    con.execute("CREATE TABLE news (id TEXT PRIMARY KEY, jev TEXT)")
    con.execute("INSERT INTO jev_review_queue (id,queued_at,status) "
                "VALUES ('a','2026-12-01 10:00','unreviewed_legacy')")
    con.execute("INSERT INTO news (id,jev) VALUES ('a','{\"bias\":\"bull\"}')")
    con.commit()
    con.close()
    d = _delivered(tmp_path, [_ok("a", False, bias="bull", llm="bear")])
    res = _apply(tmp_path, db, d)
    assert res["written"] == 1
    con = sqlite3.connect(str(db))
    jev = con.execute("SELECT jev FROM news WHERE id='a'").fetchone()[0]
    con.close()
    assert json.loads(jev)["bias"] == "bull"   # 主源未被改写


def test_no_write_when_delivered_empty(tmp_path):
    db = _mkdb(tmp_path)
    d = _delivered(tmp_path, [])
    try:
        W.build_plan(db_path=db, delivered_dir=d)
        assert False, "空 delivered 应报错"
    except RuntimeError as exc:
        assert "无有效判定行" in str(exc)


def test_no_write_when_delivered_dir_missing(tmp_path):
    db = _mkdb(tmp_path)
    try:
        W.build_plan(db_path=db, delivered_dir=tmp_path / "nope")
        assert False, "缺失目录应报错"
    except RuntimeError as exc:
        assert "不存在" in str(exc)


# ---------------------------------------------------------------- 变异测试
def test_mutation_reviewer_not_named_is_detectable():
    """变异：reviewer 不实名 → 必须能测出与约定不符。"""
    assert W.REVIEWER != "N1-AI"
    assert W.REVIEWER != "human"
    assert "R1-32B" in W.REVIEWER
    assert "@10.8.0.5" in W.REVIEWER


def test_mutation_review_type_collides_with_human_is_detectable():
    """变异：新档位若与 human/ai_first_pass 撞名 → 必须可检出。"""
    assert W.REVIEW_TYPE_AI_REMOTE not in (W.REVIEW_TYPE_HUMAN,
                                           W.REVIEW_TYPE_AI_FIRST_PASS)
    assert W.REVIEW_TYPE_AI_REMOTE == "ai_remote_review"


def test_mutation_conflict_silently_takes_last_is_detectable():
    """变异：若聚合改成「只取最后一条」，冲突 id 数量必须从 1389 口径掉到 0。"""
    rows = [_ok("a", True, at="2026-11-20T00:00:00"),
            _ok("a", False, at="2026-11-25T00:00:00")]
    agg, st = W.aggregate(rows)
    assert st["ids_conflict"] == 1
    assert agg["a"]["decision"] == "uncertain"


def test_mutation_write_wrong_review_type_is_detectable(tmp_path):
    """变异：若写入时把 ai_remote_review 换成 ai_first_pass，
    事后按 review_type 分账必须查得出来。"""
    db = _mkdb(tmp_path, [("a", "2026-12-01 10:00", "unreviewed_legacy")])
    d = _delivered(tmp_path, [_ok("a", True)])
    plan = W.build_plan(db_path=db, delivered_dir=d)
    res = W.apply_plan(plan, db_path=db, backup_dir=tmp_path / "bak",
                       manifest_path=tmp_path / "m.json")
    assert res["written"] == 1
    con = sqlite3.connect(str(db))
    rt = con.execute("SELECT review_type FROM jev_review_queue WHERE id='a'").fetchone()[0]
    ai = con.execute(
        "SELECT COUNT(*) FROM jev_review_queue WHERE status='resolved' "
        "AND review_type='ai_first_pass'").fetchone()[0]
    con.close()
    assert rt == W.REVIEW_TYPE_AI_REMOTE
    assert ai == 0     # 远端复核绝不能混进 AI 初筛档


def test_mutation_write_wrong_status_is_detectable(tmp_path):
    """变异：若把 legacy 直接写成 pending（而非 resolved），状态计数必须对不上。"""
    db = _mkdb(tmp_path, [("a", "2026-12-01 10:00", "unreviewed_legacy")])
    d = _delivered(tmp_path, [_ok("a", True)])
    res = _apply(tmp_path, db, d)
    con = sqlite3.connect(str(db))
    post = dict(con.execute(
        "SELECT status,COUNT(*) FROM jev_review_queue GROUP BY status").fetchall())
    con.close()
    assert "unreviewed_legacy" not in post   # 计数归零时 GROUP BY 不出行
    assert post.get("resolved") == 1
    assert res["legacy_after"] == 0
