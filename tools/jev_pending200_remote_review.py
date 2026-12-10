# -*- coding: utf-8 -*-
"""pending 200 条送远端复核（老田授权方案 ①）。

背景：这 200 条是「人工队列入口」（review_type/decision/note 全空、
queued_at 全 2026-11-07、delivered 命中 0/200），从未被远端独立复核。
与甲类 107 条、已复核档 10,425 条**零重叠**。
实测远端 qwen3.5:9b think=false ≈2s/条 → 200 条 ≈6 分钟，成本极低。

★ 关键约束（不可省）
--------------------
1. **只登记，不改 decision/status**：pending 200 是人工队列，
   远端结果只作为「独立复核意见」参考，不自动改主源、不自动改队列状态。
   这与「远端不升为流水线默认口径」的裁定一致。
2. **必须用 Ollama 原生 `/api/chat` + `think: false`**：
   OpenAI 兼容层不透传 think，qwen3.5:9b 强制思考会吃光 max_tokens
   → content 恒空（实测 104/104 全失败）。
3. **必须复用主源 `news_ai.jev_prompt`**：prompt 唯一真源，远端只做算力。

输出：
  - C:/aios/tmp/_wb_p200_out.jsonl   逐条远端判定
  - jev_review_queue.note 追加 'remote_review_pending=1' 标记（仅标记，不改状态）
  - 新表 jev_remote_review_log 记录复核结果（可检索、可审计）
"""
import collections
import datetime as dt
import json
import sqlite3
import sys
import time

sys.path.insert(0, "C:/aios/news_collector")
sys.stdout.reconfigure(encoding="utf-8")

import requests

import news_ai as N

API = "http://10.8.0.5:11434/api/chat"
MODEL = "qwen3.5:9b"
DB = "C:/aios/news_collector/news.db"
OUT = "C:/aios/tmp/_wb_p200_out.jsonl"
REVIEWER = "INTEL0/马超"


def ask(sess, prompt):
    r = sess.post(API, json={
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False, "format": "json", "think": False,
        "options": {"num_predict": 900},
    }, timeout=300)
    r.raise_for_status()
    return json.loads((r.json().get("message", {}).get("content") or "").strip())


def main():
    sess = requests.Session()
    sess.trust_env = False

    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row

    # ── 只补标记模式：复用已落库的 jev_remote_review_log，不重复调远端 ──
    if "--mark-only" in sys.argv:
        ids = [r[0] for r in con.execute(
            "SELECT id FROM jev_remote_review_log "
            "WHERE rule='jev-pending200-remote-review/v1'")]
        if not ids:
            print("[REFUSE] jev_remote_review_log 无该规则记录，无法补标记")
            return 2
        con.execute("BEGIN IMMEDIATE")
        fixed = 0
        for i in ids:
            cur = con.execute(
                "UPDATE jev_review_queue SET note = COALESCE(note,'') || ? "
                "WHERE id=? AND status='pending' "
                "AND (note IS NULL OR note NOT LIKE '%remote_review_pending=1%')",
                (" remote_review_pending=1", i))
            fixed += int(cur.rowcount or 0)
        con.commit()
        marked = con.execute(
            "SELECT COUNT(*) FROM jev_review_queue WHERE status='pending' "
            "AND note LIKE '%remote_review_pending=1%'").fetchone()[0]
        st = dict(con.execute(
            "SELECT status, COUNT(*) FROM jev_review_queue GROUP BY status").fetchall())
        print("补标记：本次更新 %d 条；已标记 pending %d 条" % (fixed, marked))
        print("主队列 status：", st)
        con.close()
        return 0 if marked == len(ids) else 3

    rows = con.execute(
        "SELECT q.id, q.queued_at, n.jev, n.stocks, n.title, n.ts, n.source "
        "FROM jev_review_queue q LEFT JOIN news n ON n.id=q.id "
        "WHERE q.status='pending' ORDER BY q.id").fetchall()
    print("待复核 %d 条" % len(rows))
    if len(rows) != 200:
        print("[REFUSE] pending 条数不是 200，退出")
        return 2

    results = []
    t0 = time.time()
    fails = 0
    with open(OUT, "w", encoding="utf-8") as fo:
        for i, r in enumerate(rows, 1):
            oj = {}
            if r["jev"]:
                try:
                    oj = json.loads(r["jev"])
                except Exception:
                    pass
            stocks = []
            if r["stocks"]:
                try:
                    sv = json.loads(r["stocks"])
                    stocks = [str(x).split(".")[0] for x in sv] if isinstance(sv, list) else []
                except Exception:
                    stocks = []
            prompt = N.jev_prompt(r["title"] or "", stocks)
            try:
                o = ask(sess, prompt)
                o["_ok"] = True
            except Exception as e:
                o = {"_ok": False, "_err": str(e)[:200]}
                fails += 1
            o["_id"] = r["id"]
            o["_main"] = {"bias": oj.get("bias"), "conf": oj.get("conf"),
                          "reason": (oj.get("reason") or "")[:150],
                          "scope": oj.get("scope"),
                          "event_type": oj.get("event_type")}
            o["_title"] = r["title"]
            fo.write(json.dumps(o, ensure_ascii=False) + "\n")
            fo.flush()
            results.append(o)
            if i % 25 == 0 or i == len(rows):
                print("  %d/%d  %.0fs  失败 %d" % (i, len(rows),
                                                    time.time() - t0, fails))
    print("远端复核完成：%d 条，失败 %d，耗时 %.0fs"
          % (len(results), fails, time.time() - t0))

    # ── 汇总 ──
    print()
    print("=" * 84)
    agree = collections.Counter()
    flip = collections.Counter()
    for o in results:
        if not o.get("_ok"):
            agree["失败"] += 1
            continue
        mb = o["_main"]["bias"]
        rb = o.get("bias")
        if mb == rb:
            agree["一致"] += 1
        else:
            agree["分歧"] += 1
            if rb == "neutral":
                flip["远端转中性"] += 1
            elif mb in ("bull", "bear") and rb in ("bull", "bear"):
                flip["真方向相反"] += 1
            else:
                flip["其他"] += 1
    print("一致 %d / 分歧 %d / 失败 %d"
          % (agree["一致"], agree["分歧"], agree["失败"]))
    print("分歧构成：", dict(flip))

    # ── 落库：新建 jev_remote_review_log 表 + 队列 note 追加标记 ──
    con.execute("""CREATE TABLE IF NOT EXISTS jev_remote_review_log (
        id TEXT PRIMARY KEY, model TEXT, llm_bias TEXT, llm_conf REAL,
        llm_reason TEXT, llm_scope TEXT, llm_event_type TEXT,
        main_bias TEXT, main_conf REAL, agree INTEGER,
        reviewer TEXT, reviewed_at TEXT, rule TEXT, note TEXT, created_at TEXT)""")
    ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ins = 0
    for o in results:
        if not o.get("_ok"):
            continue
        mb = o["_main"]["bias"]
        rb = o.get("bias")
        con.execute(
            "INSERT OR REPLACE INTO jev_remote_review_log "
            "(id, model, llm_bias, llm_conf, llm_reason, llm_scope, llm_event_type, "
            " main_bias, main_conf, agree, reviewer, reviewed_at, rule, note, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (o["_id"], MODEL, rb, o.get("model_conf"), (o.get("reason") or "")[:300],
             o.get("scope"), o.get("event_type"), mb, o["_main"]["conf"],
             1 if mb == rb else 0, REVIEWER, ts,
             "jev-pending200-remote-review/v1",
             "pending 人工队列条目的远端独立复核意见；仅登记，不改 decision/status",
             ts))
        ins += 1
        # note 追加标记（追加式，不覆盖原内容）
        # ★ SQL 三值逻辑坑：note 为 NULL 时 `note NOT LIKE '...'` 求值为 NULL
        #   而非 TRUE，WHERE 不成立 → 0 行更新。必须显式写 (note IS NULL OR ...)。
        con.execute(
            "UPDATE jev_review_queue SET note = COALESCE(note,'') || ? "
            "WHERE id=? AND status='pending' "
            "AND (note IS NULL OR note NOT LIKE '%remote_review_pending=1%')",
            (" remote_review_pending=1", o["_id"]))
    con.commit()
    print()
    print("落库：jev_remote_review_log 写入 %d 条" % ins)

    # 校验：主队列状态机未动
    st = dict(con.execute(
        "SELECT status, COUNT(*) FROM jev_review_queue GROUP BY status").fetchall())
    print("主队列 status：", st)
    marked = con.execute(
        "SELECT COUNT(*) FROM jev_review_queue WHERE status='pending' "
        "AND note LIKE '%remote_review_pending=1%'").fetchone()[0]
    print("已打标记的 pending 条数：", marked)
    con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
