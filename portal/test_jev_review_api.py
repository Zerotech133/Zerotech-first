# -*- coding: utf-8 -*-
"""JEV 低置信复核 API 回归：列表筛选/排序/裁决写回。"""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "portal"))
import api_jev_review as R  # noqa: E402


def _db(tmp_path, monkeypatch):
    p = tmp_path / "news.db"
    con = sqlite3.connect(str(p))
    con.execute("""CREATE TABLE jev_review_queue (
        id TEXT PRIMARY KEY, queued_at TEXT, conf REAL, bias TEXT, title TEXT,
        stocks TEXT, original_jev TEXT, status TEXT DEFAULT 'pending',
        reviewer TEXT, reviewed_at TEXT, decision TEXT, note TEXT)""")
    rows = [
        ("a", "2026-10-30 10:00", 0.3, "bull", "A"),
        ("b", "2026-10-30 10:01", 0.6, "bear", "B"),
        ("c", "2026-10-30 10:02", 0.5, "bull", "C"),
    ]
    con.executemany(
        "INSERT INTO jev_review_queue (id,queued_at,conf,bias,title) VALUES (?,?,?,?,?)",
        rows,
    )
    con.commit()
    con.close()
    monkeypatch.setattr(R, "NEWS_DB", str(p))
    return p


def test_query_sort_filter_paging(tmp_path, monkeypatch):
    _db(tmp_path, monkeypatch)
    # 2026-11-10 起 conf 正式弃用（后验证 AUC 0.414，反相关：高 conf 反而更可能错，
    # 见 docs/JEV_研究手册.md §五、docs/plans/2026-11-10_统一真相源_能力账本+执行计划_v2.md）。
    # 排序改为按入队时间 queued_at；SORTS 保留 conf_asc/conf_desc 旧 key 名只为前端不断链，
    # **不得**按 conf 排——那会把已弃用指标重新引入排序。
    # 三条 pending 的 queued_at 全同，故实际次序退化为 id ASC：a, b, c。
    d = R.query(sort="conf_asc")
    assert [x["id"] for x in d["items"]] == ["a", "b", "c"]
    assert d["summary"]["pending"] == 3
    d = R.query(bias="bull")
    assert {x["id"] for x in d["items"]} == {"a", "c"}
    d = R.query(limit=1, offset=1)
    assert d["returned"] == 1


def test_resolve_writes_back(tmp_path, monkeypatch):
    _db(tmp_path, monkeypatch)
    r = R.resolve("c", "correct", "老田", "维持")
    assert r["ok"] and r["item"]["status"] == "resolved"
    assert r["item"]["reviewer"] == "老田"
    assert r["item"]["decision"] == "correct"
    assert (r["item"]["reviewed_at"] or "")
    assert not R.resolve("c", "wrong", "老田")["ok"]
    try:
        R.resolve("a", "bad", "老田")
    except ValueError:
        pass
    else:
        raise AssertionError("非法 decision 应拒绝")


# ── WO-INTEL-REVIEW-20261031：复核预算 50/200 + unreviewed_legacy 口径 ──────


def _ids(rows):
    return {x["id"] for x in rows}


def _insert(con, rows):
    con.executemany(
        "INSERT OR REPLACE INTO jev_review_queue "
        "(id,queued_at,conf,bias,title,status,reviewer,reviewed_at,decision,note) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    con.commit()


def test_summary_budgets_and_tier_counts(tmp_path, monkeypatch):
    p = _db(tmp_path, monkeypatch)
    d = R.summary()
    assert d["human_budget"] == 50 and d["machine_budget"] == 200
    assert d["pending_budget"] == 250
    assert d["pending"] == 3 and d["resolved"] == 0
    assert d["unreviewed_legacy"] == 0
    t = d["tier_counts"]
    assert (t["human"], t["machine"], t["over_budget"]) == (3, 0, 0)
    assert t["total"] == 3 and t["pending"] == 3

    # 预算结构：50 人工 + 200 机器 + 其余 over_budget（尚未归档）
    con = sqlite3.connect(str(p))
    _insert(con, [("p%03d" % i, "2026-10-30 11:00", 0.5, "bull", "P%d" % i,
                   "pending", None, None, None, None) for i in range(300)])
    con.close()
    d = R.summary()
    assert d["pending"] == 303
    t = d["tier_counts"]
    assert (t["human"], t["machine"], t["over_budget"]) == (50, 200, 53)
    assert t["total"] == 303
    # queue 也透出预算与 tier_counts
    q = R.query(limit=1)
    assert q["human_budget"] == 50 and q["machine_budget"] == 200
    assert q["tier_counts"]["over_budget"] == 53
    assert q["summary"]["tier_counts"] == q["tier_counts"]


def test_legacy_not_counted_resolved_and_filterable(tmp_path, monkeypatch):
    p = _db(tmp_path, monkeypatch)
    con = sqlite3.connect(str(p))
    con.execute("UPDATE jev_review_queue SET status='unreviewed_legacy', "
                "note='archived' WHERE id='a'")
    con.execute("UPDATE jev_review_queue SET status='resolved', reviewer='老田', "
                "decision='correct', reviewed_at='2026-10-31 10:00' WHERE id='b'")
    con.commit()
    con.close()
    d = R.summary()
    assert d["total"] == 3
    assert d["pending"] == 1
    assert d["resolved"] == 1          # 只算真 resolved
    assert d["unreviewed_legacy"] == 1  # legacy 不混入 resolved
    assert d["tier_counts"]["unreviewed_legacy"] == 1
    assert d["tier_counts"]["resolved"] == 1
    leg = R.query(status="unreviewed_legacy")
    assert leg["total"] == 1 and _ids(leg["items"]) == {"a"}
    allq = R.query(status="all")
    assert allq["total"] == 3
    # 未知 status 仍回落 pending（不 500）
    assert R.query(status="bogus")["filters"]["status"] == "pending"


def test_resolve_only_pending_and_legacy_reopen(tmp_path, monkeypatch):
    p = _db(tmp_path, monkeypatch)
    con = sqlite3.connect(str(p))
    con.execute("UPDATE jev_review_queue SET status='unreviewed_legacy' "
                "WHERE id='a'")
    con.commit()
    con.close()
    # legacy 不可被 resolve 当 pending（不能伪装成已复核）
    r = R.resolve("a", "correct", "老田")
    assert r["ok"] is False and r["error"] == "not_pending"
    con = sqlite3.connect(str(p))
    assert con.execute("SELECT status FROM jev_review_queue WHERE id='a'"
                       ).fetchone()[0] == "unreviewed_legacy"
    con.close()
    # legacy 可重开：原文/裁决字段保留，回到 pending
    r = R.reopen("a", "老田", "补看")
    assert r["ok"] and r["item"]["status"] == "pending"
    assert "reopened by 老田" in (r["item"]["note"] or "")
    # 已非 legacy，二次重开拒绝；重开后可以正常 resolve
    assert R.reopen("a", "老田")["error"] == "not_legacy"
    assert R.resolve("a", "uncertain", "老田")["ok"] is True
    # resolved 也不可重开（避免覆盖既有结论）
    assert R.reopen("a", "老田")["error"] == "not_legacy"
    try:
        R.reopen("", "老田")
    except ValueError:
        pass
    else:
        raise AssertionError("缺 id 应拒绝")
    try:
        R.reopen("a", "")
    except ValueError:
        pass
    else:
        raise AssertionError("缺 reviewer 应拒绝")


# ── WO-INTEL-AI1ST-20261031：review_type 迁移 + AI 初筛分账 ─────────────────


def test_review_type_migration_idempotent(tmp_path, monkeypatch):
    p = _db(tmp_path, monkeypatch)
    con = sqlite3.connect(str(p))
    assert R.has_review_type(con) is False
    assert R.ensure_review_type_column(con) is True      # 首次补列
    assert R.ensure_review_type_column(con) is False     # 幂等：第二次不重复 ALTER
    assert R.has_review_type(con) is True
    # 旧行零改动（不破坏现有数据）
    assert con.execute("SELECT COUNT(*) FROM jev_review_queue").fetchone()[0] == 3
    assert {r[0] for r in con.execute(
        "SELECT status FROM jev_review_queue")} == {"pending"}
    assert {r[0] for r in con.execute(
        "SELECT review_type FROM jev_review_queue")} == {""}
    con.close()
    d = R.summary()
    assert d["review_type_column"] is True
    assert d["resolved"] == 0 and d["resolved_human"] == 0
    assert d["resolved_ai_first_pass"] == 0


def test_ai_first_pass_not_counted_as_human(tmp_path, monkeypatch):
    p = _db(tmp_path, monkeypatch)
    con = sqlite3.connect(str(p))
    R.ensure_review_type_column(con)
    con.execute("UPDATE jev_review_queue SET status='resolved', "
                "reviewer='N1-AI', decision='correct', "
                "reviewed_at='2026-10-31 10:00', review_type='ai_first_pass' "
                "WHERE id='a'")
    con.execute("UPDATE jev_review_queue SET status='resolved', "
                "reviewer='老田', decision='wrong', "
                "reviewed_at='2026-10-31 10:01', review_type='human' "
                "WHERE id='b'")
    con.commit()
    con.close()
    d = R.summary()
    assert d["resolved"] == 2                      # 总数仍是 resolved 总数
    assert d["resolved_human"] == 1                # 人工 50 只数 human
    assert d["resolved_ai_first_pass"] == 1        # AI 初筛单独分账
    assert d["review_type_counts"] == {"human": 1, "ai_first_pass": 1,
                                       "ai_remote_review": 0}
    assert d["pending"] == 1


def test_remote_review_not_counted_as_human(tmp_path, monkeypatch):
    """远端跨模型复核档（ai_remote_review）单独分账，绝不计入人工。

    2026-12-10 INTEL0 A-1 闭环：10,425 条机器复核写入后，
    resolved_human 必须仍是真实人工数（50），不得被机器档污染。
    """
    p = _db(tmp_path, monkeypatch)
    con = sqlite3.connect(str(p))
    R.ensure_review_type_column(con)
    con.execute("UPDATE jev_review_queue SET status='resolved', "
                "reviewer='INTEL0-remote:R1-32B@10.8.0.5', decision='correct', "
                "reviewed_at='2026-12-10 07:54:17', "
                "review_type='ai_remote_review' WHERE id='a'")
    con.execute("UPDATE jev_review_queue SET status='resolved', "
                "reviewer='老田', decision='wrong', "
                "reviewed_at='2026-10-31 10:01', review_type='human' "
                "WHERE id='b'")
    con.commit()
    con.close()
    d = R.summary()
    assert d["resolved"] == 2
    assert d["resolved_human"] == 1            # 只有人工 1 条
    assert d["resolved_ai_remote_review"] == 1  # 远端档单独分账
    assert d["resolved_ai_first_pass"] == 0
    assert d["review_type_counts"] == {"human": 1, "ai_first_pass": 0,
                                       "ai_remote_review": 1}
    # 三档相加 == resolved（不得有漏计/重复计）
    assert (d["resolved_human"] + d["resolved_ai_first_pass"]
            + d["resolved_ai_remote_review"]) == d["resolved"]


def test_resolve_writes_review_type_human(tmp_path, monkeypatch):
    p = _db(tmp_path, monkeypatch)
    r = R.resolve("c", "correct", "老田", "人工确认")
    assert r["ok"] and r["item"]["review_type"] == "human"
    con = sqlite3.connect(str(p))
    got = con.execute("SELECT review_type FROM jev_review_queue WHERE id='c'"
                      ).fetchone()[0]
    con.close()
    assert got == "human"
    d = R.summary()
    assert d["resolved"] == 1 and d["resolved_human"] == 1
    assert d["resolved_ai_first_pass"] == 0


def test_summary_old_schema_compatible_without_column(tmp_path, monkeypatch):
    """旧 schema（无 review_type）：summary 不崩，resolved 全计 human、AI=0。"""
    p = _db(tmp_path, monkeypatch)
    con = sqlite3.connect(str(p))
    con.execute("UPDATE jev_review_queue SET status='resolved', reviewer='老田', "
                "decision='correct' WHERE id='a'")
    con.commit()
    con.close()
    d = R.summary()
    assert d["review_type_column"] is False
    assert d["resolved"] == 1
    assert d["resolved_human"] == 1 and d["resolved_ai_first_pass"] == 0
    assert d["review_type_counts"] == {"human": 1, "ai_first_pass": 0,
                                       "ai_remote_review": 0}
    # queue 也能读（不选不存在的列）
    q = R.query(status="all")
    assert "review_type" not in q["items"][0]


# ------------------------------------------------------- 2026-12-10 R2 方向冲突列
def test_direction_conflict_column_migration_idempotent(tmp_path, monkeypatch):
    """direction_conflict 纯加列：首次 True、幂等 False，且不改既有列。"""
    p = _db(tmp_path, monkeypatch)
    con = sqlite3.connect(str(p))
    assert R.has_direction_conflict(con) is False
    assert R.ensure_direction_conflict_column(con) is True   # 首次补列
    assert R.ensure_direction_conflict_column(con) is False  # 幂等
    cols = [r[1] for r in con.execute("PRAGMA table_info(jev_review_queue)")]
    assert "direction_conflict" in cols
    # 既有行默认 0（不因加列而改数据）
    n1 = con.execute("SELECT COUNT(*) FROM jev_review_queue "
                     "WHERE direction_conflict=1").fetchone()[0]
    assert n1 == 0
    # 既有列的值不受影响
    con.execute("UPDATE jev_review_queue SET direction_conflict=1 WHERE id='a'")
    con.commit()
    con.close()
    q = R.query(status="all")
    item = [x for x in q["items"] if x["id"] == "a"][0]
    assert item["direction_conflict"] == 1
    assert item["bias"] == "bull" and item["status"] == "pending"


def test_direction_conflict_summary_and_filter(tmp_path, monkeypatch):
    """summary 暴露 direction_conflict 计数；queue 支持按该列筛选。"""
    p = _db(tmp_path, monkeypatch)
    con = sqlite3.connect(str(p))
    R.ensure_direction_conflict_column(con)
    con.execute("UPDATE jev_review_queue SET direction_conflict=1 WHERE id='a'")
    con.commit()
    con.close()
    d = R.summary()
    assert d["direction_conflict_column"] is True
    assert d["direction_conflict"] == 1
    q = R.query(status="all", direction_conflict=True)
    assert {x["id"] for x in q["items"]} == {"a"}
    assert q["filters"]["direction_conflict"] is True
    q0 = R.query(status="all", direction_conflict=False)
    assert {x["id"] for x in q0["items"]} == {"b", "c"}
    # 不传筛选 → 不过滤（None 表示「全部」）
    qn = R.query(status="all")
    assert len(qn["items"]) == 3
    assert qn["filters"]["direction_conflict"] is None


def test_direction_conflict_old_schema_compatible(tmp_path, monkeypatch):
    """旧 schema（无 direction_conflict 列）：summary 不崩，计数为 0，queue 不选该列。"""
    p = _db(tmp_path, monkeypatch)
    d = R.summary()
    assert d["direction_conflict_column"] is False
    assert d["direction_conflict"] == 0
    q = R.query(status="all")
    assert "direction_conflict" not in q["items"][0]


def test_opt_bool_parsing():
    assert R._opt_bool("1") is True
    assert R._opt_bool("true") is True
    assert R._opt_bool("0") is False
    assert R._opt_bool("false") is False
    assert R._opt_bool("") is None
    assert R._opt_bool(None) is None
    assert R._opt_bool("garbage") is None


