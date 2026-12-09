# -*- coding: utf-8 -*-
"""2026-12-09 代码审查回归锁：积压清理执行器的写库契约与 deadline 闸。

为什么单独建文件：这个执行器会直接写生产 news.db，它的两个行为一旦回退，
代价是「数据被覆盖」或「以为有时限其实没有」。审查中发现并修复：

1) `--deadline` 曾是假闸：用 `ThreadPoolExecutor.map` 会把全部行一次性提交，
   退出 `with` 时 `shutdown(wait=True)` 等整批跑完，deadline 只能决定「要不要
   再来一轮」。现改为有界窗口（`iter_bounded`），到点停止提交。
2) 幂等跳过被算成失败：判定成功但 rowcount=0（该行已被别的进程判过）旧实现
   计入 failed，并发对跑时「失败」数虚高且与 bad 列表不自洽。现单列 skipped。
3) attempt/last_error 记账必须只落失败行，成功行要清空 last_error。

本文件只用临时库，绝不触碰生产 news.db。
"""
import importlib.util
import json
import sqlite3
import time
from pathlib import Path

import pytest

_MOD_PATH = Path(__file__).resolve().parent / "_jev_backfill_parallel.py"


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location("jev_par_under_test", _MOD_PATH)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _db(tmp_path):
    db = sqlite3.connect(str(tmp_path / "news.db"), timeout=10)
    db.execute(
        "CREATE TABLE news(id TEXT PRIMARY KEY, title TEXT, ts TEXT, stocks TEXT, "
        "jev TEXT, model TEXT, judged_at TEXT, attempt INTEGER, last_error TEXT)"
    )
    db.commit()
    return db


def _ins(db, nid, jev=None):
    db.execute("INSERT INTO news(id, title, jev) VALUES(?,?,?)", (nid, "标题", jev))
    db.commit()


# ---------- 写库契约 ----------

def test_write_batch_success_row(mod, tmp_path):
    db = _db(tmp_path)
    _ins(db, "a")
    j = {"bias": "bull", "meter": {"model": "qwen3.5:9b@100805"}}
    w, sk = mod.write_batch(db, [("a", j, None)])
    assert (w, sk) == (1, 0), "成功行必须计写入，不得计跳过"
    jev, model, judged_at, attempt, last_error = db.execute(
        "SELECT jev, model, judged_at, attempt, last_error FROM news WHERE id='a'"
    ).fetchone()
    assert json.loads(jev)["bias"] == "bull"
    assert model == "qwen3.5:9b@100805", "model 列取 meter.model（算力来源可追溯）"
    assert judged_at, "judged_at 必须落库"
    assert attempt == 1
    assert last_error is None, "成功行必须清空 last_error"


def test_write_batch_idempotent_skip_is_not_failure(mod, tmp_path):
    """已判行不得被覆盖，且必须计入 skipped 而不是 failed。"""
    db = _db(tmp_path)
    _ins(db, "b", jev='{"bias":"old"}')
    w, sk = mod.write_batch(db, [("b", {"bias": "new", "meter": {}}, None)])
    assert (w, sk) == (0, 1), "幂等守卫生效时应计跳过（旧实现把这类算成失败）"
    assert json.loads(
        db.execute("SELECT jev FROM news WHERE id='b'").fetchone()[0]
    )["bias"] == "old", "已判行绝不能被二次判定覆盖"


def test_write_batch_failure_marks_attempt(mod, tmp_path):
    db = _db(tmp_path)
    _ins(db, "c")
    w, sk = mod.write_batch(db, [("c", None, "judge returned None(tlen=50)")])
    assert (w, sk) == (0, 0), "失败行既不写也不跳过"
    attempt, last_error = db.execute(
        "SELECT attempt, last_error FROM news WHERE id='c'"
    ).fetchone()
    assert attempt == 1
    assert "judge returned None" in last_error

    # 第二次失败要累加 attempt（用于判断是否毒丸条目）
    mod.write_batch(db, [("c", None, "again")])
    assert db.execute("SELECT attempt FROM news WHERE id='c'").fetchone()[0] == 2


def test_write_batch_last_error_truncated(mod, tmp_path):
    db = _db(tmp_path)
    _ins(db, "d")
    mod.write_batch(db, [("d", None, "x" * 1000)])
    assert len(db.execute("SELECT last_error FROM news WHERE id='d'").fetchone()[0]) <= 300


def test_write_batch_missing_meter_model_is_empty_string(mod, tmp_path):
    db = _db(tmp_path)
    _ins(db, "e")
    mod.write_batch(db, [("e", {"bias": "neutral"}, None)])
    assert db.execute("SELECT model FROM news WHERE id='e'").fetchone()[0] == ""


# ---------- deadline 闸 ----------

def test_iter_bounded_stops_at_deadline(mod):
    """核心回归：deadline 到点必须停止提交，不能把整批跑完再收工。"""
    rows = list(range(300))

    def slow(x):
        time.sleep(0.02)
        return x

    state = {}
    got = []
    t0 = time.time()
    for r in mod.iter_bounded(rows, slow, 2, time.time() + 0.2, state):
        got.append(r)
    elapsed = time.time() - t0

    assert state["deadline_hit"] is True
    assert len(got) < len(rows), "deadline 形同虚设：整批都被提交执行了"
    assert len(got) >= 1
    # window=conc*2=4，最多多跑 4 条；给足余量仍应远小于全量
    assert elapsed < 5, "退出时应只等少量在飞任务，不应等整批"


def test_iter_bounded_runs_all_when_deadline_far(mod):
    rows = list(range(20))
    state = {}
    got = list(mod.iter_bounded(rows, lambda x: x, 3, time.time() + 60, state))
    assert sorted(got) == rows
    assert state["deadline_hit"] is False, "跑完不该标 deadline_hit"


def test_iter_bounded_handles_empty(mod):
    state = {}
    assert list(mod.iter_bounded([], lambda x: x, 2, time.time() + 10, state)) == []
    assert state["deadline_hit"] is False


def test_iter_bounded_conc_one_still_works(mod):
    """conc=1 也要跑全；产出顺序不保证（先完成先产出），按集合比对。"""
    got = list(mod.iter_bounded([1, 2, 3], lambda x: x * 2, 1, time.time() + 10, {}))
    assert sorted(got) == [2, 4, 6]
