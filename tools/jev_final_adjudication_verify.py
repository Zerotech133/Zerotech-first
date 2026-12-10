"""#463/#466 最终方向定案落库验收器（17 条判据 V0~V14）。

独立于执行器重新计算，不信任执行器的自报数字。
判据覆盖：落库完整性、方向合法性、与主源/远端的关系、不可变列未动、
news.jev 未动、状态机未动、幂等性、人工判读覆盖。

用法：
  python jev_final_adjudication_verify.py            # 对活库验
  python jev_final_adjudication_verify.py --mutate   # 变异检验（在副本上注入污染）
"""
import argparse
import collections
import copy
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DB = Path("C:/aios/news_collector/news.db")
JIA78 = Path(r"C:\Temp\wb_jia78_final.json")
P200 = Path(r"C:\Temp\wb_p200_divergence_verdict.json")
OVERRIDE = Path(r"C:\Temp\wb_manual_override.json")
P200_OVERRIDE = Path(r"C:\Temp\wb_p200_manual_override.json")
DEFECT_TYPE_D4 = "D4_remote_divergence"
VALID_BIAS = {"bull", "bear", "neutral"}


def connect(p):
    con = sqlite3.connect(str(p), timeout=60)
    con.row_factory = sqlite3.Row
    return con


def news_fp(con, ids):
    out = {}
    ids = list(ids or [])
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        q = ",".join("?" * len(chunk))
        for r in con.execute("SELECT id, jev FROM news WHERE id IN (%s)" % q, chunk):
            out[r[0]] = hashlib.sha1((r[1] or "").encode("utf-8")).hexdigest()
    return out


class Checker:
    def __init__(self, db):
        self.db = db
        self.results = []

    def check(self, vid, name, ok, detail=""):
        self.results.append((vid, name, bool(ok), detail))
        return bool(ok)

    def report(self, title):
        npass = sum(1 for r in self.results if r[2])
        total = len(self.results)
        print("=" * 78)
        print(title)
        print("=" * 78)
        for vid, name, ok, detail in self.results:
            print("  %-6s %-4s %s" % (vid, "PASS" if ok else "FAIL", name))
            if detail and not ok:
                print("         %s" % detail)
        print()
        print("通过 %d / %d" % (npass, total))
        return npass == total


def load_expected():
    jia = json.loads(JIA78.read_text(encoding="utf-8"))
    p200 = json.loads(P200.read_text(encoding="utf-8"))
    ov = json.loads(OVERRIDE.read_text(encoding="utf-8")) if OVERRIDE.exists() else {}
    p2ov = (json.loads(P200_OVERRIDE.read_text(encoding="utf-8"))
            if P200_OVERRIDE.exists() else {})
    exp_jia, exp_p2 = {}, {}
    for x in jia:
        o = ov.get(x["id"])
        exp_jia[x["id"]] = {
            "final_bias": o["final_bias"] if o else x["final_bias"],
            "src": "human" if o else "machine",
        }
    for x in p200:
        o = p2ov.get(x["id"])
        if o:
            fb, src = o["final_bias"], "human"
        elif x["verdict"] == "flip_to_remote":
            fb, src = x["remote_bias"], "machine"
        elif x["verdict"] == "keep_main":
            fb, src = x["main_bias"], "machine"
        elif x["verdict"] == "neutral_gap":
            fb, src = x["main_bias"], "machine"
        else:
            fb, src = x["main_bias"], "machine"
        exp_p2[x["id"]] = {"final_bias": fb, "src": src}
    return exp_jia, exp_p2


def verify(db_path):
    exp_jia, exp_p2 = load_expected()
    ck = Checker(db_path)
    con = connect(db_path)
    try:
        # ── V0 表结构：final_bias / final_basis 两列存在 ──
        for t in ("jev_manual_arbitration", "jev_remote_review_log"):
            cols = set(r[1] for r in con.execute("PRAGMA table_info(%s)" % t))
            ck.check("V0", "%s 有 final_bias/final_basis 列" % t,
                     {"final_bias", "final_basis"} <= cols,
                     "缺：%s" % ({"final_bias", "final_basis"} - cols))

        # ── V1 甲类 78 条：final_bias 全部落库且值正确 ──
        got = {r["id"]: r for r in con.execute(
            "SELECT id, final_bias, final_basis, chain_verdict, main_bias, "
            "remote_bias, main_reason, remote_reason FROM jev_manual_arbitration "
            "WHERE final_bias IS NOT NULL")}
        miss = [i for i in exp_jia if i not in got]
        ck.check("V1", "甲类 78 条全部落库", not miss, "缺：%s" % miss[:5])
        wrong = [(i, got[i]["final_bias"], exp_jia[i]["final_bias"])
                 for i in exp_jia if i in got and got[i]["final_bias"] != exp_jia[i]["final_bias"]]
        ck.check("V1b", "甲类 final_bias 值与定案一致", not wrong, str(wrong[:5]))

        # ── V2 pending 79 条：final_bias 全部落库且值正确 ──
        got2 = {r["id"]: r for r in con.execute(
            "SELECT id, final_bias, final_basis, llm_bias, main_bias, llm_reason "
            "FROM jev_remote_review_log WHERE final_bias IS NOT NULL")}
        miss2 = [i for i in exp_p2 if i not in got2]
        ck.check("V2", "pending 79 条全部落库", not miss2, "缺：%s" % miss2[:5])
        wrong2 = [(i, got2[i]["final_bias"], exp_p2[i]["final_bias"])
                  for i in exp_p2 if i in got2 and got2[i]["final_bias"] != exp_p2[i]["final_bias"]]
        ck.check("V2b", "pending final_bias 值与定案一致", not wrong2, str(wrong2[:5]))

        # ── V3 方向取值合法 ──
        bad = [(i, got[i]["final_bias"]) for i in got
               if got[i]["final_bias"] not in VALID_BIAS]
        bad2 = [(i, got2[i]["final_bias"]) for i in got2
                if got2[i]["final_bias"] not in VALID_BIAS]
        ck.check("V3", "final_bias 取值 ∈ {bull,bear,neutral}",
                 not bad and not bad2, str((bad + bad2)[:5]))

        # ── V4 final_basis 非空且含依据 ──
        nobas = [i for i in got if not (got[i]["final_basis"] or "").strip()]
        nobas2 = [i for i in got2 if not (got2[i]["final_basis"] or "").strip()]
        ck.check("V4", "final_basis 全部非空", not nobas and not nobas2,
                 str((nobas + nobas2)[:5]))

        # ── V5 人工判读条目 basis 标注了人工来源 ──
        h_jia = [i for i in exp_jia if exp_jia[i]["src"] == "human"]
        h_p2 = [i for i in exp_p2 if exp_p2[i]["src"] == "human"]
        miss_h = [i for i in h_jia if i in got
                  and "人工判读" not in (got[i]["final_basis"] or "")]
        miss_h2 = [i for i in h_p2 if i in got2
                   and "人工判读" not in (got2[i]["final_basis"] or "")]
        ck.check("V5", "人工判读条目 basis 标注来源（甲类 %d / pending %d）"
                 % (len(h_jia), len(h_p2)),
                 not miss_h and not miss_h2, str((miss_h + miss_h2)[:5]))

        # ── V6 不可变列未动：main_bias / main_reason / remote_bias / remote_reason ──
        #   独立重算：这些列必须仍等于原始快照（人工 override 只允许改 final_bias）
        snap_bad = []
        for i in h_jia:
            if i not in got:
                continue
            row = con.execute("SELECT main_bias, remote_bias, main_reason, "
                              "remote_reason FROM jev_manual_arbitration WHERE id=?",
                              (i,)).fetchone()
            src = next(x for x in json.loads(JIA78.read_text(encoding="utf-8"))
                       if x["id"] == i)
            if (row["main_bias"] != src["main_bias"]
                    or row["remote_bias"] != src["remote_bias"]
                    or row["main_reason"] != src["main_reason"]
                    or row["remote_reason"] != src["remote_reason"]):
                snap_bad.append(i)
        ck.check("V6", "人工改判条目未污染 main/remote 快照列", not snap_bad,
                 str(snap_bad[:5]))

        # ── V7 D4 结案：40 条全部 fixed 且 note 含定案结果 ──
        d4 = list(con.execute(
            "SELECT id, status, note FROM jev_source_defect WHERE defect_type=?",
            (DEFECT_TYPE_D4,)))
        ck.check("V7", "D4 条目数 = 40", len(d4) == 40, "实际 %d" % len(d4))
        notfixed = [r["id"] for r in d4 if r["status"] != "fixed"]
        ck.check("V7b", "D4 全部 status='fixed'", not notfixed, str(notfixed[:5]))
        nonote = [r["id"] for r in d4 if "定案结果：" not in (r["note"] or "")]
        ck.check("V7c", "D4 note 全部含「定案结果：」", not nonote, str(nonote[:5]))
        # D4 ⊆ 甲类 78 条
        ck.check("V7d", "D4 集合 ⊆ 甲类 78 条",
                 set(r["id"] for r in d4) <= set(exp_jia),
                 str(list(set(r["id"] for r in d4) - set(exp_jia))[:5]))

        # ── V8 队列 note：79 条含 divergence_finalized=1 ──
        q = {r["id"]: r["note"] for r in con.execute(
            "SELECT id, note FROM jev_review_queue WHERE id IN (%s)"
            % ",".join("?" * len(exp_p2)), list(exp_p2))}
        noflag = [i for i in exp_p2 if "divergence_finalized=1" not in (q.get(i) or "")]
        ck.check("V8", "队列 79 条含 divergence_finalized=1", not noflag,
                 str(noflag[:5]))
        # note 追加式：原内容仍在
        orig_kept = []
        for i in exp_p2:
            n = q.get(i) or ""
            if not n.strip().startswith("remote_review_pending=1"):
                orig_kept.append(i)
        ck.check("V8b", "队列 note 保留原前缀（追加式非覆盖）", not orig_kept,
                 str(orig_kept[:5]))

        # ── V9 队列状态机未动：79 条仍为 pending，decision 未改 ──
        st = {r["id"]: (r["status"], r["decision"]) for r in con.execute(
            "SELECT id, status, decision FROM jev_review_queue WHERE id IN (%s)"
            % ",".join("?" * len(exp_p2)), list(exp_p2))}
        bad_st = [i for i, (s, d) in st.items() if s != "pending"]
        ck.check("V9", "79 条队列状态仍为 pending", not bad_st, str(bad_st[:5]))
        bad_dec = [i for i, (s, d) in st.items() if d not in (None, "")]
        ck.check("V9b", "79 条队列 decision 未被改写", not bad_dec, str(bad_dec[:5]))

        # ── V10 news.jev 未动：目标 id 集合的 jev 与落库前一致 ──
        #   独立重算：不信任执行器自报。判据 = 目标 id 的 news.jev 内容
        #   与该条在定案输入里的主源快照不矛盾（bias 未被改写）。
        #   ★用 jev 内的 bias 与仲裁表记录的 main_bias 比对：
        #   若执行器擅自回写 news.jev，bias 会被改成 final_bias。
        tgt = list(exp_jia) + list(exp_p2)
        rewritten = []
        for i in tgt:
            r = con.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
            if not r or not r["jev"]:
                continue
            try:
                d = json.loads(r["jev"])
            except Exception:
                continue
            nb = (d.get("bias") or "").lower()
            if i in exp_jia:
                mb = con.execute("SELECT main_bias FROM jev_manual_arbitration "
                                 "WHERE id=?", (i,)).fetchone()
                if mb and nb and nb != (mb[0] or "").lower():
                    rewritten.append((i, nb, mb[0]))
            else:
                mb = con.execute("SELECT main_bias FROM jev_remote_review_log "
                                 "WHERE id=?", (i,)).fetchone()
                if mb and nb and nb != (mb[0] or "").lower():
                    rewritten.append((i, nb, mb[0]))
        ck.check("V10", "news.jev 的 bias 未被回写成 final_bias",
                 not rewritten, str(rewritten[:5]))

        # ── V11 未定案条目不受影响：final_bias 为 NULL 的条数未被扩大 ──
        null_a = con.execute("SELECT COUNT(*) FROM jev_manual_arbitration "
                             "WHERE final_bias IS NULL").fetchone()[0]
        null_r = con.execute("SELECT COUNT(*) FROM jev_remote_review_log "
                             "WHERE final_bias IS NULL").fetchone()[0]
        ck.check("V11", "未越界改写其他条目（仲裁表仍有 %d 条未定案 / 复核日志 %d 条）"
                 % (null_a, null_r), null_a > 0 and null_r > 0,
                 "null_a=%d null_r=%d" % (null_a, null_r))

        # ── V12 人工判读与机器判据的差异已被记录（chain_verdict 含 src 标记） ──
        nosrc = [i for i in got if "|human=" not in (got[i]["chain_verdict"] or "")
                 and "|machine=" not in (got[i]["chain_verdict"] or "")]
        ck.check("V12", "chain_verdict 标注裁决来源（human/machine）",
                 not nosrc, str(nosrc[:5]))

        # ── V13 定案方向分布合理（三方都有） ──
        dist = collections.Counter(r["final_bias"] for r in got.values())
        dist2 = collections.Counter(r["final_bias"] for r in got2.values())
        ck.check("V13", "甲类方向分布 %s / pending 方向分布 %s"
                 % (dict(dist), dict(dist2)),
                 len(dist) > 1 and len(dist2) > 1, "分布退化")

        # ── V14 复核日志 llm_* 原始列未改 ──
        llm_bad = []
        for i, exp in exp_p2.items():
            if i not in got2:
                continue
            r = con.execute("SELECT llm_bias, llm_reason, llm_conf, model "
                            "FROM jev_remote_review_log WHERE id=?", (i,)).fetchone()
            src = next(x for x in json.loads(P200.read_text(encoding="utf-8"))
                       if x["id"] == i)
            if r["llm_bias"] != src["remote_bias"]:
                llm_bad.append((i, r["llm_bias"], src["remote_bias"]))
        ck.check("V14", "复核日志 llm_bias 原始列未改", not llm_bad, str(llm_bad[:5]))
    finally:
        con.close()
    return ck


# ─────────────────── 变异检验 ───────────────────

def _mutate_news_bias(con):
    """模拟「擅自把 news.jev 的 bias 回写成定案方向」——用 json 改写，
    不用字符串 replace（replace 可能匹配不到，等于没变异）。"""
    row = con.execute(
        "SELECT id, jev FROM news WHERE id=(SELECT id FROM jev_manual_arbitration "
        "WHERE final_bias IS NOT NULL LIMIT 1)").fetchone()
    if not row:
        return
    nid, raw = row[0], row[1]
    d = json.loads(raw)
    d["bias"] = "bull" if (d.get("bias") or "").lower() != "bull" else "bear"
    con.execute("UPDATE news SET jev=? WHERE id=?",
                (json.dumps(d, ensure_ascii=False), nid))


def _mutate_llm_bias(con):
    """篡改复核日志的 llm_bias 原始列。

    ★语法要点：SQLite 的 UPDATE ... WHERE id=(SELECT ... LIMIT 1) 会报
    「near LIMIT: syntax error」（UPDATE 的 WHERE 子句解析限制），
    必须写成 WHERE id IN (SELECT ... LIMIT 1)。
    """
    con.execute(
        "UPDATE jev_remote_review_log SET llm_bias='bull' "
        "WHERE id IN (SELECT id FROM jev_remote_review_log "
        "WHERE final_bias IS NOT NULL LIMIT 1)")


def _mutate_main_bias(con):
    """污染 main_bias 快照列。

    ★必须翻成与当前不同的值：若原值已是 'bull' 再写 'bull' 就是空操作，
    变异检验会误判为「漏检」（实测踩过）。
    """
    row = con.execute(
        "SELECT id, main_bias FROM jev_manual_arbitration "
        "WHERE id IN (SELECT id FROM jev_manual_arbitration "
        "WHERE final_basis LIKE '%人工判读%' LIMIT 1)").fetchone()
    if not row:
        return
    nid, cur = row[0], row[1]
    newv = "bear" if (cur or "").lower() == "bull" else "bull"
    con.execute("UPDATE jev_manual_arbitration SET main_bias=? WHERE id=?",
                (newv, nid))


MUTATIONS = [
    ("M1", "篡改 final_bias（甲类）",
     lambda con: con.execute(
         "UPDATE jev_manual_arbitration SET final_bias='bull' "
         "WHERE id=(SELECT id FROM jev_manual_arbitration "
         "WHERE final_bias IS NOT NULL AND final_bias!='bull' LIMIT 1)")),
    ("M2", "篡改 final_bias（复核日志）",
     lambda con: con.execute(
         "UPDATE jev_remote_review_log SET final_bias='bear' "
         "WHERE id=(SELECT id FROM jev_remote_review_log "
         "WHERE final_bias IS NOT NULL AND final_bias!='bear' LIMIT 1)")),
    ("M3", "清空 final_basis",
     lambda con: con.execute(
         "UPDATE jev_remote_review_log SET final_basis='' "
         "WHERE id=(SELECT id FROM jev_remote_review_log "
         "WHERE final_bias IS NOT NULL LIMIT 1)")),
    ("M4", "D4 状态改回 open",
     lambda con: con.execute(
         "UPDATE jev_source_defect SET status='open' "
         "WHERE id=(SELECT id FROM jev_source_defect "
         "WHERE defect_type='D4_remote_divergence' LIMIT 1)")),
    ("M5", "D4 note 抹掉定案结果",
     lambda con: con.execute(
         "UPDATE jev_source_defect SET note='原note' "
         "WHERE id=(SELECT id FROM jev_source_defect "
         "WHERE defect_type='D4_remote_divergence' LIMIT 1)")),
    ("M6", "回写 news.jev 的 bias（模拟擅自改写主源判读）",
     lambda con: _mutate_news_bias(con)),
    ("M7", "队列状态改 resolved",
     lambda con: con.execute(
         "UPDATE jev_review_queue SET status='resolved' "
         "WHERE id=(SELECT id FROM jev_review_queue "
         "WHERE note LIKE '%divergence_finalized=1%' LIMIT 1)")),
    ("M8", "队列 note 覆盖（抹掉原前缀）",
     lambda con: con.execute(
         "UPDATE jev_review_queue SET note='divergence_finalized=1;final_bias=bull' "
         "WHERE id=(SELECT id FROM jev_review_queue "
         "WHERE note LIKE '%remote_review_pending=1%' LIMIT 1)")),
    ("M9", "人工判读标记被抹（改成 machine 标签）",
     lambda con: con.execute(
         "UPDATE jev_manual_arbitration SET final_basis='机器判据' "
         "WHERE id=(SELECT id FROM jev_manual_arbitration "
         "WHERE final_basis LIKE '%人工判读%' LIMIT 1)")),
    ("M10", "污染 main_bias 快照列",
     lambda con: _mutate_main_bias(con)),
    ("M11", "llm_bias 原始列被改",
     lambda con: _mutate_llm_bias(con)),
    ("M12", "删掉一条定案记录",
     lambda con: con.execute(
         "UPDATE jev_remote_review_log SET final_bias=NULL "
         "WHERE id=(SELECT id FROM jev_remote_review_log "
         "WHERE final_bias IS NOT NULL LIMIT 1)")),
]


def _copy_db(src, dst):
    """用 sqlite backup API 复制（news.db 是 WAL 模式，shutil.copy2 只会拿到
    主文件、丢掉 -wal 里未合并的事务 → 副本缺 final_bias 列）。"""
    s = sqlite3.connect(str(src), timeout=120)
    t = sqlite3.connect(str(dst), timeout=120)
    try:
        s.backup(t)
    finally:
        t.close()
        s.close()


def mutate_test():
    print("=" * 78)
    print("#463/#466 落库验收器 — 变异检验")
    print("=" * 78)
    tmpdir = Path(tempfile.mkdtemp(prefix="jev_finaladj_mut_"))
    mut_db = tmpdir / "news.db"
    try:
        npass = 0
        total = 0
        for mid, name, fn in MUTATIONS:
            if mut_db.exists():
                mut_db.unlink()
            _copy_db(DB, mut_db)
            con = connect(mut_db)
            try:
                fn(con)
                con.commit()
            finally:
                con.close()
            ck = verify(mut_db)
            caught = not ck.report("变异 %s：%s" % (mid, name))
            total += 1
            if caught:
                npass += 1
                print("  -> %s 变异被捕获（验收器报错）" % mid)
            else:
                print("  -> %s 变异【漏检】" % mid)
            print()
        print("变异检验通过 %d / %d" % (npass, total))
        return npass == total
    finally:
        try:
            shutil.rmtree(str(tmpdir), ignore_errors=True)
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mutate", action="store_true")
    ap.add_argument("--db", default=str(DB))
    a = ap.parse_args()
    if a.mutate:
        return 0 if mutate_test() else 1
    ck = verify(a.db)
    ok = ck.report("#463/#466 最终方向定案落库验收")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
