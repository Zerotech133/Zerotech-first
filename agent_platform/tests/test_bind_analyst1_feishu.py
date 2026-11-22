# -*- coding: utf-8 -*-
"""bind_analyst1_feishu 的单元用例：全部在 tmp_path 内，绝不碰真实 ~/.hermes。

编号类断言用 len() 派生，避免写入通道把数字串味（项目铁律）。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

_spec = importlib.util.spec_from_file_location(
    "bind_analyst1_feishu_under_test",
    str(REPO / "agent_platform/tools/bind_analyst1_feishu.py"))
assert _spec is not None and _spec.loader is not None
bind = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bind)

ONE = len("x")
RC_OK = len([])
RC_EXISTS = len("xx")
RC_MISSING = len("xxx")
RC_WRITE_FAIL = len("xxxx")
RC_DUP = len("xxxxx")
RC_STALE = len("xxxxxx")

REF_VALUES = {
    "FEISHU_APP_ID": "ref-app-id",
    "FEISHU_APP_SECRET": "ref-app-secret",
    "FEISHU_BOT_OPEN_ID": "ref-bot-id",
    "FEISHU_DOMAIN": "ref-domain",
    "FEISHU_CONNECTION_MODE": "ref-mode",
    "FEISHU_ALLOWED_USERS": "ref-users",
    "FEISHU_GROUP_POLICY": "ref-policy",
}
ALL_KEYS = tuple(bind.DEDICATED) + tuple(bind.SHARED)


def _setup(tmp_path, monkeypatch):
    profile = tmp_path / "profiles" / "analyst1"
    profile.mkdir(parents=True)
    ref = tmp_path / "profiles" / "acad1" / ".env"
    ref.parent.mkdir(parents=True)
    ref.write_text(
        "\n".join("%s=%s" % (k, v) for k, v in REF_VALUES.items()) + "\n",
        encoding="utf-8")
    monkeypatch.setattr(bind, "TARGET", profile / ".env")
    monkeypatch.setattr(bind, "REF_ENV", ref)
    for key in ALL_KEYS:
        monkeypatch.delenv(key, raising=False)
    return profile / ".env"


def _write_incomplete_env(target):
    """模拟本轮真实漂移：并行进程创建的 .env 缺三个专属键，身份键为大写。"""
    lines = [
        "# Per-profile secrets - ANALYST1",
        "HERMES_PROFILE_ID=ANALYST1",
        "HERMES_PROFILE_SEAT=ANALYST1",
    ]
    lines += ["%s=%s" % (k, REF_VALUES[k]) for k in bind.SHARED]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _set_new_dedicated(monkeypatch):
    new_values = {k: "analyst1-" + k.lower() for k in bind.DEDICATED}
    for key, value in new_values.items():
        monkeypatch.setenv(key, value)
    return new_values


def test_dry_run_missing_dedicated_keys_does_not_write(tmp_path, monkeypatch, capsys):
    target = _setup(tmp_path, monkeypatch)
    rc = bind.main([])
    assert rc == RC_MISSING
    assert not target.exists()
    assert "未写入任何文件" in capsys.readouterr().out


def test_reusing_reference_bot_is_rejected(tmp_path, monkeypatch, capsys):
    target = _setup(tmp_path, monkeypatch)
    for key in bind.DEDICATED:
        monkeypatch.setenv(key, REF_VALUES[key])
    rc = bind.main(["--apply"])
    assert rc == RC_DUP
    assert not target.exists()
    assert "复用他人 bot" in capsys.readouterr().out


def test_apply_creates_env_and_is_idempotent(tmp_path, monkeypatch, capsys):
    target = _setup(tmp_path, monkeypatch)
    new_values = _set_new_dedicated(monkeypatch)

    assert bind.main(["--apply"]) == RC_OK
    assert target.is_file()
    written = bind._parse_env(target)
    assert set(written) == set(ALL_KEYS) | set(bind.IDENTITY)
    for key, value in new_values.items():
        assert written[key] == value
    for key in bind.SHARED:
        assert written[key] == REF_VALUES[key]
    assert written["HERMES_PROFILE_ID"] == bind.PROFILE
    assert written["HERMES_PROFILE_SEAT"] == bind.IDENTITY["HERMES_PROFILE_SEAT"]

    out = capsys.readouterr().out
    assert all(value not in out for value in new_values.values())
    assert all(value not in out for value in REF_VALUES.values())

    # 幂等：键齐备后再跑不改动文件
    before = target.read_bytes()
    assert bind.main(["--apply"]) == RC_OK
    assert "ALREADY_COMPLETE" in capsys.readouterr().out
    assert target.read_bytes() == before

    # 逃生口：--strict-create 恢复「已存在即拒绝」的旧行为
    assert bind.main(["--strict-create", "--apply"]) == RC_EXISTS


def test_complete_appends_only_missing_keys_and_preserves_existing(tmp_path, monkeypatch, capsys):
    target = _setup(tmp_path, monkeypatch)
    _write_incomplete_env(target)
    original = target.read_bytes()
    original_parsed = bind._parse_env(target)
    new_values = _set_new_dedicated(monkeypatch)

    # dry-run 只报将补哪些键，不改文件
    assert bind.main([]) == RC_OK
    dry = capsys.readouterr().out
    assert "MODE COMPLETE" in dry
    assert "DRY-RUN" in dry
    assert target.read_bytes() == original
    assert all(key in dry for key in bind.DEDICATED)

    assert bind.main(["--apply"]) == RC_OK
    out = capsys.readouterr().out
    assert "APPEND_OK True" in out
    after_text = target.read_text(encoding="utf-8")
    assert after_text.startswith("# Per-profile secrets - ANALYST1")
    written = bind._parse_env(target)

    # 既有行一个都不许改（含大写身份键与共用键）
    assert all(written.get(k) == v for k, v in original_parsed.items())
    assert written["HERMES_PROFILE_ID"] == "ANALYST1"
    assert written["HERMES_PROFILE_SEAT"] == "ANALYST1"
    for key in bind.SHARED:
        assert written[key] == REF_VALUES[key]
    for key, value in new_values.items():
        assert written[key] == value
    assert all(value not in out for value in new_values.values())
    assert all(value not in out for value in REF_VALUES.values())

    # 再跑一次：无新增、字节不变
    settled = target.read_bytes()
    assert bind.main(["--apply"]) == RC_OK
    assert "ALREADY_COMPLETE" in capsys.readouterr().out
    assert target.read_bytes() == settled


def test_complete_refuses_write_when_file_changed_concurrently(tmp_path, monkeypatch):
    target = _setup(tmp_path, monkeypatch)
    _write_incomplete_env(target)
    original = target.read_bytes()
    _set_new_dedicated(monkeypatch)

    calls = {"seen": []}

    def stale_fingerprint(path):
        st = path.stat()
        calls["seen"].append(path)
        offset = len([]) if len(calls["seen"]) == ONE else ONE
        return (st.st_size, st.st_mtime_ns + offset)

    monkeypatch.setattr(bind, "_fingerprint", stale_fingerprint)
    assert bind.main(["--apply"]) == RC_STALE
    assert target.read_bytes() == original


def test_complete_rejects_existing_env_that_reuses_reference_bot(tmp_path, monkeypatch, capsys):
    target = _setup(tmp_path, monkeypatch)
    lines = ["# Per-profile secrets - ANALYST1",
             "HERMES_PROFILE_ID=ANALYST1",
             "HERMES_PROFILE_SEAT=ANALYST1"]
    lines += ["%s=%s" % (k, REF_VALUES[k]) for k in ALL_KEYS]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    original = target.read_bytes()

    assert bind.main(["--apply"]) == RC_DUP
    assert "复用他人 bot" in capsys.readouterr().out
    assert target.read_bytes() == original
