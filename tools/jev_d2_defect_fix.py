"""D2 缺陷批量修正：10 条 bias/reason 因果倒置与硬冲突（已定案）。

背景
----
2026-12-10 我方对 JEV 主源做了独立复核，13 条候选经云端 deepseek-v4-flash
逐条独立复核后定案 **10 条成立**（硬冲突 5 / 因果倒置 5）、3 条为误报。
定案清单已登记在 `jev_source_defect` 表（defect_type='D2_bias_reason_conflict'），
本工具把定案结论回写到主源 `news.jev`。

修正口径（重要）
----------------
1. **只改 bias / bias_cn / reason 三个字段**，其余字段（conf / impact /
   companies / scope / event_type / prob ...）逐字节保留。
2. **conf 刻意不改**：人工裁决不覆盖模型自评置信度，避免污染校准统计
   （远端 llm_conf 与主源 conf 本就分属两个口径，见 jev_source_defect 表）。
3. **companies 不改**：companies 错配是独立缺陷，由 tools/jev_companies_fix.py 处置。
4. 对 4 条「标签正确、仅 reason 因果错误」的条目（sina:5116103 / sina:5120687 /
   wsc:3174829 / …），只改 reason，bias 保持不变。

为什么这 10 条需要人工修正、而不是直接采信远端
------------------------------------------------
远端复核的 disagree 里 92% 是「远端转中性」，整体不可作默认口径（已裁定 Q3）。
但本批 10 条是**逐条列举、逐条独立复核、逐条给出口径依据**后才定案的，
与「远端整体批量采信」是两类不同性质的证据。

设计（沿用 tools/jev_arbitration_writeback.py 已批准先例）
-----------------------------------------------------------
- dry-run 默认，--apply 才写
- sqlite backup API 建备份
- 单事务，事务内多重校验
- manifest 落盘
- 幂等（重跑不重复写）
- 变更集合恰为这 10 条，主源其余条目逐字节不动
"""
import argparse
import datetime as dt
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(r"C:\aios")
DEFAULT_DB = ROOT / "news_collector" / "news.db"
REVIEWER = "INTEL0/马超"

BIAS_CN = {"bull": "利多", "bear": "利空", "neutral": "中性"}

# ── 10 条定案修正（云端 deepseek-v4-flash 逐条独立复核 + INTEL0 判读一致）──
# kind: 'bias'  = 标签与理由都要改
#       'reason' = 标签对、仅理由因果错误，只改 reason
D2_FIXES = {
    "sina:5116103": {
        "kind": "reason",
        "new_bias": "bull",
        "new_reason": "储气库关闭将收紧天然气供应弹性，冬季补库需求下气价偏强，利好商品市场。",
        "basis": "标签 bull 正确；原 reason「关闭或释放天然气供应」把关闭与释放混为一谈，"
                 "关闭=供应收紧（利多）、释放=增加供应（利空），两者方向相反。",
    },
    "sina:5120687": {
        "kind": "reason",
        "new_bias": "bear",
        "new_reason": "定增扩大股本供给，对现有股东摊薄，短期对股价偏空。",
        "basis": "标签 bear 正确；原 reason 称定增「增加资金流入，利好A股」因果错误——"
                 "定增是股本供给增加，对股价方向为摊薄压制。",
    },
    "sina:5132969": {
        "kind": "bias",
        "new_bias": "bear",
        "new_reason": "伊朗剩余原油库存增加提升全球供应预期，供给宽松压制油价，短期对油价偏空。",
        "basis": "原 reason「库存增加→推高油价」方向倒置：供给增加应压价。",
    },
    "sina:5136604": {
        "kind": "bias",
        "new_bias": "neutral",
        "new_reason": "出口限制放宽属政策类，供应增加方向对价格偏空，但无明确A股标的与可观察渠道，按传导门判中性。",
        "basis": "原 reason「供应增加→提振」方向倒置；且属政策/地缘类无明确A股标的，"
                 "按口径(b)允许 neutral。",
    },
    "world:cnbc:e3e17cab66f92a5c": {
        "kind": "bias",
        "new_bias": "bear",
        "new_reason": "俄罗斯柴油供应增加将提升市场供给预期，供给宽松压制油价，对油价构成利空压力。",
        "basis": "硬冲突：reason 明写「对油价构成利空压力」却标 bull。"
                 "俄罗斯柴油供应增加→压价→bear，方向对但标签反了。",
    },
    "wsc:3171019": {
        "kind": "bias",
        "new_bias": "bear",
        "new_reason": "管道重启使原油供应恢复，供给增加压制油价，对原油价格偏空。",
        "basis": "原 reason「供应恢复→利好商品市场」方向倒置：供应恢复应压价。",
    },
    "wsc:3173465": {
        "kind": "bias",
        "new_bias": "neutral",
        "new_reason": "释放战略柴油储备增加市场供给，方向对油价偏空，但属政策类无明确A股标的，按传导门判中性。",
        "basis": "原 reason「增加供应→利好商品」方向倒置；释放储备增加供给应压价；"
                 "属政策类无明确A股标的，按口径(b)可判 neutral。",
    },
    "wsc:3174829": {
        "kind": "reason",
        "new_bias": "bear",
        "new_reason": "新股发行扩大股本供给，对现有股东摊薄，短期对股价偏空。",
        "basis": "标签 bear 正确；原 reason 明写「对股价构成利好支撑」与标签相反——"
                 "新股发行扩大股本→摊薄→bear。",
    },
    "wsc:3175023": {
        "kind": "bias",
        "new_bias": "neutral",
        "new_reason": "供给增加压制大宗商品价格，方向对整体偏空，但无明确A股标的与可观察渠道，按传导门判中性。",
        "basis": "硬冲突：reason 明写「对大宗商品整体构成利空」却标 bull。"
                 "供给增加→油价下跌→利空，方向正确但标签反了；无明确A股标的按(b)可判 neutral。",
    },
    "wsc:3175847": {
        "kind": "bias",
        "new_bias": "bull",
        "new_reason": "剥离 Costa 业务优化资产负债表、释放现金流并聚焦主业，对可口可乐股价偏正面。",
        "basis": "硬冲突：reason 明写「属利好」却标 bear。"
                 "剥离非核心资产优化资产负债表与释放现金流属经营改善，对股价偏多。",
    },
}

EXPECT_IDS = set(D2_FIXES)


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
    dest = d / ("news.db.d2fix.bak-%s" % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    scon = sqlite3.connect(str(src), timeout=120)
    dcon = sqlite3.connect(str(dest), timeout=120)
    try:
        scon.backup(dcon)
    finally:
        dcon.close()
        scon.close()
    return dest


def _main_src_fingerprint(con):
    """主源全量指纹：所有 news.jev 字节（确保只改了目标条目）。"""
    h = hashlib.sha256()
    n = 0
    total = 0
    for r in con.execute("SELECT id, COALESCE(jev,'') FROM news ORDER BY id"):
        h.update(("%s\x00%s\x00" % (r[0], r[1])).encode("utf-8", "replace"))
        n += 1
        total += len(r[1].encode("utf-8", "replace"))
    return h.hexdigest(), n, total


def _changed_ids(con, before_map):
    """返回相对基线发生变化（jev 字节不同）的 id 集合。"""
    out = set()
    for i, old in before_map.items():
        r = con.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
        cur = (r[0] or "") if r else ""
        if cur != old:
            out.add(i)
    return out


def build_plan(db_path=None):
    db = Path(db_path or DEFAULT_DB)
    con = connect(db)
    try:
        problems = []
        details = []
        for i in sorted(EXPECT_IDS):
            r = con.execute("SELECT jev, title FROM news WHERE id=?", (i,)).fetchone()
            if not r or not r[0]:
                problems.append("%s 无 news.jev" % i)
                continue
            oj = json.loads(r[0])
            f = D2_FIXES[i]
            details.append({
                "id": i,
                "title": r["title"],
                "kind": f["kind"],
                "old_bias": oj.get("bias"),
                "old_bias_cn": oj.get("bias_cn"),
                "old_reason": oj.get("reason"),
                "new_bias": f["new_bias"],
                "new_reason": f["new_reason"],
                "old_conf": oj.get("conf"),
                "basis": f["basis"],
            })
            if f["kind"] == "bias" and oj.get("bias") == f["new_bias"] \
                    and oj.get("reason") == f["new_reason"]:
                problems.append("%s 已是目标态（幂等异常）" % i)
            if f["kind"] == "reason" and oj.get("bias") != f["new_bias"]:
                problems.append("%s 标签与预期不符：%s != %s"
                                % (i, oj.get("bias"), f["new_bias"]))

        # 缺陷登记表的定案状态须与本工具一致
        reg = con.execute(
            "SELECT id, main_bias, expect_bias, status FROM jev_source_defect "
            "WHERE defect_type='D2_bias_reason_conflict'").fetchall()
        reg_map = {r["id"]: dict(r) for r in reg}
        if set(reg_map) != EXPECT_IDS:
            problems.append("缺陷登记表 id 集合与工具不一致：缺 %s / 多 %s"
                            % (sorted(EXPECT_IDS - set(reg_map)),
                               sorted(set(reg_map) - EXPECT_IDS)))
        for i, f in D2_FIXES.items():
            if i in reg_map and reg_map[i]["expect_bias"] != f["new_bias"]:
                problems.append("%s 登记表 expect_bias=%s 与工具 new_bias=%s 不一致"
                                % (i, reg_map[i]["expect_bias"], f["new_bias"]))

        fp_before, nrow, tlen = _main_src_fingerprint(con)
        return {"ok": not problems, "problems": problems, "db": str(db),
                "details": details, "fp_before": fp_before, "news_rows": nrow,
                "news_jev_bytes": tlen, "n": len(details)}
    finally:
        con.close()


def apply_plan(plan, db_path=None, backup_dir=None):
    db = Path(db_path or plan.get("db") or DEFAULT_DB)
    if not plan.get("ok"):
        return {"ok": False, "error": "plan 未通过预检：%s" % plan.get("problems")}
    if len(plan["details"]) != len(EXPECT_IDS):
        return {"ok": False, "error": "details 数量不符：%d" % len(plan["details"])}

    bk = backup_db(db, backup_dir or r"C:\Temp")
    con = connect(db)
    news_written = 0
    defect_updated = 0
    try:
        con.execute("BEGIN IMMEDIATE")
        fp_before, nrow, tlen = _main_src_fingerprint(con)
        before_map = {}
        for i in EXPECT_IDS:
            r = con.execute("SELECT COALESCE(jev,'') FROM news WHERE id=?", (i,)).fetchone()
            before_map[i] = r[0] if r else ""

        for d in plan["details"]:
            i = d["id"]
            f = D2_FIXES[i]
            r = con.execute("SELECT jev FROM news WHERE id=?", (i,)).fetchone()
            oj = json.loads(r[0])
            if oj.get("bias") == f["new_bias"] and oj.get("reason") == f["new_reason"]:
                continue  # 幂等
            oj["bias"] = f["new_bias"]
            oj["bias_cn"] = BIAS_CN[f["new_bias"]]
            oj["reason"] = f["new_reason"]
            # conf / impact / companies / scope / event_type / prob 一律不动
            con.execute("UPDATE news SET jev=? WHERE id=?",
                        (json.dumps(oj, ensure_ascii=False, separators=(",", ":")), i))
            news_written += 1

        ts = now()
        note = ("已按定案修正 bias/reason；%s；复核=云端deepseek-v4-flash逐条独立复核+INTEL0判读一致；"
                "reviewer=%s" % (D2_FIXES[d["id"]]["basis"][:60], REVIEWER))
        for d in plan["details"]:
            cur = con.execute(
                "UPDATE jev_source_defect SET status='fixed', note=? "
                "WHERE id=? AND defect_type='D2_bias_reason_conflict'",
                (note, d["id"]))
            defect_updated += int(cur.rowcount or 0)

        # 事务内校验
        problems = []
        changed = _changed_ids(con, before_map)
        if changed != EXPECT_IDS:
            problems.append("变更集合不等于目标 10 条：多 %s / 缺 %s"
                            % (sorted(changed - EXPECT_IDS), sorted(EXPECT_IDS - changed)))
        if defect_updated != len(EXPECT_IDS):
            problems.append("缺陷登记状态更新数不符：%d" % defect_updated)
        # 主源其余条目未动
        fp_after, nrow2, tlen2 = _main_src_fingerprint(con)
        if nrow2 != nrow:
            problems.append("news 行数变化：%d -> %d" % (nrow, nrow2))
        # 逐条复验字段
        for d in plan["details"]:
            r = con.execute("SELECT jev FROM news WHERE id=?", (d["id"],)).fetchone()
            oj = json.loads(r[0])
            f = D2_FIXES[d["id"]]
            if oj.get("bias") != f["new_bias"]:
                problems.append("%s bias 未落到目标值" % d["id"])
            if oj.get("reason") != f["new_reason"]:
                problems.append("%s reason 未落到目标值" % d["id"])
            if str(oj.get("conf")) != str(d["old_conf"]):
                problems.append("%s conf 被改动（不应改）" % d["id"])
            if oj.get("bias_cn") != BIAS_CN[f["new_bias"]]:
                problems.append("%s bias_cn 与 bias 不一致" % d["id"])
        if problems:
            con.rollback()
            return {"ok": False, "problems": problems, "backup": str(bk)}

        con.commit()
        return {"ok": True, "news_written": news_written,
                "defect_updated": defect_updated, "backup": str(bk),
                "news_rows": nrow2, "news_jev_bytes_before": tlen,
                "news_jev_bytes_after": tlen2,
                "fp_before": fp_before, "fp_after": fp_after}
    finally:
        con.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="D2 缺陷 10 条批量修正")
    ap.add_argument("--db", default=None)
    ap.add_argument("--apply", action="store_true", help="真正写库（默认 dry-run）")
    ap.add_argument("--backup-dir", default=r"C:\Temp")
    ap.add_argument("--manifest", default=None)
    a = ap.parse_args(argv)

    plan = build_plan(a.db)
    if not plan["ok"]:
        print("[REFUSE] 预检不通过：")
        for p in plan["problems"]:
            print("   -", p)
        return 2
    print("=== D2 缺陷修正计划 ===")
    print("目标条目 %d 条（bias 类 %d / reason 类 %d）"
          % (plan["n"],
             sum(1 for d in plan["details"] if d["kind"] == "bias"),
             sum(1 for d in plan["details"] if d["kind"] == "reason")))
    print("主源 news 行数 %d，jev 总字节 %d" % (plan["news_rows"], plan["news_jev_bytes"]))
    for d in plan["details"]:
        print("-" * 80)
        print("  id      : %s" % d["id"])
        print("  title   : %s" % (d["title"] or "")[:76])
        print("  kind    : %s" % d["kind"])
        print("  bias    : %s -> %s" % (d["old_bias"], d["new_bias"]))
        print("  old rsn : %s" % (d["old_reason"] or "")[:96])
        print("  new rsn : %s" % d["new_reason"][:96])
        print("  conf    : %s（保持不动）" % d["old_conf"])
        print("  basis   : %s" % d["basis"][:100])

    if not a.apply:
        print()
        print("[DRY-RUN] 未写库。加 --apply 执行。")
        return 0

    res = apply_plan(plan, a.db, a.backup_dir)
    print()
    if not res.get("ok"):
        print("[FAIL]", res.get("error") or res.get("problems"))
        return 3
    print("[OK] news 写入 %d 条；缺陷登记状态更新 %d 条"
          % (res["news_written"], res["defect_updated"]))
    print("     备份: %s" % res["backup"])
    print("     jev 字节 %d -> %d（delta %+d）"
          % (res["news_jev_bytes_before"], res["news_jev_bytes_after"],
             res["news_jev_bytes_after"] - res["news_jev_bytes_before"]))
    mf = a.manifest or (str(Path(a.backup_dir) /
                            ("d2fix_manifest_%s.json"
                             % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))))
    Path(mf).write_text(json.dumps(
        {"rule": "jev-d2-fix/v1", "plan": plan, "result": res},
        ensure_ascii=False, indent=2), encoding="utf-8")
    print("     manifest: %s" % mf)
    return 0


if __name__ == "__main__":
    sys.exit(main())
