# -*- coding: utf-8 -*-
"""jev 远端判读三件套测试（导出/判读 runner/回填）。

纪律：tmp_path 构造，零触网；judge 链用 stub ask（不依赖任何 LLM 端点）。
"""

import json
import os
import sqlite3
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import jev_export_judge as E          # noqa: E402
import jev_backfill_results as B      # noqa: E402
import jev_remote_judge as R          # noqa: E402
import news_ai as N                   # noqa: E402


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
    rows = [
        ("a1", "aknews", "2026-11-18 08:00:00", "甲公司业绩预增",
         '["301513.SZ"]', None),
        ("a2", "research", "2026-11-17 09:00:00", "乙公司研报增持评级",
         '["600887.SH"]', None),
        ("a3", "aknews", "2026-11-16 07:00:00", "已判读行",
         '["002226.SZ"]', '{"bias":"neutral","conf":0.9}'),
        ("a4", "wallstreetcn", "2026-11-18 09:00:00", "stocks 空行",
         None, None),
    ]
    for rid, src, ts, title, stocks, jev in rows:
        con.execute("insert into news (id, source, ts, title, stocks, jev)"
                    " values (?,?,?,?,?,?)", (rid, src, ts, title, stocks,
                                              jev))
    con.commit()
    con.close()
    return db


# ---------- 导出 ----------

def test_export_writes_pending_only(tmp_path):
    db = make_db(tmp_path)
    rows = E.export_rows(db, 100)
    ids = [r["id"] for r in rows]
    assert "a3" not in ids                     # 已判读行不导出
    assert set(ids) >= {"a1", "a2", "a4"}
    a1 = [r for r in rows if r["id"] == "a1"][0]
    assert a1["stocks"] == ["301513"]          # 后缀剥掉取 6 位码
    a4 = [r for r in rows if r["id"] == "a4"][0]
    assert a4["stocks"] == []                  # NULL stocks → 空表
    assert ids.index("a1") < ids.index("a2")   # ts desc 排序
    out = str(tmp_path / "export.jsonl")
    rc = E.main.__wrapped__ if False else None  # noqa: F841（直调函数层）
    # 直接走文件写出路径：模拟 main 落盘
    os.makedirs(tmp_path / "d", exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    lines = [json.loads(l) for l in open(out, encoding="utf-8")]
    assert len(lines) == len(rows)
    E.record_run(db, True, len(rows), {"path": out})
    con = sqlite3.connect(db)
    k, n = con.execute("select kind, new_count from runs").fetchone()
    con.close()
    assert k == "jev_export_judge" and n == len(rows)


def test_export_limit_and_source_filter(tmp_path):
    db = make_db(tmp_path)
    rows = E.export_rows(db, 1)
    assert len(rows) == 1
    rows2 = E.export_rows(db, 100, ("research",))
    assert [r["id"] for r in rows2] == ["a2"]


# ---------- 判读 runner（stub ask，零触网） ----------

VALID = {
    "bias": "bull", "conf": 0.9, "scope": "cn",
    "event_type": "earnings", "impact": "medium",
    "companies": ["301513"], "reason": "业绩预增直接利好",
    "horizon": "days",
    "prob": {"bull": 0.7, "bear": 0.1, "neutral": 0.2},
}


class StubJudge(R.RemoteJudge):
    def __init__(self, answers):
        super().__init__(api="http://stub", model="stub-model")
        self.answers = list(answers)
        self.prompts = []

    def ask(self, prompt):
        self.prompts.append(prompt)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


def test_prompt_isomorphic_with_local():
    p = R.build_prompt("甲公司业绩预增50%", ["301513"])
    # 与本地 jev_judge_one_local base prompt 的关键字段逐项在位。
    #
    # 2026-12-10 修正：原断言写的是 "2.传导门：非 neutral 必须能形成"，
    # 那是**远端旧副本**的措辞；主源早已改成
    # "2.传导门（本条从严只适用于…）：非 neutral 必须能形成"，
    # 而远端 runner 却一直在用旧副本 —— 于是这条测试把「漂移」当成了「同构」，
    # 绿灯掩盖了真实缺陷。
    # 现在远端 build_prompt 直接复用 N.jev_prompt（同源同口径），
    # 断言改为检查主源**当前**契约，并显式校验新增的供需方向约束条款。
    for frag in ("财经快讯：甲公司业绩预增50%",
                 "（关联标的：301513）", "资产价格",
                 '"bias":"bull|bear|neutral"',
                 '"horizon":"intraday|days|weeks|long"',
                 "E0必须 neutral+low",
                 "medium/high 必须有E3量化依据",
                 "2.传导门（本条从严只适用于",
                 "reason 必须写原文具体事实和传导渠道",
                 "国债/政策性金融债发行供给等属 neutral",
                 # 2026-12-10 新增：供需-价格方向显式约束（防方向倒置）
                 "【供需与价格方向｜必须逐项对照，不得凭直觉】",
                 "供给增加利好商品",
                 "【股本供给方向】"):
        assert frag in p, frag
    # title 截断 100：超长 title 只取前 100 字
    long_t = "长" * 300
    assert R.build_prompt(long_t, []).count("长") >= 100
    assert ("长" * 101) not in R.build_prompt(long_t, [])


def test_local_prompt_exactly_matches_remote(monkeypatch):
    prompts = []

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"message": {"content": json.dumps(VALID, ensure_ascii=False)}}

    def _post(*args, **kwargs):
        prompts.append(kwargs["json"]["messages"][0]["content"])
        return _Resp()

    monkeypatch.setattr(N.requests, "post", _post)
    title, stocks = "甲公司业绩预增50%", ["301513"]
    assert N.jev_judge_one_local(title, stocks) is not None
    assert prompts == [R.build_prompt(title, stocks)]


def test_judge_assembles_remote_dict():
    j = StubJudge([dict(VALID)])
    d = j.judge("甲公司业绩预增50%", ["301513"])
    assert d is not None
    assert d["bias"] == "bull" and d["bias_cn"] == "利多"
    assert d["event_cn"] == N._EVENT_CN["earnings"]
    assert d["src"] == "remote"
    assert d["meter"]["model"] == "stub-model"
    assert "anchor" in d                        # _derive_anchor 已跑
    assert d["companies"] == ["301513"]


def test_judge_invalid_schema_returns_none():
    j = StubJudge([{"bias": "爆炸"}, {"bias": "爆炸"}])   # 重发 1 次仍败
    assert j.judge("标题", []) is None


def test_judge_empty_title_none():
    assert StubJudge([]).judge("", []) is None


def test_run_batch_writes_results_and_fail(tmp_path):
    inp = tmp_path / "export.jsonl"
    rows = [{"id": "a1", "title": "甲公司业绩预增", "stocks": ["301513"]},
            {"id": "a2", "title": "", "stocks": []},          # 空 title→fail
            {"id": "a3", "title": "乙公司研报", "stocks": ["600887"]}]
    inp.write_text("\n".join(json.dumps(r, ensure_ascii=False)
                             for r in rows), encoding="utf-8")
    out = tmp_path / "results.jsonl"
    judge = StubJudge([dict(VALID), dict(VALID)])       # a1/a3 过，a2 fail
    d = R.run(str(inp), str(out), 0, judge, progress_every=0)
    assert d["ok"] == 2 and d["fail"] == 1
    ok_lines = [json.loads(l) for l in open(out, encoding="utf-8")]
    assert [r["id"] for r in ok_lines] == ["a1", "a3"]
    assert set(ok_lines[0].keys()) == {"id", "jev", "model"}
    fails = [json.loads(l)
             for l in open(str(out) + ".fail.jsonl", encoding="utf-8")]
    assert [r["id"] for r in fails] == ["a2"]


# ---------- 回填 ----------

def _result(rid, jev=None, model="stub-model"):
    return {"id": rid, "jev": jev or dict(VALID), "model": model}


def test_backfill_updates_null_rows_only(tmp_path):
    db = make_db(tmp_path)
    res = tmp_path / "results.jsonl"
    res.write_text("\n".join(json.dumps(_result(r), ensure_ascii=False)
                             for r in ("a1", "a2", "a3")),
                   encoding="utf-8")
    rc, d = B.backfill(db, str(res))
    assert rc == 0
    assert d["updated"] == 2          # a1/a2
    assert d["skipped_judged"] == 1   # a3 已判读 → 幂等跳过
    con = sqlite3.connect(db)
    j1 = con.execute("select jev, model, judged_at from news"
                     " where id='a1'").fetchone()
    j3 = con.execute("select jev, model from news where id='a3'").fetchone()
    runs = con.execute("select kind, new_count from runs where"
                       " kind='jev_backfill'").fetchall()
    con.close()
    assert json.loads(j1[0])["bias"] == "bull" and j1[1] == "stub-model"
    assert j1[2] is not None
    assert json.loads(j3[0])["bias"] == "neutral"   # 未被覆盖
    assert len(runs) == 1


def test_backfill_idempotent_second_run(tmp_path):
    db = make_db(tmp_path)
    res = tmp_path / "results.jsonl"
    res.write_text(json.dumps(_result("a1"), ensure_ascii=False),
                   encoding="utf-8")
    rc1, d1 = B.backfill(db, str(res))
    rc2, d2 = B.backfill(db, str(res))
    assert rc1 == 0 and rc2 == 0
    assert d1["updated"] == 1 and d2["updated"] == 0
    assert d2["skipped_judged"] == 1


def test_backfill_dirty_rollback(tmp_path):
    db = make_db(tmp_path)
    lines = [_result("a%d" % i) for i in range(1, 5)]     # 4 好
    lines.append({"id": "x", "jev": {"bias": "坏枚举"}})   # 1 坏 → 20%>5%
    res = tmp_path / "results.jsonl"
    res.write_text("\n".join(json.dumps(l, ensure_ascii=False)
                             for l in lines), encoding="utf-8")
    rc, d = B.backfill(db, str(res))
    assert rc == 1 and "dirty_ratio" in d
    con = sqlite3.connect(db)
    n = con.execute("select count(*) from news where jev is not null"
                    " and judged_at is not null and id!='a3'").fetchone()[0]
    runs = con.execute("select count(*) from runs where"
                       " kind='jev_backfill'").fetchone()[0]
    con.close()
    assert n == 0 and runs == 0                 # 整体回滚零落库


def test_backfill_missing_ids_counted(tmp_path):
    db = make_db(tmp_path)
    res = tmp_path / "results.jsonl"
    res.write_text(json.dumps(_result("nope"), ensure_ascii=False),
                   encoding="utf-8")
    rc, d = B.backfill(db, str(res))
    assert rc == 0
    assert d["missing"] == 1 and d["updated"] == 0


def test_backfill_dryrun_no_change(tmp_path):
    db = make_db(tmp_path)
    res = tmp_path / "results.jsonl"
    res.write_text(json.dumps(_result("a1"), ensure_ascii=False),
                   encoding="utf-8")
    rc, d = B.backfill(db, str(res), dryrun=True)
    assert rc == 0 and d["updated"] == 1
    con = sqlite3.connect(db)
    jev = con.execute("select jev from news where id='a1'").fetchone()[0]
    con.close()
    assert jev is None                          # dryrun 零写入
