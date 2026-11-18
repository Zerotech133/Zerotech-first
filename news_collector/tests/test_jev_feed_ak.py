# -*- coding: utf-8 -*-
"""jev_feed_ak 接入适配器回归测试（2026-11-18 判例锁定）。

覆盖：幂等重跑、水位截断推进、脏码 fail-loud、后缀映射、
pushed/jev 约定（pushed=0 + jev NULL 留给 JevNight）。
"""

import json
import os
import sqlite3
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import jev_feed_ak as F


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """临时 news.db（真实 schema）+ 两源临时目录。"""
    db = str(tmp_path / "news.db")
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE news (
            id TEXT PRIMARY KEY, source TEXT, ts TEXT, title TEXT, content TEXT,
            hit INTEGER DEFAULT 0, pushed INTEGER DEFAULT 0, digested INTEGER DEFAULT 0,
            created_at TEXT, stocks TEXT, jev TEXT, model TEXT, judged_at TEXT,
            attempt INTEGER NOT NULL DEFAULT 0, last_error TEXT, origin_kind TEXT,
            origin_fp TEXT, repost_of TEXT, lag_min INTEGER, origin_ev TEXT, tag_conf TEXT);
        CREATE TABLE runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, ts TEXT,
            ok INTEGER, new_count INTEGER, push_count INTEGER, detail TEXT);
        """)
    con.commit()
    con.close()
    ak = tmp_path / "aknews"
    rs = tmp_path / "research"
    ak.mkdir()
    rs.mkdir()
    monkeypatch.setattr(F, "DB", db)
    monkeypatch.setattr(F, "AKNEWS_DIR", str(ak))
    monkeypatch.setattr(F, "RESEARCH_DIR", str(rs))
    return {"db": db, "ak": ak, "rs": rs}


def _write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def _news_rows(db):
    con = sqlite3.connect(db)
    try:
        return con.execute("select id, source, ts, title, content, stocks, "
                           "pushed, jev, origin_kind from news order by ts, id").fetchall()
    finally:
        con.close()


def test_suffix_mapping():
    assert F.suffix_of("600519") == ".SH"
    assert F.suffix_of("002737") == ".SZ"
    assert F.suffix_of("300804") == ".SZ"
    assert F.suffix_of("920599") == ".BJ"
    assert F.suffix_of("832000") == ".BJ"


def test_norm_ts_date_and_datetime():
    assert F.norm_ts("2024-06-24") == "2024-06-24 00:00:00"
    assert F.norm_ts("2026-10-30 10:18:36") == "2026-10-30 10:18:36"
    assert F.norm_ts("2026-10-30 10:18") == "2026-10-30 10:18:00"
    assert F.norm_ts("bad") is None
    assert F.norm_ts("") is None


def test_round_insert_and_conventions(env):
    _write_jsonl(os.path.join(env["ak"], "002737.jsonl"), [
        {"ts": "2026-10-30 10:18:36", "title": "标题A", "content": "正文",
         "source": "界面新闻", "url": "http://x/1"}])
    _write_jsonl(os.path.join(env["rs"], "600519.jsonl"), [
        {"ts": "2024-06-24", "title": "研报T", "org": "西南证券",
         "rating": "买入", "pdf": "https://pdf/x"}])
    rc, d = F.run_round(F.DB, cap=100)
    assert rc == 0
    rows = _news_rows(F.DB)
    assert len(rows) == 2
    by_src = {r[1]: r for r in rows}
    ak = by_src["aknews"]
    assert ak[2] == "2026-10-30 10:18:36"
    assert json.loads(ak[5]) == ["002737.SZ"]     # 后缀入库
    assert ak[6] == 0 and ak[7] is None            # pushed=0 / jev NULL→JevNight
    assert ak[8] == "akshare_aknews"
    rs = by_src["research"]
    assert rs[2] == "2024-06-24 00:00:00"
    assert json.loads(rs[5]) == ["600519.SH"]
    assert "研报：西南证券（买入）" in rs[4]       # org/rating 在 content 列
    # 水位已推进到各源最大 ts
    assert d["wm"]["aknews"] == "2026-10-30 10:18:36"
    assert d["wm"]["research"] == "2024-06-24 00:00:00"


def test_idempotent_rerun(env):
    _write_jsonl(os.path.join(env["ak"], "002737.jsonl"), [
        {"ts": "2026-10-30 10:18:36", "title": "标题A", "content": "c",
         "url": "http://x/1"}])
    F.run_round(F.DB, cap=100)
    rc, d = F.run_round(F.DB, cap=100)     # 重跑：水位重叠窗口内全为已存在
    assert rc == 0
    assert d["src"]["aknews"]["inserted"] == 0
    assert len(_news_rows(F.DB)) == 1      # 无重复


def test_truncated_watermark_advances_not_skips(env):
    """cap 截断：水位=最后已处理行，不跳过未处理区间。"""
    rows = [{"ts": "2026-11-%02d 08:00:00" % d, "title": "t%d" % d,
             "content": "c", "url": "http://x/%d" % d}
            for d in range(1, 6)]          # 5 行不同日期
    _write_jsonl(os.path.join(env["ak"], "002737.jsonl"), rows)
    rc, d = F.run_round(F.DB, cap=2)
    assert rc == 0 and d["src"]["aknews"]["truncated"] is True
    assert d["wm"]["aknews"] == "2026-11-02 08:00:00"   # 升序前 2 行的末行
    assert d["src"]["aknews"]["inserted"] == 2
    # 续跑：剩余 3 行全部进库
    rc, d = F.run_round(F.DB, cap=100)
    assert d["src"]["aknews"]["inserted"] == 3
    assert len(_news_rows(F.DB)) == 5


def test_missing_dir_fails_loud(env, tmp_path):
    """源目录缺失 → runs.ok=0 + rc=1（失败可见，不冒充成功）。"""
    import shutil
    shutil.rmtree(env["ak"])
    rc, d = F.run_round(F.DB, cap=100)
    assert rc == 1
    assert any(e["source"] == "aknews" for e in d["errors"])
    con = sqlite3.connect(F.DB)
    ok = con.execute("select ok from runs where kind=? order by id desc limit 1",
                     (F.FEED_KIND,)).fetchone()[0]
    con.close()
    assert ok == 0


def test_dirty_rows_over_tolerance_fail(env):
    """坏行超 5% → rc=1（fail-loud，不静默吞）。"""
    good = [{"ts": "2026-11-01 08:00:00", "title": "t", "content": "c",
             "url": "http://x/1"}]
    bad = [{"ts": "oops", "title": "x"}] * 3     # 3 坏 1 好 → 75% > 5%
    _write_jsonl(os.path.join(env["ak"], "002737.jsonl"), good + bad)
    rc, d = F.run_round(F.DB, cap=100)
    assert rc == 1
    assert any("bad rows" in e.get("error", "") for e in d["errors"])


def test_dirty_code_file_counted_bad(env):
    """文件名非 6 位码 → 计坏行（不进库）。"""
    _write_jsonl(os.path.join(env["ak"], "abc123.jsonl"),
                 [{"ts": "2026-11-01 08:00:00", "title": "t"}])
    rc, d = F.run_round(F.DB, cap=100)
    assert rc == 0                                # 仅 1 坏 0 好 → 100%? 见下
    assert d["src"]["aknews"]["bad"] == 1
    assert d["src"]["aknews"]["candidates"] == 0


def test_dryrun_writes_nothing(env):
    _write_jsonl(os.path.join(env["ak"], "002737.jsonl"), [
        {"ts": "2026-11-01 08:00:00", "title": "t", "url": "u"}])
    rc, d = F.run_round(F.DB, 100, True)
    assert rc == 0
    assert d["src"]["aknews"]["would_insert"] == 1
    assert len(_news_rows(F.DB)) == 0             # dryrun 零写入


def test_backlog_old_ts_must_be_ingested(env):
    """回归（判例 2026-11-18）：目录型回补源 append 的行天然带历史 ts，
    不得被信息水位挡掉——id 新即入库，无论 ts 多旧。"""
    # 预置：库中已有一行"新"ts（模拟昨日已入库的高水位）
    con = sqlite3.connect(F.DB)
    con.execute("insert into news(id, source, ts, title, content, created_at,"
                " stocks, origin_kind) values (?,?,?,?,?,?,?,?)",
                ("ak:aknews:seed00000001", "aknews", "2026-11-17 02:25:37",
                 "seed", "", "2026-11-18 02:23:00", '["002737.SZ"]',
                 "akshare_aknews"))
    con.commit()
    con.close()
    _write_jsonl(os.path.join(env["ak"], "002737.jsonl"), [
        {"ts": "2026-11-15 09:00:00", "title": "旧闻一", "url": "u1"},
        {"ts": "2026-11-14 09:00:00", "title": "旧闻二", "url": "u2"}])
    rc, d = F.run_round(F.DB, cap=100)
    assert rc == 0
    assert d["src"]["aknews"]["inserted"] == 2    # 旧 ts 回补必须入库
    assert d["src"]["aknews"]["candidates"] == 2
    titles = [r[3] for r in _news_rows(F.DB)]
    assert "旧闻一" in titles and "旧闻二" in titles


def test_id_dedupe_skips_db_rows_regardless_of_ts(env):
    """id 已在盘中 → 一律去重（ts 不同也不重插）；候选数只含真新行。"""
    _write_jsonl(os.path.join(env["ak"], "002737.jsonl"), [
        {"ts": "2026-10-30 10:18:36", "title": "标题A", "url": "http://x/1"}])
    F.run_round(F.DB, cap=100)
    # 同 id 行（title/url 同 → md5 同），即便 ts 变化也必须被去重
    _write_jsonl(os.path.join(env["ak"], "002737.jsonl"), [
        {"ts": "2026-11-01 10:18:36", "title": "标题A", "url": "http://x/1"},
        {"ts": "2026-11-01 12:00:00", "title": "新行", "url": "http://x/2"}])
    rc, d = F.run_round(F.DB, cap=100)
    assert rc == 0
    assert d["src"]["aknews"]["candidates"] == 1  # id 反查已剔除旧行
    assert d["src"]["aknews"]["inserted"] == 1
    assert len(_news_rows(F.DB)) == 2
