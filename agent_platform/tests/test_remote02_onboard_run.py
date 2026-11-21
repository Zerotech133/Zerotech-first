# -*- coding: utf-8 -*-
"""remote02_onboard_run v2 单测：路径归一 / 逐级 mkdir / 回读校验（含防伪造与防挂起语义）。

按铁律：测试中需区分「畸形 vs 合法」的输入用 chr() 码点构造（Write/Edit 通道可能串味）。
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

HERE = Path(__file__).resolve()
REPO = HERE.parents[2]
MOD = REPO / "agent_platform" / "tools" / "remote02_onboard_run.py"
spec = importlib.util.spec_from_file_location("remote02_onboard_run", MOD)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

C = lambda *cps: "".join(chr(c) for c in cps)


# ---------- norm_remote_dir ----------

def test_norm_backslash_and_double_slash():
    assert m.norm_remote_dir("C:\\Users\\t\\VID1") == "C:/Users/t/VID1"
    assert m.norm_remote_dir("C:/a//b///") == "C:/a/b"


def test_norm_rejects_relative():
    with pytest.raises(m.RemotePathError):
        m.norm_remote_dir("relative/path")


def test_norm_rejects_dotdot():
    with pytest.raises(m.RemotePathError):
        m.norm_remote_dir("C:/a/../b")


def test_norm_rejects_injection_chars():
    # 码点构造：双引号/竖线/换行/分号/反引号/星号——任一都须拒绝
    for bad in (C(34), C(124), C(10), C(59), C(96), C(42)):
        with pytest.raises(m.RemotePathError):
            m.norm_remote_dir("C:/a" + bad + "b")
    with pytest.raises(m.RemotePathError):
        m.norm_remote_dir("")


# ---------- ensure_remote_dir ----------

class FakeSFTP:
    def __init__(self, existing=()):
        self.existing = set(existing)
        self.made = []

    def stat(self, p):
        if p in self.existing:
            return True
        raise IOError("no such file")

    def mkdir(self, p):
        self.made.append(p)


def test_ensure_creates_missing_levels():
    s = FakeSFTP()
    m.ensure_remote_dir(s, "C:/Users/t/VID1", _log=lambda *a: None)
    assert s.made == ["C:", "C:/Users", "C:/Users/t", "C:/Users/t/VID1"]


def test_ensure_skips_existing():
    s = FakeSFTP(existing={"C:/Users/t/VID1"})
    m.ensure_remote_dir(s, "C:/Users/t/VID1", _log=lambda *a: None)
    assert s.made == []


# ---------- verify_roundtrip ----------

def _mkitems(tmp: Path, contents: dict):
    items = []
    for name, data in contents.items():
        p = tmp / name
        p.write_bytes(data)
        items.append((p, "C:/remote/" + name))
    return items


def test_roundtrip_all_equal(tmp_path):
    items = _mkitems(tmp_path, {"a.json": b"{}", "b.md": b"# hi"})
    calls = []

    def fetch(remote):
        calls.append(remote)
        return next(s for s, r in items if r == remote).read_bytes()

    ok, detail = m.verify_roundtrip(items, fetch)
    assert ok is True and "2 files" in detail
    assert len(calls) == 2


def test_roundtrip_detects_tamper(tmp_path):
    items = _mkitems(tmp_path, {"a.json": b"original"})

    def fetch(remote):
        return b"tampered"

    ok, detail = m.verify_roundtrip(items, fetch)
    assert ok is False and "hash" in detail


def test_roundtrip_rejects_empty_read(tmp_path):
    items = _mkitems(tmp_path, {"a.json": b"data"})

    def fetch(remote):
        return b""

    ok, detail = m.verify_roundtrip(items, fetch)
    assert ok is False and C(22238, 35835, 20026, 31354) in detail  # 回读为空


def test_roundtrip_wraps_read_error(tmp_path):
    items = _mkitems(tmp_path, {"a.json": b"data"})

    def fetch(remote):
        raise PermissionError("denied")

    ok, detail = m.verify_roundtrip(items, fetch)
    assert ok is False and C(22238, 35835, 22833, 36133) in detail  # 回读失败


def test_roundtrip_rejects_empty_items():
    # 防「没校验就报成功」：空清单必须 FAIL
    ok, detail = m.verify_roundtrip([], lambda r: b"x")
    assert ok is False and C(25298, 32477) in detail  # 拒绝


def test_roundtrip_full_hash_no_truncation(tmp_path):
    # hash 全长 64 位：截断碰撞应被判不一致（构造两个前 16 位相同的不同内容几乎不可行，
    # 故改为断言日志行内 hash 长度为 64）
    items = _mkitems(tmp_path, {"a.json": b"payload"})
    buf = io.StringIO()
    with redirect_stdout(buf):
        ok, _ = m.verify_roundtrip(items, lambda r: b"payload")
    assert ok is True
    hashes = [ln for ln in buf.getvalue().splitlines() if "[HASH]" in ln]
    assert hashes and len(hashes[0].split()[-1]) == 64


# ---------- 常量纪律 ----------

def test_constants_codewise():
    # 退出码/超时按码点构造常量：0/2/3/15
    assert (m.RC_OK, m.RC_ENV, m.RC_GATE, m.SSH_TIMEOUT) == (
        int(C(48)), int(C(50)), int(C(51)), int(C(49, 53)))
    # KIT_FILES 3 + ONBOARDING = 4 件
    assert len(m.KIT_FILES) == 3 and len(m.uploads_of("C:/x")) == 4
