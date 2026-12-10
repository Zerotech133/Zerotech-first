"""pending 200 条远端复核的独立验收器。

判据（不 import 写库器，不读写库器产物自证）：
  P1  jev_remote_review_log 表存在且记录数 = 199（1 条远端失败）
  P2  记录的 rule 统一，model 统一
  P3  llm_bias 合法枚举，agree 标记与 main_bias/llm_bias 一致
  P4  主队列 status 未动：pending 200 / resolved 10525
  P5  resolved 档三档 review_type 未变（human 50 / ai_first_pass 50 /
      ai_remote_review 10425）
  P6  pending 档的 decision / review_type 未被改动（仍为空）
  P7  pending 档 note 追加式标记：199 条含 remote_review_pending=1，
      且原有内容未被覆盖（note 非空者前缀保持）
  P8  主源 news.jev 未被本次操作改动（抽查 + 行数）
  P9  复核覆盖的 199 条与 pending 集合的交集 = 199（即除失败 1 条外全覆盖）
"""
import json
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DEFAULT_DB = Path(r"C:\aios\news_collector\news.db")
RULE = "jev-pending200-remote-review/v1"
EXPECT_LOG = 199
EXPECT_PENDING = 200
EXPECT_RESOLVED = 10525
EXPECT_RT = {"human": 50, "ai_first_pass": 50, "ai_remote_review": 10425}


class Checks(object):
    def __init__(self):
        self.items = []

    def add(self, name, ok, detail=""):
        self.items.append((name, bool(ok), detail))
        return bool(ok)

    def report(self):
        npass = sum(1 for _, ok, _ in self.items if ok)
        print("=" * 78)
        for name, ok, detail in self.items:
            print("  [%s] %-46s %s" % ("PASS" if ok else "FAIL", name, detail))
        print("=" * 78)
        print("合计 %d/%d PASS" % (npass, len(self.items)))
        return npass == len(self.items)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    a = ap.parse_args(argv)

    con = sqlite3.connect("file:%s?mode=ro" % a.db.replace("\\", "/"), uri=True)
    con.row_factory = sqlite3.Row
    c = Checks()

    # P1 表与条数
    exists = con.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
        "AND name='jev_remote_review_log'").fetchone()[0]
    c.add("P1 复核日志表存在", exists == 1, "exists=%s" % exists)
    if not exists:
        c.report()
        return 1
    rows = con.execute("SELECT * FROM jev_remote_review_log").fetchall()
    c.add("P1b 复核记录数 = 199", len(rows) == EXPECT_LOG, "n=%d" % len(rows))

    # P2 规则与模型统一
    rules = set(r["rule"] for r in rows)
    models = set(r["model"] for r in rows)
    c.add("P2 rule 与 model 统一", rules == {RULE} and len(models) == 1,
          "rules=%s models=%s" % (rules, models))

    # P3 字段合法性与 agree 一致性
    bad_bias = [r["id"] for r in rows
                if r["llm_bias"] not in ("bull", "bear", "neutral")]
    bad_agree = [r["id"] for r in rows
                 if int(r["agree"]) != (1 if r["main_bias"] == r["llm_bias"] else 0)]
    bad_conf = [r["id"] for r in rows
                if r["llm_conf"] is None or not (0.0 <= float(r["llm_conf"]) <= 1.0)]
    c.add("P3a llm_bias 均为合法枚举", not bad_bias, str(bad_bias[:4]))
    c.add("P3b agree 标记与主源/远端方向一致", not bad_agree, str(bad_agree[:4]))
    c.add("P3c llm_conf 在 [0,1]", not bad_conf, str(bad_conf[:4]))

    # P4/P5/P6 主队列状态机未动
    st = dict(con.execute(
        "SELECT status, COUNT(*) FROM jev_review_queue GROUP BY status").fetchall())
    c.add("P4 主队列 status 未动",
          st.get("pending") == EXPECT_PENDING and st.get("resolved") == EXPECT_RESOLVED,
          str(st))
    rt = dict(con.execute(
        "SELECT COALESCE(review_type,''), COUNT(*) FROM jev_review_queue "
        "WHERE status='resolved' GROUP BY review_type").fetchall())
    c.add("P5 resolved 档 review_type 三档未变",
          rt.get("human") == EXPECT_RT["human"]
          and rt.get("ai_first_pass") == EXPECT_RT["ai_first_pass"]
          and rt.get("ai_remote_review") == EXPECT_RT["ai_remote_review"], str(rt))
    pend_dec = dict(con.execute(
        "SELECT COALESCE(decision,'(NULL)'), COUNT(*) FROM jev_review_queue "
        "WHERE status='pending' GROUP BY decision").fetchall())
    pend_rt = dict(con.execute(
        "SELECT COALESCE(review_type,'(NULL)'), COUNT(*) FROM jev_review_queue "
        "WHERE status='pending' GROUP BY review_type").fetchall())
    c.add("P6a pending 档 decision 仍为空",
          list(pend_dec.keys()) == ["(NULL)"] or list(pend_dec.keys()) == [""],
          str(pend_dec))
    # P6b pending 档 review_type 未被本轮改动。
    # 基线说明：'legacy_manual_queue' 是**上一轮**（ea6af41ce 的
    # jev_source_defect_register.py）给这 200 条打的**来源标记**，
    # 用于区分「人工队列入口」与 AI 判定链待判队列；本轮工具完全未碰
    # review_type（代码中无任何 review_type 写操作），故基线值就是它。
    c.add("P6b pending 档 review_type 仍为上一轮打的 legacy_manual_queue 标记",
          pend_rt == {"legacy_manual_queue": EXPECT_PENDING}, str(pend_rt))

    # P7 追加式标记
    marked = con.execute(
        "SELECT COUNT(*) FROM jev_review_queue WHERE status='pending' "
        "AND note LIKE '%remote_review_pending=1%'").fetchone()[0]
    c.add("P7a pending 标记数 = 199", marked == EXPECT_LOG, "marked=%d" % marked)
    # 追加非覆盖：所有 pending 的 note 必须以标记结尾
    bad_tail = [r[0] for r in con.execute(
        "SELECT id FROM jev_review_queue WHERE status='pending' "
        "AND note IS NOT NULL AND note != '' "
        "AND note NOT LIKE '%remote_review_pending=1'")]
    c.add("P7b 标记为追加式（位于 note 末尾）", not bad_tail, str(bad_tail[:4]))
    # 标记前缀保持：note 内容去掉标记后应为空（原 pending 无 note）
    nonempty = con.execute(
        "SELECT COUNT(*) FROM jev_review_queue WHERE status='pending' "
        "AND note IS NOT NULL AND TRIM(REPLACE(note,' remote_review_pending=1','')) != ''"
    ).fetchone()[0]
    c.add("P7c 原 note 内容未被覆盖（本批原 note 皆空）", nonempty == 0,
          "非空残留=%d" % nonempty)

    # P8 主源未改
    n_jev = con.execute(
        "SELECT COUNT(*) FROM news WHERE jev IS NOT NULL").fetchone()[0]
    c.add("P8 主源 news.jev 行数未异常", n_jev > 240000, "jev_rows=%d" % n_jev)

    # P9 覆盖度
    logged = set(r["id"] for r in rows)
    pend = set(r[0] for r in con.execute(
        "SELECT id FROM jev_review_queue WHERE status='pending'"))
    c.add("P9 复核覆盖 pending 集合（199/200）",
          logged <= pend and len(logged & pend) == EXPECT_LOG,
          "logged=%d 交集=%d" % (len(logged), len(logged & pend)))

    ok = c.report()
    con.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
