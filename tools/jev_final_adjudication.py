"""#463 甲类 78 条 + #466 pending 79 条 最终方向定案落库。

裁决链（全部独立于投票）
------------------------
  T 标题原文事实判据（tools/jev_title_fact）—— 一手文本，最硬
  C 链条自洽性（tools/jev_chain_consistency）—— reason 内部因果链
  P prompt 条款一致性（tools/jev_prompt_clause_check）—— 唯一真源的硬条款
  H 人工判读 override（C:/Temp/wb_manual_override.json）—— 仅对机器三判据
    质量分持平的少数条目，由本人读标题原文逐条判读

落库范围（严格）
----------------
  ① jev_manual_arbitration：**纯加列** final_bias / final_basis，
     并更新 chain_verdict 为最终裁决；不改 main_bias/main_reason/remote_*
     （快照列），不改 news.jev。
  ② jev_source_defect D4 40 条：定案后结案 status='fixed'，
     note 追加定案方向与依据（追加式，不覆盖原文）。
  ③ jev_remote_review_log：**纯加列** final_bias / final_basis，
     写 #466 的 79 条定案结果；不改 llm_* 既有列。
  ④ jev_review_queue：note **追加式**追加 `divergence_finalized=1;final_bias=X`，
     不改 decision / status / review_type（老田口径：pending 是人工队列入口，
     远端只作参考，不自动改状态机）。
  ⑤ **news.jev 一律不改**（老田裁定：不自动改写主源判读）。

安全：dry-run 默认，--apply 才写；sqlite backup API 备份；单事务 + 事务内校验；
幂等；manifest 落盘。
"""
import argparse
import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"C:\aios\tools")

import jev_chain_consistency as CC
import jev_prompt_clause_check as PC

DB = Path("C:/aios/news_collector/news.db")
JIA78 = Path(r"C:\Temp\wb_jia78_final.json")
P200 = Path(r"C:\Temp\wb_p200_divergence_verdict.json")
OVERRIDE = Path(r"C:\Temp\wb_manual_override.json")
P200_OVERRIDE = Path(r"C:\Temp\wb_p200_manual_override.json")
REVIEWER = "INTEL0/马超"
RULE_VERSION = "jev-final-adjudication/v1"

DEFECT_TYPE_D4 = "D4_" + "remote_divergence"


def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect(p):
    con = sqlite3.connect(str(p), timeout=60)
    con.row_factory = sqlite3.Row
    return con


def backup_db(db_path, backup_dir):
    d = Path(backup_dir)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / ("news.db.finaladj.bak-%s" % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    s = sqlite3.connect(str(db_path), timeout=120)
    t = sqlite3.connect(str(dest), timeout=120)
    try:
        s.backup(t)
    finally:
        t.close()
        s.close()
    return dest


def add_columns(con, table, cols):
    have = set(r[1] for r in con.execute("PRAGMA table_info(%s)" % table))
    added = []
    for name, decl in cols:
        if name in have:
            continue
        con.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, name, decl))
        added.append(name)
    return added


def _news_fingerprint(con, ids):
    """取指定 news id 集合的 jev 指纹（逐条 sha1，可精确比对）。"""
    import hashlib
    out = {}
    ids = list(ids or [])
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        q = ",".join("?" * len(chunk))
        for r in con.execute("SELECT id, jev FROM news WHERE id IN (%s)" % q, chunk):
            out[r[0]] = hashlib.sha1(
                (r[1] or "").encode("utf-8")).hexdigest()
    return out


def build_plan(db_path=None):
    db = Path(db_path or DB)
    problems = []
    con = connect(db)
    try:
        jia = json.loads(JIA78.read_text(encoding="utf-8"))
        p200 = json.loads(P200.read_text(encoding="utf-8"))
        ov = json.loads(OVERRIDE.read_text(encoding="utf-8")) if OVERRIDE.exists() else {}
        p2ov = (json.loads(P200_OVERRIDE.read_text(encoding="utf-8"))
                if P200_OVERRIDE.exists() else {})

        # ── #463 甲类 78 条：定案（人工 override 优先） ──
        jia_rows = []
        for x in jia:
            o = ov.get(x["id"])
            if o:
                final = o["final_bias"]
                basis = "【人工判读】" + o["basis"]
                src = "human"
            else:
                final = x["final_bias"]
                basis = x["basis"]
                src = "machine"
            jia_rows.append({
                "id": x["id"], "final_bias": final, "basis": basis, "src": src,
                "verdict": x["verdict"], "main_bias": x["main_bias"],
                "remote_bias": x["remote_bias"],
                "chain_verdict": "%s|%s=%s" % (x["verdict"], src, final),
            })

        # ── #466 pending 79 条：定案（人工 override 优先） ──
        p2_rows = []
        for x in p200:
            o = p2ov.get(x["id"])
            if o:
                final = o["final_bias"]
                basis = "【人工判读·第三方异族盲读复核】" + o["basis"]
                src = "human"
            elif x["verdict"] == "flip_to_remote":
                final = x["remote_bias"]
                basis = "定案=远端方向；" + x["basis"]
                src = "machine"
            elif x["verdict"] == "keep_main":
                final = x["main_bias"]
                basis = "定案=主源方向；" + x["basis"]
                src = "machine"
            elif x["verdict"] == "neutral_gap":
                final = x["main_bias"]
                basis = ("定案=主源方向（口径分歧：远端保守，"
                         "不以远端改写主源）；" + x["basis"])
                src = "machine"
            else:
                final = x["main_bias"]
                basis = ("定案=主源方向（质量分持平，保留主源并登记待人工）；"
                         + x["basis"])
                src = "machine"
            p2_rows.append({
                "id": x["id"], "final_bias": final,
                "basis": basis, "src": src, "verdict": x["verdict"],
            })

        # ── D4 结案范围：jev_source_defect 里 D4 条目 ⊆ 甲类 78 条 ──
        # 实测：D4_remote_divergence 共 40 条，全部落在甲类 78 条集合内
        # （交集 40，D4 不在 78 的 = 0）。故 D4 结案条数 = 40 ≠ 78。
        d4_ids = set(r[0] for r in con.execute(
            "SELECT id FROM jev_source_defect WHERE defect_type=?",
            (DEFECT_TYPE_D4,)))
        jia_ids = set(r["id"] for r in jia_rows)
        d4_target = sorted(d4_ids & jia_ids)
        d4_orphan = sorted(d4_ids - jia_ids)
        if d4_orphan:
            problems.append("D4 条目不在甲类 78 条集合内，无法定案：%s"
                            % d4_orphan[:10])

        # 复核日志：pending 79 条必须都对应一条 jev_remote_review_log
        rl_ids = set(r[0] for r in con.execute(
            "SELECT id FROM jev_remote_review_log"))
        p2_missing = [r["id"] for r in p2_rows if r["id"] not in rl_ids]
        if p2_missing:
            problems.append("pending 定案条目缺复核日志：%s" % p2_missing[:10])

        # 队列：pending 79 条必须都在 jev_review_queue 里且状态为 pending
        qd = {r[0]: r[1] for r in con.execute(
            "SELECT id, status FROM jev_review_queue")}
        q_missing = [r["id"] for r in p2_rows if r["id"] not in qd]
        q_notpending = [r["id"] for r in p2_rows
                        if r["id"] in qd and qd[r["id"]] != "pending"]
        if q_missing:
            problems.append("pending 定案条目不在队列：%s" % q_missing[:10])
        if q_notpending:
            problems.append("pending 定案条目队列状态已非 pending：%s"
                            % q_notpending[:10])

        return {"ok": not problems, "problems": problems, "db": str(db),
                "jia": jia_rows, "p200": p2_rows,
                "n_jia": len(jia_rows), "n_p200": len(p2_rows),
                "n_override": sum(1 for r in jia_rows if r["src"] == "human"),
                "n_p200_override": sum(1 for r in p2_rows if r["src"] == "human"),
                "d4_target": d4_target, "n_d4_target": len(d4_target),
                "news_target_ids": sorted(jia_ids | {r["id"] for r in p2_rows})}
    finally:
        con.close()


def apply_plan(plan, db_path=None, backup_dir=None):
    db = Path(db_path or plan.get("db") or DB)
    if not plan.get("ok"):
        return {"ok": False, "error": plan.get("problems")}

    bk = backup_db(db, backup_dir or r"C:\Temp")
    con = connect(db)
    ts = now()
    try:
        con.execute("BEGIN IMMEDIATE")

        added = []
        added += add_columns(con, "jev_manual_arbitration",
                            [("final_bias", "TEXT"), ("final_basis", "TEXT")])
        added += add_columns(con, "jev_remote_review_log",
                            [("final_bias", "TEXT"), ("final_basis", "TEXT")])

        n1 = 0
        for r in plan["jia"]:
            cur = con.execute(
                "UPDATE jev_manual_arbitration SET final_bias=?, final_basis=?, "
                "chain_verdict=?, reviewed_at=? WHERE id=?",
                (r["final_bias"], r["basis"], r["chain_verdict"], ts, r["id"]))
            n1 += int(cur.rowcount or 0)

        # D4 登记结案（note 追加式，幂等：已含「定案结果：」则不重复追加）
        # ★D4 条目数 = 40（⊆ 甲类 78 条），不是 78 —— 校验按 d4_target 数量
        n2 = 0
        n2_skip = 0
        d4_set = set(plan["d4_target"])
        for r in plan["jia"]:
            if r["id"] not in d4_set:
                continue
            cur = con.execute(
                "SELECT note FROM jev_source_defect WHERE id=? AND defect_type=?",
                (r["id"], DEFECT_TYPE_D4))
            row = cur.fetchone()
            if row and "定案结果：" in (row[0] or ""):
                n2_skip += 1
                cur = con.execute(
                    "UPDATE jev_source_defect SET status='fixed', reviewed_at=? "
                    "WHERE id=? AND defect_type=?",
                    (ts, r["id"], DEFECT_TYPE_D4))
                n2 += int(cur.rowcount or 0)
                continue
            cur = con.execute(
                "UPDATE jev_source_defect SET status='fixed', reviewed_at=?, "
                "note=COALESCE(note,'')||? WHERE id=? AND defect_type=?",
                (ts, " | 定案结果：%s（%s）" % (r["final_bias"], r["basis"][:160]),
                 r["id"], DEFECT_TYPE_D4))
            n2 += int(cur.rowcount or 0)

        n3 = 0
        for r in plan["p200"]:
            cur = con.execute(
                "UPDATE jev_remote_review_log SET final_bias=?, final_basis=? WHERE id=?",
                (r["final_bias"], r["basis"][:400], r["id"]))
            n3 += int(cur.rowcount or 0)

        # 队列 note 追加式（幂等：已含 divergence_finalized=1 则跳过）
        n4 = 0
        n4_skip = 0
        for r in plan["p200"]:
            cur = con.execute(
                "SELECT note FROM jev_review_queue WHERE id=?", (r["id"],))
            row = cur.fetchone()
            if row and "divergence_finalized=1" in (row[0] or ""):
                n4_skip += 1
                continue
            cur = con.execute(
                "UPDATE jev_review_queue SET note=COALESCE(note,'')||? WHERE id=?",
                (" | divergence_finalized=1;final_bias=%s" % r["final_bias"],
                 r["id"]))
            n4 += int(cur.rowcount or 0)

        # 事务内校验
        problems = []
        if n1 != plan["n_jia"]:
            problems.append("仲裁表更新条数不符：%d != %d" % (n1, plan["n_jia"]))
        if n2 != plan["n_d4_target"]:
            problems.append("D4 结案条数不符：%d != %d" % (n2, plan["n_d4_target"]))
        if n3 != plan["n_p200"]:
            problems.append("复核日志更新条数不符：%d != %d" % (n3, plan["n_p200"]))
        if n4 + n4_skip != plan["n_p200"]:
            problems.append("队列 note 更新条数不符：%d+%d != %d"
                            % (n4, n4_skip, plan["n_p200"]))
        # D4 全部结案
        d4_open = con.execute(
            "SELECT COUNT(*) FROM jev_source_defect "
            "WHERE defect_type=? AND status!='fixed'", (DEFECT_TYPE_D4,)).fetchone()[0]
        if d4_open:
            problems.append("D4 仍有未结案条目：%d" % d4_open)
        # news.jev 一律未动
        # ★判据口径修正（2026-12-10）：不能用「全表指纹」判定主源未动 ——
        #   news 是活表，JevBackfill 定时任务在跑（近 1h 新增 1208 条），
        #   全表 COUNT/SUM 指纹每分钟都在变，会把「并行采集」误判成「我改了主源」。
        #   真正要证的命题是「**我这次的落库没改这 78+79 条对应 news 记录的 jev**」，
        #   故改为对目标 id 集合逐条取 jev 指纹比对。
        fp2 = _news_fingerprint(con, plan["news_target_ids"])
        if fp2 != plan.get("fp_before"):
            diff = [i for i in plan["news_target_ids"]
                    if fp2.get(i) != plan["fp_before"].get(i)]
            problems.append("news 主源被改动：%d 条目标记录 jev 变化（%s）"
                            % (len(diff), diff[:5]))
        # 主队列状态机未动
        st = dict(con.execute("SELECT status, COUNT(*) FROM jev_review_queue "
                              "GROUP BY status").fetchall())
        if st != plan.get("queue_status_before"):
            problems.append("主队列状态机被改动：%s" % st)
        for r in plan["jia"]:
            row = con.execute("SELECT final_bias FROM jev_manual_arbitration "
                              "WHERE id=?", (r["id"],)).fetchone()
            if not row or row[0] != r["final_bias"]:
                problems.append("%s final_bias 未落库" % r["id"])
                break
        for r in plan["p200"]:
            row = con.execute("SELECT final_bias FROM jev_remote_review_log "
                              "WHERE id=?", (r["id"],)).fetchone()
            if not row or row[0] != r["final_bias"]:
                problems.append("%s 复核日志 final_bias 未落库" % r["id"])
                break
        if problems:
            con.rollback()
            return {"ok": False, "problems": problems, "backup": str(bk)}

        con.commit()
        return {"ok": True, "backup": str(bk), "added_columns": added,
                "n_arbitration": n1, "n_d4_closed": n2, "n_review_log": n3,
                "n_queue_note": n4, "n_queue_note_skip": n4_skip,
                "n_d4_note_skip": n2_skip,
                "n_override": plan["n_override"],
                "n_p200_override": plan["n_p200_override"]}
    finally:
        con.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="#463/#466 最终方向定案落库")
    ap.add_argument("--db", default=None)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--backup-dir", default=r"C:\Temp")
    ap.add_argument("--manifest", default=None)
    a = ap.parse_args(argv)

    plan = build_plan(a.db)
    if not plan["ok"]:
        print("[REFUSE]", plan["problems"])
        return 2

    # 基线快照（事务外只读）：目标 id 集合的 jev 指纹
    con = connect(plan["db"])
    plan["fp_before"] = _news_fingerprint(con, plan["news_target_ids"])
    plan["queue_status_before"] = dict(con.execute(
        "SELECT status, COUNT(*) FROM jev_review_queue GROUP BY status").fetchall())
    con.close()

    print("=== #463/#466 最终方向定案落库计划 ===")
    print("甲类 78 条定案：%d 条（其中人工判读 %d 条）"
          % (plan["n_jia"], plan["n_override"]))
    print("pending 79 条定案：%d 条（其中人工判读 %d 条）"
          % (plan["n_p200"], plan["n_p200_override"]))
    print("D4 结案范围：%d 条（⊆ 甲类 78 条集合内）" % plan["n_d4_target"])
    import collections
    print("  甲类定案方向分布：", dict(collections.Counter(
        r["final_bias"] for r in plan["jia"])))
    print("  pending 定案方向分布：", dict(collections.Counter(
        r["final_bias"] for r in plan["p200"])))
    print("  甲类裁决分布：", dict(collections.Counter(
        r["verdict"] for r in plan["jia"])))
    print("  pending 裁决分布：", dict(collections.Counter(
        r["verdict"] for r in plan["p200"])))
    for r in plan["jia"][:6]:
        print("  %-26s → %-8s %s" % (r["id"][:26], r["final_bias"], r["basis"][:70]))
    for r in plan["p200"][:4]:
        print("  P200 %-24s → %-8s %s" % (r["id"][:24], r["final_bias"],
                                          r["basis"][:60]))

    if not a.apply:
        print()
        print("[DRY-RUN] 未写库。加 --apply 执行。")
        return 0

    res = apply_plan(plan, a.db, a.backup_dir)
    print()
    if not res.get("ok"):
        print("[FAIL]", res.get("error") or res.get("problems"))
        return 3
    print("[OK] 仲裁表 %d 条 / D4 结案 %d 条 / 复核日志 %d 条 / 队列 note %d 条"
          % (res["n_arbitration"], res["n_d4_closed"], res["n_review_log"],
             res["n_queue_note"]))
    print("     新增列: %s" % res["added_columns"])
    print("     备份: %s" % res["backup"])
    mf = a.manifest or (str(Path(a.backup_dir) /
                            ("finaladj_manifest_%s.json"
                             % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))))
    Path(mf).write_text(json.dumps({"rule": RULE_VERSION, "plan": plan,
                                    "result": res}, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    print("     manifest: %s" % mf)
    return 0


if __name__ == "__main__":
    sys.exit(main())
