"""落库三件事（全部只加列/加表，不动主源 jev 内容）：

1. jev_manual_arbitration 加 subclass_code / subclass_reason 列
   → 甲类 107 条按结构特征细分（甲1~甲5），供下游按子类处置
2. 新建 jev_source_defect 表
   → 登记本轮查明的两类数据缺陷：
      D1 companies 张冠李戴（nev.companies 与 news.stocks 不一致）
      D2 bias/reason 因果倒置或硬冲突（10 条已独立复核定案）
3. jev_review_queue 的 pending 200 条：只加 review_type='legacy_manual_queue' 标记
   → 标明这批来自人工队列入口（meter 显示 jev-latest/cloud + 本地 9b），
     从未进入远端复核（delivered 命中 0/200）
   不改 decision/status（改档属状态机变更，不在授权内）
"""
import argparse
import datetime as dt
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(r"C:\aios")
DEFAULT_DB = ROOT / "news_collector" / "news.db"

# ── 缺陷 D2：10 条已定案（我的判读 + 云端独立复核一致）──
D2 = [
    ("wsc:3175847", "bear", "bull", "硬冲突",
     "reason 明写「属利好」却标 bear；剥离 Costa 优化资产负债表、释放现金流、聚焦主业，对可口可乐股价偏正面。"),
    ("wsc:3175023", "bull", "neutral", "硬冲突",
     "reason 明写「对大宗商品整体构成利空」却标 bull；供给增加→油价下跌→利空，方向正确但标签反了。"),
    ("sina:5120687", "bear", "bear", "因果倒置",
     "reason 把定增（股本供给增加）说成「增加资金流入，利好A股」；供给增加对股价偏空，reason 与 bias 同向但因果错误。"),
    ("wsc:3174829", "bear", "bear", "硬冲突",
     "reason 明写「对股价构成利好支撑」却标 bear；新股发行扩大股本→摊薄→bear 标签对，reason 结论与标签相反。"),
    ("world:cnbc:e3e17cab66f92a5c", "bull", "bear", "硬冲突",
     "reason 明写「对油价构成利空压力」却标 bull；俄罗斯柴油供应增加→压价→bear，方向对但标签反了。"),
    ("sina:5132969", "bull", "bear", "因果倒置",
     "「库存增加→提升供应预期→推高油价」方向倒置：供应增加应压价。"),
    ("sina:5136604", "bull", "neutral", "因果倒置",
     "「出口限制放宽→供应增加→提振」方向倒置：供应增加应压价；且属政策/地缘类无明确A股标的，可判 neutral。"),
    ("wsc:3171019", "bull", "bear", "因果倒置",
     "「管道重启→原油供应恢复→利好商品市场」方向倒置：供应恢复应压价。"),
    ("wsc:3173465", "bull", "neutral", "因果倒置",
     "「释放战略柴油储备→增加供应→利好商品」方向倒置：释放储备增加供给应压价；属政策类无明确A股标的，可判 neutral。"),
    ("sina:5116103", "bull", "bull", "因果倒置",
     "「储气库关闭或释放天然气供应→利好商品市场」表述错位：关闭意味着供应弹性收紧，与「释放供应」不是一回事。"),
]

SUBCLASS_DEF = {
    "甲1": "供给冲击且有量级(E3)",
    "甲2": "供给冲击但无量级",
    "甲3": "价格/供需事实且有量级(E3)",
    "甲4": "价格/供需事实但无量级",
    "甲5": "无供给/价格特征词（异质区）",
}

FACTS = re.compile(
    r"(涨|跌|上涨|下跌|涨幅|跌幅|价格|报价|指数|库存|产能|产量|出口|进口|"
    r"供给|供应|需求|短缺|过剩|紧张|宽松|减产|增产|复产|停产|中断|关闭|关停|封锁|"
    r"制裁|关税|协议|达成|签署|OPEC|欧佩克|配额|飓风|台风|地震|袭击|冲突|战争)")
E3 = re.compile(r"[0-9]+(\.[0-9]+)?\s*(%|亿|万|吨|桶|美元|元|万桶)")
SUPPLY_SHOCK = re.compile(
    r"(减产|停产|关停|关闭|中断|断供|飓风|台风|地震|罢工|制裁|封锁|禁运|"
    r"爆炸|起火|泄漏|事故|撤离)")


def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def classify_jia(title):
    t = title or ""
    has_fact = bool(FACTS.search(t))
    has_e3 = bool(E3.search(t))
    is_supply = bool(SUPPLY_SHOCK.search(t))
    if is_supply and has_e3:
        return "甲1", SUBCLASS_DEF["甲1"]
    if is_supply:
        return "甲2", SUBCLASS_DEF["甲2"]
    if has_fact and has_e3:
        return "甲3", SUBCLASS_DEF["甲3"]
    if has_fact:
        return "甲4", SUBCLASS_DEF["甲4"]
    return "甲5", SUBCLASS_DEF["甲5"]


def backup_db(db_path, backup_dir):
    src = Path(db_path).resolve()
    d = Path(backup_dir)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / ("news.db.subclass.bak-%s" % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    s = sqlite3.connect(str(src), timeout=120)
    t = sqlite3.connect(str(dest), timeout=120)
    try:
        s.backup(t)
    finally:
        t.close()
        s.close()
    return dest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--backup-dir", default=r"C:\Temp")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    db = Path(args.db)
    con = sqlite3.connect(str(db), timeout=60)
    con.row_factory = sqlite3.Row

    # ── 预检 ──
    cols = [r[1] for r in con.execute("PRAGMA table_info(jev_manual_arbitration)")]
    need_new_col = "subclass_code" not in cols
    tabs = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")]
    need_new_tab = "jev_source_defect" not in tabs

    jia_rows = con.execute(
        "SELECT id, title FROM jev_manual_arbitration WHERE class_code LIKE '甲%'"
    ).fetchall()
    pend = con.execute(
        "SELECT id FROM jev_review_queue WHERE status='pending'").fetchall()
    plan_sub = {}
    for r in jia_rows:
        code, why = classify_jia(r["title"])
        plan_sub[r["id"]] = (code, why)

    sub_dist = {}
    for v in plan_sub.values():
        sub_dist[v[0]] = sub_dist.get(v[0], 0) + 1

    print("[plan] 甲类 %d 条，pending %d 条" % (len(jia_rows), len(pend)))
    print("[plan] 甲类子类分布: %s" % dict(sorted(sub_dist.items())))
    print("[plan] 需加列 subclass_code: %s；需建表 jev_source_defect: %s"
          % (need_new_col, need_new_tab))
    print("[plan] D2 缺陷登记 %d 条" % len(D2))

    if not args.apply:
        print("\n[dry-run] 未写入。加 --apply 执行。")
        con.close()
        return 0

    bk = backup_db(db, args.backup_dir)
    print("[backup] %s" % bk)
    ts = now()
    try:
        con.execute("BEGIN IMMEDIATE")
        # 1) 加列
        if need_new_col:
            con.execute("ALTER TABLE jev_manual_arbitration "
                        "ADD COLUMN subclass_code TEXT")
            con.execute("ALTER TABLE jev_manual_arbitration "
                        "ADD COLUMN subclass_reason TEXT")
        # 2) 建表
        con.execute("""CREATE TABLE IF NOT EXISTS jev_source_defect (
            id TEXT PRIMARY KEY,
            defect_type TEXT NOT NULL,
            detail TEXT,
            main_bias TEXT,
            expect_bias TEXT,
            severity TEXT,
            review_source TEXT,
            reviewer TEXT,
            reviewed_at TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            note TEXT,
            created_at TEXT)""")
        # 3) 甲类子类落库
        sub_written = 0
        for nid, (code, why) in plan_sub.items():
            cur = con.execute(
                "UPDATE jev_manual_arbitration SET subclass_code=?, subclass_reason=? "
                "WHERE id=? AND (subclass_code IS NULL OR subclass_code='')",
                (code, why, nid))
            sub_written += int(cur.rowcount or 0)
        # 4) D2 缺陷登记
        d2_written = 0
        for nid, mb, eb, ft, detail in D2:
            cur = con.execute(
                "INSERT OR IGNORE INTO jev_source_defect "
                "(id,defect_type,detail,main_bias,expect_bias,severity,review_source,"
                "reviewer,reviewed_at,status,note,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (nid, "D2_bias_reason_conflict", detail, mb, eb,
                 "high", "cloud:deepseek-v4-flash(independent)+INTEL0",
                 "INTEL0/马超", ts, "open",
                 "已定案：reason 与 bias 冲突或因果倒置；云端独立复核与主审判读一致", ts))
            d2_written += int(cur.rowcount or 0)
        # 5) pending 200 标记 review_type（不改 status/decision）
        p_written = 0
        for r in pend:
            cur = con.execute(
                "UPDATE jev_review_queue SET review_type='legacy_manual_queue' "
                "WHERE id=? AND status='pending' AND COALESCE(review_type,'')=''",
                (r["id"],))
            p_written += int(cur.rowcount or 0)

        # 事务内校验
        problems = []
        got = dict(con.execute(
            "SELECT COALESCE(subclass_code,''), COUNT(*) FROM jev_manual_arbitration "
            "WHERE class_code LIKE '甲%' GROUP BY 1").fetchall())
        if got != sub_dist:
            problems.append("子类分布不符：库=%s 计划=%s" % (got, sub_dist))
        n_d2 = con.execute(
            "SELECT COUNT(*) FROM jev_source_defect WHERE defect_type='D2_bias_reason_conflict'"
        ).fetchone()[0]
        if n_d2 != len(D2):
            problems.append("D2 登记数不符：%d" % n_d2)
        n_leg = con.execute(
            "SELECT COUNT(*) FROM jev_review_queue WHERE review_type='legacy_manual_queue'"
        ).fetchone()[0]
        if n_leg != len(pend):
            problems.append("legacy 标记数不符：%d != %d" % (n_leg, len(pend)))
        st = dict(con.execute(
            "SELECT status, COUNT(*) FROM jev_review_queue GROUP BY status").fetchall())
        if st.get("pending") != 200 or st.get("resolved") != 10525:
            problems.append("主队列状态机被改动：%s" % st)
        if problems:
            con.rollback()
            print("[apply] 事务内校验失败，已回滚：%s" % problems)
            con.close()
            return 2
        con.commit()
        print("[apply] 成功：子类写入 %d 条（甲 %d）、D2 登记 %d 条、legacy 标记 %d 条"
              % (sub_written, len(jia_rows), d2_written, p_written))
        print("[apply] 主队列状态机未动：%s" % st)
        con.close()
        return 0
    except Exception as e:
        con.rollback()
        print("[apply] 失败已回滚：%s: %s" % (type(e).__name__, e))
        con.close()
        return 3


if __name__ == "__main__":
    sys.exit(main())
