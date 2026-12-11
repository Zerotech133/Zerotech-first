# -*- coding: utf-8 -*-
"""fc 10 条 wrong 回写主源 news.jev 的 bias（INTEL0-PR-20261211-01，五角色会议决议 C）。

授权链：老田「邀请五角色开会决定」→ 五席全票 C（仅批 fc 10，xc 53 维持）
→ 关羽三闸核查全过（①语义契约=资产价格口径/经济学链条定方向 jev_prompt
唯一真源；②jev_backfill UPDATE 带空值守卫永不覆盖已有 jev；③fc 10 证据链
经关羽抽检逐条回溯原文核验 4/4 合格）→ 双票方向与 replay jsonl 交叉验证
10/10 全中。

写法：解析 news.jev JSON，改 bias 键 + 按 _default_prob 口径重算 prob，
加 writeback 溯源键；reason/model_conf/model 等一律不动。幂等（含溯源键
跳过）。写前备份 10 条全字段到 vault 可重建目录。--rollback 用备份原样
还原。
"""
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.stdout.reconfigure(encoding="utf-8")

REPO = Path(__file__).resolve().parents[1]
WORK = REPO / "tools" / "work" / "wp2_writeback"
DB = Path(os.environ.get("JEV_DB") or (REPO / "news_collector" / "news.db"))
WB_TAG = "INTEL0-PR-20261211-01-council-C"


def targets():
    """fc wrong 10 条 → (queue_id, news_id, new_dir)。方向解析见模块 docstring。"""
    import re
    db = _db()
    rows = db.execute(
        "SELECT id, bias, note FROM jev_review_queue WHERE status='resolved'"
        " AND decision='wrong' AND review_type='remote_flip_conflict'").fetchall()
    db.close()
    blind = {}
    for p in (WORK / "replay_full.jsonl",):
        if p.exists():
            for line in open(p, encoding="utf-8"):
                r = json.loads(line)
                m = re.search(r'\{[^{}]*"dir"[^{}]*\}', r.get("raw") or "")
                if m:
                    try:
                        blind[r["id"]] = json.loads(m.group(0)).get("dir")
                    except ValueError:
                        pass
    out = []
    for qid, bias, note in rows:
        nid = qid.split(":", 1)[1]
        bdir = blind.get(qid) or blind.get(nid)
        m = re.search(r"llm_bias=(\w+)", note or "")
        rdir = m.group(1) if m else None
        assert bdir == rdir and bdir in ("bull", "bear") and bdir != bias, \
            "判据不一致拒绝回写: %s bias=%s blind=%s remote=%s" % (qid, bias, bdir, rdir)
        out.append((qid, nid, bdir))
    return out


def _db():
    uri = "file:%s?mode=ro" % str(DB).replace("\\", "/")
    if "--rollback" not in sys.argv[1:]:
        uri = uri.replace("mode=ro", "mode=rw")
    db = sqlite3.connect(uri, uri=True)
    db.row_factory = sqlite3.Row
    return db


def backup(db, tgs):
    WORK.mkdir(parents=True, exist_ok=True)
    path = WORK / ("news_backup_%s.json" % time.strftime("%Y%m%d_%H%M%S"))
    dump = {}
    for _qid, nid, _d in tgs:
        row = db.execute("SELECT * FROM news WHERE id=?", (nid,)).fetchone()
        assert row is not None, "news 缺行: %s" % nid
        dump[nid] = dict(row)
    path.write_text(json.dumps(dump, ensure_ascii=False, indent=1), encoding="utf-8")
    print("备份 %d 条 -> %s" % (len(dump), path))
    return path


def writeback():
    db = _db()
    tgs = targets()
    # 写前再核：未回写过的行，news.jev bias 必须与 queue.bias 一致（防期间漂移）；
    # 已带溯源 tag 的行（上次已翻正）跳过该断言走幂等跳过分支。
    for qid, nid, ndir in tgs:
        j = json.loads(db.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()[0] or "{}")
        if j.get("writeback_tag") == WB_TAG:
            continue
        cur = j.get("bias")
        qb = db.execute("SELECT bias FROM jev_review_queue WHERE id=?", (qid,)).fetchone()[0]
        assert cur == qb, "news.jev bias 漂移: %s jev=%s queue=%s" % (nid, cur, qb)
    bak = backup(db, tgs)
    changed = skipped = 0
    for qid, nid, ndir in tgs:
        jev_raw = db.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()[0]
        j = json.loads(jev_raw)
        if j.get("writeback_tag") == WB_TAG:
            skipped += 1
            continue
        conf = float(j.get("conf") or j.get("model_conf") or 0.6)
        conf = min(max(conf, 0.05), 0.95)
        rest = round((1.0 - conf) / 2, 3)
        j["prob"] = {ndir: round(conf, 3), **{k: rest for k in ("bull", "bear", "neutral") if k != ndir}}
        j["bias"] = ndir
        j["writeback_tag"] = WB_TAG
        j["writeback_basis"] = ("双独立异族判据同向(远端R1-32B批间复核+8796异族盲读)"
                                "+五角色会议决议C+关羽三闸核查; 原bias已备份")
        cur = db.execute(
            "UPDATE news SET jev=? WHERE id=?", (json.dumps(j, ensure_ascii=False), nid))
        changed += int(cur.rowcount or 0)
    db.commit()
    db.close()
    print("回写 changed=%d skipped=%d (备份=%s)" % (changed, skipped, bak.name))
    # 后置核对
    db = _db()
    ok = 0
    for qid, nid, ndir in tgs:
        j = json.loads(db.execute("SELECT jev FROM news WHERE id=?", (nid,)).fetchone()[0])
        assert j["bias"] == ndir and j.get("writeback_tag") == WB_TAG, "后置核对失败: %s" % nid
        ok += 1
    print("后置核对: %d/%d 全中" % (ok, len(tgs)))


def rollback():
    baks = sorted(WORK.glob("news_backup_*.json"))
    assert baks, "无备份可回滚"
    path = baks[-1]
    dump = json.loads(path.read_text(encoding="utf-8"))
    db = _db()
    n = 0
    for nid, row in dump.items():
        cur = db.execute(
            "UPDATE news SET jev=? WHERE id=?",
            (row["jev"] if isinstance(row["jev"], str) else json.dumps(row["jev"], ensure_ascii=False),
             nid))
        n += int(cur.rowcount or 0)
    db.commit()
    db.close()
    print("回滚 %d/%d 条 <- %s" % (n, len(dump), path.name))


if __name__ == "__main__":
    if "--rollback" in sys.argv[1:]:
        rollback()
    else:
        writeback()
