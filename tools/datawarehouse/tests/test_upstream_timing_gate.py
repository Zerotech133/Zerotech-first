# -*- coding: utf-8 -*-
"""时序前提修复单测（2026-12-01 t_761cddcf）：freshness / backup 两处上游竞态。

覆盖验收判据 1~3：
  1. 「上游未跑完」→ section 输出 pending_upstream 而非 code=1；
  2. 「上游已跑完但仍滞后/仍缺 receipt」→ 仍必须 code=1；
  3. backup 段对 offsite_remote_receipt 同构复验；
  另加 fail-closed（任务查询失败不抑制红）与无上游配置回归。
"""
from __future__ import annotations

import datetime as dt
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import freshness_report as m  # noqa: E402
import backup_receipt_check as b  # noqa: E402


def _make_db(days_behind: int):
    """建临时 sqlite：chanlun_pool.detect_date = today - days_behind。"""
    td = tempfile.TemporaryDirectory()
    db = Path(td.name) / "t.db"
    con = sqlite3.connect(str(db))
    con.execute("create table chanlun_pool (detect_date text)")
    con.execute("insert into chanlun_pool values (?)",
                ((dt.date.today() - dt.timedelta(days=days_behind)).isoformat(),))
    con.commit()
    con.close()
    return db, td


def _iso(date_part: dt.date, hms: str = "07:20:01") -> str:
    return date_part.isoformat() + "T" + hms


def _make_backup_root(with_receipt: bool = False):
    """建临时备份根：最新代 2026-12-01_0745，5 个产物，缺/含 receipt。"""
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    gen = root / "2026-12-01_0745"
    gen.mkdir()
    for name in ["jev_eval.tar.gz", "neo4j_kg.tar.gz", "quant_code.tar.gz",
                 "quant_data.tar.gz", "zhice_db.sql.gz.enc"]:
        (gen / name).write_bytes(b"x")
    if with_receipt:
        (gen / "offsite_remote_receipt.txt").write_text(
            "offsite remote: C:\\aios\\backups\\2026-12-01_0745 -> aiosbackup@10.205.0.118:"
            "/home/aios-offsite/2026-12-01 | files=9 ok=9 mismatch=0 missing=0 pruned=0 "
            "at=2026-12-01T14:34:26", encoding="utf-8")
    return root, td


class TestFreshnessUpstreamGate(unittest.TestCase):
    def setUp(self):
        self._date_col = m.DATE_COL
        self._stall = m.STALL_DBS
        self._ts = m.task_state
        m.DATE_COL = {}  # 只跑 STALL_DBS 分支，隔离 parquet 表
        self.db, self.td = _make_db(4)  # 滞后 4 天 > max_days=2
        m.STALL_DBS = [{
            "name": "quant.db", "path": self.db,
            "sql": "select max(detect_date) from chanlun_pool",
            "label": "chanlun_pool.detect_date", "max_days": 2,
            "upstream_task": "ChanlunScan"}]

    def tearDown(self):
        m.DATE_COL = self._date_col
        m.STALL_DBS = self._stall
        m.task_state = self._ts
        self.td.cleanup()

    # 判据 1：上游今天还没跑（读到昨天的完成时刻）→ pending_upstream，不是 code=1
    def test_pending_upstream_when_task_not_run_today(self):
        m.task_state = lambda name: {"state": "Ready",
                                     "last_run": _iso(dt.date.today() - dt.timedelta(days=1)),
                                     "last_task_result": 0}
        res = m.collect()
        self.assertEqual(res["code"], 0, res["issues"])
        self.assertIn("quant.db (chanlun_pool.detect_date)", res["pending_upstream"])
        q = next(c for c in res["checks"] if c["db"] == "quant.db")
        self.assertEqual(q["upstream"], "pending")
        self.assertFalse(any("停摆" in i for i in res["issues"]))

    # 判据 2：上游已跑完（今天）但 chanlun_pool 停在 4 天前 → 仍必须 code=1
    def test_red_when_task_done_but_stale(self):
        m.task_state = lambda name: {"state": "Ready",
                                     "last_run": _iso(dt.date.today()),
                                     "last_task_result": 0}
        res = m.collect()
        self.assertEqual(res["code"], 1, res["issues"])
        self.assertTrue(any("停摆" in i and "chanlun_pool" in i for i in res["issues"]))
        self.assertEqual(res["pending_upstream"], [])
        q = next(c for c in res["checks"] if c["db"] == "quant.db")
        self.assertEqual(q["upstream"], "done")

    # 上游今天跑完但任务失败（LastTaskResult != 0）→ 仍判红且带注记
    def test_red_when_task_failed_today(self):
        m.task_state = lambda name: {"state": "Ready",
                                     "last_run": _iso(dt.date.today(), "07:20:59"),
                                     "last_task_result": 1}
        res = m.collect()
        self.assertEqual(res["code"], 1)
        q = next(c for c in res["checks"] if c["db"] == "quant.db")
        self.assertIn("LastTaskResult", q.get("upstream_note", ""))

    # fail-closed：任务查询失败（返回 None）→ 不抑制，按真实滞后判红
    def test_fail_closed_when_task_unreadable(self):
        m.task_state = lambda name: None
        res = m.collect()
        self.assertEqual(res["code"], 1, res["issues"])
        self.assertEqual(res["pending_upstream"], [])
        q = next(c for c in res["checks"] if c["db"] == "quant.db")
        self.assertEqual(q["upstream"], "unknown_fail_closed")

    # 无 upstream_task 配置：行为与修复前一致（回归）
    def test_no_upstream_task_unchanged(self):
        m.STALL_DBS = [dict(m.STALL_DBS[0], upstream_task=None)]
        m.task_state = lambda name: None
        res = m.collect()
        self.assertEqual(res["code"], 1)
        self.assertEqual(res["pending_upstream"], [])

    # 上游跑完 + 数据新鲜（lag 1 <= max_days 2）→ 正常通过
    def test_ok_when_task_done_and_fresh(self):
        db2, td2 = _make_db(1)
        m.STALL_DBS = [dict(m.STALL_DBS[0], path=db2)]
        m.task_state = lambda name: {"state": "Ready",
                                     "last_run": _iso(dt.date.today()),
                                     "last_task_result": 0}
        try:
            res = m.collect()
            self.assertEqual(res["code"], 0, res["issues"])
            q = next(c for c in res["checks"] if c["db"] == "quant.db")
            self.assertEqual(q["upstream"], "done")
            self.assertEqual(q["ok"], True)
        finally:
            td2.cleanup()


class TestBackupUpstreamGate(unittest.TestCase):
    def setUp(self):
        self._root = b.BACKUP_ROOT
        self._ts = b.task_state
        self.root, self.td = _make_backup_root(with_receipt=False)
        b.BACKUP_ROOT = self.root

    def tearDown(self):
        b.BACKUP_ROOT = self._root
        b.task_state = self._ts
        self.td.cleanup()

    # 判据 3a：push 正在运行（今天 07:45 的代，receipt 还没写）→ pending_upstream
    def test_backup_pending_when_push_running(self):
        b.task_state = lambda name: {"state": "Running",
                                     "last_run": "2026-12-01T07:45:01",
                                     "last_task_result": None}
        res = b.collect()
        self.assertEqual(res["code"], 0, res["issues"])
        self.assertIsNotNone(res["pending_upstream"])
        self.assertEqual(res["pending_upstream"]["task"], b.PUSH_TASK_NAME)
        self.assertFalse(any("offsite_remote_receipt" in i for i in res["issues"]))

    # 判据 3b：push 已完成（Ready，last_run >= 本代生成时刻）但仍缺 receipt → code=1
    def test_backup_red_when_push_done_no_receipt(self):
        b.task_state = lambda name: {"state": "Ready",
                                     "last_run": "2026-12-01T07:45:01",
                                     "last_task_result": 0}
        res = b.collect()
        self.assertEqual(res["code"], 1, res["issues"])
        self.assertTrue(any("offsite_remote_receipt" in i for i in res["issues"]))
        self.assertIsNone(res["pending_upstream"])

    # push 已完成但最近一次早于本代生成（尚未覆盖本代）→ pending_upstream
    def test_backup_pending_when_push_not_covering_gen(self):
        b.task_state = lambda name: {"state": "Ready",
                                     "last_run": "2026-12-01T06:00:00",
                                     "last_task_result": 0}
        res = b.collect()
        self.assertEqual(res["code"], 0, res["issues"])
        self.assertIsNotNone(res["pending_upstream"])

    # fail-closed：push 任务查询失败 → 缺 receipt 仍判红
    def test_backup_fail_closed_when_task_unreadable(self):
        b.task_state = lambda name: None
        res = b.collect()
        self.assertEqual(res["code"], 1, res["issues"])
        self.assertIsNone(res["pending_upstream"])

    # 回归：receipt 存在且内容干净 → code=0（即使 push 状态查询也正常返回）
    def test_backup_ok_when_receipt_present(self):
        root2, td2 = _make_backup_root(with_receipt=True)
        b.BACKUP_ROOT = root2
        try:
            res = b.collect()
            self.assertEqual(res["code"], 0, res["issues"])
            self.assertIsNone(res["pending_upstream"])
            self.assertTrue(res["receipt_present"])
        finally:
            td2.cleanup()


if __name__ == "__main__":
    unittest.main()
