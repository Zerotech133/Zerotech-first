# -*- coding: utf-8 -*-
"""日报层 pending 豁免单测（2026-12-03 甲批，CMP-121）。

背景：backup_receipt_check.collect 自 t_761cddcf 起对「异地 push 尚未覆盖
本备份代」返回 pending_upstream 并在 issues 里豁免 offsite_remote_receipt，
但 missing 字段保持 raw；metadata_daily.summarize 直接吃 raw missing，
导致 MetadataDaily 每天 10:30 --check 假红（回执 11:46 才落）。

覆盖判据：
  1. pending_upstream 存在 → summarize 豁免 offsite_remote_receipt，不报
     backup:missing，backup_ok=True（10:30 时序场景）；
  2. pending_upstream 为 None（push 已结束仍缺 receipt）→ 仍必须报、判红；
  3. 豁免只针对 offsite_remote_receipt：其他产物缺失照报（fail-closed 不放水）；
  4. 回归：无 missing / 无 pending 行为与修复前一致；
  5. render_line 在时序场景输出 backup=ok。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

TOOLS_DW = Path(__file__).resolve().parents[1]
TOOLS = TOOLS_DW.parent
for p in (str(TOOLS_DW), str(TOOLS)):
    if p not in sys.path:
        sys.path.insert(0, p)
import metadata_daily as md  # noqa: E402


def _meta() -> dict:
    return {"code": 0, "issues": [], "catalog_version": "v46",
            "tables": 316, "physical_count": 268}


def _fresh() -> dict:
    return {"code": 0, "checks": []}


def _backup(**over) -> dict:
    d = {"code": 0, "issues": [], "missing": [],
         "latest_generation": "2026-12-02_0745", "age_hours": 3.0,
         "pending_upstream": None}
    d.update(over)
    return d


_PENDING = {"task": "BackupDaily",
            "reason": "异地推送尚未覆盖本备份代（push 运行中或最近一次早于本代生成时刻）",
            "generation": "2026-12-02_0745"}


class TestSummarizePendingExempt(unittest.TestCase):
    # 判据 1：10:30 时序场景——push 未覆盖本代（pending），缺 receipt → 不报异常
    def test_pending_exempt_offsite_receipt(self):
        s = md.summarize(_meta(), _fresh(),
                         _backup(missing=["offsite_remote_receipt"],
                                 pending_upstream=dict(_PENDING)),
                         "abc123")
        self.assertEqual(s["backup_missing"], [])
        self.assertFalse(any("backup:missing" in a for a in s["anomalies"]),
                         s["anomalies"])
        self.assertEqual(s["anomalies"], [])
        self.assertTrue(s["backup_ok"])

    # 判据 2：push 已结束仍缺 receipt（真断链）→ 仍必须报、判红
    def test_no_pending_still_red(self):
        s = md.summarize(_meta(), _fresh(),
                         _backup(code=1,
                                 issues=["备份代缺 offsite_remote_receipt.txt"],
                                 missing=["offsite_remote_receipt"]),
                         "abc123")
        self.assertTrue(any("backup:missing=offsite_remote_receipt" in a
                            for a in s["anomalies"]), s["anomalies"])
        self.assertEqual(s["backup_missing"], ["offsite_remote_receipt"])
        self.assertFalse(s["backup_ok"])

    # 判据 3：豁免只针对 receipt——其他产物缺失照报，不放水
    def test_exempt_only_receipt_other_products_still_red(self):
        s = md.summarize(_meta(), _fresh(),
                         _backup(code=1,
                                 issues=["备份代缺产物: jev_eval"],
                                 missing=["jev_eval", "offsite_remote_receipt"],
                                 pending_upstream=dict(_PENDING)),
                         "abc123")
        self.assertEqual(s["backup_missing"], ["jev_eval"])
        self.assertTrue(any("backup:missing=jev_eval" in a
                            for a in s["anomalies"]), s["anomalies"])
        self.assertFalse(any("offsite_remote_receipt" in a
                             for a in s["anomalies"] if a.startswith("backup:missing")),
                         s["anomalies"])
        self.assertFalse(s["backup_ok"])

    # 判据 4：回归——无 missing / 无 pending，行为与修复前一致
    def test_regression_clean_backup_unchanged(self):
        s = md.summarize(_meta(), _fresh(), _backup(), "abc123")
        self.assertEqual(s["backup_missing"], [])
        self.assertTrue(s["backup_ok"])
        self.assertEqual(s["anomalies"], [])

    # 判据 4b：回归——collect 查不到上游（pending 缺键）→ raw missing 照报
    def test_regression_missing_key_untouched(self):
        s = md.summarize(_meta(), _fresh(),
                         _backup(code=1, issues=["备份代缺产物: zhice_db"],
                                 missing=["zhice_db"]),
                         "abc123")
        self.assertEqual(s["backup_missing"], ["zhice_db"])
        self.assertTrue(any("backup:missing=zhice_db" in a
                            for a in s["anomalies"]), s["anomalies"])
        self.assertFalse(s["backup_ok"])

    # 判据 5：时序场景一行摘要 backup=ok（豁免生效可见）
    def test_render_line_ok_when_pending(self):
        s = md.summarize(_meta(), _fresh(),
                         _backup(missing=["offsite_remote_receipt"],
                                 pending_upstream=dict(_PENDING)),
                         "abc123")
        line = md.render_line(s)
        self.assertIn("backup=ok", line)
        self.assertIn("missing=0", line)
        self.assertIn("anomalies=0", line)


if __name__ == "__main__":
    unittest.main()
