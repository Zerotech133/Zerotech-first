# -*- coding: utf-8 -*-
"""datawarehouse 工具层单测（纯本地，不依赖网络/真实数据仓/凭据）。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))

import backup_receipt_check  # noqa: E402
import catalog_snapshot  # noqa: E402
import common  # noqa: E402
import freshness_report  # noqa: E402
import manifest_check  # noqa: E402
import quality_test  # noqa: E402

_UNSET = object()  # _store(): registered 未显式传入时默认取磁盘文件数


class TestCommon(unittest.TestCase):
    def test_sha256_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.txt"
            p.write_text("hello", encoding="utf-8")
            self.assertEqual(len(common.sha256_file(p)), 64)
            self.assertIsNone(common.sha256_file(Path(d) / "nope.txt"))

    def test_rel(self):
        self.assertIsInstance(common.rel(common.CATALOG), str)


class TestCatalogSnapshot(unittest.TestCase):
    def test_compare_sha_match_and_mismatch(self):
        self.assertTrue(catalog_snapshot.compare_sha("abc", {"catalog_sha256": "abc"})["match"])
        self.assertFalse(catalog_snapshot.compare_sha("abc", {"catalog_sha256": "def"})["match"])
        self.assertFalse(catalog_snapshot.compare_sha(None, {})["match"])

    def _store(self, root: Path, layout: str, files: int, ext: str,
               registered=_UNSET) -> dict:
        store = root / (layout + "_store")
        store.mkdir(exist_ok=True)
        # T92：造真实 parquet（1 行/片）。原来写 b"" 造的不是 parquet，
        # T92 起 diff>=1 会读 footer 重数非空片，空字节片会被当成 0 行。
        if ext == ".parquet":
            import pyarrow as _pa
            import pyarrow.parquet as _pq
            for i in range(files):
                _pq.write_table(_pa.table({"x": [1]}), str(store / ("f%03d%s" % (i, ext))))
        else:
            for i in range(files):
                (store / ("f%03d%s" % (i, ext))).write_bytes(b"")
        reg = files if registered is _UNSET else registered
        return {"tables": {"t1": {"store": str(store), "layout": layout, "files": reg}}}

    def test_drift_sample_missing_store(self):
        cat = {"tables": {"t1": {"store": "Z:/definitely/not/exist",
                                 "layout": "parquet", "files": 1}}}
        rows = catalog_snapshot.drift_sample(cat)
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["store_exists"])
        self.assertEqual(rows[0]["file_check"], "store_missing")
        self.assertIn("t1", [s["table"] for s in rows
                             if s["file_check"] == "store_missing"])

    def test_drift_sample_parquet_layout_counts_parquet(self):
        """part/by_date 等 parquet 系 layout 只数 *.parquet，jsonl 干扰文件不算。"""
        with tempfile.TemporaryDirectory() as d:
            cat = self._store(Path(d), "part", 3, ".parquet")
            store = Path(cat["tables"]["t1"]["store"])
            (store / "noise.jsonl").write_bytes(b"")
            rows = catalog_snapshot.drift_sample(cat)
            self.assertEqual(rows[0]["files_on_disk"], 3)
            self.assertEqual(rows[0]["file_check"], "ok")

    def test_drift_sample_jsonl_layout_counts_jsonl(self):
        """jsonl layout 按 *.jsonl 计数（guba_posts 误报回归）。"""
        with tempfile.TemporaryDirectory() as d:
            cat = self._store(Path(d), "jsonl", 4, ".jsonl")
            store = Path(cat["tables"]["t1"]["store"])
            (store / "noise.parquet").write_bytes(b"")
            rows = catalog_snapshot.drift_sample(cat)
            self.assertEqual(rows[0]["files_on_disk"], 4)
            self.assertEqual(rows[0]["file_check"], "ok")

    def test_drift_sample_sqlite_skipped_files_na(self):
        """sqlite/pg 库型不数文件，标 files_na，不产生 warn。"""
        with tempfile.TemporaryDirectory() as d:
            cat = self._store(Path(d), "sqlite", 0, ".db", registered=99)
            rows = catalog_snapshot.drift_sample(cat)
            self.assertTrue(rows[0]["files_na"])
            self.assertEqual(rows[0]["file_check"], "na")
            self.assertNotIn("diff", rows[0])
            self.assertFalse(rows[0].get("mismatch"))

    def test_drift_sample_diff_one_small_table_is_warn(self):
        """T92 新契约：**小表**（reg < SMALL_TABLE_REL=20）±1 升级为 warn。

        原用例（T92 前）断言「|diff|==1 一律 info」——那正是本次要修的盲区：
        reg=2 掉 1 片 = 50% 数据丢失，只记 info 等于不报警。
        """
        with tempfile.TemporaryDirectory() as d:
            cat = self._store(Path(d), "by_date", 4, ".parquet", registered=3)
            rows = catalog_snapshot.drift_sample(cat)
            self.assertEqual(rows[0]["diff"], 1)
            self.assertEqual(rows[0]["file_check"], "warn")
            self.assertIn("小表", rows[0].get("info_reason") or "")

    def test_drift_sample_diff_one_big_table_is_info(self):
        """T92：大表（reg >= 20）保留 ±1 → info，避免正常写盘抖动变成噪声。"""
        with tempfile.TemporaryDirectory() as d:
            cat = self._store(Path(d), "by_date", 101, ".parquet", registered=100)
            rows = catalog_snapshot.drift_sample(cat)
            self.assertEqual(rows[0]["diff"], 1)
            self.assertEqual(rows[0]["file_check"], "info")
            self.assertNotIn("mismatch", rows[0])

    def test_drift_sample_diff_gt_one_is_warn(self):
        with tempfile.TemporaryDirectory() as d:
            cat = self._store(Path(d), "by_code", 5, ".parquet", registered=3)
            rows = catalog_snapshot.drift_sample(cat)
            self.assertEqual(rows[0]["diff"], 2)
            self.assertEqual(rows[0]["file_check"], "warn")

    def test_drift_sample_registered_zero_or_null_is_info(self):
        with tempfile.TemporaryDirectory() as d:
            cat = self._store(Path(d), "parquet", 2, ".parquet", registered=0)
            rows = catalog_snapshot.drift_sample(cat)
            self.assertEqual(rows[0]["file_check"], "info")
            cat = self._store(Path(d), "parquet", 2, ".parquet", registered=None)
            rows = catalog_snapshot.drift_sample(cat)
            self.assertEqual(rows[0]["file_check"], "info")


class TestManifestCheck(unittest.TestCase):
    def test_flat_and_nested(self):
        flat = {"daily": {}, "adj_factor": {}}
        self.assertEqual(manifest_check.manifest_keys("tushare", flat), {"daily", "adj_factor"})
        nested = {"version": 1, "tables": {"a": {}, "b": {}}}
        self.assertEqual(manifest_check.manifest_keys("cnopendata", nested), {"a", "b"})

    def test_coverage(self):
        cov = manifest_check.coverage({"a", "b", "x"}, {"a", "b", "c"})
        self.assertEqual(cov["keys"], 3)
        self.assertEqual(cov["covered"], 2)
        self.assertEqual(cov["missing_count"], 1)
        self.assertIn("c", cov["missing_sample"])
        self.assertIn("x", cov["extra_names"])


class TestFreshness(unittest.TestCase):
    def test_date_from_name(self):
        self.assertEqual(freshness_report.date_from_name("d_20261026.parquet"), "20261026")
        self.assertIsNone(freshness_report.date_from_name("part_0001.parquet"))

    def test_norm_date(self):
        self.assertEqual(freshness_report._norm_date("2026-10-26 15:00:00"), "20261026")
        self.assertEqual(freshness_report._norm_date(20261026), "20261026")
        self.assertIsNone(freshness_report._norm_date("abc"))

    def test_parse_day(self):
        self.assertEqual(str(freshness_report._parse_day("20261026")), "2026-10-26")
        self.assertIsNone(freshness_report._parse_day("bad"))

    def test_margin_detail_uses_t1_publish_sla(self):
        # 2026-10-27 DIAG2：margin_detail 源侧 T+1 发布，不能用 2 天阈值误报
        self.assertEqual(freshness_report.TABLE_LAG_DAYS.get("margin_detail"), 4)

    def test_stall_db_semantics(self):
        specs = {s["name"]: s for s in freshness_report.STALL_DBS}
        # warehouse_runs 为手工台账：只有非 manual 写入存在时才按心跳判停摆
        self.assertIn("manual_only_sql", specs["warehouse_runs.sqlite3"])
        # jev_audit 的 trade_day 是 T+1 目标日，活性改看 updated_at
        self.assertIn("updated_at", specs["jev_audit.db"]["sql"])
        self.assertIn("trade_day", specs["jev_audit.db"]["info_sql"])


class TestQuality(unittest.TestCase):
    def test_missing_table_is_failed_not_raised(self):
        r = quality_test.check_table("__no_such_table__")
        self.assertFalse(r["ok"])
        self.assertFalse(r["checks"][0]["ok"])


class TestBackup(unittest.TestCase):
    def test_age_hours(self):
        now = 1_700_000_000.0
        self.assertAlmostEqual(backup_receipt_check.age_hours(now - 3600, now=now), 1.0, places=2)

    def test_clean_receipt_bom_and_non_ascii(self):
        raw = "\ufefffiles=6 ok=6 mismatch=0\r\n中文".encode("utf-8")
        out = backup_receipt_check.clean_receipt(raw)
        self.assertFalse(out.startswith("\ufeff"))
        self.assertIn("files=6 ok=6 mismatch=0", out)
        self.assertTrue(all(ord(ch) < 127 for ch in out))

    def test_latest_generation(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for n in ("2026-10-25_0300", "2026-10-26_0300", "2026-10-26_1545"):
                (root / n).mkdir()
            (root / "notageneration").mkdir()
            self.assertEqual(backup_receipt_check.latest_generation(root).name, "2026-10-26_1545")
            self.assertIsNone(backup_receipt_check.latest_generation(root / "nope"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
