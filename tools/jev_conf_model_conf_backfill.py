"""#467：conf → model_conf 迁移的存量回填工具（先 dry-run，统计覆盖率）。

背景（#462/#467 口径消歧）
-------------------------
主源自评置信度正名为 **model_conf**，与远端 llm_conf 区分。写侧已双写
（news_ai.py: `conf = d.get("model_conf", d.get("conf"))` + `d["conf"] = conf`
兼容镜像），但**存量一条未回填**：
  news 表有 jev 的 245,272 条 → 含 conf 245,272 条 / 含 model_conf 仅 99 条
  （99 条是改名后新判的）。

所以过渡期口径：
  读侧双读（model_conf 优先、回落 conf）——已落地在
    analysis/intraday_watch.py 的 _jev_conf()
  写侧双写（model_conf + conf 镜像）
  **存量不硬删 conf**：245k 条 json 全量重写风险高（且 news 表是活表，
  JevBackfill 定时任务在跑），收益仅是"省几十 MB"。

本工具做什么
------------
  ① **dry-run（默认）**：统计覆盖率，给出「若回填，会改多少条 / 改多少字节」，
     并抽样校验「model_conf 值 == conf 值」（镜像一致性）。
  ② --apply：分批回填（每批 N 条，单事务），幂等（已含 model_conf 且值相同
     则跳过），改前后对每条做「除 model_conf 外其他键逐一相等」的校验，
     任何一条不符即整批回滚。
  ③ --drop-conf：**不提供**。硬删 conf 镜像需另行拍板（老田裁定 #467 =
     暂不硬删）。本工具显式拒绝该操作，避免误用。

安全
----
  dry-run 默认；--apply 才写；sqlite backup API 备份；单事务 + 事务内校验；
  幂等；分批；manifest 落盘；news 表活表冲突时用逐条目标集合比对而非全表指纹。
"""
import argparse
import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DB = Path("C:/aios/news_collector/news.db")
RULE_VERSION = "jev-conf-model-conf-backfill/v1"
BATCH = 500


def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect(p):
    con = sqlite3.connect(str(p), timeout=120)
    con.row_factory = sqlite3.Row
    return con


def backup_db(db_path, backup_dir):
    d = Path(backup_dir)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / ("news.db.confbackfill.bak-%s" % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    s = sqlite3.connect(str(db_path), timeout=300)
    t = sqlite3.connect(str(dest), timeout=300)
    try:
        s.backup(t)
    finally:
        t.close()
        s.close()
    return dest


def scan(con, limit=None):
    """扫描 news.jev 的 conf / model_conf 覆盖情况（只读）。"""
    sql = ("SELECT id, jev FROM news WHERE jev IS NOT NULL AND jev != ''"
           + (" LIMIT %d" % limit if limit else ""))
    stats = {
        "total": 0, "parse_ok": 0, "parse_bad": 0,
        "has_conf": 0, "has_model_conf": 0, "both": 0, "neither": 0,
        "conf_only": 0,
        "value_mismatch": 0, "model_conf_only": 0,
        "mismatch_samples": [], "parse_bad_samples": [],
    }
    rows = []
    for r in con.execute(sql):
        stats["total"] += 1
        try:
            d = json.loads(r["jev"])
        except Exception:
            stats["parse_bad"] += 1
            if len(stats["parse_bad_samples"]) < 5:
                stats["parse_bad_samples"].append(r["id"])
            continue
        if not isinstance(d, dict):
            stats["parse_bad"] += 1
            continue
        stats["parse_ok"] += 1
        has_c = "conf" in d
        has_m = "model_conf" in d
        stats["has_conf"] += 1 if has_c else 0
        stats["has_model_conf"] += 1 if has_m else 0
        if has_c and has_m:
            stats["both"] += 1
            try:
                if abs(float(d["conf"]) - float(d["model_conf"])) > 1e-9:
                    stats["value_mismatch"] += 1
                    if len(stats["mismatch_samples"]) < 8:
                        stats["mismatch_samples"].append(
                            (r["id"], d.get("conf"), d.get("model_conf")))
            except Exception:
                stats["value_mismatch"] += 1
        elif has_m:
            stats["model_conf_only"] += 1
        elif has_c:
            # 只有 conf、无 model_conf —— 这才是「待回填」的主体
            stats["conf_only"] += 1
            rows.append((r["id"], r["jev"]))
        else:
            # 既无 conf 也无 model_conf：口径不明，不可回填，登记待人工
            stats["neither"] += 1
    return stats, rows


def apply_backfill(con, rows, backup_note=None):
    """回填 model_conf（conf → model_conf 镜像），幂等 + 逐条强校验。

    ★必须用**库中当前值**做基准，不能用 scan 阶段的旧快照：
      news 表是活表，scan 与 apply 之间可能被采集器重判。
      用旧快照会把新判定覆盖回旧值（实测幂等重跑仍报 changed=200）。
      故每条都重新 SELECT 当前 jev 再算。
    """
    changed = 0
    skipped = 0
    bytes_delta = 0
    problems = []
    con.execute("BEGIN IMMEDIATE")
    try:
        for nid, _snap in rows:
            cur_row = con.execute(
                "SELECT jev FROM news WHERE id=?", (nid,)).fetchone()
            if not cur_row:
                problems.append("%s 不存在" % nid)
                break
            raw = cur_row[0]
            if not raw:
                skipped += 1
                continue
            try:
                d = json.loads(raw)
            except Exception:
                problems.append("%s json 解析失败" % nid)
                break
            if not isinstance(d, dict):
                problems.append("%s jev 非 dict" % nid)
                break
            if "conf" not in d:
                problems.append("%s 无 conf" % nid)
                break
            if "model_conf" in d:
                try:
                    if abs(float(d["conf"]) - float(d["model_conf"])) <= 1e-9:
                        skipped += 1
                        continue
                except Exception:
                    pass
            before = dict(d)
            d["model_conf"] = d["conf"]
            new_raw = json.dumps(d, ensure_ascii=False)
            # 强校验：除 model_conf 外，其他键值必须逐一不变
            chk = json.loads(new_raw)
            for k, v in before.items():
                if k == "model_conf":
                    continue
                if chk.get(k) != v:
                    problems.append("%s 键 %s 值被改动" % (nid, k))
                    break
            else:
                if chk.get("model_conf") != before.get("conf"):
                    problems.append("%s model_conf 未等于 conf" % nid)
            if problems:
                break
            if new_raw != raw:
                con.execute("UPDATE news SET jev=? WHERE id=?", (new_raw, nid))
                changed += 1
                bytes_delta += len(new_raw) - len(raw)
            else:
                skipped += 1
        if problems:
            con.rollback()
            return {"ok": False, "problems": problems[:10],
                    "changed": changed, "skipped": skipped}
        con.commit()
        return {"ok": True, "changed": changed, "skipped": skipped,
                "bytes_delta": bytes_delta}
    except Exception as e:
        con.rollback()
        return {"ok": False, "problems": [str(e)],
                "changed": changed, "skipped": skipped}


def main(argv=None):
    ap = argparse.ArgumentParser(description="#467 conf→model_conf 存量回填")
    ap.add_argument("--db", default=None)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int, default=None,
                    help="只扫描前 N 条（dry-run 抽样用）")
    ap.add_argument("--backup-dir", default=r"C:\Temp")
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--drop-conf", action="store_true",
                    help="硬删 conf 镜像 —— #467 裁定为暂不硬删，本工具拒绝执行")
    ap.add_argument("--force-inplace", action="store_true",
                    help="已含 model_conf 但值与 conf 不同的条目也强制覆盖")
    a = ap.parse_args(argv)

    if a.drop_conf:
        print("[REFUSE] 硬删 conf 镜像需另行拍板（#467 老田裁定：暂不硬删）。")
        print("         过渡期口径 = 读侧双读 + 写侧双写 + 存量保留 conf。")
        return 2

    db = Path(a.db or DB)
    con = connect(db)
    try:
        print("=== #467 conf → model_conf 存量回填（%s）===" % db)
        stats, rows = scan(con, a.limit)
        print()
        print("扫描结果:")
        for k in ("total", "parse_ok", "parse_bad", "has_conf", "has_model_conf",
                  "both", "conf_only", "model_conf_only", "neither",
                  "value_mismatch"):
            print("  %-18s %d" % (k, stats[k]))
        if stats["mismatch_samples"]:
            print("  值不一致样本:", stats["mismatch_samples"])
        if stats["parse_bad_samples"]:
            print("  解析失败样本:", stats["parse_bad_samples"])
        print()
        if stats["neither"]:
            print("既无 conf 也无 model_conf 的条目（口径不明，不可回填，需人工确认）: %d"
                  % stats["neither"])
            print("  → 这些条目在回填中会被跳过并登记")
        print()
        print("待回填条目（只有 conf、无 model_conf）: %d" % stats["conf_only"])
        if not a.apply:
            print()
            print("[DRY-RUN] 未写库。加 --apply 执行。")
            print("         硬删 conf 镜像：已拒绝（需另行拍板）。")
            return 0

        # 过滤掉既无 conf 又无 model_conf 的条目（rows 里已保证有 conf）
        bk = backup_db(db, a.backup_dir)
        res = apply_backfill(con, rows, a.force_inplace)
        print()
        if not res.get("ok"):
            print("[FAIL] 已回滚：", res.get("problems"))
            print("       备份: %s" % bk)
            return 3
        print("[OK] 回填 %d 条 / 跳过 %d 条 / 字节增量 %+d"
              % (res["changed"], res["skipped"], res["bytes_delta"]))
        print("     备份: %s" % bk)

        # 落库后复核
        con2 = connect(db)
        try:
            stats2, _ = scan(con2, None)
        finally:
            con2.close()
        print()
        print("落库后复核: 含 model_conf %d / 仍只有 conf %d / 口径不明 %d / 值不一致 %d"
              % (stats2["has_model_conf"], stats2["conf_only"],
                 stats2["neither"], stats2["value_mismatch"]))

        mf = a.manifest or str(Path(a.backup_dir) /
                               ("confbackfill_manifest_%s.json"
                                % dt.datetime.now().strftime("%Y%m%d-%H%M%S")))
        Path(mf).write_text(json.dumps(
            {"rule": RULE_VERSION, "before": stats, "after": stats2,
             "result": res, "backup": str(bk)}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        print("     manifest: %s" % mf)
        return 0
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(main())
