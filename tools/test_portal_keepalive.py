# -*- coding: utf-8 -*-
"""门户族保活脚本测试（2026-11-16 WO-PORTAL-KEEPALIVE）。

只测纯函数与错误路径，不真起服务、不碰生产端口。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def _load():
    path = REPO / "tools" / "portal_keepalive.py"
    spec = importlib.util.spec_from_file_location("portal_keepalive_t", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ka = _load()


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_log(tmp_path, monkeypatch):
    """测试不写生产日志 logs/portal_keepalive.log（2026-11-16 修：曾污染）。"""
    monkeypatch.setattr(ka, "LOG", tmp_path / "keepalive.log")


def test_listening_false_on_closed_port():
    # 高位端口既没监听也不该抛错
    assert ka.listening(59631) is False


def test_listening_true_on_live_port():
    import socket

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        assert ka.listening(port) is True
    finally:
        srv.close()


def test_http_probe_none_on_unreachable():
    status, err = ka.http_probe("http://127.0.0.1:59632/health", timeout=0.5)
    assert status is None and err


def test_http_probe_none_when_url_empty():
    assert ka.http_probe(None) == (None, "")


def test_owner_pid_returns_none_or_int():
    pid = ka.owner_pid(59633)
    assert pid is None or isinstance(pid, int)


def test_dry_run_reports_would_start_for_existing_script(tmp_path):
    """脚本存在时 dry-run 只报「将会启动」，不真起进程。"""
    fake = tmp_path / "fake_service.py"
    fake.write_text("raise SystemExit(0)\n", encoding="utf-8")
    svc = {"name": "fake", "port": 59634, "script": "fake_service.py",
           "workdir": tmp_path, "health": None, "critical": False}
    row = ka.check_one(svc, sys.executable, dry_run=True)
    assert row["action"] == "dry_run_would_start"
    assert row["ok"] is True
    assert row["would_start"].endswith("fake_service.py")
    assert ka.listening(59634) is False  # 没真起


def test_dry_run_missing_script_is_visible(tmp_path):
    """脚本缺失时 dry-run 也如实报错，不假装会成功。"""
    svc = {"name": "ghost", "port": 59635, "script": "no_such_service.py",
           "workdir": tmp_path, "health": None, "critical": False}
    row = ka.check_one(svc, sys.executable, dry_run=True)
    assert row["action"] == "start_failed"
    assert row["ok"] is False
    assert "script_missing" in row["error"]


def test_start_failure_is_visible(tmp_path):
    svc = {"name": "ghost2", "port": 59636, "script": "no_such_service.py",
           "workdir": tmp_path, "health": None, "critical": False}
    row = ka.check_one(svc, sys.executable, dry_run=False)
    assert row["action"] == "start_failed"
    assert row["ok"] is False
    assert "script_missing" in row["error"]


def test_services_table_shape():
    ports = {s["port"] for s in ka.SERVICES}
    assert {8091, 8098, 8789} <= ports
    for svc in ka.SERVICES:
        assert svc["script"].endswith(".py")
        assert svc["workdir"].is_dir()


# --- 2026-12-14 t109：通用回测授权根必须随「守护拉起」持久生效 ----------------
def test_portal_api_declares_snapshot_root():
    """8091 必须声明通用回测授权根，且是**父目录**（root/snapshot_id 才能解析）。"""
    svc = [s for s in ka.SERVICES if s["port"] == 8091][0]
    env = svc.get("env") or {}
    assert "GENERAL_BT_SNAPSHOT_ROOT" in env, "8091 未声明快照根，重启后通用回测会整段 400"
    assert env["GENERAL_BT_SNAPSHOT_ROOT"] == str(ka.SNAPSHOT_ROOT)
    assert ka.SNAPSHOT_ROOT.name == "snapshots", "必须是父目录，不能是单个快照目录"
    assert ka.SNAPSHOT_ROOT.is_dir(), "授权根目录必须真实存在"


def test_child_env_inherits_and_overrides(monkeypatch):
    monkeypatch.setenv("GENERAL_BT_SNAPSHOT_ROOT", "C:\\wrong")
    monkeypatch.setenv("PATH", "keep-me")
    env = ka.child_env({"env": {"GENERAL_BT_SNAPSHOT_ROOT": "C:\\right"}})
    assert env["GENERAL_BT_SNAPSHOT_ROOT"] == "C:\\right", "专属 env 必须覆盖继承值"
    assert env["PATH"] == "keep-me", "其余环境必须继承，不能清空"


def test_start_service_really_injects_env(tmp_path, monkeypatch):
    """真起一个子进程，读它自己的环境 —— 证明注入不是「写了没生效」。"""
    import json
    import time

    monkeypatch.setattr(ka, "REPO", tmp_path)          # 日志兜进 tmp
    (tmp_path / "logs").mkdir()
    (tmp_path / "probe_env.py").write_text(
        "import json, os, pathlib\n"
        "p = pathlib.Path(__file__).with_name('env_dump.json')\n"
        "p.write_text(json.dumps({k: v for k, v in os.environ.items()"
        " if k.startswith('GENERAL_BT')}, ensure_ascii=False), encoding='utf-8')\n",
        encoding="utf-8")
    want = str(tmp_path / "snap")
    svc = {"name": "probe", "port": 59637, "script": "probe_env.py",
           "workdir": tmp_path, "health": None, "critical": False,
           "env": {"GENERAL_BT_SNAPSHOT_ROOT": want}}
    res = ka.start_service(svc, sys.executable, dry_run=False)
    assert res["started"] is True and res["env"]["GENERAL_BT_SNAPSHOT_ROOT"]["value"] == want
    dump = tmp_path / "env_dump.json"
    for _ in range(150):                                # 最多 15s
        if dump.exists() and dump.stat().st_size:
            break
        time.sleep(0.1)
    assert dump.exists(), "子进程没写出环境快照（可能没被拉起来）"
    got = json.loads(dump.read_text(encoding="utf-8"))
    assert got.get("GENERAL_BT_SNAPSHOT_ROOT") == want, (
        "被拉起的进程没拿到授权根：%r" % (got,))


# ── t126：门2 证据载体 --out ─────────────────────────────────────────────
def test_status_out_writes_parseable_evidence(tmp_path):
    """判据 1：--status --json --out → 文件生成、可解析、含快照根 exists=true。"""
    import json as _json
    out = tmp_path / "ev" / "keepalive_status.json"
    rc = ka.main(["--status", "--json", "--out", str(out)])
    assert rc == 0
    assert out.exists(), "证据文件必须真的落盘"
    doc = _json.loads(out.read_text(encoding="utf-8"))
    assert doc["schema"] == "portal_keepalive_status/v1"
    rows = doc["services"]
    hits = [r for r in rows if "GENERAL_BT_SNAPSHOT_ROOT" in (r.get("env_required") or {})]
    assert hits, "没有任何服务声明 GENERAL_BT_SNAPSHOT_ROOT"
    assert rows[0]["name"] == "portal-api", "portal-api 必须是 services[0]"
    ent = rows[0]["env_required"]["GENERAL_BT_SNAPSHOT_ROOT"]
    assert ent["exists"] is True, ent
    assert str(ent["value"]).endswith("snapshots"), ent   # 卡片口径 services[0].env_required.GENERAL_BT_SNAPSHOT_ROOT.exists


def test_status_without_out_prints_only(tmp_path):
    """判据 2：不传 --out → 只打印，不产生任何文件。"""
    before = set(p.name for p in tmp_path.rglob("*"))
    rc = ka.main(["--status", "--json"])
    after = set(p.name for p in tmp_path.rglob("*"))
    assert rc == 0
    assert before == after, "不传 --out 不该写文件：%s" % (after - before)


def test_status_out_unwritable_path_fails_loudly(tmp_path, capsys):
    """判据 3：--out 指向不可写路径 → 非 0 退出且给出原因，不许静默成功。"""
    blocker = tmp_path / "afile"
    blocker.write_text("x", encoding="utf-8")
    bad = blocker / "sub" / "keepalive_status.json"   # 父级是文件 ⇒ 建目录必失败
    rc = ka.main(["--status", "--json", "--out", str(bad)])
    assert rc != 0, "不可写路径必须非 0 退出"
    err = capsys.readouterr().err
    assert "dump_evidence failed" in err, err