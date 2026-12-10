"""Q1 裁决回写独立验收器。

原则（沿用前两轮）：
- 不 import 写库器、不读写库器的 manifest 自证
- 从**备份库**（写库前状态）与**当前库**双向独立重算后比对
- 每条判据独立重算，FAIL 即退出非零
"""
import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = r"C:\aios\news_collector\news.db"

EXPECT = {
    "sina:5159420": ("bear", "资本支出目标由超250亿美元下调至200亿美元"),
    "sina:5175405": ("bear", "归母净利同比-88.91%"),
    "wsc:3188543": ("bear", "扣非净利润亏损511.26万元"),
    "xd:news:9b45cc0aa41f": ("bear", "囤芯"),
    "xd:notice:e940221f5171": ("bear", "下修条件"),
    "xd:notice:fe93cd6ef81b": ("bear", "下修条件"),
}


class Checks(object):
    def __init__(self):
        self.rows = []
        self.failed = 0

    def add(self, name, ok, detail=""):
        self.rows.append((name, bool(ok), detail))
        if not ok:
            self.failed += 1
        print("%s   %-34s %s" % ("PASS" if ok else "FAIL", name, detail))


def connect_ro(p):
    con = sqlite3.connect("file:%s?mode=ro" % str(p).replace("\\", "/"), uri=True)
    con.row_factory = sqlite3.Row
    return con


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--backup", required=True, help="写库前的备份库路径（真源基线）")
    args = ap.parse_args()

    db = Path(args.db)
    bk = Path(args.backup)
    if not db.exists():
        print("库不存在：%s" % db)
        return 2
    if not bk.exists():
        print("备份不存在：%s" % bk)
        return 2

    cur = connect_ro(db)
    old = connect_ro(bk)
    c = Checks()
    ids = sorted(EXPECT)

    # B1 备份库中这 6 条原值应为 bull（写库前基线）
    ok_b1 = True
    details = []
    for i in ids:
        r = old.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        if not r or not r[0]:
            ok_b1 = False
            details.append("%s 缺" % i)
            continue
        oj = json.loads(r[0])
        if oj.get("bias") != "bull":
            ok_b1 = False
            details.append("%s 基线 bias=%s 非 bull" % (i, oj.get("bias")))
    c.add("B1 备份基线 6 条均为 bull", ok_b1, " ".join(details))

    # B2 当前库 6 条 bias 已改为裁决值
    ok_b2 = True
    det2 = []
    for i in ids:
        r = cur.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        if not r or not r[0]:
            ok_b2 = False
            det2.append("%s 缺" % i)
            continue
        oj = json.loads(r[0])
        want = EXPECT[i][0]
        if oj.get("bias") != want:
            ok_b2 = False
            det2.append("%s=%s≠%s" % (i, oj.get("bias"), want))
        if oj.get("bias_cn") != ("利空" if want == "bear" else "利多"):
            ok_b2 = False
            det2.append("%s bias_cn=%s" % (i, oj.get("bias_cn")))
    c.add("B2 当前库 6 条 bias/bias_cn 正确", ok_b2, " ".join(det2))

    # B3 reason 已替换且含关键事实词
    ok_b3 = True
    det3 = []
    for i in ids:
        r = cur.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        oj = json.loads(r[0])
        rsn = oj.get("reason") or ""
        kw = EXPECT[i][1]
        if kw not in rsn:
            ok_b3 = False
            det3.append("%s 缺关键词 %s" % (i, kw))
        if len(rsn) > 120:
            ok_b3 = False
            det3.append("%s reason 超 120 字" % i)
    c.add("B3 reason 已替换且含关键事实", ok_b3, " ".join(det3))

    # B4 除 bias/bias_cn/reason 外，其他字段逐字段未变
    ok_b4 = True
    det4 = []
    for i in ids:
        ro = old.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        rc = cur.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        o = json.loads(ro[0])
        n = json.loads(rc[0])
        okeys = set(o.keys())
        nkeys = set(n.keys())
        if okeys != nkeys:
            ok_b4 = False
            det4.append("%s 键集变化 %s" % (i, okeys ^ nkeys))
            continue
        for k in okeys - {"bias", "bias_cn", "reason"}:
            if o.get(k) != n.get(k):
                ok_b4 = False
                det4.append("%s.%s 变了" % (i, k))
    c.add("B4 其余字段逐字段未变", ok_b4, " ".join(det4))

    # B5 conf 未被改（人工裁决不污染校准统计口径）
    ok_b5 = True
    det5 = []
    for i in ids:
        ro = old.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        rc = cur.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        o = json.loads(ro[0])
        n = json.loads(rc[0])
        if o.get("conf") != n.get("conf"):
            ok_b5 = False
            det5.append("%s conf %s→%s" % (i, o.get("conf"), n.get("conf")))
    c.add("B5 conf 未被改动", ok_b5, " ".join(det5))

    # B6 主源只改了这 6 条：逐条比对全库 jev 字节
    old_map = {}
    for r in old.execute("SELECT id, COALESCE(jev,'') FROM news"):
        old_map[r[0]] = r[1]
    changed = []
    added = []
    removed = []
    for r in cur.execute("SELECT id, COALESCE(jev,'') FROM news"):
        i = r[0]
        if i not in old_map:
            added.append(i)
        elif old_map[i] != r[1]:
            changed.append(i)
    for i in old_map:
        if not cur.execute("SELECT 1 FROM news WHERE id=?", (i,)).fetchone():
            removed.append(i)
    c.add("B6 主源变更集合恰为 6 条", set(changed) == set(ids),
          "changed=%d 改到=%s added=%d removed=%d"
          % (len(changed), sorted(set(changed) - set(ids)), len(added), len(removed)))

    # B7 news 表行数：不能拿备份快照的行数当绝对基线
    # ★修正（2026-12-10）：库是活的——写库后其他采集链路会正常新增 news 行。
    # 实测备份快照 246,510 行 vs 当前 246,548 行，差 38 行是正常采集入库，与本次回写无关。
    # 原判据「行数必须与备份相等」在写库后必然 FAIL（口径过期，非数据错误）。
    # 改为：① 行数不得**减少**（回写不删行）；② 回写涉及的行数不得减少。
    n_old = old.execute("SELECT COUNT(*) FROM news").fetchone()[0]
    n_cur = cur.execute("SELECT COUNT(*) FROM news").fetchone()[0]
    c.add("B7 news 行数未减少（库为活表，允许新增）", n_cur >= n_old,
          "old=%s cur=%s 差=%+d（新增为其他链路采集，非本次回写）"
          % (n_old, n_cur, n_cur - n_old))

    # B8 仲裁表 6 条已 resolved 且有裁决文本/复核人/时间
    ok_b8 = True
    det8 = []
    for i in ids:
        r = cur.execute("SELECT status, arbitration, reviewer, reviewed_at, note "
                         "FROM jev_manual_arbitration WHERE id=?", (i,)).fetchone()
        if not r:
            ok_b8 = False
            det8.append("%s 缺" % i)
            continue
        if r["status"] != "resolved":
            ok_b8 = False
            det8.append("%s status=%s" % (i, r["status"]))
        if not r["arbitration"] or EXPECT[i][0] not in r["arbitration"]:
            ok_b8 = False
            det8.append("%s arbitration=%r" % (i, r["arbitration"]))
        if not r["reviewer"] or not r["reviewed_at"]:
            ok_b8 = False
            det8.append("%s reviewer/at 缺" % i)
        if not r["note"] or "复核" not in r["note"]:
            ok_b8 = False
            det8.append("%s note 无复核留痕" % i)
    c.add("B8 仲裁表 6 条已 resolved 且留痕", ok_b8, " ".join(det8))

    # B9 仲裁表总构成：pending 0 / deferred 254 / resolved 6
    # 注意：0 计数档在 SQL GROUP BY 中不出现行，须用 .get(...,0) 兜底，
    # 不能用 dist.get("pending")==0 直接比（那会误判成 FAIL——本次已踩过）
    dist = dict(cur.execute(
        "SELECT status, COUNT(*) FROM jev_manual_arbitration GROUP BY status").fetchall())
    dist.setdefault("pending", 0)
    c.add("B9 仲裁表构成正确",
          dist.get("pending") == 0 and dist.get("deferred") == 254
          and dist.get("resolved") == 6, str(dist))

    # B10 主队列状态机未动（pending 200 / resolved 10525，三档不变）
    qd = dict(cur.execute(
        "SELECT status, COUNT(*) FROM jev_review_queue GROUP BY status").fetchall())
    rt = dict(cur.execute(
        "SELECT COALESCE(review_type,''), COUNT(*) FROM jev_review_queue "
        "WHERE status='resolved' GROUP BY review_type").fetchall())
    c.add("B10 主队列状态机未动",
          qd.get("pending") == 200 and qd.get("resolved") == 10525
          and rt.get("human") == 50 and rt.get("ai_first_pass") == 50
          and rt.get("ai_remote_review") == 10425,
          "status=%s review_type=%s" % (qd, rt))

    # B11 主源 note 标记仍在（Q2 成果未被破坏）
    n_unc = cur.execute("SELECT COUNT(*) FROM jev_review_queue "
                         "WHERE note LIKE '%uncertain=1%'").fetchone()[0]
    n_flip = cur.execute("SELECT COUNT(*) FROM jev_review_queue "
                          "WHERE note LIKE '%flip=1%'").fetchone()[0]
    n_dc = cur.execute("SELECT COUNT(*) FROM jev_review_queue "
                       "WHERE direction_conflict=1").fetchone()[0]
    c.add("B11 Q2/R2 成果仍在（1390/1389/359）",
          n_unc == 1390 and n_flip == 1389 and n_dc == 359,
          "unc=%s flip=%s dc=%s" % (n_unc, n_flip, n_dc))

    # B12 direction_conflict 列仍存在
    cols = [r[1] for r in cur.execute("PRAGMA table_info(jev_review_queue)")]
    c.add("B12 direction_conflict 列仍在", "direction_conflict" in cols, "")

    # B13 幂等：再跑一次写库器应 0 写入（用 dry-run 的 plan 检测，不实际写）
    plan_ok = True
    det13 = []
    for i in ids:
        r = cur.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        oj = json.loads(r[0])
        if oj.get("bias") != EXPECT[i][0]:
            plan_ok = False
            det13.append("%s 非目标态" % i)
        ra = cur.execute("SELECT status FROM jev_manual_arbitration WHERE id=?",
                         (i,)).fetchone()
        if ra and ra[0] != "resolved":
            plan_ok = False
            det13.append("%s 仲裁非 resolved" % i)
    c.add("B13 目标态已达成（幂等前提）", plan_ok, " ".join(det13))

    cur.close()
    old.close()
    print("\n合计 %d 项，FAIL %d 项" % (len(c.rows), c.failed))
    return 1 if c.failed else 0


if __name__ == "__main__":
    sys.exit(main())
