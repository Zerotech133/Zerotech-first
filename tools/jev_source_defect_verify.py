"""缺陷登记 + 子类落库 独立验收器（不 import 写库器）。"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = r"C:\aios\news_collector\news.db"

EXPECT_SUB = {"甲1": 2, "甲2": 9, "甲3": 27, "甲4": 32, "甲5": 37}
EXPECT_D2 = 10
EXPECT_LEGACY = 200


class C(object):
    def __init__(self):
        self.rows = []
        self.fail = 0

    def add(self, name, ok, detail=""):
        self.rows.append(ok)
        if not ok:
            self.fail += 1
        print("%s   %-36s %s" % ("PASS" if ok else "FAIL", name, detail))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DEFAULT_DB)
    args = ap.parse_args()
    con = sqlite3.connect("file:%s?mode=ro" % Path(args.db).as_posix(), uri=True)
    con.row_factory = sqlite3.Row
    c = C()

    # C1 加列存在
    cols = [r[1] for r in con.execute("PRAGMA table_info(jev_manual_arbitration)")]
    c.add("C1 subclass 列已加", "subclass_code" in cols and "subclass_reason" in cols,
          str([x for x in cols if x.startswith("subclass")]))

    # C2 甲类子类分布
    got = dict(con.execute(
        "SELECT COALESCE(subclass_code,''), COUNT(*) FROM jev_manual_arbitration "
        "WHERE class_code LIKE '甲%' GROUP BY 1").fetchall())
    c.add("C2 甲类子类分布正确", got == EXPECT_SUB, "库=%s" % got)

    # C3 非甲类未被误标
    n_bad = con.execute(
        "SELECT COUNT(*) FROM jev_manual_arbitration "
        "WHERE class_code NOT LIKE '甲%' AND subclass_code IS NOT NULL").fetchone()[0]
    c.add("C3 非甲类未误标子类", n_bad == 0, "误标 %d" % n_bad)

    # C4 甲类 107 条全部有子类且 reason 非空
    n_no = con.execute(
        "SELECT COUNT(*) FROM jev_manual_arbitration WHERE class_code LIKE '甲%' "
        "AND (subclass_code IS NULL OR subclass_code='' OR subclass_reason IS NULL "
        "OR subclass_reason='')").fetchone()[0]
    c.add("C4 甲类子类无缺失", n_no == 0, "缺 %d" % n_no)

    # C5 缺陷表存在
    tabs = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")]
    c.add("C5 jev_source_defect 表存在", "jev_source_defect" in tabs, "")

    # C6 D2 登记 10 条
    n = con.execute("SELECT COUNT(*) FROM jev_source_defect "
                    "WHERE defect_type='D2_bias_reason_conflict'").fetchone()[0]
    c.add("C6 D2 缺陷登记 10 条", n == EXPECT_D2, "库=%d" % n)

    # C7 D2 每条都有 expect_bias / detail / 复核来源 / 状态
    n_bad = con.execute(
        "SELECT COUNT(*) FROM jev_source_defect WHERE defect_type='D2_bias_reason_conflict' "
        "AND (expect_bias IS NULL OR expect_bias='' OR detail IS NULL OR detail='' "
        "OR review_source IS NULL OR review_source='' OR status IS NULL)").fetchone()[0]
    c.add("C7 D2 条目字段完整", n_bad == 0, "不完整 %d" % n_bad)

    # C8 D2 涉及 10 个不同 id
    n_u = con.execute("SELECT COUNT(DISTINCT id) FROM jev_source_defect "
                      "WHERE defect_type='D2_bias_reason_conflict'").fetchone()[0]
    c.add("C8 D2 id 去重后 10 个", n_u == EXPECT_D2, "库=%d" % n_u)

    # C9 legacy 标记 200 条
    n = con.execute("SELECT COUNT(*) FROM jev_review_queue "
                    "WHERE review_type='legacy_manual_queue'").fetchone()[0]
    c.add("C9 legacy_manual_queue 标记 200 条", n == EXPECT_LEGACY, "库=%d" % n)

    # C10 legacy 标记的全是 pending
    n_bad = con.execute("SELECT COUNT(*) FROM jev_review_queue "
                        "WHERE review_type='legacy_manual_queue' AND status<>'pending'"
                        ).fetchone()[0]
    c.add("C10 legacy 标记全在 pending", n_bad == 0, "越界 %d" % n_bad)

    # C11 主队列状态机未动
    st = dict(con.execute("SELECT status, COUNT(*) FROM jev_review_queue "
                           "GROUP BY status").fetchall())
    rt = dict(con.execute("SELECT COALESCE(review_type,''), COUNT(*) "
                          "FROM jev_review_queue WHERE status='resolved' "
                          "GROUP BY review_type").fetchall())
    c.add("C11 主队列状态机未动",
          st.get("pending") == 200 and st.get("resolved") == 10525
          and rt.get("human") == 50 and rt.get("ai_first_pass") == 50
          and rt.get("ai_remote_review") == 10425,
          "status=%s rt=%s" % (st, rt))

    # C11b pending 档的 decision 不得被写；note 只允许为「远端复核已派发」标记
    # 变异测试 M6 实证：给 pending 条目写 decision 时，只校验 status/review_type 的验收器
    # 不会变红 —— 必须显式校验 pending 档 decision 为空。
    #
    # ★口径修正（2026-12-10，本轮 pending200 授权后）：
    #   老判据要求 pending 档 note 全空，但本轮 jev_pending200_remote_review.py
    #   按授权给 199 条 pending 追加了 ' remote_review_pending=1' 标记（仅标记、
    #   改状态机、无裁决内容）。老判据因此假红。
    #   修正口径：note 允许为空或**恰好等于该标记**；任何其他内容仍判越权。
    #   变异测试 M6 的探测能力保留 —— 写 decision 照样变红。
    pend_dec = con.execute(
        "SELECT COUNT(*) FROM jev_review_queue WHERE status='pending' "
        "AND COALESCE(decision,'') NOT IN ('','None')").fetchone()[0]
    pend_note_bad = con.execute(
        "SELECT COUNT(*) FROM jev_review_queue WHERE status='pending' "
        "AND note IS NOT NULL AND note<>'' "
        "AND TRIM(note)<>'remote_review_pending=1'").fetchone()[0]
    pend_note_marked = con.execute(
        "SELECT COUNT(*) FROM jev_review_queue WHERE status='pending' "
        "AND TRIM(note)='remote_review_pending=1'").fetchone()[0]
    c.add("C11b pending 档 decision 未被写、note 仅为远端复核标记",
          pend_dec == 0 and pend_note_bad == 0,
          "decision非空=%d note越权内容=%d 已标记=%d"
          % (pend_dec, pend_note_bad, pend_note_marked))

    # C11c resolved 档 decision 分布未变
    # ★口径修正（2026-12-10）：4095/4940/1390 是**远端档 ai_remote_review 内部**的分布，
    # 不是 resolved 全档分布。全档含 human 50 + ai_first_pass 50 两档，
    # 实际基线为 correct 4162 / wrong 4968 / uncertain 1395（已用写库前备份独立比对确认）。
    # 这里按 review_type 分档校验，避免再次混淆两个口径。
    dec_all = dict(con.execute(
        "SELECT COALESCE(decision,''), COUNT(*) FROM jev_review_queue "
        "WHERE status='resolved' GROUP BY decision").fetchall())
    dec_rr = dict(con.execute(
        "SELECT COALESCE(decision,''), COUNT(*) FROM jev_review_queue "
        "WHERE status='resolved' AND review_type='ai_remote_review' "
        "GROUP BY decision").fetchall())
    c.add("C11c resolved decision 分布未变（全档）",
          dec_all.get("correct") == 4162 and dec_all.get("wrong") == 4968
          and dec_all.get("uncertain") == 1395, str(dec_all))
    c.add("C11d 远端档 decision 分布未变",
          dec_rr.get("correct") == 4095 and dec_rr.get("wrong") == 4940
          and dec_rr.get("uncertain") == 1390, str(dec_rr))

    # C12 Q1 裁决成果仍在
    d = dict(con.execute("SELECT status, COUNT(*) FROM jev_manual_arbitration "
                          "GROUP BY status").fetchall())
    c.add("C12 仲裁表 resolved6/deferred254", d.get("resolved") == 6
          and d.get("deferred") == 254, str(d))

    # C13 Q2/R2 成果仍在
    u = con.execute("SELECT COUNT(*) FROM jev_review_queue "
                    "WHERE note LIKE '%uncertain=1%'").fetchone()[0]
    f = con.execute("SELECT COUNT(*) FROM jev_review_queue "
                    "WHERE note LIKE '%flip=1%'").fetchone()[0]
    dc = con.execute("SELECT COUNT(*) FROM jev_review_queue "
                      "WHERE direction_conflict=1").fetchone()[0]
    c.add("C13 Q2/R2 成果仍在", u == 1390 and f == 1389 and dc == 359,
          "unc=%s flip=%s dc=%s" % (u, f, dc))

    # C14 主源未被本工具改动（6 条已裁决 + 其余全未动）
    n_bull = con.execute(
        "SELECT COUNT(*) FROM news WHERE jev IS NOT NULL AND jev<>'' "
        "AND json_extract(jev,'$.bias')='bull' AND id IN "
        "(SELECT id FROM jev_manual_arbitration WHERE class_code LIKE '乙%')").fetchone()[0]
    c.add("C14 乙类 6 条已非 bull", n_bull == 0, "仍 bull %d" % n_bull)

    con.close()
    print("\n合计 %d 项，FAIL %d 项" % (len(c.rows), c.fail))
    return 1 if c.fail else 0


if __name__ == "__main__":
    sys.exit(main())
