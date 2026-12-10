# -*- coding: utf-8 -*-
"""变异测试：注入违规，验收器必须变红。

防「验收器自证及格」。每个变异都独立在**临时库副本**上做，不碰生产 news.db。
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import jev_remote_writeback as W  # noqa: E402
from jev_backup_paths import BAK_REMOTE_WB  # noqa: E402

PY = sys.executable
BACKUP = BAK_REMOTE_WB
DELIVERED = Path(
    r"C:\Users\t\WorkBuddy\2026-11-05-02-38-30\work\jev_remote\delivered")
TMP = ROOT / "tmp"


def _fresh(tmp_path) -> Path:
    p = tmp_path / "mut.db"
    shutil.copy2(BACKUP, p)
    return p


def _run_verify(db: Path) -> tuple[int, str]:
    out = subprocess.run(
        [PY, "-X", "utf8", str(ROOT / "tools" / "jev_remote_writeback_verify.py"),
         "--db", str(db), "--delivered-dir", str(DELIVERED)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    return out.returncode, (out.stdout or "") + (out.stderr or "")


def _apply_to(db: Path, tmp_path) -> None:
    plan = W.build_plan(db_path=db, delivered_dir=DELIVERED)
    res = W.apply_plan(plan, db_path=db, backup_dir=tmp_path / "bak",
                       manifest_path=tmp_path / "m.json")
    assert res.get("ok"), res


def test_baseline_after_apply_is_green(tmp_path):
    db = _fresh(tmp_path)
    _apply_to(db, tmp_path)
    code, out = _run_verify(db)
    assert code == 0, out
    assert "6/6 PASS" in out


def test_mutant_missing_row_must_fail(tmp_path):
    """变异：删掉一条已回写行 → V1/V3 必须变红。"""
    db = _fresh(tmp_path)
    _apply_to(db, tmp_path)
    con = sqlite3.connect(str(db))
    victim = con.execute(
        "SELECT id FROM jev_review_queue WHERE review_type='ai_remote_review' "
        "LIMIT 1").fetchone()[0]
    con.execute("DELETE FROM jev_review_queue WHERE id=?", (victim,))
    con.commit()
    con.close()
    code, out = _run_verify(db)
    assert code == 1, "删除行后验收必须失败\n%s" % out
    assert "FAIL" in out


def test_mutant_wrong_decision_must_fail(tmp_path):
    """变异：把一条 decision 改错 → V3 必须变红。"""
    db = _fresh(tmp_path)
    _apply_to(db, tmp_path)
    con = sqlite3.connect(str(db))
    victim = con.execute(
        "SELECT id FROM jev_review_queue WHERE review_type='ai_remote_review' "
        "AND decision='correct' LIMIT 1").fetchone()[0]
    con.execute("UPDATE jev_review_queue SET decision='wrong' WHERE id=?",
                (victim,))
    con.commit()
    con.close()
    code, out = _run_verify(db)
    assert code == 1, "改错 decision 后验收必须失败\n%s" % out


def test_mutant_strip_reviewer_must_fail(tmp_path):
    """变异：抹掉 reviewer 实名 → V4 必须变红。"""
    db = _fresh(tmp_path)
    _apply_to(db, tmp_path)
    con = sqlite3.connect(str(db))
    con.execute("UPDATE jev_review_queue SET reviewer='N1-AI' WHERE "
                "review_type='ai_remote_review'")
    con.commit()
    con.close()
    code, out = _run_verify(db)
    assert code == 1, "抹掉实名后验收必须失败\n%s" % out


def test_mutant_blank_note_must_fail(tmp_path):
    """变异：note 清空 → V2/V4 必须变红。"""
    db = _fresh(tmp_path)
    _apply_to(db, tmp_path)
    con = sqlite3.connect(str(db))
    con.execute("UPDATE jev_review_queue SET note='' WHERE "
                "review_type='ai_remote_review'")
    con.commit()
    con.close()
    code, out = _run_verify(db)
    assert code == 1, "清空 note 后验收必须失败\n%s" % out


def test_mutant_status_not_resolved_must_fail(tmp_path):
    """变异：把 remote-review 行改回 pending → V2 必须变红。"""
    db = _fresh(tmp_path)
    _apply_to(db, tmp_path)
    con = sqlite3.connect(str(db))
    con.execute("UPDATE jev_review_queue SET status='pending' WHERE "
                "review_type='ai_remote_review'")
    con.commit()
    con.close()
    code, out = _run_verify(db)
    assert code == 1, "状态非 resolved 后验收必须失败\n%s" % out


def test_mutant_mixed_into_ai_first_pass_must_fail(tmp_path):
    """变异：把 remote-review 档偷换成 ai_first_pass → V5/V1 必须变红。"""
    db = _fresh(tmp_path)
    _apply_to(db, tmp_path)
    con = sqlite3.connect(str(db))
    con.execute("UPDATE jev_review_queue SET review_type='ai_first_pass' WHERE "
                "review_type='ai_remote_review'")
    con.commit()
    con.close()
    code, out = _run_verify(db)
    assert code == 1, "档位偷换后验收必须失败\n%s" % out


def test_mutant_extra_row_not_in_delivered_must_fail(tmp_path):
    """变异：凭空多一条 remote-review 行 → V1/V3 必须变红。"""
    db = _fresh(tmp_path)
    _apply_to(db, tmp_path)
    con = sqlite3.connect(str(db))
    con.execute(
        "INSERT INTO jev_review_queue (id,queued_at,status,decision,reviewer,"
        "reviewed_at,note,review_type) VALUES "
        "('ghost:x','2026-12-01','resolved','correct','INTEL0-remote:R1-32B',"
        "'2026-12-10 00:00:00','ai_remote_review:x;model=x;n=1','ai_remote_review')")
    con.commit()
    con.close()
    code, out = _run_verify(db)
    assert code == 1, "凭空多行后验收必须失败\n%s" % out
