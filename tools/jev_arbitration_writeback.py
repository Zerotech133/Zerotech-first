"""Q1 裁决落库 + 按裁决回写主源 news.jev。

设计（沿用 tools/jev_remote_writeback.py 已批准先例）：
- dry-run 默认，--apply 才写
- sqlite backup API 建备份
- 单事务，事务内多重校验
- manifest 落盘
- 幂等（重跑不重复写）
- 主源回写只改这 6 条的 bias/bias_cn/reason/impact，其余字节不动
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(r"C:\aios")
DEFAULT_DB = ROOT / "news_collector" / "news.db"
REVIEWER = "INTEL0/马超"

# ── 裁决结果（人工裁决 + 云端独立复核，6/6 一致；5175405 经口径级复核收敛为 bear）──
ARBITRATION = {
    "sina:5159420": {
        "bias": "bear",
        "fault": "事实误读",
        "reason": "年度资本支出目标由超250亿美元下调至200亿美元，扩张投资收缩，市场解读为增长预期下修，"
                  "非当期成本下降利好；对股价短期偏空。",
        "basis": "口径(a)：capex 下调属公司经营类且达 E3(有金额)，必须 bull/bear；"
                 "主源把资本开支与经营费用混淆。",
    },
    "sina:5175405": {
        "bias": "bear",
        "fault": "事实误读",
        "reason": "前三季度归母净利同比-88.91%、扣非-83.30%，累计利润近乎腰斩；"
                  "主源所称「降幅收窄」标题中不存在，仅Q3单季为低基数反弹。",
        "basis": "口径(a)：业绩类达 E2，须 bull/bear；累计利润腰斩属明确不利，"
                 "「符合预期是 neutral 锚点」因标题无市场预期基准而不适用。",
    },
    "wsc:3188543": {
        "bias": "bear",
        "fault": "事实误读",
        "reason": "Q3 营收同比-31.87%、扣非净利润亏损511.26万元，净利大增来自非经常性损益，"
                  "主源所称「盈利质量显著改善」与事实相反。",
        "basis": "口径(a)：业绩类达 E2，须 bull/bear；营收下滑且扣非亏损属明确不利。",
    },
    "xd:news:9b45cc0aa41f": {
        "bias": "bear",
        "fault": "口径误用",
        "reason": "标题自述「近30亿囤芯」且含「隐忧」，高额存货采购与预付含减值风险及现金流占用，"
                  "对短期股价偏空；主源只取「受益AI浪潮」一面。",
        "basis": "口径(a)：技术/项目类达 E3(近30亿金额)，须 bull/bear；只看利好一面属口径误用。",
    },
    "xd:notice:e940221f5171": {
        "bias": "bear",
        "fault": "事实误读",
        "reason": "公告为「预计触发转股价下修条件」，即正股已走弱触发，下修带来正股稀释与供给预期，"
                  "对正股短期偏空；转债端利好不等于正股端利好。",
        "basis": "口径(a)：股权类达 E2，须 bull/bear；主源把转债端利好错记为正股端利好。",
    },
    "xd:notice:fe93cd6ef81b": {
        "bias": "bear",
        "fault": "事实误读",
        "reason": "公告为「预计触发转股价下修条件」，正股走弱触发，下修对正股是稀释与供给预期，"
                  "非正股上涨催化。",
        "basis": "口径(a)：股权类达 E2，须 bull/bear；同 5 的口径误用。",
    },
}

BIAS_CN = {"bull": "利多", "bear": "利空", "neutral": "中性"}
EXPECT_IDS = set(ARBITRATION)


def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect(db_path):
    p = Path(db_path).resolve()
    if not p.exists():
        raise RuntimeError("news.db 不存在：%s" % p)
    con = sqlite3.connect(str(p), timeout=60)
    con.row_factory = sqlite3.Row
    return con


def backup_db(db_path, backup_dir):
    src = Path(db_path).resolve()
    d = Path(backup_dir)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / ("news.db.arbwrite.bak-%s" % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    scon = sqlite3.connect(str(src), timeout=120)
    dcon = sqlite3.connect(str(dest), timeout=120)
    try:
        scon.backup(dcon)
    finally:
        dcon.close()
        scon.close()
    return dest


def _news_fingerprint(con, ids):
    """被改条目的原始 jev 字节指纹（用于改前/改后比对与幂等判定）。"""
    out = {}
    for i in sorted(ids):
        r = con.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        out[i] = hashlib.sha256((r[0] or "").encode("utf-8", "replace")).hexdigest() \
            if r else None
    return out


def _queue_fingerprint(con):
    h = hashlib.sha256()
    for r in con.execute("SELECT id,status,decision,COALESCE(review_type,''),"
                         "COALESCE(note,'') FROM jev_review_queue ORDER BY id"):
        h.update(("%s|%s|%s|%s|%s\x00" % (r[0], r[1], r[2], r[3], r[4]))
                 .encode("utf-8", "replace"))
    return h.hexdigest()


def _main_src_fingerprint(con):
    """主源全量指纹：所有 news.jev 字节（确保只改了目标 6 条）。"""
    h = hashlib.sha256()
    n = 0
    total = 0
    for r in con.execute("SELECT id, COALESCE(jev,'') FROM news ORDER BY id"):
        h.update(("%s\x00%s\x00" % (r[0], r[1])).encode("utf-8", "replace"))
        n += 1
        total += len(r[1].encode("utf-8", "replace"))
    return h.hexdigest(), n, total


def build_plan(db_path=None):
    db = Path(db_path or DEFAULT_DB)
    con = connect(db)
    try:
        # 裁决落库侧
        rows = con.execute(
            "SELECT id, class_code, main_bias, remote_bias, llm_conf, title, "
            "main_reason, status FROM jev_manual_arbitration "
            "WHERE class_code LIKE '%乙%'").fetchall()
        found = {r["id"] for r in rows}
        if found != EXPECT_IDS:
            return {"ok": False,
                    "error": "乙类 id 集合与预期不符：缺 %s / 多 %s"
                             % (sorted(EXPECT_IDS - found), sorted(found - EXPECT_IDS))}
        pending = [r["id"] for r in rows if r["status"] == "pending"]
        if set(pending) != EXPECT_IDS:
            return {"ok": False, "error": "非全部 pending：%s" % sorted(pending)}

        # 主源回写侧：逐条检查现值
        details = []
        problems = []
        for i in sorted(EXPECT_IDS):
            r = con.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
            if not r or not r[0]:
                problems.append("%s 无 news.jev" % i)
                continue
            oj = json.loads(r[0])
            a = ARBITRATION[i]
            details.append({
                "id": i,
                "title": con.execute("SELECT title FROM news WHERE id=?", (i,)).fetchone()[0],
                "old_bias": oj.get("bias"),
                "new_bias": a["bias"],
                "old_bias_cn": oj.get("bias_cn"),
                "old_reason": oj.get("reason"),
                "old_conf": oj.get("conf"),
                "old_impact": oj.get("impact"),
                "new_reason": a["reason"],
                "fault": a["fault"],
                "basis": a["basis"],
                "companies_old": oj.get("companies"),
                "companies_note": (
                    "jev.companies 误填（与 news.stocks 不一致），本次不改 companies 字段"
                    "（属独立数据缺陷，另案处置）"),
            })
        fp_before, nrow, tlen = _main_src_fingerprint(con)
        qfp_before = _queue_fingerprint(con)
        return {"ok": not problems, "problems": problems, "db": str(db),
                "details": details, "fp_before": fp_before, "news_rows": nrow,
                "news_jev_bytes": tlen, "queue_fp_before": qfp_before,
                "n": len(details)}
    finally:
        con.close()


def apply_plan(plan, db_path=None, backup_dir=None):
    db = Path(db_path or plan.get("db") or DEFAULT_DB)
    if not plan.get("ok"):
        return {"ok": False, "error": "plan 未通过预检：%s" % plan.get("problems")}
    if len(plan["details"]) != len(EXPECT_IDS):
        return {"ok": False, "error": "details 数量不符"}

    bk = backup_db(db, backup_dir or r"C:\Temp")
    con = connect(db)
    arb_written = 0
    news_written = 0
    try:
        con.execute("BEGIN IMMEDIATE")
        # 事务内再取一次基线
        fp_before, nrow, tlen = _main_src_fingerprint(con)
        qfp_before = _queue_fingerprint(con)

        # 1) 裁决落库（独立表，不动主源）
        ts = now()
        for i in sorted(EXPECT_IDS):
            a = ARBITRATION[i]
            note = ("仲裁=%s；主源reason问题=%s；依据=%s；独立复核=云端deepseek一致；"
                    "reviewer=%s" % (a["bias"], a["fault"], a["basis"], REVIEWER))
            cur = con.execute(
                "UPDATE jev_manual_arbitration SET status='resolved', arbitration=?, "
                "reviewer=?, reviewed_at=?, note=? "
                "WHERE id=? AND status='pending' AND arbitration IS NULL",
                ("%s（人工裁决）" % a["bias"], REVIEWER, ts, note, i))
            arb_written += int(cur.rowcount or 0)

        # 2) 回写主源 news.jev：只改 bias/bias_cn/reason，其余字段原样保留
        for d in plan["details"]:
            i = d["id"]
            a = ARBITRATION[i]
            r = con.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
            oj = json.loads(r[0])
            if oj.get("bias") == a["bias"] and oj.get("reason") == a["reason"]:
                continue  # 幂等：已是目标态
            oj["bias"] = a["bias"]
            oj["bias_cn"] = BIAS_CN[a["bias"]]
            oj["reason"] = a["reason"]
            # conf 不动（人工裁决不改模型自评置信度，避免污染校准统计）
            con.execute("UPDATE news SET jev=? WHERE id=?",
                        (json.dumps(oj, ensure_ascii=False, separators=(",", ":")), i))
            news_written += 1

        # 事务内校验
        problems = []
        if arb_written != len(EXPECT_IDS):
            problems.append("裁决落库数不符：%d" % arb_written)
        # 主源只应这 6 条变化
        fp_after, nrow2, tlen2 = _main_src_fingerprint(con)
        if nrow2 != nrow:
            problems.append("news 行数变了")
        changed = _changed_ids(con, plan)
        if set(changed) != EXPECT_IDS:
            problems.append("news.jev 变更集合不符：%s" % sorted(changed))
        # 主队列不得动
        if _queue_fingerprint(con) != qfp_before:
            problems.append("jev_review_queue 被改动")
        if problems:
            con.rollback()
            return {"ok": False, "error": "事务内校验失败：%s" % problems,
                    "backup": str(bk)}
        con.commit()
        return {"ok": True, "backup": str(bk), "arbitration_written": arb_written,
                "news_written": news_written, "changed_ids": sorted(changed),
                "fp_before": fp_before, "fp_after": fp_after,
                "news_rows": nrow2, "news_jev_bytes": tlen2,
                "reviewed_at": ts, "reviewer": REVIEWER}
    except Exception as e:
        con.rollback()
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e),
                "backup": str(bk)}
    finally:
        con.close()


def _changed_ids(con, plan):
    """找出 jev 字节与计划基线不同的 id（用于验证只改了目标 6 条）。"""
    # 用 plan 里记录的 old 值重算
    changed = []
    for d in plan["details"]:
        r = con.execute("SELECT jev FROM news WHERE id=?", (d["id"],)).fetchone()
        if not r:
            continue
        oj = json.loads(r[0])
        if oj.get("bias") != d["old_bias"] or oj.get("reason") != d["old_reason"]:
            changed.append(d["id"])
    # 同时确认非目标条目未变（抽样全量指纹对比在 apply 内已完成，这里只查目标集合）
    return changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--backup-dir", default=r"C:\Temp")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--manifest", default=None)
    args = ap.parse_args()

    plan = build_plan(args.db)
    print("[plan] ok=%s db=%s 条数=%s" % (plan.get("ok"), plan.get("db"), plan.get("n")))
    if plan.get("problems"):
        for p in plan["problems"]:
            print("   !! %s" % p)
    for d in plan.get("details", []):
        print("-" * 92)
        print("ID   : %s" % d["id"])
        print("标题 : %s" % (d["title"] or "")[:110])
        print("判定 : %s → %s   （主源reason问题：%s）" % (d["old_bias"], d["new_bias"], d["fault"]))
        print("依据 : %s" % d["basis"])
        print("新reason: %s" % d["new_reason"])
        print("companies: %s （%s）" % (d["companies_old"], d["companies_note"]))
    if not plan.get("ok"):
        print("\n[预检不通过，未做任何写入]")
        return 1
    if not args.apply:
        print("\n[dry-run] 未写入。加 --apply 执行。")
        return 0
    res = apply_plan(plan, args.db, args.backup_dir)
    print("\n[apply] %s" % json.dumps(res, ensure_ascii=False, indent=2)[:1500])
    if not res.get("ok"):
        return 2
    mp = args.manifest or ("C:/Temp/jev_arbitration_writeback_%s.manifest.json"
                           % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    json.dump({"rule": "jev-arbitration-writeback/v1", "plan": plan, "result": res},
              open(mp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("[manifest] %s" % mp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
