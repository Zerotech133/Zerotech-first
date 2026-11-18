# -*- coding: utf-8 -*-
"""run_jev_remote_daily 驱动测试：锁语义 + 全链路集成（本地桩服务器）。"""

import json
import os
import sqlite3
import sys
import time
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import run_jev_remote_daily as D     # noqa: E402

VALID = {
    "bias": "bull", "conf": 0.9, "scope": "cn",
    "event_type": "earnings", "impact": "medium",
    "companies": ["301513"], "reason": "业绩预增直接利好",
    "horizon": "days",
    "prob": {"bull": 0.7, "bear": 0.1, "neutral": 0.2},
}


# ---------- 锁语义 ----------

def test_lock_fresh_refuse_and_release(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "LOCK", str(tmp_path / "l.lock"))
    monkeypatch.setattr(D, "DATA", str(tmp_path))
    assert D.acquire_lock() is True
    assert D.acquire_lock() is False           # 前轮存活 → 让路
    D.release_lock()
    assert D.acquire_lock() is True            # 释放后可再抢


def test_lock_stale_steal(tmp_path, monkeypatch):
    lp = tmp_path / "l.lock"
    monkeypatch.setattr(D, "LOCK", str(lp))
    monkeypatch.setattr(D, "DATA", str(tmp_path))
    lp.write_text("999", encoding="utf-8")
    old = time.time() - (D.LOCK_STALE_S + 3600)
    os.utime(lp, (old, old))
    assert D.acquire_lock() is True            # 锁龄>24h → 抢占


def test_dead_pid_fresh_lock_steal(tmp_path, monkeypatch):
    # 判例回归：前轮 mid-chain 死亡留下「锁龄<24h 但进程已死」→ 必须抢占，
    # 否则次日触发误让路跳空一整天（2026-11-18 16:26 轮实证）。
    import subprocess
    p = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"])
    p.terminate()
    p.wait(timeout=10)
    assert D._pid_alive(p.pid) is False
    lp = tmp_path / "l.lock"
    monkeypatch.setattr(D, "LOCK", str(lp))
    monkeypatch.setattr(D, "DATA", str(tmp_path))
    lp.write_text(str(p.pid), encoding="utf-8")   # 锁龄新鲜（刚写）
    assert D.acquire_lock() is True            # 进程已死 → 抢占


def test_newest_orders_by_name_stamp(tmp_path):
    a = tmp_path / "export_20261118_120000.jsonl"
    b = tmp_path / "export_20261118_130000.jsonl"
    a.write_text("a", encoding="utf-8")
    b.write_text("b", encoding="utf-8")
    assert D.newest(str(tmp_path / "export_*.jsonl")) == str(b)


# ---------- 全链路集成（本地桩服务器，零触外网） ----------

class _StubHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        self.rfile.read(n)
        body = json.dumps({
            "choices": [{"message": {"content": json.dumps(VALID)}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 50,
                      "total_tokens": 60},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):     # 静音
        pass


@pytest.fixture()
def stub_api():
    srv = HTTPServer(("127.0.0.1", 0), _StubHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield "http://127.0.0.1:%d/v1/chat/completions" % srv.server_address[1]
    srv.shutdown()


def make_db(tmp_path):
    db = str(tmp_path / "news.db")
    con = sqlite3.connect(db)
    con.execute(
        "create table news (id text primary key, source text, ts text,"
        " title text, content text, created_at text, stocks text,"
        " origin_kind text, jev text, model text, judged_at text)")
    con.execute(
        "create table runs (id integer primary key autoincrement,"
        " kind text, ts text, ok integer, new_count integer,"
        " push_count integer, detail text)")
    for rid, title, stocks in (
            ("r1", "甲公司业绩预增", '["301513.SZ"]'),
            ("r2", "乙公司获大额订单", '["600887.SH"]')):
        con.execute("insert into news (id, source, ts, title, stocks)"
                    " values (?,?,?,?,?)", (rid, "aknews",
                                            "2026-11-18 08:00:00",
                                            title, stocks))
    con.commit()
    con.close()
    return db


def test_chain_end_to_end(tmp_path, monkeypatch, stub_api, capsys):
    # 判例：pytest fd 级捕获把 std 句柄换成不可复制对象，在本机
    # （双大小写代理环境变量共存）下子进程创建即 WinError 50——
    # 链测试体内必须局部禁捕获（capsys.disabled），否则假失败。
    with capsys.disabled():
        db = make_db(tmp_path)
        monkeypatch.setattr(D, "DATA", str(tmp_path))
        monkeypatch.setattr(D, "LOCK", str(tmp_path / "l.lock"))
        rc, summary = D.run_chain(db, api=stub_api)
        assert rc == 0, summary
        assert summary["stage"] == "all"
        con = sqlite3.connect(db)
        n = con.execute("select count(*) from news where jev is not null"
                        " and model='qwen2.5-7b-instruct'").fetchone()[0]
        runs = con.execute("select kind, new_count from runs order by rowid"
                           ).fetchall()
        con.close()
    assert n == 2                              # 两行全判读回填
    assert runs[0][0] == "jev_export_judge" and runs[0][1] == 2
    assert runs[-1][0] == "jev_backfill" and runs[-1][1] == 2


def test_chain_noop_when_no_pending(tmp_path, monkeypatch, capsys):
    # 同上判例：链测试体内局部禁捕获，防坏环境下 WinError 50 假失败。
    with capsys.disabled():
        db = make_db(tmp_path)
        con = sqlite3.connect(db)
        con.execute("update news set jev='{}'")    # 全部已判读
        con.commit()
        con.close()
        monkeypatch.setattr(D, "DATA", str(tmp_path))
        monkeypatch.setattr(D, "LOCK", str(tmp_path / "l.lock"))
        rc, summary = D.run_chain(db)
        assert rc == 0 and summary.get("noop") is True
