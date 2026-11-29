# -*- coding: utf-8 -*-
"""D-20261129-006：陆股通（沪深股通持股，北向）接入测试。

覆盖：build 口径（vol=股→万股、ratio 透传、as_of 截断、节奏判定、覆盖区间）、
extras 挂点（无缓存 None / 有缓存出块）、snapshot domains 形状（schema 兼容键集）、
sync 注册（hk_hold 在 CODE_SPECS）、南向数据混入防御（ts_code 过滤）。
无网络依赖：全部走内存 df 或 mock。
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

import pandas as pd

WT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(WT))
sys.path.insert(0, WT)

from analysis import extras, northbound, sync  # noqa: E402

CODE = "600337.SH"


def _mk_df(rows):
    """rows: list of (trade_date, vol, ratio) —— 与实测字段口径一致。"""
    return pd.DataFrame(
        [{"ts_code": CODE, "code": "90337", "trade_date": d, "name": "ST美克",
          "vol": v, "ratio": r, "exchange": "SH"} for d, v, r in rows])


QUARTERLY_600337 = [
    ("20260331", 225873, 0.01),
    ("20260630", 77473, 0.0),
    ("20260930", 28163, 0.0),
]
DAILY_600337 = [
    ("20261123", 28163, 0.0),
    ("20261124", 30000, 0.0),
    ("20261125", 31234, 0.0),
    ("20261126", 32000, 0.0),
]


class TestNorthboundBuild(unittest.TestCase):
    def test_quarterly_block_from_raw(self):
        df = _mk_df(QUARTERLY_600337)
        snap = {"code": CODE, "as_of": "2026-11-27", "raw": {"northbound": df}}
        out = northbound.build(snap)
        assert out is not None
        self.assertEqual(out["as_of"], "20260930")
        self.assertEqual(out["cadence"], "quarter")
        # 单位为「股」：vol 28,163 股 = 2.82 万股（不是 28163 万股）
        self.assertEqual(out["vol_gu"], 28163.0)
        self.assertAlmostEqual(out["vol_wan_gu"], 2.82, places=2)
        self.assertEqual(out["ratio_of_float_pct"], 0.0)
        # delta = 28,163 - 77,473 = -49,310 股 = -4.93 万股
        self.assertAlmostEqual(out["delta_last_wan_gu"], -4.93, places=2)
        self.assertEqual(out["coverage"]["first_date"], "20260331")
        self.assertEqual(out["coverage"]["last_date"], "20260930")
        self.assertEqual(out["coverage"]["points"], 3)
        self.assertEqual(len(out["trend_wan_gu"]), 3)
        self.assertEqual(out["trend_wan_gu"][-1]["vol_wan_gu"], 2.82)
        self.assertIn("hk_hold", out["source"])

    def test_daily_cadence(self):
        snap = {"code": CODE, "as_of": "2026-11-27", "raw": {"northbound": _mk_df(DAILY_600337)}}
        out = northbound.build(snap)
        assert out is not None
        self.assertEqual(out["cadence"], "daily")
        self.assertAlmostEqual(out["vol_wan_gu"], 3.2, places=2)

    def test_as_of_truncation(self):
        rows = QUARTERLY_600337 + [("20261231", 10000, 0.0)]
        snap = {"code": CODE, "as_of": "2026-11-27", "raw": {"northbound": _mk_df(rows)}}
        out = northbound.build(snap)
        assert out is not None
        self.assertEqual(out["as_of"], "20260930")  # 20261231 > as_of 被截断
        self.assertEqual(out["coverage"]["points"], 3)

    def test_none_without_data(self):
        with mock.patch.object(northbound, "load", return_value=None):
            self.assertIsNone(northbound.build({"code": CODE, "as_of": "2026-11-27"}))


class TestLoadDefense(unittest.TestCase):
    def _cache_ctx(self, df):
        """把 df 落成临时 parquet（模拟 by_code/hk_hold/600337_SH.parquet），缓存路径指过去。"""
        tmp = tempfile.mkdtemp(prefix="nb_test_")
        path = os.path.join(tmp, "600337_SH.parquet")
        df.to_parquet(path, index=False)
        return mock.patch.object(northbound, "_cache_path", lambda c: path)

    def test_load_filters_foreign_ts_code(self):
        """南向（.HK、列名相同）行混入同一缓存文件：按本股 ts_code 过滤。"""
        df = _mk_df(QUARTERLY_600337)
        df.loc[len(df)] = {"ts_code": "00001.HK", "code": "1", "trade_date": "20261127",
                           "name": "長和", "vol": 61670071, "ratio": 1.6, "exchange": "HK"}
        with self._cache_ctx(df):
            mine = northbound.load(CODE)
            assert mine is not None
            self.assertEqual(len(mine), 3)  # 只留本股 3 行
            self.assertTrue((mine["ts_code"].astype(str) == CODE).all())  # 无任何 .HK 行混入

    def test_load_rejects_wrong_schema(self):
        bad = pd.DataFrame([{"ex_date": "20260930", "vol2": 1}])  # 无 trade_date/vol
        with self._cache_ctx(bad):
            self.assertIsNone(northbound.load(CODE))


class TestExtrasHook(unittest.TestCase):
    def _run(self, nb_df):
        ps = [mock.patch.object(extras.sync, "load_code", return_value=None),
              mock.patch.object(extras.sync, "load_daily", return_value=None),
              mock.patch.object(northbound, "load", return_value=nb_df)]
        for p in ps:
            p.start()
        try:
            return extras.build({"code": CODE, "as_of": "2026-11-27"})
        finally:
            for p in ps:
                p.stop()

    def test_extras_none_without_cache(self):
        out = self._run(None)
        self.assertIn("northbound", out)
        self.assertIsNone(out["northbound"])

    def test_extras_block_with_cache(self):
        out = self._run(_mk_df(QUARTERLY_600337))
        nb = out["northbound"]
        self.assertIsInstance(nb, dict)
        self.assertEqual(nb["as_of"], "20260930")
        self.assertEqual(nb["cadence"], "quarter")


class TestSnapshotDomain(unittest.TestCase):
    def test_attach_missing_shape_schema_keys(self):
        """无缓存：domains.northbound 必须落在 schema 允许的键集内（as_of/status/rows/source/missing_reason）。"""
        snap = {"code": CODE, "as_of": "2026-11-27", "domains": {}, "raw": {}}
        with mock.patch.object(northbound, "load", return_value=None):
            northbound.attach_domain(snap)
        d = snap["domains"]["northbound"]
        self.assertTrue(set(d.keys()) <= {"as_of", "rows", "status", "missing_reason", "source"})
        self.assertEqual(d["status"], "missing")
        self.assertIn("northbound", snap["raw"])

    def test_attach_present(self):
        snap = {"code": CODE, "as_of": "2026-11-27", "domains": {}, "raw": {}}
        with mock.patch.object(northbound, "load", return_value=_mk_df(QUARTERLY_600337)):
            northbound.attach_domain(snap)
        d = snap["domains"]["northbound"]
        self.assertEqual(d["status"], "ok")
        self.assertEqual(d["rows"], 3)
        self.assertEqual(d["as_of"], "20260930")


class TestSyncRegistration(unittest.TestCase):
    def test_hk_hold_in_code_specs(self):
        self.assertIn("hk_hold", sync.CODE_SPECS)
        self.assertNotIn("date", sync.CODE_SPECS["hk_hold"])  # 无日期参数（ts_code 全量历史）

    def test_cache_path_layout(self):
        """北向缓存走 sync 的 by_code 共享目录（by_code/hk_hold/<code>.parquet）。"""
        p = northbound._cache_path(CODE)
        self.assertTrue(p.startswith(sync.BY_CODE))
        self.assertIn("hk_hold", p)
        self.assertTrue(p.endswith("600337_SH.parquet"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
