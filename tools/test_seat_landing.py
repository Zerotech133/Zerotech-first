# -*- coding: utf-8 -*-
"""test_seat_landing.py — 全编制落地判据用例（2026-11-25）。

锁住这条教训：**载体判据不全会把活人冤枉成僵尸**。
第一版只按 agent_id.lower() 找 profile 目录，把 A0（profile=tianfeng）、
DATA1（profile=zhangsong）、HOUFENG_PREOPEN（脚本型）等 8 席判成「无载体」；
真源在 hr/<ID>/resume.yaml，读对之后无载体席位是 0。
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import build_console_data as B  # noqa: E402


# ---------------- resume 载体声明 ----------------
def test_resume_meta_reads_profile_alias():
    """A0 的 profile 名叫 tianfeng —— 不是 a0，靠 resume 才认得出来。"""
    m = B.resume_meta("A0")
    assert m["profile"] == "tianfeng", m


def test_resume_meta_reads_carrier_name():
    """HOUFENG_PREOPEN 没有 hermes profile，用 carrier_name 声明脚本型载体。"""
    m = B.resume_meta("HOUFENG_PREOPEN")
    assert m["carrier_type"] == "scheduled_task", m
    assert m["carrier_name"], m


def test_resume_meta_missing_seat_is_empty():
    m = B.resume_meta("NO_SUCH_SEAT_XYZ")
    assert m == {"profile": "", "carrier_type": "", "carrier_name": ""}


def test_declared_profile_compat():
    assert B.declared_profile("DATA1") == "zhangsong"


# ---------------- 载体类型判定 ----------------
def test_carrier_kind_priority():
    # .env 非空最优先：即使有脚本任务也记 profile
    assert B.carrier_kind(True, 5, True) == "profile"
    # 无 env 但有专属脚本任务 → script
    assert B.carrier_kind(False, 2, False) == "script"
    # 目录在但 .env 空 → profile_empty（能看见，拉不起来）
    assert B.carrier_kind(False, 0, True) == "profile_empty"
    # 都没有 → none
    assert B.carrier_kind(False, 0, False) == "none"


def test_env_ready_requires_nonempty_env(tmp_path, monkeypatch):
    prof = "pytest_seat_tmp"
    base = Path(B._home()) / ".hermes" / "profiles"
    d = base / prof
    d.mkdir(parents=True, exist_ok=True)
    try:
        env = d / ".env"
        env.write_text("", encoding="utf-8")
        assert B._env_ready(prof) is False
        env.write_text("DEEPSEEK_API_KEY=x\n", encoding="utf-8")
        assert B._env_ready(prof) is True
        assert B._env_ready("pytest_seat_absent_xyz") is False
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


# ---------------- 真实数据冒烟（不跑 PowerShell） ----------------
def test_resume_profile_seats_are_recognised():
    """resume 里声明了 profile 的席位，目录解析必须命中（别名不再丢）。"""
    for aid, want in (("A0", "tianfeng"), ("DATA1", "zhangsong"),
                      ("AI1", "ai1"), ("DEV1", "dev1")):
        declared = B.declared_profile(aid)
        got = B._resolve_profile(aid, declared)
        assert got == want, (aid, declared, got)
