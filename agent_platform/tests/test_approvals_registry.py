# -*- coding: utf-8 -*-
"""M1-阶段二 Approval 注册表只读数据面测试（离线 fixture + 真实仓冒烟）。

覆盖：ro 直读（不触发建表）/ 过滤 / limit 截断 / 排序 / 库缺失
fail-visible / 只读 mtime 断言 / 真仓冒烟。
"""

import importlib.util
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DDL = """
CREATE TABLE IF NOT EXISTS approvals (
    approval_id     TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    target_type     TEXT NOT NULL,
    target_id       TEXT NOT NULL,
    from_status     TEXT,
    to_status       TEXT,
    decision        TEXT NOT NULL,
    decided_by      TEXT,
    reason          TEXT,
    decided_at      TEXT,
    schema_version  INTEGER,
    created_at      TEXT,
    trace_id        TEXT NOT NULL DEFAULT ''
)
"""


#: 凭据 key 的已知域前缀白名单（平台已接线域）。真仓冒烟用它判「最新凭据是否来自
#: 已接线域」，**不是**「允许任意前缀」——未知域必须判否（见
#: test_unknown_domain_prefix_still_rejected 的反向对照）。
#: 出处（逐条可查）：
#:   gzh / academy / invest / dev / devtask / pitch / personal —— 各域 adapter 的登记入口。
#:   devtask_l2: —— tools/devtask.py:528 L2 豁免凭据（target_type=devtask_l2_exemption）。
#:     实现新增该域而白名单没跟上，曾把「新登记的合法凭据」误报成未知域（2026-10-22 红）。
#:   sign-gate: / sign-gate-adopt: —— tools/sign_gate_cli.py:42 / :64，SIGN-GATE-ORDER-v1
#:     运行时签字闸 G3 的登记入口（commit 46784f76e，2026-11-18，A0 照准 dry-log 模式）。
#:     submit 记 `sign-gate:<seat>:<内容哈希>`（席位申报待批）；adopt 记
#:     `sign-gate-adopt:<approval_id>:<decision>`（A0 批准/否决终态）。同一闸的申报段与
#:     终态段，不是父子域，故两条都登记。库内现有 2+2 条为 enforce 切换验收票与 G3 自检批
#:     （submit=INTEL0、adopt=老田，均 2026-11-18），属设计内流程，非测试残留。
#:   skill: —— agent_platform/domains/skill_wiring.py:204 技能生命周期凭据
#:     （apply>approved / >deprecated）。同样补登记（此前从未成为「最新」，未显形）。
KNOWN_KEY_PREFIXES = (
    "gzh:",
    "academy:",
    "invest:",
    "dev:",
    "devtask:",
    "devtask_l2:",
    "pitch:",
    "personal:",
    "sign-gate:",
    "sign-gate-adopt:",
    "skill:",
)


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


reg = _load(
    "approvals_registry_under_test", "agent_platform/adapters/approvals_registry.py"
)


def _make_fixture(root: Path, rows=None) -> Path:
    db_dir = root / "agent_platform" / "data" / "approvals"
    db_dir.mkdir(parents=True)
    db = db_dir / "approvals.db"
    con = sqlite3.connect(db)
    con.execute(DDL)
    if rows is None:
        rows = [
            (
                "a1",
                "gzh:d1:reviewed",
                "workitem",
                "gzh:d1",
                "draft",
                "reviewed",
                "approved",
                "reviewer-a",
                "审查通过",
                "2026-10-17T04:53:34+00:00",
                1,
                None,
                "",
            ),
            (
                "a2",
                "gzh:d1:draft",
                "workitem",
                "gzh:d1",
                "reviewed",
                "draft",
                "approved",
                "reviewer-a",
                "打回原态",
                "2026-10-17T04:54:02+00:00",
                1,
                None,
                "",
            ),
            (
                "a3",
                "academy:c1:running",
                "workitem",
                "academy:c1",
                "planned",
                "running",
                "approved",
                "admin",
                "开课",
                "2026-10-16T08:00:00+00:00",
                1,
                None,
                "",
            ),
            (
                "a4",
                "gzh:d2:published",
                "workitem",
                "gzh:d2",
                "reviewed",
                "published",
                "rejected",
                "admin",
                "内容未达标",
                "2026-10-17T02:00:00+00:00",
                1,
                None,
                "tr-x1",
            ),
        ]
    con.executemany(
        "INSERT INTO approvals (approval_id, idempotency_key, target_type, target_id,"
        " from_status, to_status, decision, decided_by, reason, decided_at,"
        " schema_version, created_at, trace_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    con.commit()
    con.close()
    return db


class ApprovalsRegistryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db = _make_fixture(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_desc_and_fields(self):
        r = reg.build_registry(self.root, limit=100)
        self.assertEqual(r["total"], 4)
        self.assertEqual(
            [x["approval_id"] for x in r["records"]], ["a2", "a1", "a4", "a3"]
        )  # decided_at desc
        for field in (
            "approval_id",
            "idempotency_key",
            "from_status",
            "to_status",
            "decision",
            "decided_by",
            "reason",
            "trace_id",
        ):
            self.assertIn(field, r["records"][0])

    def test_filter_target_id(self):
        r = reg.build_registry(self.root, target_id="gzh:d1", limit=100)
        self.assertEqual(r["total"], 2)
        self.assertTrue(all(x["target_id"] == "gzh:d1" for x in r["records"]))

    def test_filter_decided_by(self):
        r = reg.build_registry(self.root, decided_by="admin", limit=100)
        self.assertEqual(r["total"], 2)
        self.assertEqual(r["by_decision"], {"rejected": 1, "approved": 1})

    def test_limit_and_truncated(self):
        r = reg.build_registry(self.root, limit=2)
        self.assertEqual(r["returned"], 2)
        self.assertTrue(r["truncated"])

    def test_asc_order(self):
        r = reg.build_registry(self.root, order="asc", limit=100)
        self.assertEqual(
            [x["approval_id"] for x in r["records"]], ["a3", "a4", "a1", "a2"]
        )

    def test_invalid_params(self):
        for kwargs in ({"order": "sideways"}, {"limit": 0}, {"limit": 99999}):
            with self.assertRaises(ValueError):
                reg.build_registry(self.root, **kwargs)

    def test_missing_db_fail_visible(self):
        with tempfile.TemporaryDirectory() as empty:
            r = reg.build_registry(empty, limit=10)
            self.assertEqual(r["total"], 0)
            self.assertFalse(r["source"]["exists"])
            self.assertEqual(r["errors"][0]["kind"], "missing_source")

    def test_readonly_untouched(self):
        before = {p: p.stat().st_mtime for p in self.root.rglob("*") if p.is_file()}
        reg.build_registry(self.root, limit=10)
        after = {p: p.stat().st_mtime for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    @unittest.skipUnless(
        (ROOT / "agent_platform" / "data" / "approvals" / "approvals.db").exists(),
        "真实账本不存在时跳过",
    )
    def test_real_repo_smoke(self):
        r = reg.build_registry(ROOT, limit=10)
        self.assertGreater(r["total"], 0)
        self.assertFalse(r["errors"])
        sample = r["records"][0]
        # 最新凭据带域前缀即可（域随真实批准动态变化，不硬编码）；白名单出处见
        # 模块级 KNOWN_KEY_PREFIXES 的逐条注释。
        self.assertTrue(
            sample["idempotency_key"].startswith(KNOWN_KEY_PREFIXES),
            "最新凭据无已知域前缀: %r" % sample["idempotency_key"],
        )

    def test_unknown_domain_prefix_still_rejected(self):
        """反向对照：白名单只登记已知域，未知前缀仍必须判否。

        这条是给 test_real_repo_smoke 的"牙齿"——防止它被改成"允许任意前缀"。
        """
        self.assertTrue(
            "sign-gate-adopt:c8838376ab974581b287819ae3696bf4:approved"
            .startswith(KNOWN_KEY_PREFIXES)
        )
        for bogus in (
            "weird-domain:abc:approved",
            "sign-gate-adopted:abc:approved",   # 形近但不同域，必须不匹配
            "unknown",
        ):
            self.assertFalse(
                bogus.startswith(KNOWN_KEY_PREFIXES),
                "未知域前缀被白名单误放行: %r" % bogus,
            )


if __name__ == "__main__":
    unittest.main()
